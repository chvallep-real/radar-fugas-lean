from __future__ import annotations

import pytest

from app.models import FugaCreate
from app.services.baseline import (
    ETIQUETA_AMARILLO,
    ETIQUETA_ROJO,
    ETIQUETA_VERDE,
    calcular_linea_base,
    clasificar_semaforo,
    evaluar_fuga,
    generar_ficha_aire,
)


def _make_fuga(**overrides) -> FugaCreate:
    base = {
        "giro": "Distribuidora",
        "proceso": "Conciliación manual de facturas",
        "frecuencia_semanal": 10.0,
        "minutos_por_incidente": 30.0,
        "costo_hora_estimado_mxn": 250.0,
        "responsable": "Laura Gómez",
        "tiene_datos_accesibles": True,
    }
    base.update(overrides)
    return FugaCreate(**base)


def test_linea_base_reutiliza_formulas():
    fuga = _make_fuga(frecuencia_semanal=10, minutos_por_incidente=30, costo_hora_estimado_mxn=250)
    lb = calcular_linea_base(fuga)
    assert lb.horas_mes == pytest.approx((10 * 30 / 60) * 4.33)
    assert lb.perdida_mensual_mxn == pytest.approx(lb.horas_mes * 250)


def test_semaforo_rojo_sin_datos_accesibles():
    fuga = _make_fuga(tiene_datos_accesibles=False, frecuencia_semanal=20, minutos_por_incidente=45)
    semaforo = clasificar_semaforo(fuga)
    assert semaforo.color == "ROJO"
    assert semaforo.etiqueta == ETIQUETA_ROJO
    assert "datos" in semaforo.razon.lower()


def test_semaforo_amarillo_por_horas_menores_a_4():
    # (3 * 15 / 60) * 4.33 = 3.2475 h/mes (< 4) con frecuencia >= 2
    fuga = _make_fuga(tiene_datos_accesibles=True, frecuencia_semanal=3, minutos_por_incidente=15)
    semaforo = clasificar_semaforo(fuga)
    assert semaforo.color == "AMARILLO"
    assert semaforo.etiqueta == ETIQUETA_AMARILLO


def test_semaforo_amarillo_por_frecuencia_menor_a_2():
    # (1 * 90 / 60) * 4.33 = 6.495 h/mes (>= 4) pero frecuencia_semanal < 2
    fuga = _make_fuga(tiene_datos_accesibles=True, frecuencia_semanal=1, minutos_por_incidente=90)
    semaforo = clasificar_semaforo(fuga)
    assert semaforo.color == "AMARILLO"
    assert semaforo.etiqueta == ETIQUETA_AMARILLO


def test_semaforo_verde_candidato_m1():
    # (2 * 30 / 60) * 4.33 = 4.33 h/mes (>= 4) y frecuencia_semanal == 2
    fuga = _make_fuga(tiene_datos_accesibles=True, frecuencia_semanal=2, minutos_por_incidente=30)
    semaforo = clasificar_semaforo(fuga)
    assert semaforo.color == "VERDE"
    assert semaforo.etiqueta == ETIQUETA_VERDE


@pytest.mark.parametrize(
    "overrides,expected_color",
    [
        ({"tiene_datos_accesibles": False}, "ROJO"),
        ({"tiene_datos_accesibles": True, "frecuencia_semanal": 1, "minutos_por_incidente": 30}, "AMARILLO"),
        ({"tiene_datos_accesibles": True, "frecuencia_semanal": 10, "minutos_por_incidente": 30}, "VERDE"),
    ],
)
def test_ficha_aire_estructura_y_revision_humana_obligatoria(overrides, expected_color):
    fuga = _make_fuga(**overrides)
    ficha = generar_ficha_aire(fuga)

    assert fuga.giro in ficha.analizar.resumen
    assert fuga.proceso in ficha.analizar.resumen
    assert ficha.analizar.horas_mes == pytest.approx(calcular_linea_base(fuga).horas_mes)
    assert ficha.analizar.perdida_mensual_mxn == pytest.approx(
        calcular_linea_base(fuga).perdida_mensual_mxn
    )

    assert ficha.identificar.semaforo_color == expected_color
    assert ficha.identificar.razon

    assert ficha.redisenar.revision_humana_obligatoria is True
    assert ficha.redisenar.responsable == fuga.responsable
    assert fuga.responsable in ficha.redisenar.propuesta

    assert ficha.ejecutar.horizonte_dias == 30
    assert "30 días" in ficha.ejecutar.metrica_exito


def test_evaluar_fuga_consistente():
    fuga = _make_fuga()
    ev = evaluar_fuga(fuga)
    assert ev.semaforo.color == "VERDE"
    assert ev.ficha_aire.identificar.semaforo_color == ev.semaforo.color
    assert ev.ficha_aire.redisenar.revision_humana_obligatoria is True
