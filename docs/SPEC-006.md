# SPEC-006 · Exportación CSV sanitizada desde el tablero principal

## Alcance

1. **Endpoint de exportación (`GET /casos/exportar`)**:
   - Genera y descarga un archivo CSV (`Content-Disposition: attachment; filename="radar_fugas.csv"`, `text/csv; charset=utf-8`) usando únicamente `csv` e `io` de la biblioteca estándar de Python.
   - Reutiliza exactamente la misma lógica de filtros (`semaforo`, `giro`, `estado`) y ordenamiento (`orden`) de `GET /`.
2. **UI en el tablero (`app/templates/dashboard.html`)**:
   - Botón/enlace **Exportar CSV** que conserva los query params activos del tablero y desactiva `hx-boost` (`hx-boost="false"`) para descarga directa.
3. **Sanitización y protección contra CSV injection (`app/services/exporter.py`)**:
   - Pasa las celdas de texto por `app/services/sanitizer.py` para garantizar ausencia de PII cruda.
   - Prefija con comilla simple (`'`) cualquier celda de texto que inicie (directamente o tras espacios iniciales) con `=`, `+`, `-`, `@`, `\t` o `\r`.
4. **Auditoría (`audit_logs`)**:
   - Registra el evento `EXPORTACION_CSV` con la cantidad de filas exportadas y los filtros aplicados (sanitizando `giro` antes de guardarlo para no almacenar PII).
   - Permite `caso_id NULL` en `audit_logs` (con migración segura para bases SQLite existentes).

## Fuera de alcance

- Sin autenticación/login, sin Docker, sin llamadas a LLM ni dependencias nuevas.
