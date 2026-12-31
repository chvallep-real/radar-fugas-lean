from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from app.models import (
    AuditAction,
    DecisionCreate,
    DecisionState,
    FugaCreate,
    calcular_resumen,
    create_audit_log,
    create_audit_logs,
    create_fuga_with_audit,
    get_fuga,
    get_latest_decision_states,
    init_db,
    list_audit_logs,
    list_fugas,
    update_fuga_with_audit,
)
from app.services.baseline import clasificar_semaforo, evaluar_fuga
from app.services.exporter import export_fugas_csv
from app.services.sanitizer import format_pii_summary, sanitize_fields, sanitize_text

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["mxn"] = lambda value: f"${value:,.2f} MXN"
templates.env.filters["horas"] = lambda value: f"{value:,.2f} h"

_FUGA_TEXT_LIMITS: dict[str, int] = {
    "giro": 120,
    "proceso": 200,
    "responsable": 120,
}
_PII_PLACEHOLDERS: dict[str, str] = {
    "EMAIL": "[EMAIL_OCULTO]",
    "CURP": "[CURP_OCULTO]",
    "RFC": "[RFC_OCULTO]",
    "TEL": "[TEL_OCULTO]",
}
_PII_STATE_SECRET = secrets.token_bytes(32)


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _encode_pii_state(state: dict[str, dict[str, object]]) -> str:
    if not state:
        return ""
    payload = json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(_PII_STATE_SECRET, payload, hashlib.sha256).hexdigest()
    encoded = base64.urlsafe_b64encode(payload).decode("ascii")
    return f"{encoded}.{sig}"


