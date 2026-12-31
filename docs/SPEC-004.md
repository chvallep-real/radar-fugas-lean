# SPEC-004 · Edición de casos existentes («Edición de comanda»)

## Objetivo
Permitir editar los campos operativos de un caso ya registrado sin borrar su historial en SQLite, recalculando automáticamente la línea base, el semáforo de viabilidad y la Ficha A.I.R.E., aplicando sanitización determinística de PII y registrando cada edición en `audit_logs`.

## Alcance
1. **Rutas y vista mínima de edición**:
   - `GET /casos/{id}/editar`: muestra el formulario prellenado con los valores actuales del caso (`404` si no existe).
   - `POST /casos/{id}/editar`: valida mismo origen (`403` ante origen externo), valida los campos editables (`422` si son inválidos, `404` si no existe), actualiza el registro en SQLite y redirige con `303` a `/casos/{id}`.
   - En `/casos/{id}` se agrega el acceso directo **Editar caso**.

2. **Recálculo determinístico**:
   - Al consultar `/casos/{id}` y `/` tras guardar cambios, `app/services/baseline.py` recalcula `horas_mes`, `perdida_mensual_mxn`, el semáforo (`ROJO`, `AMARILLO`, `VERDE`) y la Ficha A.I.R.E. con `revision_humana_obligatoria = True`.

3. **Sanitización de PII y preservación en reintentos `422`**:
   - Los campos de texto editados (`giro`, `proceso`, `responsable` y el campo opcional `actor`) pasan por `app/services/sanitizer.py`.
   - Se reutiliza el mecanismo `pii_state` firmado con HMAC-SHA256 (con conteo base de marcadores literales) en respuestas `422` para permitir reenviar campos expandidos por marcadores sin fallo por `max_length` y conservar conteos exactos de `PII_ENMASCARADA`.

4. **Auditoría atómica en SQLite (`audit_logs`)**:
   - `update_fuga_with_audit` actualiza `fugas` e inserta en la misma transacción el evento `EDICION` (indicando campos modificados, actor y resumen de PII si aplica) y, cuando hubo enmascaramiento, el evento `PII_ENMASCARADA`.
   - Se conserva intacto todo el historial previo (`CREACION`, decisiones humanas y eventos anteriores).

## Fuera de alcance
- Autenticación / login.
- Llamadas a LLMs o servicios externos.
- Docker o nuevas dependencias.
