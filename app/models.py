from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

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
    giro: str
    proceso: str
    responsable: str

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


AuditAction = Literal[
    "CREACION",
    "EDICION",
    "APROBADO_HUMANO",
    "RECHAZADO_HUMANO",
    "PII_ENMASCARADA",
    "EXPORTACION_CSV",
]

DecisionState = Literal["PENDIENTE", "APROBADO", "RECHAZADO"]


class AuditLog(BaseModel):
    id: int
    caso_id: int | None
    accion: AuditAction
    actor: str
    detalle: str
    created_at: str


class DecisionCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    accion: Literal["APROBADO_HUMANO", "RECHAZADO_HUMANO"]
    actor: str = Field(..., min_length=1, max_length=260)
    detalle: str = Field(default="", max_length=500)

    @field_validator("actor", "detalle", mode="before")
    @classmethod
    def _strip_decision_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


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
    conn.execute("PRAGMA foreign_keys = ON")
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                caso_id INTEGER,
                accion TEXT NOT NULL,
                actor TEXT NOT NULL,
                detalle TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (caso_id) REFERENCES fugas(id) ON DELETE CASCADE
            )
            """
        )
        conn.commit()
        cols = conn.execute("PRAGMA table_info(audit_logs)").fetchall()
        caso_id_col = next((col for col in cols if col["name"] == "caso_id"), None)
        if caso_id_col is not None and caso_id_col["notnull"]:
            conn.execute("PRAGMA foreign_keys = OFF")
            try:
                conn.execute("DROP TABLE IF EXISTS audit_logs_new")
                conn.execute(
                    """
                    CREATE TABLE audit_logs_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        caso_id INTEGER,
                        accion TEXT NOT NULL,
                        actor TEXT NOT NULL,
                        detalle TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (caso_id) REFERENCES fugas(id) ON DELETE CASCADE
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO audit_logs_new (id, caso_id, accion, actor, detalle, created_at)
                    SELECT id, caso_id, accion, actor, detalle, created_at FROM audit_logs
                    """
                )
                conn.execute("DROP TABLE audit_logs")
                conn.execute("ALTER TABLE audit_logs_new RENAME TO audit_logs")
                conn.commit()
            finally:
                conn.execute("PRAGMA foreign_keys = ON")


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


def create_fuga_with_audit(
    data: FugaCreate,
    audit_entries: list[tuple[AuditAction, str, str]],
    db_path: Path | str | None = None,
) -> Fuga:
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
        assert fuga_id is not None
        for accion, actor, detalle in audit_entries:
            conn.execute(
                """
                INSERT INTO audit_logs (caso_id, accion, actor, detalle, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (fuga_id, accion, actor, detalle, created_at),
            )
        conn.commit()

    return Fuga(id=fuga_id, created_at=created_at, **data.model_dump())


def update_fuga_with_audit(
    fuga_id: int,
    data: FugaCreate,
    audit_entries: list[tuple[AuditAction, str, str]],
    db_path: Path | str | None = None,
) -> Fuga | None:
    init_db(db_path)
    updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT created_at FROM fugas WHERE id = ?",
            (fuga_id,),
        ).fetchone()
        if existing is None:
            return None
        created_at = existing["created_at"]
        conn.execute(
            """
            UPDATE fugas
            SET giro = ?,
                proceso = ?,
                frecuencia_semanal = ?,
                minutos_por_incidente = ?,
                costo_hora_estimado_mxn = ?,
                responsable = ?,
                tiene_datos_accesibles = ?
            WHERE id = ?
            """,
            (
                data.giro,
                data.proceso,
                data.frecuencia_semanal,
                data.minutos_por_incidente,
                data.costo_hora_estimado_mxn,
                data.responsable,
                int(data.tiene_datos_accesibles),
                fuga_id,
            ),
        )
        for accion, actor, detalle in audit_entries:
            conn.execute(
                """
                INSERT INTO audit_logs (caso_id, accion, actor, detalle, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (fuga_id, accion, actor, detalle, updated_at),
            )
        conn.commit()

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


def _row_to_audit_log(row: sqlite3.Row) -> AuditLog:
    return AuditLog(
        id=row["id"],
        caso_id=row["caso_id"],
        accion=row["accion"],
        actor=row["actor"],
        detalle=row["detalle"],
        created_at=row["created_at"],
    )


def create_audit_log(
    caso_id: int | None,
    accion: AuditAction,
    actor: str,
    detalle: str = "",
    db_path: Path | str | None = None,
) -> AuditLog:
    init_db(db_path)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO audit_logs (caso_id, accion, actor, detalle, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (caso_id, accion, actor, detalle, created_at),
        )
        log_id = cursor.lastrowid
        conn.commit()

    assert log_id is not None
    return AuditLog(
        id=log_id,
        caso_id=caso_id,
        accion=accion,
        actor=actor,
        detalle=detalle,
        created_at=created_at,
    )


def create_audit_logs(
    caso_id: int,
    entries: list[tuple[AuditAction, str, str]],
    db_path: Path | str | None = None,
) -> list[AuditLog]:
    init_db(db_path)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    created: list[AuditLog] = []
    with get_connection(db_path) as conn:
        for accion, actor, detalle in entries:
            cursor = conn.execute(
                """
                INSERT INTO audit_logs (caso_id, accion, actor, detalle, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (caso_id, accion, actor, detalle, created_at),
            )
            log_id = cursor.lastrowid
            assert log_id is not None
            created.append(
                AuditLog(
                    id=log_id,
                    caso_id=caso_id,
                    accion=accion,
                    actor=actor,
                    detalle=detalle,
                    created_at=created_at,
                )
            )
        conn.commit()
    return created


def list_audit_logs(caso_id: int, db_path: Path | str | None = None) -> list[AuditLog]:
    init_db(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM audit_logs WHERE caso_id = ? ORDER BY id DESC",
            (caso_id,),
        ).fetchall()
    return [_row_to_audit_log(row) for row in rows]


def list_all_audit_logs(
    accion: AuditAction | None = None,
    db_path: Path | str | None = None,
) -> list[AuditLog]:
    init_db(db_path)
    with get_connection(db_path) as conn:
        if accion is not None:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE accion = ? ORDER BY id DESC",
                (accion,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC").fetchall()
    return [_row_to_audit_log(row) for row in rows]


def get_latest_decision_states(db_path: Path | str | None = None) -> dict[int, DecisionState]:
    init_db(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT a.caso_id, a.accion
            FROM audit_logs a
            INNER JOIN (
                SELECT caso_id, MAX(id) AS max_id
                FROM audit_logs
                WHERE accion IN ('APROBADO_HUMANO', 'RECHAZADO_HUMANO')
                GROUP BY caso_id
            ) latest ON a.id = latest.max_id
            """
        ).fetchall()
    states: dict[int, DecisionState] = {}
    for row in rows:
        if row["accion"] == "APROBADO_HUMANO":
            states[row["caso_id"]] = "APROBADO"
        elif row["accion"] == "RECHAZADO_HUMANO":
            states[row["caso_id"]] = "RECHAZADO"
    return states
