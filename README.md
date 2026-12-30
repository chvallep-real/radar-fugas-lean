# Radar de Fugas Lean

Herramienta ligera para capturar pérdidas operativas en PyMEs y calcular su línea base mensual en horas y MXN (FastAPI + SQLite + Jinja2/HTMX, sin build de Node).

## Requisitos

- Python 3.12

## Cómo correr en local

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Abre `http://127.0.0.1:8000` en tu navegador.

La base de datos SQLite se crea automáticamente al iniciar (por defecto en `radar_fugas.db`; puedes cambiar la ruta con la variable de entorno `DATABASE_PATH`).

## Cómo correr las pruebas

```bash
pytest
```

## Estructura del proyecto

```text
app/
  main.py            # Rutas FastAPI (/, /captura, POST /casos, GET /casos/{id})
  models.py          # Esquemas Pydantic v2, fórmulas y acceso a SQLite
  templates/
    base.html        # Layout base con Pico CSS y HTMX por CDN
    dashboard.html   # Tablero ejecutivo y listado de fugas
    captura.html     # Wizard de captura en 3 pasos
    detalle.html     # Detalle de un caso
docs/
  SPEC-001.md        # Alcance exacto de S0 + SPEC-001
tests/
  test_crud.py       # Pruebas de creación, listado, detalle, fórmulas y 404
```
