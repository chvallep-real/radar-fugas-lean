from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from app.models import (
    AuditAction,
    DecisionCreate,
    FugaCreate,
    calcular_resumen,
    create_audit_logs,
    create_fuga_with_audit,
    get_fuga,
    init_db,
    list_audit_logs,
    list_fugas,
)
from app.services.baseline import clasificar_semaforo, evaluar_fuga
from app.services.sanitizer import format_pii_summary, sanitize_fields

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.filters["mxn"] = lambda value: f"${value:,.2f} MXN"
templates.env.filters["horas"] = lambda value: f"{value:,.2f} h"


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


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
    fugas = list_fugas(_db_path_for(request))
    resumen = calcular_resumen(fugas)
    semaforos = {fuga.id: clasificar_semaforo(fuga) for fuga in fugas}
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "fugas": fugas,
            "resumen": resumen,
            "semaforos": semaforos,
        },
    )


@app.get("/captura", response_class=HTMLResponse)
def captura(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="captura.html",
        context={
            "errores": [],
            "valores": {},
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
):
    _verify_same_origin(request)
    valores = {
        "giro": giro,
        "proceso": proceso,
        "frecuencia_semanal": frecuencia_semanal,
        "minutos_por_incidente": minutos_por_incidente,
        "costo_hora_estimado_mxn": costo_hora_estimado_mxn,
        "responsable": responsable,
        "tiene_datos_accesibles": tiene_datos_accesibles,
    }
    try:
        payload = FugaCreate(**valores)
    except ValidationError as exc:
        errores = [err["msg"] for err in exc.errors()]
        safe_limits = {"giro": 120, "proceso": 200, "responsable": 120}
        bounded_text = {
            field: value.strip() if len(value.strip()) <= limit else ""
            for field, limit in safe_limits.items()
            for value in [str(valores[field])]
        }
        sanitized_valores, _ = sanitize_fields(bounded_text)
        valores_seguros = {**valores, **sanitized_valores}
        return templates.TemplateResponse(
            request=request,
            name="captura.html",
            context={"errores": errores, "valores": valores_seguros},
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    sanitized_text, pii_counts = sanitize_fields(
        {
            "giro": payload.giro,
            "proceso": payload.proceso,
            "responsable": payload.responsable,
        }
    )
    payload = payload.model_copy(update=sanitized_text)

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
