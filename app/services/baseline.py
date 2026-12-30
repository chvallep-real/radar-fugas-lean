from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.models import (
    FugaCreate,
    calcular_horas_mes,
    calcular_perdida_mensual_mxn,
)

SemaforoColor = Literal["ROJO", "AMARILLO", "VERDE"]

MIN_HORAS_MES_VERDE = 4.0
MIN_FRECUENCIA_SEMANAL_VERDE = 2.0

ETIQUETA_ROJO = "ROJO — Primero ordenar datos"
ETIQUETA_AMARILLO = "AMARILLO — Simplificar antes de automatizar"
ETIQUETA_VERDE = "VERDE — Candidato a agente supervisado (M1)"


class LineaBase(BaseModel):
    horas_mes: float
    perdida_mensual_mxn: float


class SemaforoViabilidad(BaseModel):
    color: SemaforoColor
    etiqueta: str
    razon: str


class BloqueAnalizar(BaseModel):
    giro: str
    proceso: str
    horas_mes: float
    perdida_mensual_mxn: float
    resumen: str


class BloqueIdentificar(BaseModel):
    semaforo_color: SemaforoColor
    semaforo_etiqueta: str
    razon: str


class BloqueRedisenar(BaseModel):
    propuesta: str
    revision_humana_obligatoria: Literal[True] = True
    responsable: str


class BloqueEjecutar(BaseModel):
    metrica_exito: str
    horizonte_dias: int = 30


class FichaAIRE(BaseModel):
    analizar: BloqueAnalizar
    identificar: BloqueIdentificar
    redisenar: BloqueRedisenar
    ejecutar: BloqueEjecutar


class EvaluacionFuga(BaseModel):
    linea_base: LineaBase
    semaforo: SemaforoViabilidad
    ficha_aire: FichaAIRE


def calcular_linea_base(fuga: FugaCreate) -> LineaBase:
    horas_mes = calcular_horas_mes(fuga.frecuencia_semanal, fuga.minutos_por_incidente)
    perdida_mensual_mxn = calcular_perdida_mensual_mxn(
        horas_mes, fuga.costo_hora_estimado_mxn
    )
    return LineaBase(
        horas_mes=horas_mes,
        perdida_mensual_mxn=perdida_mensual_mxn,
    )


def clasificar_semaforo(fuga: FugaCreate) -> SemaforoViabilidad:
    linea_base = calcular_linea_base(fuga)

    if not fuga.tiene_datos_accesibles:
        return SemaforoViabilidad(
            color="ROJO",
            etiqueta=ETIQUETA_ROJO,
            razon=(
                "No existen datos accesibles en formato digital o estructurado; "
                "antes de diseñar un agente conviene estandarizar y registrar la fuente de datos."
            ),
        )

    motivos_amarillo: list[str] = []
    if linea_base.horas_mes < MIN_HORAS_MES_VERDE:
        motivos_amarillo.append(
            f"impacto mensual bajo ({linea_base.horas_mes:.2f} h/mes < {MIN_HORAS_MES_VERDE:.0f} h/mes)"
        )
    if fuga.frecuencia_semanal < MIN_FRECUENCIA_SEMANAL_VERDE:
        motivos_amarillo.append(
            f"frecuencia semanal baja ({fuga.frecuencia_semanal:g} < {MIN_FRECUENCIA_SEMANAL_VERDE:.0f} incidentes/semana)"
        )

    if motivos_amarillo:
        detalle = " y ".join(motivos_amarillo)
        return SemaforoViabilidad(
            color="AMARILLO",
            etiqueta=ETIQUETA_AMARILLO,
            razon=(
                f"Hay datos accesibles, pero el caso presenta {detalle}; "
                "conviene simplificar el flujo manual antes de automatizar con un agente."
            ),
        )

    return SemaforoViabilidad(
        color="VERDE",
        etiqueta=ETIQUETA_VERDE,
        razon=(
            f"Cuenta con datos accesibles, volumen recurrente ({fuga.frecuencia_semanal:g} incidentes/semana) "
            f"y carga suficiente ({linea_base.horas_mes:.2f} h/mes) para un agente supervisado M1."
        ),
    )


def generar_ficha_aire(fuga: FugaCreate) -> FichaAIRE:
    linea_base = calcular_linea_base(fuga)
    semaforo = clasificar_semaforo(fuga)

    resumen_analizar = (
        f"En el giro {fuga.giro}, el proceso «{fuga.proceso}» consume "
        f"{linea_base.horas_mes:,.2f} h/mes con una pérdida mensual estimada de "
        f"${linea_base.perdida_mensual_mxn:,.2f} MXN."
    )

    if semaforo.color == "VERDE":
        propuesta_redisenar = (
            f"Implementar un paso acotado donde un agente supervisado prepare un borrador o "
            f"clasificación inicial para «{fuga.proceso}» a partir de los datos accesibles, "
            f"dejando la validación y aprobación final bajo revisión humana obligatoria de {fuga.responsable}."
        )
    elif semaforo.color == "AMARILLO":
        propuesta_redisenar = (
            f"Simplificar primero los pasos manuales de «{fuga.proceso}» con una plantilla estándar; "
            f"si se incorpora apoyo de IA, acotarlo a preparar un borrador o clasificación preliminar "
            f"siempre sujeto a revisión humana obligatoria de {fuga.responsable}."
        )
    else:
        propuesta_redisenar = (
            f"Ordenar y digitalizar primero los registros de «{fuga.proceso}»; una vez disponibles, "
            f"acotar la IA únicamente a preparar un borrador o clasificación inicial con "
            f"revisión humana obligatoria de {fuga.responsable}."
        )

    metrica_ejecutar = (
        f"Comparar el tiempo invertido y el retrabajo de la línea base "
        f"({linea_base.horas_mes:,.2f} h/mes y ${linea_base.perdida_mensual_mxn:,.2f} MXN/mes) "
        f"contra la corrida supervisada durante 30 días bajo seguimiento de {fuga.responsable}."
    )

    return FichaAIRE(
        analizar=BloqueAnalizar(
            giro=fuga.giro,
            proceso=fuga.proceso,
            horas_mes=linea_base.horas_mes,
            perdida_mensual_mxn=linea_base.perdida_mensual_mxn,
            resumen=resumen_analizar,
        ),
        identificar=BloqueIdentificar(
            semaforo_color=semaforo.color,
            semaforo_etiqueta=semaforo.etiqueta,
            razon=semaforo.razon,
        ),
        redisenar=BloqueRedisenar(
            propuesta=propuesta_redisenar,
            revision_humana_obligatoria=True,
            responsable=fuga.responsable,
        ),
        ejecutar=BloqueEjecutar(
            metrica_exito=metrica_ejecutar,
            horizonte_dias=30,
        ),
    )


def evaluar_fuga(fuga: FugaCreate) -> EvaluacionFuga:
    return EvaluacionFuga(
        linea_base=calcular_linea_base(fuga),
        semaforo=clasificar_semaforo(fuga),
        ficha_aire=generar_ficha_aire(fuga),
    )
