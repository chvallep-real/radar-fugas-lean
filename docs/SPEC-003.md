# SPEC-003 · Sanitización Básica de PII y Bitácora de Auditoría de Decisiones Humanas

## Objetivo

Proteger datos personales identificables (PII) comunes en México antes de persistirlos o mostrarlos y mantener una bitácora auditable en SQLite de cada evento relevante y decisión humana sobre la Ficha A.I.R.E.

## Reglas de sanitización (`app/services/sanitizer.py`)

Servicio determinístico con funciones puras y expresiones regulares (sin LLM ni APIs externas):

| Tipo PII | Patrón objetivo | Reemplazo |
| --- | --- | --- |
| Correo electrónico (`EMAIL`) | Direcciones estándar `usuario@dominio.tld` | `[EMAIL_OCULTO]` |
| CURP (`CURP`) | Clave mexicana de 18 caracteres | `[CURP_OCULTO]` |
| RFC (`RFC`) | Persona física (13) y persona moral (12) | `[RFC_OCULTO]` |
| Teléfono MX (`TEL`) | 10 dígitos locales con o sin espacios, guiones, paréntesis o prefijo `+52` / `+52 1` | `[TEL_OCULTO]` |

- Orden de evaluación: `EMAIL` → `CURP` → `RFC` → `TEL`, para evitar colisiones parciales (por ejemplo, que una CURP sea parcialmente detectada como RFC).
- `sanitize_text` retorna `SanitizeResult` (`texto_sanitizado`, `conteo_por_tipo`, `tipos_detectados`, `hubo_enmascaramiento`) sin almacenar nunca el valor original de la PII.
- Se aplica al texto libre al crear un caso (`POST /casos`: `giro`, `proceso`, `responsable`) y al registrar notas de revisión humana (`POST /casos/{id}/decision`: `actor`, `detalle`).

## Estructura de la bitácora (`audit_logs` en SQLite)

Tabla `audit_logs` con clave foránea hacia `fugas(id)`:

| Columna | Tipo | Descripción |
| --- | --- | --- |
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Identificador secuencial del evento |
| `caso_id` | `INTEGER NOT NULL` | FK a `fugas(id)` (`ON DELETE CASCADE`) |
| `accion` | `TEXT NOT NULL` | `CREACION`, `APROBADO_HUMANO`, `RECHAZADO_HUMANO` o `PII_ENMASCARADA` |
| `actor` | `TEXT NOT NULL` | Nombre libre de quien ejecuta la acción (sin login) o `sistema` |
| `detalle` | `TEXT NOT NULL DEFAULT ''` | Resumen auditable (ya sanitizado, sin PII original) |
| `created_at` | `TEXT NOT NULL` | Timestamp ISO-8601 UTC |

### Eventos registrados automáticamente
- Al crear un caso (`POST /casos`): registra `CREACION` y, si hubo enmascaramiento, registra además `PII_ENMASCARADA` con el conteo por tipo detectado.
- Al aprobar o rechazar la recomendación en `/casos/{id}` (`POST /casos/{id}/decision`): registra `APROBADO_HUMANO` o `RECHAZADO_HUMANO` (y `PII_ENMASCARADA` si la nota contenía PII).

## Interfaz (`/casos/{id}`)

- Alerta discreta confirmando el enmascaramiento cuando se detectó PII en el caso.
- Formulario en la Ficha A.I.R.E. para **Aprobar recomendación** o **Rechazar recomendación**, capturando quién revisa (`actor`) y una nota opcional (`detalle`).
- Tabla **Bitácora de Auditoría** ordenada de forma cronológica inversa (`ORDER BY id DESC`).

## Fuera de alcance
- Sin autenticación/login.
- Sin llamadas a LLMs.
- Sin Docker.
