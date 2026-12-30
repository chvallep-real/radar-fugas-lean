# SPEC-001: Arranque S0 y Captura Base de Fugas Operativas

## Objetivo

Establecer el arranque S0 del repositorio `radar-fugas-lean` y entregar el flujo base de captura, persistencia en SQLite, cálculo de línea base mensual y consulta de fugas operativas.

## Alcance incluido en este PR

### 1. Estructura y configuración
- `README.md` con instrucciones de ejecución local (Python 3.12 + FastAPI + Uvicorn) y ejecución de pruebas con `pytest`.
- `docs/SPEC-001.md` documentando este alcance.
- `.gitignore` para Python, SQLite y entornos virtuales.
- `requirements.txt` con dependencias mínimas de runtime y pruebas.

### 2. Modelo de datos y SQLite (`app/models.py`)
- Esquemas Pydantic v2 (`FugaCreate`, `Fuga`, `ResumenTablero`).
- Tabla `fugas` en SQLite con columnas:
  - `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
  - `giro` (`TEXT NOT NULL`)
  - `proceso` (`TEXT NOT NULL`)
  - `frecuencia_semanal` (`REAL NOT NULL`)
  - `minutos_por_incidente` (`REAL NOT NULL`)
  - `costo_hora_estimado_mxn` (`REAL NOT NULL`)
  - `responsable` (`TEXT NOT NULL`)
  - `tiene_datos_accesibles` (`INTEGER NOT NULL DEFAULT 0`)
  - `created_at` (`TEXT NOT NULL`, ISO-8601 UTC)

### 3. Fórmulas de línea base
- `horas_mes = (frecuencia_semanal * minutos_por_incidente / 60) * 4.33`
- `perdida_mensual_mxn = horas_mes * costo_hora_estimado_mxn`

### 4. Endpoints y vistas (`app/main.py` y `app/templates/`)
- `GET /`: tablero ejecutivo (`dashboard.html`) con listado de fugas, total de horas/mes, pérdida mensual estimada y botón `+ Nueva fuga` hacia `/captura`.
- `GET /captura`: wizard de 3 pasos (`captura.html`):
  1. Giro y proceso
  2. Frecuencia semanal, minutos por incidente y costo hora estimado (MXN)
  3. Responsable y accesibilidad de datos
- `POST /casos`: valida con Pydantic v2, persiste en SQLite y redirige (`303 See Other`) a `/casos/{id}`.
- `GET /casos/{id}`: detalle del caso (`detalle.html`); devuelve `404` si el ID no existe.
- UI servida con Jinja2 + HTMX y CSS ligero (Pico CSS) por CDN, sin build de Node.

### 5. Pruebas (`tests/test_crud.py`)
- Cobertura de creación, listado en tablero, detalle, cálculo de fórmulas, validación y respuesta `404`, pasando al 100% con `pytest`.

## Fuera de alcance (explícito en este PR)
- Sin login ni autenticación/autorización.
- Sin facturación ni pagos.
- Sin Docker ni contenedores.
- Sin llamadas a LLM/IA.
