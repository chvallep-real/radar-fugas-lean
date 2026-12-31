# SPEC-005 · Filtros y ordenamiento en el tablero principal

## Alcance

1. **Filtros combinables por query params en `GET /`**:
   - `semaforo`: `ROJO`, `AMARILLO` o `VERDE` (insensible a mayúsculas/minúsculas).
   - `giro`: valores de `giro` existentes en SQLite (insensible a mayúsculas/minúsculas).
   - `estado`: estado de la última decisión humana registrada en `audit_logs` (`PENDIENTE`, `APROBADO` / `APROBADO_HUMANO`, `RECHAZADO` / `RECHAZADO_HUMANO`).
2. **Ordenamiento por query param `orden`**:
   - `recientes` (por defecto): fecha de creación descendente (`created_at DESC, id DESC`).
   - `antiguos`: fecha de creación ascendente (`created_at ASC, id ASC`).
   - `impacto_desc`: pérdida mensual estimada de mayor a menor.
   - `impacto_asc`: pérdida mensual estimada de menor a mayor.
3. **UI mínima sin JS adicional**:
   - Formulario `GET /` estándar en `app/templates/dashboard.html` con selectores de `Semáforo`, `Giro`, `Decisión humana`, `Ordenar por` y botones **Aplicar** / **Limpiar**.
   - Columna `Decisión` en la tabla del tablero.
4. **Totales generales vs. visibles**:
   - Las tarjetas KPI superiores mantienen los totales generales de todas las fugas registradas.
   - El resumen sobre la tabla indica cuántas fugas están visibles respecto al total general (y sus horas/pérdida mensual visibles cuando hay filtros activos).
5. **Validación segura**:
   - Parámetros inválidos en `semaforo`, `estado` u `orden` se ignoran de forma controlada (HTTP `200`, sin `500`) con aviso discreto y valores por defecto.
   - Combinaciones sin coincidencias muestran un estado vacío claro con enlace para limpiar filtros.

## Fuera de alcance

- Sin autenticación/login, sin Docker, sin llamadas a LLM ni dependencias nuevas.
