from __future__ import annotations

import html
import re

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import get_fuga, init_db, list_audit_logs


@pytest.fixture
def db_and_client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_audit.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    app.state.db_path = db_path
    init_db(db_path)
    with TestClient(app) as test_client:
        yield db_path, test_client
    app.state.db_path = None


def test_creacion_sin_pii_registra_bitacora_sin_alerta(db_and_client):
    db_path, client = db_and_client
    payload = {
        "giro": "Distribuidora",
        "proceso": "Conciliación manual de facturas",
        "frecuencia_semanal": "10",
        "minutos_por_incidente": "30",
        "costo_hora_estimado_mxn": "250",
        "responsable": "Laura Gómez",
        "tiene_datos_accesibles": "true",
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/casos/1"

    logs = list_audit_logs(1, db_path)
    assert len(logs) == 1
    assert logs[0].accion == "CREACION"
    assert logs[0].actor == "Laura Gómez"

    detail = client.get("/casos/1")
    assert detail.status_code == 200
    assert "Bitácora de Auditoría" in detail.text
    assert "CREACION" in detail.text
    assert "Protección de datos:" not in detail.text


def test_creacion_con_pii_enmascara_y_registra_auditoria(db_and_client):
    db_path, client = db_and_client
    payload = {
        "giro": "Clínica",
        "proceso": "Confirmar cita con ana@clinica.mx al +52 55 1234 5678 RFC GODE561231GR8",
        "frecuencia_semanal": "12",
        "minutos_por_incidente": "20",
        "costo_hora_estimado_mxn": "300",
        "responsable": "Dr. Pérez",
        "tiene_datos_accesibles": "true",
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 303
    assert res.headers["location"] == "/casos/1?pii_enmascarada=1"

    fuga = get_fuga(1, db_path)
    assert fuga is not None
    assert "ana@clinica.mx" not in fuga.proceso
    assert "55 1234 5678" not in fuga.proceso
    assert "GODE561231GR8" not in fuga.proceso
    assert "[EMAIL_OCULTO]" in fuga.proceso
    assert "[TEL_OCULTO]" in fuga.proceso
    assert "[RFC_OCULTO]" in fuga.proceso

    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["PII_ENMASCARADA", "CREACION"]
    assert "EMAIL (1)" in logs[0].detalle
    assert "TEL (1)" in logs[0].detalle
    assert "RFC (1)" in logs[0].detalle
    assert "ana@clinica.mx" not in logs[0].detalle

    detail = client.get(res.headers["location"])
    assert detail.status_code == 200
    assert "Protección de datos:" in detail.text
    assert "PII_ENMASCARADA" in detail.text
    assert "ana@clinica.mx" not in detail.text


def test_decision_humana_aprobar_y_rechazar_en_orden_inverso(db_and_client):
    db_path, client = db_and_client
    payload = {
        "giro": "Manufactura",
        "proceso": "Validación de órdenes de compra",
        "frecuencia_semanal": "8",
        "minutos_por_incidente": "30",
        "costo_hora_estimado_mxn": "280",
        "responsable": "Carlos Ruiz",
        "tiene_datos_accesibles": "true",
    }
    assert client.post("/casos", data=payload, follow_redirects=False).status_code == 303

    res_approve = client.post(
        "/casos/1/decision",
        data={
            "accion": "APROBADO_HUMANO",
            "actor": "Dirección Operaciones",
            "detalle": "Autorizado piloto supervisado de 30 días",
        },
        follow_redirects=False,
    )
    assert res_approve.status_code == 303
    assert res_approve.headers["location"] == "/casos/1"

    res_reject = client.post(
        "/casos/1/decision",
        data={
            "accion": "RECHAZADO_HUMANO",
            "actor": "Comité Finanzas",
            "detalle": "Pausar hasta cierre mensual; contacto jefe@pyme.mx",
        },
        follow_redirects=False,
    )
    assert res_reject.status_code == 303
    assert res_reject.headers["location"] == "/casos/1?pii_enmascarada=1"

    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == [
        "PII_ENMASCARADA",
        "RECHAZADO_HUMANO",
        "APROBADO_HUMANO",
        "CREACION",
    ]
    assert "[EMAIL_OCULTO]" in logs[1].detalle
    assert "jefe@pyme.mx" not in logs[1].detalle

    detail = client.get("/casos/1")
    assert detail.status_code == 200
    bitacora_html = detail.text[detail.text.index("Bitácora de Auditoría") :]
    pos_pii = bitacora_html.index("PII_ENMASCARADA")
    pos_rechazado = bitacora_html.index("RECHAZADO_HUMANO")
    pos_aprobado = bitacora_html.index("APROBADO_HUMANO")
    pos_creacion = bitacora_html.index("CREACION")
    assert pos_pii < pos_rechazado < pos_aprobado < pos_creacion


def test_decision_humana_validaciones_y_seguridad(db_and_client):
    _db_path, client = db_and_client
    payload = {
        "giro": "Servicios",
        "proceso": "Alta de clientes",
        "frecuencia_semanal": "6",
        "minutos_por_incidente": "20",
        "costo_hora_estimado_mxn": "200",
        "responsable": "Sofía",
        "tiene_datos_accesibles": "true",
    }
    assert client.post("/casos", data=payload, follow_redirects=False).status_code == 303

    res_404 = client.post(
        "/casos/99999/decision",
        data={"accion": "APROBADO_HUMANO", "actor": "Sofía", "detalle": ""},
        follow_redirects=False,
    )
    assert res_404.status_code == 404

    res_403 = client.post(
        "/casos/1/decision",
        data={"accion": "APROBADO_HUMANO", "actor": "Sofía", "detalle": ""},
        headers={"Origin": "http://localhost:3000"},
        follow_redirects=False,
    )
    assert res_403.status_code == 403

    res_422 = client.post(
        "/casos/1/decision",
        data={"accion": "APROBADO_HUMANO", "actor": "   ", "detalle": "Nota"},
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    assert "Revisa los campos de la decisión:" in res_422.text


def test_proceso_de_200_caracteres_con_telefono_se_guarda_y_lee_tras_enmascarar(db_and_client):
    _db_path, client = db_and_client
    proceso_200 = ("a" * 189) + " 5512345678"
    assert len(proceso_200) == 200
    payload = {
        "giro": "Distribuidora",
        "proceso": proceso_200,
        "frecuencia_semanal": "10",
        "minutos_por_incidente": "30",
        "costo_hora_estimado_mxn": "250",
        "responsable": "Laura Gómez",
        "tiene_datos_accesibles": "true",
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 303
    detail = client.get(res.headers["location"])
    assert detail.status_code == 200
    assert "[TEL_OCULTO]" in detail.text
    assert "5512345678" not in detail.text


def test_error_validacion_enmascara_pii_en_formulario_422(db_and_client):
    _db_path, client = db_and_client
    payload = {
        "giro": "Servicios",
        "proceso": "Cobranza con ana@cliente.mx",
        "frecuencia_semanal": "0",
        "minutos_por_incidente": "20",
        "costo_hora_estimado_mxn": "200",
        "responsable": "Carlos 5512345678",
        "tiene_datos_accesibles": "true",
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 422
    assert "ana@cliente.mx" not in res.text
    assert "5512345678" not in res.text
    assert "[EMAIL_OCULTO]" in res.text
    assert "[TEL_OCULTO]" in res.text


def test_decision_acepta_responsable_autocompletado_expandido_por_pii(db_and_client):
    db_path, client = db_and_client
    responsable_120 = ("r" * 109) + " 5512345678"
    assert len(responsable_120) == 120
    payload = {
        "giro": "Servicios",
        "proceso": "Seguimiento de cobranza",
        "frecuencia_semanal": "8",
        "minutos_por_incidente": "20",
        "costo_hora_estimado_mxn": "200",
        "responsable": responsable_120,
        "tiene_datos_accesibles": "true",
    }
    res = client.post("/casos", data=payload, follow_redirects=False)
    assert res.status_code == 303

    fuga = get_fuga(1, db_path)
    assert fuga is not None
    assert len(fuga.responsable) > 120

    res_decision = client.post(
        "/casos/1/decision",
        data={
            "accion": "APROBADO_HUMANO",
            "actor": fuga.responsable,
            "detalle": "Aprobado con responsable autocompletado",
        },
        follow_redirects=False,
    )
    assert res_decision.status_code == 303
    logs = list_audit_logs(1, db_path)
    assert logs[0].accion == "APROBADO_HUMANO"


def _extract_input_value(html_text: str, field_name: str) -> str:
    match = re.search(
        rf'<input[^>]*\bname="{re.escape(field_name)}"[^>]*\bvalue="([^"]*)"',
        html_text,
    )
    assert match is not None, f"No se encontró el campo {field_name} en el HTML"
    return html.unescape(match.group(1))


def test_reintento_tras_422_permite_campos_enmascarados_expandidos_sobre_max_length(db_and_client):
    db_path, client = db_and_client
    proceso_200 = ("a" * 189) + " 5512345678"
    responsable_120 = ("r" * 113) + " a@b.co"
    assert len(proceso_200) == 200
    assert len(responsable_120) == 120

    res_422 = client.post(
        "/casos",
        data={
            "giro": "Servicios",
            "proceso": proceso_200,
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": responsable_120,
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    proceso_masked = _extract_input_value(res_422.text, "proceso")
    responsable_masked = _extract_input_value(res_422.text, "responsable")
    pii_state = _extract_input_value(res_422.text, "pii_state")
    assert len(proceso_masked) == 202
    assert len(responsable_masked) == 128
    assert pii_state

    res_ok = client.post(
        "/casos",
        data={
            "giro": "Servicios",
            "proceso": proceso_masked,
            "frecuencia_semanal": "10",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": responsable_masked,
            "tiene_datos_accesibles": "true",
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
    assert [log.accion for log in logs] == ["PII_ENMASCARADA", "CREACION"]
    assert "EMAIL (1)" in logs[0].detalle
    assert "TEL (1)" in logs[0].detalle


def test_reintento_tras_422_conserva_conteo_por_campo_de_pii_en_bitacora(db_and_client):
    db_path, client = db_and_client
    res_422 = client.post(
        "/casos",
        data={
            "giro": "Distribuidora",
            "proceso": "Cobranza a ana@cliente.mx y juan@cliente.mx",
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "250",
            "responsable": "Carlos 5512345678",
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    proceso_masked = _extract_input_value(res_422.text, "proceso")
    responsable_masked = _extract_input_value(res_422.text, "responsable")
    pii_state = _extract_input_value(res_422.text, "pii_state")

    res_ok = client.post(
        "/casos",
        data={
            "giro": "Distribuidora",
            "proceso": proceso_masked,
            "frecuencia_semanal": "8",
            "minutos_por_incidente": "30",
            "costo_hora_estimado_mxn": "250",
            "responsable": responsable_masked,
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state,
        },
        follow_redirects=False,
    )
    assert res_ok.status_code == 303
    assert res_ok.headers["location"] == "/casos/1?pii_enmascarada=1"

    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["PII_ENMASCARADA", "CREACION"]
    assert "EMAIL (2)" in logs[0].detalle
    assert "TEL (1)" in logs[0].detalle


def test_reintento_tras_422_descarta_conteo_si_se_edita_campo_y_rechaza_token_alterado(
    db_and_client,
):
    db_path, client = db_and_client
    res_422 = client.post(
        "/casos",
        data={
            "giro": "Servicios",
            "proceso": "Cobranza a ana@cliente.mx",
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Carlos 5512345678",
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    responsable_masked = _extract_input_value(res_422.text, "responsable")
    pii_state = _extract_input_value(res_422.text, "pii_state")

    res_ok = client.post(
        "/casos",
        data={
            "giro": "Servicios",
            "proceso": "Cobranza sin datos personales",
            "frecuencia_semanal": "6",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": responsable_masked,
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state,
        },
        follow_redirects=False,
    )
    assert res_ok.status_code == 303
    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["PII_ENMASCARADA", "CREACION"]
    assert "TEL (1)" in logs[0].detalle
    assert "EMAIL" not in logs[0].detalle

    res_tampered = client.post(
        "/casos",
        data={
            "giro": "Servicios",
            "proceso": "x" * 205,
            "frecuencia_semanal": "6",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura",
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state + "tampered",
        },
        follow_redirects=False,
    )
    assert res_tampered.status_code == 422


def test_reintento_tras_422_no_cuenta_marcador_literal_previo_si_se_borra_el_enmascarado(
    db_and_client,
):
    db_path, client = db_and_client
    res_422 = client.post(
        "/casos",
        data={
            "giro": "Servicios",
            "proceso": "Plantilla [EMAIL_OCULTO] y ana@cliente.mx",
            "frecuencia_semanal": "0",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura",
            "tiene_datos_accesibles": "true",
        },
        follow_redirects=False,
    )
    assert res_422.status_code == 422
    pii_state = _extract_input_value(res_422.text, "pii_state")

    res_ok = client.post(
        "/casos",
        data={
            "giro": "Servicios",
            "proceso": "Plantilla [EMAIL_OCULTO]",
            "frecuencia_semanal": "6",
            "minutos_por_incidente": "20",
            "costo_hora_estimado_mxn": "200",
            "responsable": "Laura",
            "tiene_datos_accesibles": "true",
            "pii_state": pii_state,
        },
        follow_redirects=False,
    )
    assert res_ok.status_code == 303
    assert res_ok.headers["location"] == "/casos/1"
    logs = list_audit_logs(1, db_path)
    assert [log.accion for log in logs] == ["CREACION"]
