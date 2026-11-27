"""Normalize AutoCAD dimension callouts into reviewable drawing semantics."""

from __future__ import annotations

import re

PLACEHOLDER = "<>"
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"

_DIMENSION_SUBTYPE_KINDS = {
    "AcDbRadialDimension": "radius",
    "AcDbDiametricDimension": "diameter",
    "AcDb2LineAngularDimension": "angle",
    "AcDb3PointAngularDimension": "angle",
}
_THREAD_PATTERN = re.compile(
    r"^\s*M\s*(\d+(?:\.\d+)?)(?:\s*[×xX]\s*(\d+(?:\.\d+)?))?\s*$"
)


def clean_callout(raw: str) -> str:
    """Turn MTEXT control codes into readable text while keeping tolerance carets."""
    text = raw or ""
    text = text.replace("%%%", "\x00PERCENT\x00")
    text = re.sub(r"%%[Cc]", "Ø", text)
    text = re.sub(r"%%[Pp]", "±", text)
    text = re.sub(r"%%[Dd]", "°", text)
    text = text.replace("\x00PERCENT\x00", "%")
    text = re.sub(r"\\S([^;]*);", lambda match: re.sub(r"\s+", "", match.group(1)), text)
    text = re.sub(r"\\[A-Za-z][^;]*;", "", text)
    text = text.replace("\\P", " ").replace("\\~", " ")
    text = text.replace("{", "").replace("}", "").replace("\\", "")
    text = text.replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def kind_from_subtypes(subtypes: list[str] | None) -> str | None:
    for subtype in subtypes or ():
        if subtype in _DIMENSION_SUBTYPE_KINDS:
            return _DIMENSION_SUBTYPE_KINDS[subtype]
    return None


def _format_number(value: float) -> str:
    text = f"{float(value):.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _parse_tolerance(cleaned: str, unit: str) -> dict | None:
    symmetric = re.search(r"±\s*(\d+(?:\.\d+)?)\s*([′'″\"]?)", cleaned)
    if symmetric:
        value = float(symmetric.group(1))
        suffix = symmetric.group(2)
        if unit == "deg" and suffix in ("′", "'"):
            value /= 60.0
        elif unit == "deg" and suffix in ("″", '"'):
            value /= 3600.0
        return {"upper": round(value, 9), "lower": round(-value, 9), "unit": unit}

    stacked = re.search(rf"({NUMBER})\s*\^\s*({NUMBER})", cleaned)
    if stacked:
        return {
            "upper": round(float(stacked.group(1)), 9),
            "lower": round(float(stacked.group(2)), 9),
            "unit": unit,
        }
    return None


def _spaced_display(analysis: str, value_text: str) -> str:
    display = analysis.replace("°±", "° ±")
    display = re.sub(
        rf"({re.escape(value_text)})(?=[+±]?\d+(?:\.\d+)?\^)",
        r"\1 ",
        display,
    )
    display = re.sub(r"(?<=\d)(?=±)", " ", display)
    display = display.replace("^", "/")
    if re.search(r" 0/-", display):
        display = display.replace(" 0/-", " +0/-", 1)
    return display


def normalize_callout(
    raw: str,
    measured: float,
    unit: str,
    dimension_kind: str | None = None,
) -> dict:
    """Return display text and normalized meaning for one dimension.

    ``dimension_kind`` comes from the DXF dimension subtype and is more reliable
    than glyphs for radial and diametric dimensions whose text omits R or Ø.
    """
    issues: list[str] = []
    if "\ufffd" in (raw or ""):
        issues.append("encoding_loss")
    cleaned = clean_callout(raw)
    if not cleaned:
        cleaned = PLACEHOLDER
    if "%%" in cleaned:
        issues.append("unexpanded_code")

    value_text = _format_number(measured)
    analysis = cleaned.replace(PLACEHOLDER, value_text).strip()
    reference = bool(re.fullmatch(r"\(\s*.*\s*\)", analysis))
    core = analysis[1:-1].strip() if reference else analysis

    tolerance = _parse_tolerance(cleaned, unit)
    thread_match = _THREAD_PATTERN.match(core)

    if thread_match:
        kind = "thread"
    elif dimension_kind in ("radius", "diameter", "angle"):
        kind = dimension_kind
    elif unit == "deg":
        kind = "angle"
    elif re.search(r"[ØøΦφ]", core):
        kind = "diameter"
    elif re.search(rf"(?:^|[^A-Za-z])R\s*{NUMBER}", core):
        kind = "radius"
    else:
        kind = "linear"

    quantity = 1
    if not thread_match:
        quantity_match = re.match(r"^\s*(\d+)\s*[×xX*]\s*", core)
        if quantity_match:
            quantity = int(quantity_match.group(1))

    thread = None
    if thread_match:
        designation = f"M{thread_match.group(1)}"
        pitch = None
        if thread_match.group(2):
            designation += f"×{thread_match.group(2)}"
            pitch = float(thread_match.group(2))
        thread = {"designation": designation, "pitch_mm": pitch}

    display = analysis
    if unit == "deg":
        if not re.match(rf"^{re.escape(value_text)}\s*[°′″]", display):
            display = display.replace(value_text, value_text + "°", 1)
        display = display.replace("'", "′").replace('"', "″")
    display = _spaced_display(display, value_text)

    role_hint = "reference" if reference else ("thread" if kind == "thread" else None)
    return {
        "display": display,
        "quantity": quantity,
        "kind": kind,
        "reference": reference,
        "tolerance": tolerance,
        "thread": thread,
        "role_hint": role_hint,
        "issues": issues,
    }