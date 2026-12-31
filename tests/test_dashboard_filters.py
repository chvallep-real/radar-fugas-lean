from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import get_connection, init_db


@pytest.fixture
def db_and_client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_radar_fugas_spec005.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    app.state.db_path = db_path
    init_db(db_path)
    with TestClient(app) as test_client:
        yield db_path, test_client
    app.state.db_path = None


def _seed_cases(client: TestClient, db_path) -> None:
    # Caso 1: VERDE, Manufactura, 12*15/60*4.33 = 12.99 h -> $2,598.00 MXN, APROBADO
    res_1 = client.post(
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
    )
    assert res_1.status_code == 303

    # Caso 2: ROJO, Clínica, 20*12/60*4.33 = 17.32 h -> $5,196.00 MXN, RECHAZADO
    res_2 = client.post(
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
    )
    assert res_2.status_code == 303

    # Caso 3: AMARILLO, Manufactura, 1*30/60*4.33 = 2.165 h -> $866.00 MXN, PENDIENTE
    res_3 = client.post(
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
    )
    assert res_3.status_code == 303

    # Decisiones humanas: caso 1 primero rechazado y luego aprobado (debe prevalecer APROBADO)
    assert (
        client.post(
            "/casos/1/decision",
            data={"accion": "RECHAZADO_HUMANO", "actor": "Dirección", "detalle": "Faltaba dato"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert (
        client.post(
            "/casos/1/decision",
            data={"accion": "APROBADO_HUMANO", "actor": "Dirección", "detalle": "Dato listo"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert (
        client.post(
            "/casos/2/decision",
            data={"accion": "RECHAZADO_HUMANO", "actor": "Operaciones", "detalle": "Sin datos"},
            follow_redirects=False,
        ).status_code
        == 303
    )

    # Fechas distintas para validar ordenamiento explícito por created_at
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


def _extract_row_processes(html: str) -> list[str]:
    tbody_match = re.search(r"<tbody>(.*?)</tbody>", html, re.DOTALL)
    if not tbody_match:
        return []
    rows = re.findall(r"<tr>(.*?)</tr>", tbody_match.group(1), re.DOTALL)
    processes: list[str] = []
    for row in rows:
        cells = re.findall(r"<td>(.*?)</td>", row, re.DOTALL)
        if len(cells) >= 3:
            processes.append(cells[2].strip())
    return processes


def test_sin_filtros_muestra_todos_los_casos_y_totales_generales(db_and_client):
    db_path, client = db_and_client
    _seed_cases(client, db_path)

    res = client.get("/")
    assert res.status_code == 200
    # Orden por defecto: más recientes primero (caso 2 -> 2026-01-03, caso 3 -> 01-02, caso 1 -> 01-01)
    assert _extract_row_processes(res.text) == [
        "Caso Rojo Clínica",
        "Caso Amarillo Manufactura",
        "Caso Verde Manufactura",
    ]
    # Totales generales: 12.99 + 17.32 + 2.165 = 32.475 -> 32.48 h; 2598 + 5196 + 866 = $8,660.00 MXN
    assert "32.48 h" in res.text
    assert "$8,660.00 MXN" in res.text
    assert "Mostrando <strong>3</strong> de <strong>3</strong> fugas." in res.text


def test_filtros_individuales_semaforo_giro_y_estado(db_and_client):
    db_path, client = db_and_client
    _seed_cases(client, db_path)

    # Semáforo (insensible a mayúsculas/minúsculas)
    res_verde = client.get("/?semaforo=verde")
    assert res_verde.status_code == 200
    assert _extract_row_processes(res_verde.text) == ["Caso Verde Manufactura"]

    res_rojo = client.get("/?semaforo=ROJO")
    assert res_rojo.status_code == 200
    assert _extract_row_processes(res_rojo.text) == ["Caso Rojo Clínica"]

    res_amarillo = client.get("/?semaforo=AMARILLO")
    assert res_amarillo.status_code == 200
    assert _extract_row_processes(res_amarillo.text) == ["Caso Amarillo Manufactura"]

    # Giro (valores existentes en SQLite)
    res_giro = client.get("/?giro=manufactura")
    assert res_giro.status_code == 200
    assert _extract_row_processes(res_giro.text) == [
        "Caso Amarillo Manufactura",
        "Caso Verde Manufactura",
    ]

    # Estado de decisión humana (tanto etiqueta corta como valor exacto de audit_logs)
    res_aprobado = client.get("/?estado=aprobado")
    assert res_aprobado.status_code == 200
    assert _extract_row_processes(res_aprobado.text) == ["Caso Verde Manufactura"]

    res_rechazado = client.get("/?estado=RECHAZADO_HUMANO")
    assert res_rechazado.status_code == 200
    assert _extract_row_processes(res_rechazado.text) == ["Caso Rojo Clínica"]

    res_pendiente = client.get("/?estado=pendiente")
    assert res_pendiente.status_code == 200
    assert _extract_row_processes(res_pendiente.text) == ["Caso Amarillo Manufactura"]


def test_filtros_combinados_conservan_totales_generales_y_muestran_visibles(db_and_client):
    db_path, client = db_and_client
    _seed_cases(client, db_path)

    res = client.get("/?semaforo=VERDE&giro=Manufactura&estado=APROBADO")
    assert res.status_code == 200
    assert _extract_row_processes(res.text) == ["Caso Verde Manufactura"]
    # Totales generales intactos en KPIs
    assert "$8,660.00 MXN" in res.text
    # Conteo y totales visibles claros
    assert "Mostrando <strong>1</strong> de <strong>3</strong> fugas" in res.text
    assert "$2,598.00 MXN visibles" in res.text


def test_ordenamiento_por_impacto_mensual_y_fecha(db_and_client):
    db_path, client = db_and_client
    _seed_cases(client, db_path)

    # Mayor impacto mensual: $5,196 (caso 2) -> $2,598 (caso 1) -> $866 (caso 3)
    res_desc = client.get("/?orden=impacto_desc")
    assert res_desc.status_code == 200
    assert _extract_row_processes(res_desc.text) == [
        "Caso Rojo Clínica",
        "Caso Verde Manufactura",
        "Caso Amarillo Manufactura",
    ]

    # Menor impacto mensual: $866 (caso 3) -> $2,598 (caso 1) -> $5,196 (caso 2)
    res_asc = client.get("/?orden=impacto_asc")
    assert res_asc.status_code == 200
    assert _extract_row_processes(res_asc.text) == [
        "Caso Amarillo Manufactura",
        "Caso Verde Manufactura",
        "Caso Rojo Clínica",
    ]

    # Fecha ascendente: caso 1 (01-01) -> caso 3 (01-02) -> caso 2 (01-03)
    res_antiguos = client.get("/?orden=antiguos")
    assert res_antiguos.status_code == 200
    assert _extract_row_processes(res_antiguos.text) == [
        "Caso Verde Manufactura",
        "Caso Amarillo Manufactura",
        "Caso Rojo Clínica",
    ]

    # Fecha descendente: caso 2 (01-03) -> caso 3 (01-02) -> caso 1 (01-01)
    res_recientes = client.get("/?orden=recientes")
    assert res_recientes.status_code == 200
    assert _extract_row_processes(res_recientes.text) == [
        "Caso Rojo Clínica",
        "Caso Amarillo Manufactura",
        "Caso Verde Manufactura",
    ]


def test_filtros_invalidos_y_sin_resultados_devuelven_estado_controlado(db_and_client):
    db_path, client = db_and_client
    _seed_cases(client, db_path)

    # Valores inválidos: sin 500, ignorados de forma segura con aviso
    res_invalido = client.get("/?semaforo=MORADO&estado=DESCONOCIDO&orden=aleatorio")
    assert res_invalido.status_code == 200
    assert "Se ignoraron parámetros de filtro no válidos" in res_invalido.text
    assert len(_extract_row_processes(res_invalido.text)) == 3

    # Combinación válida sin resultados: tabla vacía controlada y totales generales intactos
    res_vacio = client.get("/?semaforo=VERDE&giro=Clínica")
    assert res_vacio.status_code == 200
    assert _extract_row_processes(res_vacio.text) == []
    assert "No hay fugas que coincidan con los filtros seleccionados." in res_vacio.text
    assert "Limpiar filtros" in res_vacio.text
    assert "Mostrando <strong>0</strong> de <strong>3</strong> fugas" in res_vacio.text
    assert "$8,660.00 MXN" in res_vacio.text

    # Giro inexistente: sin 500, estado vacío claro
    res_giro_inexistente = client.get("/?giro=Aeroespacial")
    assert res_giro_inexistente.status_code == 200
    assert _extract_row_processes(res_giro_inexistente.text) == []
    assert "No hay fugas que coincidan con los filtros seleccionados." in res_giro_inexistente.text
