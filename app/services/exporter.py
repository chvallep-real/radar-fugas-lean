from __future__ import annotations

import csv
import io

from app.models import DecisionState, Fuga
from app.services.baseline import SemaforoViabilidad
from app.services.sanitizer import sanitize_text

_CSV_INJECTION_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")

CSV_HEADERS: tuple[str, ...] = (
    "id",
    "giro",
    "proceso",
    "responsable",
    "frecuencia_semanal",
    "minutos_por_incidente",
    "costo_hora_estimado_mxn",
    "horas_mes",
    "perdida_mensual_mxn",
    "semaforo",
    "decision_humana",
    "tiene_datos_accesibles",
    "created_at",
)


def neutralize_csv_cell(value: str) -> str:
    sanitized = sanitize_text(value).texto_sanitizado
    if not sanitized:
        return ""
    if sanitized.startswith(_CSV_INJECTION_PREFIXES) or sanitized.lstrip(" ").startswith(
        _CSV_INJECTION_PREFIXES
    ):
        return f"'{sanitized}"
    return sanitized


def export_fugas_csv(
    fugas: list[Fuga],
    semaforos: dict[int, SemaforoViabilidad],
    estados: dict[int, DecisionState],
) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADERS)
    for fuga in fugas:
        writer.writerow(
            [
                fuga.id,
                neutralize_csv_cell(fuga.giro),
                neutralize_csv_cell(fuga.proceso),
                neutralize_csv_cell(fuga.responsable),
                f"{fuga.frecuencia_semanal:g}",
                f"{fuga.minutos_por_incidente:g}",
                f"{fuga.costo_hora_estimado_mxn:.2f}",
                f"{fuga.horas_mes:.2f}",
                f"{fuga.perdida_mensual_mxn:.2f}",
                semaforos[fuga.id].color,
                estados[fuga.id],
                "Sí" if fuga.tiene_datos_accesibles else "No",
                fuga.created_at,
            ]
        )
    return buffer.getvalue()
