from __future__ import annotations

import html
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import get_fuga, init_db, list_audit_logs


@pytest.fixture
def db_and_client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_edit.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    app.state.db_path = db_path
    init_db(db_path)
    with TestClient(app) as test_client:
        yield db_path, test_client
    app.state.db_path = None


def _extract_input_value(html_text: str, field_name: str) -> str:
    match = re.search(
        rf'<input[^>]*\bname="{re.escape(field_name)}"[^>]*\bvalue="([^"]*)"',
        html_text,
    )
    assert match is not None, f"No se encontró el campo {field_name} en el HTML"
    return html.unescape(match.group(1))


def _create_base_case(client: TestClient, **overrides: str) -> None:
    payload = {
        "giro": "Distribuidora",
        "proceso": "Conciliación manual de facturas",
        "frecuencia_semanal": "1",
        "minutos_por_incidente": "30",
        "costo_hora_estimado_mxn": "200",
        "responsable": "Laura Gómez",
        "tiene_datos_accesibles": "false",
        **overrides,
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 303


def test_editar_metricas_actualiza_semaforo_y_ficha_aire_preservando_historial(db_and_client):
    db_path, client = db_and_client
    _create_base_case(client)

    detail_before = client.get("/casos/1")
    assert detail_before.status_code == 200
    assert "ROJO — Primero ordenar datos" in detail_before.text
    assert "/casos/1/editar" in detail_before.text

    edit_page = client.get("/casos/1/editar")
    assert edit_page.status_code == 200
    assert "Editar caso #1" in edit_page.text

    # ROJO -> AMARILLO (datos accesibles pero frecuencia < 2)
    res_amarillo = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": "Conciliación manual de facturas",
            "frecuencia_semanal": "1",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "250",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
            "actor": "Dirección Operaciones",
        },
        follow_redirects=False,
    )
    assert res_amarillo.status_code == 303
    assert res_amarillo.headers["location"] == "/casos/1"

    detail_amarillo = client.get("/casos/1")
    assert "AMARILLO — Simplificar antes de automatizar" in detail_amarillo.text

    # AMARILLO -> VERDE (horas_mes >= 4 y frecuencia >= 2)
    res_verde = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": "Conciliación manual de facturas",
            "frecuencia_semanal": "10",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "300",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
            "actor": "Dirección Operaciones",
        },
        follow_redirects=False,
    )
    assert res_verde.status_code == 303

    detail_verde = client.get("/casos/1")
    assert "VERDE — Candidato a agente supervisado (M1)" in detail_verde.text
    assert "21.65 h" in detail_verde.text
    assert "$6,495.00 MXN" in detail_verde.text
    assert "Revisión humana obligatoria" in detail_verde.text

    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["EDICION", "EDICION", "CREACION"]
    assert logs[0].actor == "Dirección Operaciones"
    assert "frecuencia_semanal" in logs[0].detalle
    assert "costo_hora_estimado_mxn" in logs[0].detalle


def test_editar_texto_y_responsable_con_pii_enmascara_y_registra_auditoria(db_and_client):
    db_path, client = db_and_client
    _create_base_case(client, frecuencia_semanal="8", tiene_datos_accesibles="true")

    res = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": "Enviar factura a ana@cliente.mx con RFC GODE561231GR8",
            "frecuencia_semanal": "8",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Carlos 5512345678",
            "tiene_datos_accesibles": "true",
            "actor": "Auditoría",
        },
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert res.headers["location"] == "/casos/1?pii_enmascarada=1"

    fuga = get_fuga(1, db_path)
    assert fuga is not None
    assert "ana@cliente.mx" not in fuga.proceso
    assert "GODE561231GR8" not in fuga.proceso
    assert "5512345678" not in fuga.responsable
    assert "[EMAIL_OCULTO]" in fuga.proceso
    assert "[RFC_OCULTO]" in fuga.proceso
    assert "[TEL_OCULTO]" in fuga.responsable

    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["PII_ENMASCARADA", "EDICION", "CREACION"]
    assert "EMAIL (1)" in logs[0].detalle
    assert "RFC (1)" in logs[0].detalle
    assert "TEL (1)" in logs[0].detalle
    assert logs[1].actor == "Auditoría"
    assert "proceso" in logs[1].detalle
    assert "responsable" in logs[1].detalle


