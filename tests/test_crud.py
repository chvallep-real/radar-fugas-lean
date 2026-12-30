from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import (
    calcular_horas_mes,
    calcular_perdida_mensual_mxn,
    init_db,
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_radar_fugas.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    app.state.db_path = db_path
    init_db(db_path)
    with TestClient(app) as test_client:
        yield test_client
    app.state.db_path = None


def test_formulas_linea_base():
    horas = calcular_horas_mes(frecuencia_semanal=10, minutos_por_incidente=30)
    assert horas == pytest.approx((10 * 30 / 60) * 4.33)
    perdida = calcular_perdida_mensual_mxn(horas, costo_hora_estimado_mxn=250)
    assert perdida == pytest.approx(horas * 250)


def test_dashboard_vacio_y_vista_captura(client: TestClient):
    res_home = client.get("/")
    assert res_home.status_code == 200
    assert "Tablero Ejecutivo" in res_home.text
    assert "+ Nueva fuga" in res_home.text
    assert 'href="/captura"' in res_home.text
    assert "0.00 h" in res_home.text
    assert "$0.00 MXN" in res_home.text

    res_captura = client.get("/captura")
    assert res_captura.status_code == 200
    assert "Paso 1: Giro y proceso" in res_captura.text
    assert "Paso 2: Frecuencia, tiempo y costo por hora" in res_captura.text
    assert "Paso 3: Responsable y accesibilidad de datos" in res_captura.text


def test_crear_y_ver_detalle_caso(client: TestClient):
    payload = {
        "giro": "Distribuidora",
        "proceso": "Conciliación manual de facturas",
        "frecuencia_semanal": "10",
        "minutos_por_incidente": "30",
        "costo_hora_estimado_mxn": "250",
        "responsable": "Laura Gómez",
        "tiene_datos_accesibles": "true",
    }
    res_create = client.post("/casos", data=payload, follow_redirects=False)
    assert res_create.status_code == 303
    location = res_create.headers["location"]
    assert location.startswith("/casos/")

    res_detail = client.get(location)
    assert res_detail.status_code == 200
    assert "Distribuidora" in res_detail.text
    assert "Conciliación manual de facturas" in res_detail.text
    assert "Laura Gómez" in res_detail.text
    assert "Sí disponibles" in res_detail.text
    # horas_mes = (10 * 30 / 60) * 4.33 = 21.65 h
    # perdida_mensual_mxn = 21.65 * 250 = $5,412.50 MXN
    assert "21.65 h" in res_detail.text
    assert "$5,412.50 MXN" in res_detail.text
    assert "Ficha A.I.R.E." in res_detail.text
    assert "Revisión humana obligatoria" in res_detail.text
    assert "A · Analizar" in res_detail.text
    assert "I · Identificar" in res_detail.text
    assert "R · Rediseñar" in res_detail.text
    assert "E · Ejecutar" in res_detail.text
    assert "VERDE — Candidato a agente supervisado (M1)" in res_detail.text


def test_listado_y_totales_en_dashboard(client: TestClient):
    caso_1 = {
        "giro": "Manufactura",
        "proceso": "Captura manual de órdenes",
        "frecuencia_semanal": "12",
        "minutos_por_incidente": "15",
        "costo_hora_estimado_mxn": "200",
        "responsable": "Carlos Ruiz",
        "tiene_datos_accesibles": "true",
    }
    caso_2 = {
        "giro": "Clínica",
        "proceso": "Reagendamiento por WhatsApp",
        "frecuencia_semanal": "20",
        "minutos_por_incidente": "12",
        "costo_hora_estimado_mxn": "300",
        "responsable": "Ana Torres",
    }

    assert client.post("/casos", data=caso_1, follow_redirects=False).status_code == 303
    assert client.post("/casos", data=caso_2, follow_redirects=False).status_code == 303

    res = client.get("/")
    assert res.status_code == 200
    assert "Captura manual de órdenes" in res.text
    assert "Reagendamiento por WhatsApp" in res.text

    # Caso 1: (12 * 15 / 60) * 4.33 = 12.99 h -> $2,598.00 MXN
    # Caso 2: (20 * 12 / 60) * 4.33 = 17.32 h -> $5,196.00 MXN
    # Total: 30.31 h -> $7,794.00 MXN
    assert "30.31 h" in res.text
    assert "$7,794.00 MXN" in res.text
    assert "Semáforo" in res.text
    assert ">VERDE<" in res.text
    assert ">ROJO<" in res.text


def test_detalle_caso_inexistente_retorna_404(client: TestClient):
    res = client.get("/casos/99999")
    assert res.status_code == 404


def test_crear_caso_invalido_retorna_422(client: TestClient):
    payload = {
        "giro": "Servicios",
        "proceso": "Reporte semanal",
        "frecuencia_semanal": "0",
        "minutos_por_incidente": "15",
        "costo_hora_estimado_mxn": "200",
        "responsable": "Mario",
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 422
    assert "Revisa los datos capturados:" in res.text


def test_crear_caso_responsable_solo_espacios_retorna_422(client: TestClient):
    payload = {
        "giro": "Servicios",
        "proceso": "Reporte semanal",
        "frecuencia_semanal": "5",
        "minutos_por_incidente": "15",
        "costo_hora_estimado_mxn": "200",
        "responsable": "   ",
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 422
    assert "Revisa los datos capturados:" in res.text
    assert 'hx-boost="false"' in res.text


def test_crear_caso_rechaza_otros_origenes(client: TestClient):
    payload = {
        "giro": "Servicios",
        "proceso": "Reporte semanal",
        "frecuencia_semanal": "5",
        "minutos_por_incidente": "15",
        "costo_hora_estimado_mxn": "200",
        "responsable": "Mario",
    }

    res_origin = client.post(
        "/casos",
        data=payload,
        headers={"Origin": "http://localhost:3000"},
        follow_redirects=False,
    )
    assert res_origin.status_code == 403

    res_fetch_site = client.post(
        "/casos",
        data=payload,
        headers={"Sec-Fetch-Site": "cross-site"},
        follow_redirects=False,
    )
    assert res_fetch_site.status_code == 403

    res_same_origin = client.post(
        "/casos",
        data=payload,
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        follow_redirects=False,
    )
    assert res_same_origin.status_code == 303
