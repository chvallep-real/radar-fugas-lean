from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from app.models import (
    FugaCreate,
    calcular_resumen,
    create_fuga,
    get_fuga,
    init_db,
    list_fugas,
)
from app.services.baseline import clasificar_semaforo, evaluar_fuga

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
        return templates.TemplateResponse(
            request=request,
            name="captura.html",
            context={"errores": errores, "valores": valores},
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )

    fuga = create_fuga(payload, _db_path_for(request))
    return RedirectResponse(
        url=f"/casos/{fuga.id}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@app.get("/casos/{caso_id}", response_class=HTMLResponse)
def detalle_caso(request: Request, caso_id: int) -> HTMLResponse:
    fuga = get_fuga(caso_id, _db_path_for(request))
    if fuga is None:
        raise HTTPException(status_code=404, detail="Caso no encontrado")
    evaluacion = evaluar_fuga(fuga)
    return templates.TemplateResponse(
        request=request,
        name="detalle.html",
        context={
            "fuga": fuga,
            "semaforo": evaluacion.semaforo,
            "ficha_aire": evaluacion.ficha_aire,
        },
    )
