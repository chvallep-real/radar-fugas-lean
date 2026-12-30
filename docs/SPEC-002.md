# SPEC-002 · Motor de Línea Base, Semáforo de Viabilidad y Ficha A.I.R.E.

## Objetivo

Incorporar un motor determinístico de negocio en `app/services/baseline.py` (sin llamadas a LLM ni APIs externas) para evaluar cada fuga operativa con su semáforo de viabilidad y generar su **Ficha A.I.R.E.** con revisión humana obligatoria, sin romper rutas ni pruebas de `SPEC-001`.

## Alcance incluido en este PR

### 1. Módulo puro de negocio (`app/services/baseline.py`)
- Reutiliza las fórmulas de línea base de `SPEC-001`:
  - `horas_mes = (frecuencia_semanal * minutos_por_incidente / 60) * 4.33`
  - `perdida_mensual_mxn = horas_mes * costo_hora_estimado_mxn`
- **Semáforo de viabilidad para agente supervisado:**
  - `ROJO — Primero ordenar datos`: `tiene_datos_accesibles == False`.
  - `AMARILLO — Simplificar antes de automatizar`: `tiene_datos_accesibles == True` y (`horas_mes < 4` o `frecuencia_semanal < 2`).
  - `VERDE — Candidato a agente supervisado (M1)`: `tiene_datos_accesibles == True`, `horas_mes >= 4` y `frecuencia_semanal >= 2`.
- **Ficha A.I.R.E. (`FichaAIRE`):**
  - `analizar`: resumen cuantificado del problema (giro, proceso, horas/mes y pérdida mensual MXN).
  - `identificar`: estado del semáforo y razón explícita de viabilidad.
  - `redisenar`: propuesta de paso acotado donde la IA prepara un borrador o clasificación inicial, siempre con `revision_humana_obligatoria = True` y el `responsable` asignado.
  - `ejecutar`: métrica de éxito sugerida comparando tiempo y retrabajo de la línea base vs. corrida supervisada durante 30 días.

### 2. Vistas (`app/main.py` y `app/templates/`)
- `GET /` (`dashboard.html`): agrega columna visual **Semáforo** (`VERDE`, `AMARILLO`, `ROJO`) en la tabla de fugas y elimina el botón duplicado `+ Nueva fuga` en el encabezado del tablero (se mantiene en la barra superior).
- `GET /casos/{id}` (`detalle.html`): muestra el semáforo de viabilidad y la sección **Ficha A.I.R.E.** con los 4 bloques (`Analizar`, `Identificar`, `Rediseñar`, `Ejecutar`) y el distintivo visible **Revisión humana obligatoria**.

### 3. Pruebas
- `tests/test_baseline.py`: pruebas unitarias del módulo puro (los 3 colores del semáforo, frontera, estructura de la Ficha A.I.R.E. y `revision_humana_obligatoria == True`).
- `tests/test_crud.py`: mantiene el 100% de pruebas de `SPEC-001` y verifica el renderizado del semáforo en `GET /` y de la Ficha A.I.R.E. en `GET /casos/{id}`.

## Fuera de alcance (explícito en este PR)
- Sin login ni autenticación.
- Sin facturación.
- Sin Docker.
- Sin sanitización PII (`SPEC-003`).
- Sin llamadas a LLM ni APIs externas.
