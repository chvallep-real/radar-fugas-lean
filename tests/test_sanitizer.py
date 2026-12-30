from __future__ import annotations

import pytest

from app.services.sanitizer import format_pii_summary, sanitize_fields, sanitize_text


def test_enmascara_correo_electronico():
    res = sanitize_text("Enviar factura a maria.lopez+ventas@empresa.com.mx urgente")
    assert res.texto_sanitizado == "Enviar factura a [EMAIL_OCULTO] urgente"
    assert res.hubo_enmascaramiento is True
    assert res.conteo_por_tipo == {"EMAIL": 1}
    assert res.tipos_detectados == ["EMAIL"]


def test_enmascara_correo_con_apostrofo():
    res = sanitize_text("Contactar a o'connor@empresa.mx y 'maria@pyme.mx'")
    assert res.texto_sanitizado == "Contactar a [EMAIL_OCULTO] y '[EMAIL_OCULTO]'"
    assert res.conteo_por_tipo == {"EMAIL": 2}
    assert "o'connor" not in res.texto_sanitizado


def test_enmascara_correo_seguido_de_guion():
    res = sanitize_text("Nota: juan@empresa.mx-urgente y ana@sub.mx-company.com")
    assert res.texto_sanitizado == "Nota: [EMAIL_OCULTO]-urgente y [EMAIL_OCULTO]"
    assert res.conteo_por_tipo == {"EMAIL": 2}


@pytest.mark.parametrize(
    "telefono",
    [
        "5512345678",
        "55 1234 5678",
        "55-1234-5678",
        "555-123-4567",
        "(55) 1234-5678",
        "(55) 12 34 56 78",
        "(55) 12-34-56-78",
        "+52 55 1234 5678",
        "+525512345678",
        "+52 1 55 1234 5678",
    ],
)
def test_enmascara_telefonos_mx(telefono: str):
    res = sanitize_text(f"Llamar al {telefono} para confirmar entrega")
    assert res.texto_sanitizado == "Llamar al [TEL_OCULTO] para confirmar entrega"
    assert res.conteo_por_tipo == {"TEL": 1}
    assert telefono not in res.texto_sanitizado


def test_enmascara_telefono_con_parentesis_antes_de_cantidad():
    res = sanitize_text("Contacto (55) 1234-5678 5 veces por semana")
    assert res.texto_sanitizado == "Contacto [TEL_OCULTO] 5 veces por semana"
    assert res.conteo_por_tipo == {"TEL": 1}


def test_no_altera_codigos_alfanumericos_con_diez_digitos():
    res = sanitize_text("SKU AB1234567890CD y lote XZ0987654321")
    assert res.texto_sanitizado == "SKU AB1234567890CD y lote XZ0987654321"
    assert res.hubo_enmascaramiento is False


def test_enmascara_rfc_persona_fisica_y_moral():
    texto = "Facturar con RFC GODE561231GR8 o moral EJM900115AB1"
    res = sanitize_text(texto)
    assert res.texto_sanitizado == "Facturar con RFC [RFC_OCULTO] o moral [RFC_OCULTO]"
    assert res.conteo_por_tipo == {"RFC": 2}
    assert "GODE561231GR8" not in res.texto_sanitizado
    assert "EJM900115AB1" not in res.texto_sanitizado


def test_enmascara_curp_sin_colisionar_con_rfc():
    curp = "GODE561231HDFRRL09"
    res = sanitize_text(f"Expediente con CURP {curp} pendiente")
    assert res.texto_sanitizado == "Expediente con CURP [CURP_OCULTO] pendiente"
    assert res.conteo_por_tipo == {"CURP": 1}
    assert "RFC" not in res.conteo_por_tipo


def test_enmascara_multiples_tipos_y_resume_sin_datos_originales():
    texto = (
        "Contacto juan@pyme.mx tel +52 33 9876 5432, "
        "RFC GODE561231GR8 y CURP GODE561231HDFRRL09"
    )
    res = sanitize_text(texto)
    assert res.hubo_enmascaramiento is True
    assert res.conteo_por_tipo == {"EMAIL": 1, "CURP": 1, "RFC": 1, "TEL": 1}
    assert "[EMAIL_OCULTO]" in res.texto_sanitizado
    assert "[TEL_OCULTO]" in res.texto_sanitizado
    assert "[RFC_OCULTO]" in res.texto_sanitizado
    assert "[CURP_OCULTO]" in res.texto_sanitizado

    resumen = format_pii_summary(res.conteo_por_tipo)
    assert "EMAIL (1)" in resumen
    assert "CURP (1)" in resumen
    assert "RFC (1)" in resumen
    assert "TEL (1)" in resumen
    assert "juan@pyme.mx" not in resumen
    assert "GODE561231GR8" not in resumen


def test_texto_normal_sin_pii_no_se_altera():
    texto = (
        "Conciliación manual de facturas 2026-12-29 por $10,175.50 MXN "
        "(folio interno 123456789012345 y 45 minutos por lote)."
    )
    res = sanitize_text(texto)
    assert res.texto_sanitizado == texto
    assert res.hubo_enmascaramiento is False
    assert res.conteo_por_tipo == {}
    assert res.tipos_detectados == []


def test_sanitize_fields_agrega_conteos():
    sanitized, counts = sanitize_fields(
        {
            "proceso": "Cobranza a ana@cliente.mx",
            "responsable": "Carlos 55-4321-8765",
        }
    )
    assert sanitized["proceso"] == "Cobranza a [EMAIL_OCULTO]"
    assert sanitized["responsable"] == "Carlos [TEL_OCULTO]"
    assert counts == {"EMAIL": 1, "TEL": 1}