def _decode_pii_state(token: str) -> dict[str, dict[str, object]]:
    if not token or "." not in token:
        return {}
    encoded, sig = token.rsplit(".", 1)
    try:
        payload = base64.urlsafe_b64decode(encoded.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return {}
    expected_sig = hmac.new(_PII_STATE_SECRET, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return {}
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _merge_pii_counts(*count_maps: dict[str, int]) -> dict[str, int]:
    merged: dict[str, int] = {}
    for pii_type in _PII_PLACEHOLDERS:
        total = sum(counts.get(pii_type, 0) for counts in count_maps)
        if total > 0:
            merged[pii_type] = total
    return merged


_EDITABLE_FIELDS: tuple[str, ...] = (
    "giro",
    "proceso",
    "frecuencia_semanal",
    "minutos_por_incidente",
    "costo_hora_estimado_mxn",
    "responsable",
    "tiene_datos_accesibles",
)


def _process_fuga_form(
    valores: dict[str, object],
    pii_state: str,
    *,
    extra_text_limits: dict[str, int] | None = None,
) -> tuple[FugaCreate | None, dict[str, int], list[str], dict[str, object], str]:
    prior_state = _decode_pii_state(pii_state)
    text_limits = {**_FUGA_TEXT_LIMITS, **(extra_text_limits or {})}

    preserved_fields: dict[str, str] = {}
    preserved_counts: dict[str, dict[str, int]] = {}
    preserved_baselines: dict[str, dict[str, int]] = {}
    effective_limits: dict[str, int] = dict(text_limits)
    validation_valores = {k: v for k, v in valores.items() if k in _EDITABLE_FIELDS}
    extra_errors: list[str] = []

    for field, limit in text_limits.items():
        stripped = str(valores.get(field, "")).strip()
        entry = prior_state.get(field)
        if isinstance(entry, dict) and isinstance(entry.get("c"), dict):
            prior_counts = entry["c"]
            prior_baselines = entry.get("b") if isinstance(entry.get("b"), dict) else {}
            prior_excess = max(0, int(entry.get("x", 0))) if isinstance(entry.get("x"), int) else 0
            if entry.get("h") == _hash_text(stripped):
                preserved_fields[field] = stripped
                preserved_counts[field] = {
                    k: int(v)
                    for k, v in prior_counts.items()
                    if k in _PII_PLACEHOLDERS and int(v) > 0
                }
                preserved_baselines[field] = {
                    k: int(v)
                    for k, v in prior_baselines.items()
                    if k in _PII_PLACEHOLDERS and int(v) > 0
                }
                effective_limits[field] = max(limit, len(stripped))
                if field in _FUGA_TEXT_LIMITS:
                    validation_valores[field] = "x"
                continue

            carried = {}
            for pii_type, placeholder in _PII_PLACEHOLDERS.items():
                prior_qty = int(prior_counts.get(pii_type, 0))
                if prior_qty <= 0:
                    continue
                baseline_qty = max(0, int(prior_baselines.get(pii_type, 0)))
                remaining_generated = max(0, stripped.count(placeholder) - baseline_qty)
                kept = min(prior_qty, remaining_generated)
                if kept > 0:
                    carried[pii_type] = kept
            if carried:
                preserved_counts[field] = carried

            has_placeholder = any(ph in stripped for ph in _PII_PLACEHOLDERS.values())
            if prior_excess > 0 and has_placeholder:
                effective_limits[field] = limit + prior_excess
                if field in _FUGA_TEXT_LIMITS and 1 <= len(stripped) <= effective_limits[field]:
                    validation_valores[field] = "x"

        if field not in _FUGA_TEXT_LIMITS and len(stripped) > effective_limits[field]:
            extra_errors.append(
                f"El campo {field} no puede exceder {effective_limits[field]} caracteres."
            )

    errores: list[str] = list(extra_errors)
    payload: FugaCreate | None = None
    try:
        payload = FugaCreate(**validation_valores)
    except ValidationError as exc:
        errores = [err["msg"] for err in exc.errors()] + extra_errors

    if errores or payload is None:
        sanitized_valores: dict[str, str] = {}
        next_state: dict[str, dict[str, object]] = {}
        for field, limit in text_limits.items():
            if field in preserved_fields:
                sanitized_valores[field] = preserved_fields[field]
                next_state[field] = {
                    "h": _hash_text(preserved_fields[field]),
                    "c": preserved_counts.get(field, {}),
                    "b": preserved_baselines.get(field, {}),
                    "x": max(0, len(preserved_fields[field]) - limit),
                }
                continue
            stripped = str(valores.get(field, "")).strip()
            if len(stripped) > effective_limits[field]:
                sanitized_valores[field] = ""
                continue
            result = sanitize_text(stripped)
            sanitized_valores[field] = result.texto_sanitizado
            carried_for_field = preserved_counts.get(field, {})
            combined = _merge_pii_counts(carried_for_field, result.conteo_por_tipo)
            excess = max(0, len(result.texto_sanitizado) - limit)
            if combined or excess > 0:
                baseline_for_field = {
                    pii_type: max(
                        0,
                        stripped.count(placeholder) - carried_for_field.get(pii_type, 0),
                    )
                    for pii_type, placeholder in _PII_PLACEHOLDERS.items()
                    if stripped.count(placeholder) > carried_for_field.get(pii_type, 0)
                }
                next_state[field] = {
                    "h": _hash_text(result.texto_sanitizado),
                    "c": combined,
                    "b": baseline_for_field,
                    "x": excess,
                }
        valores_seguros = {**valores, **sanitized_valores}
        return None, {}, errores, valores_seguros, _encode_pii_state(next_state)

    fields_to_sanitize = {
        field: str(valores.get(field, "")).strip()
        for field in text_limits
        if field not in preserved_fields
    }
    sanitized_new, new_pii_counts = sanitize_fields(fields_to_sanitize)
    final_text = {**preserved_fields, **sanitized_new}
    fuga_updates = {k: v for k, v in final_text.items() if k in _FUGA_TEXT_LIMITS}
    payload = payload.model_copy(update=fuga_updates)
    pii_counts = _merge_pii_counts(*preserved_counts.values(), new_pii_counts)
    return payload, pii_counts, [], {**valores, **final_text}, ""


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db(getattr(app.state, "db_path", None))
    yield


app = FastAPI(title="Radar de Fugas Lean", lifespan=lifespan)


def _db_path_for(request: Request) -> Path | str | None:
    return getattr(request.app.state, "db_path", None)


def _verify_same_origin(request: Request) -> None:
    sec_fetch_site = request.headers.get("sec-fetch-site")
    if sec_fetch_site is not None and sec_fetch_site.lower() not in {"same-origin", "none"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Origen no permitido")

    host = request.headers.get("host", "").lower()
    origin = request.headers.get("origin")
    if origin is not None:
        if urlsplit(origin).netloc.lower() != host:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Origen no permitido")
        return

    referer = request.headers.get("referer")
    if referer is not None and urlsplit(referer).netloc.lower() != host:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Origen no permitido")


_VALID_SEMAFOROS: frozenset[str] = frozenset({"ROJO", "AMARILLO", "VERDE"})
_ESTADO_ALIASES: dict[str, DecisionState] = {
    "PENDIENTE": "PENDIENTE",
    "APROBADO": "APROBADO",
    "APROBADO_HUMANO": "APROBADO",
    "RECHAZADO": "RECHAZADO",
    "RECHAZADO_HUMANO": "RECHAZADO",
}
_VALID_ORDENES: frozenset[str] = frozenset(
    {"recientes", "antiguos", "impacto_desc", "impacto_asc"}
)


def _query_dashboard_fugas(
    db_path: Path | str | None,
    semaforo: str = "",
    giro: str = "",
    estado: str = "",
    orden: str = "",
) -> dict[str, object]:
    todas_fugas = list_fugas(db_path)
    resumen = calcular_resumen(todas_fugas)
    semaforos = {fuga.id: clasificar_semaforo(fuga) for fuga in todas_fugas}
    decision_map = get_latest_decision_states(db_path)
    estados: dict[int, DecisionState] = {
        fuga.id: decision_map.get(fuga.id, "PENDIENTE") for fuga in todas_fugas
    }
    giros_lookup: dict[str, str] = {}
    for giro_val in sorted((fuga.giro for fuga in todas_fugas), key=str.casefold):
        giros_lookup.setdefault(giro_val.casefold(), giro_val)
    giros_disponibles = list(giros_lookup.values())

    filtros_ignorados: list[str] = []

    semaforo_raw = semaforo.strip().upper()
    if semaforo_raw in _VALID_SEMAFOROS:
        semaforo_activo = semaforo_raw
    else:
        if semaforo_raw:
            filtros_ignorados.append("semáforo")
        semaforo_activo = ""

    estado_raw = estado.strip().upper()
    if estado_raw in _ESTADO_ALIASES:
        estado_activo = _ESTADO_ALIASES[estado_raw]
    else:
        if estado_raw:
            filtros_ignorados.append("estado")
        estado_activo = ""

    giro_raw = giro.strip()
    giro_activo = giros_lookup.get(giro_raw.casefold(), giro_raw) if giro_raw else ""

    orden_raw = orden.strip().lower()
    if orden_raw in _VALID_ORDENES:
        orden_activo = orden_raw
    else:
        if orden_raw:
            filtros_ignorados.append("orden")
        orden_activo = "recientes"

    fugas_filtradas = [
        fuga
        for fuga in todas_fugas
        if (not semaforo_activo or semaforos[fuga.id].color == semaforo_activo)
        and (not giro_activo or fuga.giro.casefold() == giro_activo.casefold())
        and (not estado_activo or estados[fuga.id] == estado_activo)
    ]

    if orden_activo == "antiguos":
        fugas_filtradas.sort(key=lambda f: (f.created_at, f.id))
    elif orden_activo == "impacto_desc":
        fugas_filtradas.sort(key=lambda f: (f.perdida_mensual_mxn, f.id), reverse=True)
    elif orden_activo == "impacto_asc":
        fugas_filtradas.sort(key=lambda f: (f.perdida_mensual_mxn, f.id))
    else:
        fugas_filtradas.sort(key=lambda f: (f.created_at, f.id), reverse=True)

    resumen_visible = calcular_resumen(fugas_filtradas)
    hay_filtros = bool(semaforo_activo or giro_activo or estado_activo)
    export_params = {
        k: v
        for k, v in (
            ("semaforo", semaforo_activo),
            ("giro", giro_activo),
            ("estado", estado_activo),
            ("orden", orden_activo if orden_activo != "recientes" else ""),
        )
        if v
    }
    export_url = (
        f"/casos/exportar?{urlencode(export_params)}" if export_params else "/casos/exportar"
    )

    return {
        "fugas": fugas_filtradas,
        "resumen": resumen,
        "resumen_visible": resumen_visible,
        "semaforos": semaforos,
        "estados": estados,
        "giros_disponibles": giros_disponibles,
        "filtros": {
            "semaforo": semaforo_activo,
            "giro": giro_activo,
            "estado": estado_activo,
            "orden": orden_activo,
        },
        "hay_filtros": hay_filtros,
        "filtros_ignorados": filtros_ignorados,
        "export_url": export_url,
    }


@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request,
    semaforo: str = "",
    giro: str = "",
    estado: str = "",
    orden: str = "",
) -> HTMLResponse:
    context = _query_dashboard_fugas(
        _db_path_for(request),
        semaforo=semaforo,
        giro=giro,
        estado=estado,
        orden=orden,
    )
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context=context,
    )


@app.get("/casos/exportar")
def exportar_csv(
    request: Request,
    semaforo: str = "",
    giro: str = "",
    estado: str = "",
    orden: str = "",
) -> Response:
    _verify_same_origin(request)
    db_path = _db_path_for(request)
    data = _query_dashboard_fugas(
        db_path,
        semaforo=semaforo,
        giro=giro,
        estado=estado,
        orden=orden,
    )
    fugas_filtradas = data["fugas"]
    semaforos = data["semaforos"]
    estados = data["estados"]
    filtros = data["filtros"]

    csv_content = export_fugas_csv(fugas_filtradas, semaforos, estados)

    giro_seguro = sanitize_text(str(filtros["giro"])).texto_sanitizado
    detalle = (
        f"Exportación CSV: {len(fugas_filtradas)} fila(s). "
        f"Filtros: semaforo={filtros['semaforo'] or 'todos'}, "
        f"giro={giro_seguro or 'todos'}, "
        f"estado={filtros['estado'] or 'todos'}, "
        f"orden={filtros['orden']}."
    )
    create_audit_log(
        caso_id=None,
        accion="EXPORTACION_CSV",
        actor="sistema",
        detalle=detalle,
        db_path=db_path,
    )

    return Response(
        content=csv_content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="radar_fugas.csv"'},
    )


@app.get("/captura", response_class=HTMLResponse)
def captura(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="captura.html",
        context={
            "errores": [],
            "valores": {},
            "pii_state": "",
        },
    )


@app.post("/casos", response_class=HTMLResponse)
def crear_caso(
    request: Request,
    giro: str = Form(...),
    proceso: str = Form(...),
    frecuencia_semanal: float = Form(...),
    minutos_por_incidente: float = Form(...),
    costo_hora_estimado_mxn: float = Form(...),
    responsable: str = Form(...),
    tiene_datos_accesibles: bool = Form(False),
    pii_state: str = Form(""),
):
    _verify_same_origin(request)
    valores: dict[str, object] = {
        "giro": giro,
        "proceso": proceso,
        "frecuencia_semanal": frecuencia_semanal,
        "minutos_por_incidente": minutos_por_incidente,
        "costo_hora_estimado_mxn": costo_hora_estimado_mxn,
        "responsable": responsable,
        "tiene_datos_accesibles": tiene_datos_accesibles,
    }
    payload, pii_counts, errores, valores_seguros, next_pii_state = _process_fuga_form(
        valores, pii_state
    )
    if errores or payload is None:
        return templates.TemplateResponse(
            request=request,
            name="captura.html",
            context={
                "errores": errores,
                "valores": valores_seguros,
                "pii_state": next_pii_state,
            },
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    db_path = _db_path_for(request)
    audit_entries: list[tuple[AuditAction, str, str]] = [
        (
            "CREACION",
            payload.responsable,
            f"Caso registrado para proceso «{payload.proceso}».",
        )
    ]
    if pii_counts:
        audit_entries.append(("PII_ENMASCARADA", "sistema", format_pii_summary(pii_counts)))

    fuga = create_fuga_with_audit(payload, audit_entries, db_path)
    redirect_url = f"/casos/{fuga.id}?pii_enmascarada=1" if pii_counts else f"/casos/{fuga.id}"

    return RedirectResponse(
        url=redirect_url,
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/casos/{caso_id}/editar", response_class=HTMLResponse)
def editar_caso_vista(request: Request, caso_id: int) -> HTMLResponse:
    db_path = _db_path_for(request)
    fuga = get_fuga(caso_id, db_path)
    if fuga is None:
        raise HTTPException(status_code=404, detail="Caso no encontrado")

    initial_state: dict[str, dict[str, object]] = {}
    for field, limit in _FUGA_TEXT_LIMITS.items():
        current = str(getattr(fuga, field))
        if len(current) > limit:
            initial_state[field] = {
                "h": _hash_text(current),
                "c": {},
                "b": {},
                "x": len(current) - limit,
            }

    return templates.TemplateResponse(
        request=request,
        name="editar.html",
        context={
            "fuga": fuga,
            "errores": [],
            "valores": {
                "giro": fuga.giro,
                "proceso": fuga.proceso,
                "frecuencia_semanal": fuga.frecuencia_semanal,
                "minutos_por_incidente": fuga.minutos_por_incidente,
                "costo_hora_estimado_mxn": fuga.costo_hora_estimado_mxn,
                "responsable": fuga.responsable,
                "tiene_datos_accesibles": fuga.tiene_datos_accesibles,
                "actor": "",
            },
            "pii_state": _encode_pii_state(initial_state),
        },
    )


@app.post("/casos/{caso_id}/editar", response_class=HTMLResponse)
def editar_caso(
    request: Request,
    caso_id: int,
    giro: str = Form(...),
    proceso: str = Form(...),
    frecuencia_semanal: float = Form(...),
    minutos_por_incidente: float = Form(...),
    costo_hora_estimado_mxn: float = Form(...),
    responsable: str = Form(...),
    tiene_datos_accesibles: bool = Form(False),
    actor: str = Form(""),
    pii_state: str = Form(""),
):
    _verify_same_origin(request)
    db_path = _db_path_for(request)
    fuga_actual = get_fuga(caso_id, db_path)
    if fuga_actual is None:
        raise HTTPException(status_code=404, detail="Caso no encontrado")

    valores: dict[str, object] = {
        "giro": giro,
        "proceso": proceso,
        "frecuencia_semanal": frecuencia_semanal,
        "minutos_por_incidente": minutos_por_incidente,
        "costo_hora_estimado_mxn": costo_hora_estimado_mxn,
        "responsable": responsable,
        "tiene_datos_accesibles": tiene_datos_accesibles,
        "actor": actor,
    }
    payload, pii_counts, errores, valores_seguros, next_pii_state = _process_fuga_form(
        valores,
        pii_state,
        extra_text_limits={"actor": 260},
    )
    if errores or payload is None:
        return templates.TemplateResponse(
            request=request,
            name="editar.html",
            context={
                "fuga": fuga_actual,
                "errores": errores,
                "valores": valores_seguros,
                "pii_state": next_pii_state,
            },
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    changed_fields = [
        field
        for field in _EDITABLE_FIELDS
        if getattr(fuga_actual, field) != getattr(payload, field)
    ]
    actor_final = str(valores_seguros.get("actor", "")).strip() or payload.responsable
    if changed_fields:
        detalle_edicion = f"Campos modificados: {', '.join(changed_fields)}."
    else:
        detalle_edicion = "Edición guardada sin cambios en los campos."
    if pii_counts:
        detalle_edicion = f"{detalle_edicion} {format_pii_summary(pii_counts)}."

    audit_entries: list[tuple[AuditAction, str, str]] = [
        ("EDICION", actor_final, detalle_edicion)
    ]
    if pii_counts:
        audit_entries.append(("PII_ENMASCARADA", "sistema", format_pii_summary(pii_counts)))

    updated = update_fuga_with_audit(caso_id, payload, audit_entries, db_path)
    if updated is None:
        raise HTTPException(status_code=404, detail="Caso no encontrado")

    redirect_url = f"/casos/{caso_id}?pii_enmascarada=1" if pii_counts else f"/casos/{caso_id}"
    return RedirectResponse(
        url=redirect_url,
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/casos/{caso_id}", response_class=HTMLResponse)
def detalle_caso(request: Request, caso_id: int) -> HTMLResponse:
    db_path = _db_path_for(request)
    fuga = get_fuga(caso_id, db_path)
    if fuga is None:
        raise HTTPException(status_code=404, detail="Caso no encontrado")
    evaluacion = evaluar_fuga(fuga)
    audit_logs = list_audit_logs(caso_id, db_path)
    pii_enmascarada = (
        request.query_params.get("pii_enmascarada") == "1"
        or any(log.accion == "PII_ENMASCARADA" for log in audit_logs)
    )
    return templates.TemplateResponse(
        request=request,
        name="detalle.html",
        context={
            "fuga": fuga,
            "semaforo": evaluacion.semaforo,
            "ficha_aire": evaluacion.ficha_aire,
            "audit_logs": audit_logs,
            "pii_enmascarada": pii_enmascarada,
            "decision_errores": [],
        },
    )


@app.post("/casos/{caso_id}/decision", response_class=HTMLResponse)
def registrar_decision_humana(
    request: Request,
    caso_id: int,
    accion: str = Form(...),
    actor: str = Form(...),
    detalle: str = Form(""),
):
    _verify_same_origin(request)
    db_path = _db_path_for(request)
    fuga = get_fuga(caso_id, db_path)
    if fuga is None:
        raise HTTPException(status_code=404, detail="Caso no encontrado")

    try:
        decision = DecisionCreate(
            accion=accion,
            actor=actor,
            detalle=detalle,
        )
    except ValidationError as exc:
        evaluacion = evaluar_fuga(fuga)
        audit_logs = list_audit_logs(caso_id, db_path)
        return templates.TemplateResponse(
            request=request,
            name="detalle.html",
            context={
                "fuga": fuga,
                "semaforo": evaluacion.semaforo,
                "ficha_aire": evaluacion.ficha_aire,
                "audit_logs": audit_logs,
                "pii_enmascarada": any(log.accion == "PII_ENMASCARADA" for log in audit_logs),
                "decision_errores": [err["msg"] for err in exc.errors()],
            },
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    sanitized_text, pii_counts = sanitize_fields(
        {"actor": decision.actor, "detalle": decision.detalle}
    )
    decision = decision.model_copy(update=sanitized_text)

    audit_entries: list[tuple[AuditAction, str, str]] = [
        (decision.accion, decision.actor, decision.detalle)
    ]
    if pii_counts:
        audit_entries.append(("PII_ENMASCARADA", "sistema", format_pii_summary(pii_counts)))

    create_audit_logs(caso_id=caso_id, entries=audit_entries, db_path=db_path)
    redirect_url = f"/casos/{caso_id}?pii_enmascarada=1" if pii_counts else f"/casos/{caso_id}"

    return RedirectResponse(
        url=redirect_url,
        status_code=status.HTTP_303_SEE_OTHER,
    )
