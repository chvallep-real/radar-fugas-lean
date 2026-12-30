from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

WEEKS_PER_MONTH = 4.33


def calcular_horas_mes(frecuencia_semanal: float, minutos_por_incidente: float) -> float:
    return (frecuencia_semanal * minutos_por_incidente / 60) * WEEKS_PER_MONTH


def calcular_perdida_mensual_mxn(horas_mes: float, costo_hora_estimado_mxn: float) -> float:
    return horas_mes * costo_hora_estimado_mxn


class FugaCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    giro: str = Field(..., min_length=1, max_length=120)
    proceso: str = Field(..., min_length=1, max_length=200)
    frecuencia_semanal: float = Field(..., gt=0)
    minutos_por_incidente: float = Field(..., gt=0)
    costo_hora_estimado_mxn: float = Field(..., gt=0)
    responsable: str = Field(..., min_length=1, max_length=120)
    tiene_datos_accesibles: bool = False

    @field_validator("giro", "proceso", "responsable", mode="before")
    @classmethod
    def _strip_required_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class Fuga(FugaCreate):
    id: int
    created_at: str

    @computed_field
    @property
    def horas_mes(self) -> float:
        return calcular_horas_mes(self.frecuencia_semanal, self.minutos_por_incidente)

    @computed_field
    @property
    def perdida_mensual_mxn(self) -> float:
        return calcular_perdida_mensual_mxn(self.horas_mes, self.costo_hora_estimado_mxn)


class ResumenTablero(BaseModel):
    total_casos: int
    total_horas_mes: float
    total_perdida_mensual_mxn: float


def get_db_path(db_path: Path | str | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    return Path(os.getenv("DATABASE_PATH", "radar_fugas.db"))


def get_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    resolved = get_db_path(db_path)
    if str(resolved) != ":memory:":
        resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(resolved)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: Path | str | None = None) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fugas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                giro TEXT NOT NULL,
                proceso TEXT NOT NULL,
                frecuencia_semanal REAL NOT NULL,
                minutos_por_incidente REAL NOT NULL,
                costo_hora_estimado_mxn REAL NOT NULL,
                responsable TEXT NOT NULL,
                tiene_datos_accesibles INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def _row_to_fuga(row: sqlite3.Row) -> Fuga:
    return Fuga(
        id=row["id"],
        giro=row["giro"],
        proceso=row["proceso"],
        frecuencia_semanal=row["frecuencia_semanal"],
        minutos_por_incidente=row["minutos_por_incidente"],
        costo_hora_estimado_mxn=row["costo_hora_estimado_mxn"],
        responsable=row["responsable"],
        tiene_datos_accesibles=bool(row["tiene_datos_accesibles"]),
        created_at=row["created_at"],
    )


def create_fuga(data: FugaCreate, db_path: Path | str | None = None) -> Fuga:
    init_db(db_path)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO fugas (
                giro,
                proceso,
                frecuencia_semanal,
                minutos_por_incidente,
                costo_hora_estimado_mxn,
                responsable,
                tiene_datos_accesibles,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data.giro,
                data.proceso,
                data.frecuencia_semanal,
                data.minutos_por_incidente,
                data.costo_hora_estimado_mxn,
                data.responsable,
                int(data.tiene_datos_accesibles),
                created_at,
            ),
        )
        fuga_id = cursor.lastrowid
        conn.commit()

    assert fuga_id is not None
    return Fuga(id=fuga_id, created_at=created_at, **data.model_dump())


def list_fugas(db_path: Path | str | None = None) -> list[Fuga]:
    init_db(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM fugas ORDER BY id DESC").fetchall()
    return [_row_to_fuga(row) for row in rows]


def get_fuga(fuga_id: int, db_path: Path | str | None = None) -> Fuga | None:
    init_db(db_path)
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM fugas WHERE id = ?", (fuga_id,)).fetchone()
    if row is None:
        return None
    return _row_to_fuga(row)


def calcular_resumen(fugas: list[Fuga]) -> ResumenTablero:
    return ResumenTablero(
        total_casos=len(fugas),
        total_horas_mes=sum(fuga.horas_mes for fuga in fugas),
        total_perdida_mensual_mxn=sum(fuga.perdida_mensual_mxn for fuga in fugas),
    )
