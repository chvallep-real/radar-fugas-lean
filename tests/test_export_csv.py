from __future__ import annotations

import csv
import io
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import get_connection, init_db, list_all_audit_logs
from app.services.exporter import CSV_HEADERS, neutralize_csv_cell


@pytest.fixture
def db_and_client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_radar_fugas_spec006.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    app.state.db_path = db_path
    init_db(db_path)
    with TestClient(app) as test_client:
        yield db_path, test_client
    app.state.db_path = None


def _seed_cases(client: TestClient, db_path) -> None:
    # Caso 1: VERDE, Manufactura, $2,598.00 MXN, APROBADO
    assert (
        client.post(
            "/casos",
            data={
                "giro": "Manufactura",
                "proceso": "Caso Verde Manufactura",
                "frecuencia_semanal": "12",
                "minutos_por_incidente": "15",
                "costo_hora_estimado_mxn": "200",
                "responsable": "Carlos Ruiz",
                "tiene_datos_accesibles": "true",
            },
            follow_redirects=False,
        ).status_code
        == 303
    )
    # Caso 2: ROJO, Clínica, $5,196.00 MXN, RECHAZADO
    assert (
        client.post(
            "/casos",
            data={
                "giro": "Clínica",
                "proceso": "Caso Rojo Clínica",
                "frecuencia_semanal": "20",
                "minutos_por_incidente": "12",
                "costo_hora_estimado_mxn": "300",
                "responsable": "Ana Torres",
            },
            follow_redirects=False,
        ).status_code
        == 303
    )
    # Caso 3: AMARILLO, Manufactura, $866.00 MXN, PENDIENTE
    assert (
        client.post(
            "/casos",
            data={
                "giro": "Manufactura",
                "proceso": "Caso Amarillo Manufactura",
                "frecuencia_semanal": "1",
                "minutos_por_incidente": "30",
                "costo_hora_estimado_mxn": "400",
                "responsable": "Luis Pérez",
                "tiene_datos_accesibles": "true",
            },
            follow_redirects=False,
        ).status_code
        == 303
    )

    assert (
        client.post(
            "/casos/1/decision",
            data={"accion": "APROBADO_HUMANO", "actor": "Dirección", "detalle": "OK"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert (
        client.post(
            "/casos/2/decision",
            data={"accion": "RECHAZADO_HUMANO", "actor": "Operaciones", "detalle": "Falta dato"},
            follow_redirects=False,
        ).status_code
        == 303
    )

    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE fugas SET created_at = '2026-01-01T10:00:00+00:00' WHERE id = 1"
        )
        conn.execute(
            "UPDATE fugas SET created_at = '2026-01-03T10:00:00+00:00' WHERE id = 2"
        )
        conn.execute(
            "UPDATE fugas SET created_at = '2026-01-02T10:00:00+00:00' WHERE id = 3"
        )
        conn.commit()


def _parse_csv(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def test_exportar_sin_filtros_descarga_todos_los_casos_con_encabezados(db_and_client):
    db_path, client = db_and_client
    _seed_cases(client, db_path)

    res = client.get("/casos/exportar")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="radar_fugas.csv"' in res.headers["content-disposition"]

    reader = csv.reader(io.StringIO(res.text))
    headers = next(reader)
    assert tuple(headers) == CSV_HEADERS

    rows = _parse_csv(res.text)
    assert [row["proceso"] for row in rows] == [
        "Caso Rojo Clínica",
        "Caso Amarillo Manufactura",
        "Caso Verde Manufactura",
    ]
    assert rows[0]["semaforo"] == "ROJO"
    assert rows[0]["decision_humana"] == "RECHAZADO"
    assert rows[0]["perdida_mensual_mxn"] == "5196.00"


def test_exportar_con_filtros_y_ordenamiento_y_enlace_en_tablero(db_and_client):
    db_path, client = db_and_client
    _seed_cases(client, db_path)

    # El botón en GET / conserva los query params activos y desactiva hx-boost
    res_home = client.get("/?giro=Manufactura&orden=impacto_asc")
    assert res_home.status_code == 200
    assert (
        'href="/casos/exportar?giro=Manufactura&amp;orden=impacto_asc"' in res_home.text
    )
    assert 'hx-boost="false"' in res_home.text

    # Exportar con giro=Manufactura y orden=impacto_asc -> Amarillo ($866) antes que Verde ($2,598)
    res_csv = client.get("/casos/exportar?giro=Manufactura&orden=impacto_asc")
    assert res_csv.status_code == 200
    rows = _parse_csv(res_csv.text)
    assert [row["proceso"] for row in rows] == [
        "Caso Amarillo Manufactura",
        "Caso Verde Manufactura",
    ]

    # Exportar combinando semaforo + giro + estado
    res_combo = client.get("/casos/exportar?semaforo=VERDE&giro=Manufactura&estado=APROBADO")
    assert res_combo.status_code == 200
    rows_combo = _parse_csv(res_combo.text)
    assert [row["proceso"] for row in rows_combo] == ["Caso Verde Manufactura"]


def test_exportar_enmascara_pii_y_neutraliza_csv_injection(db_and_client):
    db_path, client = db_and_client

    # Prueba unitaria directa de todos los prefijos peligrosos
    for prefix in ("=", "+", "-", "@", "\t", "\r"):
        assert neutralize_csv_cell(f"{prefix}CMD('calc')") == f"'{prefix}CMD('calc')"
    assert neutralize_csv_cell("  =SUM(A1:A2)") == "'  =SUM(A1:A2)"
    assert neutralize_csv_cell("Proceso normal") == "Proceso normal"

    # Insertamos caso con fórmula y PII vía POST (normal) y también simulamos PII cruda en BD legacy
    assert (
        client.post(
            "/casos",
            data={
                "giro": "=HYPERLINK(\"http://evil\")",
                "proceso": "+SUM(A1:A2) enviar a juan@empresa.mx tel 5512345678",
                "frecuencia_semanal": "10",
                "minutos_por_incidente": "30",
                "costo_hora_estimado_mxn": "200",
                "responsable": "@admin_ops",
                "tiene_datos_accesibles": "true",
            },
            follow_redirects=False,
        ).status_code
        == 303
    )
    # Simulamos fila legacy con PII sin enmascarar e inicio con '-' directamente en SQLite
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO fugas (
                giro, proceso, frecuencia_semanal, minutos_por_incidente,
                costo_hora_estimado_mxn, responsable, tiene_datos_accesibles, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "-Servicios",
                "Contactar a maria@dominio.mx o 5587654321",
                5.0,
                20.0,
                150.0,
                "Pedro",
                1,
                "2026-01-05T10:00:00+00:00",
            ),
        )
        conn.commit()

    res = client.get("/casos/exportar")
    assert res.status_code == 200
    rows = _parse_csv(res.text)
    assert len(rows) == 2
    by_id = {row["id"]: row for row in rows}

    # Caso 1: fórmulas neutralizadas y PII enmascarada
    assert by_id["1"]["giro"].startswith("'=")
    assert by_id["1"]["proceso"].startswith("'+")
    assert by_id["1"]["responsable"].startswith("'@")
    assert "juan@empresa.mx" not in res.text
    assert "5512345678" not in res.text
    assert "[EMAIL_OCULTO]" in by_id["1"]["proceso"]
    assert "[TEL_OCULTO]" in by_id["1"]["proceso"]

    # Caso 2 (legacy): neutralizada y sanitizada al exportar
    assert by_id["2"]["giro"] == "'-Servicios"
    assert "maria@dominio.mx" not in res.text
    assert "5587654321" not in res.text
    assert "[EMAIL_OCULTO]" in by_id["2"]["proceso"]
    assert "[TEL_OCULTO]" in by_id["2"]["proceso"]


def test_exportar_registra_auditoria_sin_pii_y_migra_tabla_legacy(tmp_path, monkeypatch):
    # Creamos una BD con el esquema anterior (audit_logs.caso_id NOT NULL)
    db_path = tmp_path / "legacy_audit.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE fugas (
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
        CREATE TABLE audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            caso_id INTEGER NOT NULL,
            accion TEXT NOT NULL,
            actor TEXT NOT NULL,
            detalle TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (caso_id) REFERENCES fugas(id) ON DELETE CASCADE
        )
        """
    )
    # Simulamos tabla auxiliar residual de una migración interrumpida previamente
    conn.execute("CREATE TABLE audit_logs_new (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    app.state.db_path = db_path
    try:
        with TestClient(app) as client:
            res = client.get("/casos/exportar?semaforo=VERDE&giro=contacto@pyme.mx&orden=impacto_desc")
            assert res.status_code == 200
    finally:
        app.state.db_path = None

    export_logs = list_all_audit_logs(accion="EXPORTACION_CSV", db_path=db_path)
    assert len(export_logs) == 1
    log = export_logs[0]
    assert log.caso_id is None
    assert log.accion == "EXPORTACION_CSV"
    assert "0 fila(s)" in log.detalle
    assert "semaforo=VERDE" in log.detalle
    assert "orden=impacto_desc" in log.detalle
    assert "contacto@pyme.mx" not in log.detalle
    assert "[EMAIL_OCULTO]" in log.detalle


def test_exportar_rechaza_origen_externo_403_sin_registrar_auditoria(db_and_client):
    db_path, client = db_and_client
    res = client.get(
        "/casos/exportar",
        headers={"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"},
    )
    assert res.status_code == 403
    assert list_all_audit_logs(accion="EXPORTACION_CSV", db_path=db_path) == []


def test_exportar_conserva_precision_de_entradas_numericas(db_and_client):
    _, client = db_and_client
    assert (
        client.post(
            "/casos",
            data={
                "giro": "Logística",
                "proceso": "Cálculo fino de tarifa",
                "frecuencia_semanal": "12.345678",
                "minutos_por_incidente": "7.125",
                "costo_hora_estimado_mxn": "125.555",
                "responsable": "Elena",
                "tiene_datos_accesibles": "true",
            },
            follow_redirects=False,
        ).status_code
        == 303
    )

    res = client.get("/casos/exportar")
    assert res.status_code == 200
    rows = _parse_csv(res.text)
    assert rows[0]["frecuencia_semanal"] == "12.345678"
    assert rows[0]["minutos_por_incidente"] == "7.125"
    assert rows[0]["costo_hora_estimado_mxn"] == "125.555"