def test_reintento_tras_422_en_edicion_conserva_campos_expandidos_y_conteos_exactos(
    db_and_client,
):
    db_path, client = db_and_client
    _create_base_case(client, frecuencia_semanal="8", tiene_datos_accesibles="true")

    proceso_200 = ("p" * 189) + " 5512345678"
    responsable_120 = ("r" * 113) + " a@b.co"
    assert len(proceso_200) == 200
    assert len(responsable_120) == 120

    res_422 = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": proceso_200,
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": responsable_120,
            "tiene_datos_accesibles": "true",
            "actor": "Revisor",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    assert "5512345678" not in res_422.text
    assert "a@b.co" not in res_422.text
    proceso_masked = _extract_input_value(res_422.text, "proceso")
    responsable_masked = _extract_input_value(res_422.text, "responsable")
    pii_state = _extract_input_value(res_422.text, "pii_state")
    assert len(proceso_masked) == 202
    assert len(responsable_masked) == 128
    assert pii_state

    res_ok = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": proceso_masked,
            "frecuencia_semanal": "12",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": responsable_masked,
            "tiene_datos_accesibles": "true",
            "actor": "Revisor",
            "pii_state": pii_state,
        },
        follow_redirects=False,
    )
    assert res_ok.status_code == 303
    assert res_ok.headers["location"] == "/casos/1?pii_enmascarada=1"

    fuga = get_fuga(1, db_path)
    assert fuga is not None
    assert fuga.proceso == proceso_masked
    assert fuga.responsable == responsable_masked

    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["PII_ENMASCARADA", "EDICION", "CREACION"]
    assert "EMAIL (1)" in logs[0].detalle
    assert "TEL (1)" in logs[0].detalle


def test_reintento_tras_422_en_edicion_no_cuenta_marcador_literal_previo(db_and_client):
    db_path, client = db_and_client
    _create_base_case(client, frecuencia_semanal="8", tiene_datos_accesibles="true")

    res_422 = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": "Plantilla [EMAIL_OCULTO] y ana@cliente.mx",
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    pii_state = _extract_input_value(res_422.text, "pii_state")

    res_ok = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": "Plantilla [EMAIL_OCULTO]",
            "frecuencia_semanal": "8",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state,
        },
        follow_redirects=False,
    )
    assert res_ok.status_code == 303
    assert res_ok.headers["location"] == "/casos/1"
    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["EDICION", "CREACION"]


def test_editar_caso_ya_expandido_en_bd_sin_tocar_texto_no_re_registra_pii(db_and_client):
    db_path, client = db_and_client
    proceso_200 = ("p" * 189) + " 5512345678"
    _create_base_case(client, proceso=proceso_200, frecuencia_semanal="8", tiene_datos_accesibles="true")

    edit_page = client.get("/casos/1/editar")
    assert edit_page.status_code == 200
    proceso_guardado = _extract_input_value(edit_page.text, "proceso")
    pii_state = _extract_input_value(edit_page.text, "pii_state")
    assert len(proceso_guardado) == 202
    assert pii_state

    res = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": proceso_guardado,
            "frecuencia_semanal": "15",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state,
        },
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert res.headers["location"] == "/casos/1"
    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["EDICION", "PII_ENMASCARADA", "CREACION"]


def test_corregir_texto_del_mismo_tamano_expandido_por_pii_no_borra_borrador_ni_falla(
    db_and_client,
):
    db_path, client = db_and_client
    _create_base_case(client, frecuencia_semanal="8", tiene_datos_accesibles="true")

    proceso_200 = ("p" * 189) + " 5512345678"
    res_422 = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": proceso_200,
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    proceso_masked = _extract_input_value(res_422.text, "proceso")
    pii_state = _extract_input_value(res_422.text, "pii_state")
    proceso_editado = "q" + proceso_masked[1:]
    assert len(proceso_editado) == 202

    res_422_again = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": proceso_editado,
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state,
        },
        follow_redirects=False,
    )
    assert res_422_again.status_code == 422
    assert _extract_input_value(res_422_again.text, "proceso") == proceso_editado
    pii_state_2 = _extract_input_value(res_422_again.text, "pii_state")

    res_ok = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": proceso_editado,
            "frecuencia_semanal": "10",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura Gómez",
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state_2,
        },
        follow_redirects=False,
    )
    assert res_ok.status_code == 303
    fuga = get_fuga(1, db_path)
    assert fuga is not None
    assert fuga.proceso == proceso_editado
    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["PII_ENMASCARADA", "EDICION", "CREACION"]
    assert "TEL (1)" in logs[0].detalle


def test_editar_caso_inexistente_404_invalido_422_y_origen_externo_403(db_and_client):
    _db_path, client = db_and_client
    _create_base_case(client)

    assert client.get("/casos/99999/editar").status_code == 404
    res_404 = client.post(
        "/casos/99999/editar",
        data={
            "giro": "Servicios",
            "proceso": "Proceso",
            "frecuencia_semanal": "5",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura",
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_404.status_code == 404

    res_422 = client.post(
        "/casos/1/editar",
        data={
            "giro": "   ",
            "proceso": "Proceso",
            "frecuencia_semanal": "-2",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura",
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    assert "Revisa los datos editados:" in res_422.text

    res_403 = client.post(
        "/casos/1/editar",
        data={
            "giro": "Distribuidora",
            "proceso": "Proceso",
            "frecuencia_semanal": "5",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura",
            "tiene_datos_accesibles": "true",
        },
        headers={"Origin": "http://evil.example"},
        follow_redirects=False,
    )
    assert res_403.status_code == 403
