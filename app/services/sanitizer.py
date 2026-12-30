from __future__ import annotations

import re

from pydantic import BaseModel

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

CURP_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"[A-Z][AEIOUX][A-Z]{2}"
    r"\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
    r"[HMX]"
    r"(?:AS|BC|BS|CC|CL|CM|CS|CH|DF|DG|GT|GR|HG|JC|MC|MN|MS|NT|NL|OC|PL|QT|QR|SP|SL|SR|TC|TS|TL|VZ|YN|ZS|NE)"
    r"[B-DF-HJ-NP-TV-Z]{3}"
    r"[A-Z0-9]\d"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)

RFC_RE = re.compile(
    r"(?<![A-Za-z0-9Ññ&])"
    r"[A-ZÑ&]{3,4}"
    r"\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
    r"[A-Z0-9]{3}"
    r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)

PHONE_MX_RE = re.compile(
    r"(?<![\d+])"
    r"(?P<prefix>\+?52[\s-]?(?:1[\s-]?)?)?"
    r"(?P<local>(?:\(\d{2,3}\)[\s-]?|\d)(?:[\s-]?\d){6,9})"
    r"(?!\d)"
)


class SanitizeResult(BaseModel):
    texto_sanitizado: str
    conteo_por_tipo: dict[str, int]
    tipos_detectados: list[str]
    hubo_enmascaramiento: bool


def _mask_regex(text: str, pattern: re.Pattern[str], placeholder: str) -> tuple[str, int]:
    count = 0

    def _replace(_match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return placeholder

    return pattern.sub(_replace, text), count


def _mask_phone_mx(text: str) -> tuple[str, int]:
    count = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal count
        local_digits = re.sub(r"\D", "", match.group("local"))
        if len(local_digits) != 10:
            return match.group(0)
        count += 1
        return "[TEL_OCULTO]"

    return PHONE_MX_RE.sub(_replace, text), count


def sanitize_text(text: str) -> SanitizeResult:
    if not text:
        return SanitizeResult(
            texto_sanitizado=text,
            conteo_por_tipo={},
            tipos_detectados=[],
            hubo_enmascaramiento=False,
        )

    conteo: dict[str, int] = {}

    sanitized, email_count = _mask_regex(text, EMAIL_RE, "[EMAIL_OCULTO]")
    if email_count:
        conteo["EMAIL"] = email_count

    sanitized, curp_count = _mask_regex(sanitized, CURP_RE, "[CURP_OCULTO]")
    if curp_count:
        conteo["CURP"] = curp_count

    sanitized, rfc_count = _mask_regex(sanitized, RFC_RE, "[RFC_OCULTO]")
    if rfc_count:
        conteo["RFC"] = rfc_count

    sanitized, tel_count = _mask_phone_mx(sanitized)
    if tel_count:
        conteo["TEL"] = tel_count

    tipos = list(conteo.keys())
    return SanitizeResult(
        texto_sanitizado=sanitized,
        conteo_por_tipo=conteo,
        tipos_detectados=tipos,
        hubo_enmascaramiento=bool(tipos),
    )


def sanitize_fields(fields: dict[str, str]) -> tuple[dict[str, str], dict[str, int]]:
    sanitized_fields: dict[str, str] = {}
    total_counts: dict[str, int] = {}

    for key, value in fields.items():
        result = sanitize_text(value)
        sanitized_fields[key] = result.texto_sanitizado
        for pii_type, qty in result.conteo_por_tipo.items():
            total_counts[pii_type] = total_counts.get(pii_type, 0) + qty

    return sanitized_fields, total_counts


def format_pii_summary(conteo_por_tipo: dict[str, int]) -> str:
    if not conteo_por_tipo:
        return ""
    partes = [f"{tipo} ({cantidad})" for tipo, cantidad in conteo_por_tipo.items()]
    return "Se enmascararon datos sensibles: " + ", ".join(partes)
