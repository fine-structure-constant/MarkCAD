"""Normalize AutoCAD dimension callouts into reviewable drawing semantics."""

from __future__ import annotations

import math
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
_ACROSS_FLATS = re.compile(r"^S\s*\d+(?:\.\d+)?$")
_PIPE_THREAD = re.compile(r"^(?:G|Rc|Rp|NPT|BSP)\s*\d+(?:/\d+)?$", re.IGNORECASE)
_UNSIGNED_DECIMAL = r"(?:\d+(?:\.\d+)?|\.\d+)"
_DEPTH = re.compile(rf"(?:深|DEPTH)\s*({_UNSIGNED_DECIMAL})", re.IGNORECASE)
_DIAMETER_AND_DEPTH = re.compile(
    rf"(?:[1-9]\d*\s*[×xX*]\s*)?[ØøΦφ]\s*({_UNSIGNED_DECIMAL}|<>)\s*"
    rf"(?:深|DEPTH)\s*({_UNSIGNED_DECIMAL})(?:\s*mm)?",
    re.IGNORECASE,
)
_DASH_QUANTITY = re.compile(r"^\s*(\d+)\s*[-–—]\s*(?=[ØøΦφ])")
_LEADING_MULTIPLIER = re.compile(rf"^\s*({NUMBER})\s*[×xX*]\s*")
_CALLOUT_ANCHOR = re.compile(
    r"[ØøΦφ]|±|°|^\s*[（(]?\s*\d+(?:\.\d+)?\s*[×xX*]"
    r"|(?<![A-Za-z])(?:M|G|Rc|Rp|NPT|BSP|R|SR)\s*\d",
    re.IGNORECASE,
)
_CALLOUT_WORDS = {"M", "R", "SR", "G", "RC", "RP", "NPT", "BSP", "DEPTH"}
_CALLOUT_MAX_LENGTH = 40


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


def _residue(core: str, *, thread: bool) -> list[dict]:
    """Find callout content that the normalized fields do not represent."""
    if thread or _THREAD_PATTERN.match(core):
        return []
    text = core
    residues = []
    pipe = text.strip()
    if _PIPE_THREAD.match(pipe):
        return [{
            "code": "pipe_thread_designation",
            "token": pipe,
            "message": (
                "Pipe-thread designations have no structured thread field; record the "
                "standard, fit and any modeling approximation explicitly."
            ),
        }]
    dash = _DASH_QUANTITY.match(text)
    if dash:
        residues.append({
            "code": "dash_quantity",
            "token": dash.group(0).strip(),
            "message": (
                "A quantity prefix before the diameter is not a recognized count "
                "separator; use N× or split the callout into separate fields."
            ),
        })
        text = text[dash.end():]
    multiplier = _LEADING_MULTIPLIER.match(text)
    if multiplier:
        value = float(multiplier.group(1))
        if not value.is_integer():
            residues.append({
                "code": "non_integer_multiplier",
                "token": multiplier.group(0).strip(),
                "message": (
                    "A non-integer multiplier is not a count; model the width or "
                    "spacing as a separate sourced parameter."
                ),
            })
        text = text[multiplier.end():]
    depth = _DEPTH.search(text)
    while depth:
        residues.append({
            "code": "depth_annotation",
            "token": depth.group(0).strip(),
            "message": (
                "Depth text is not represented by the normalized diameter or linear "
                "fields; add it as a separate dimension or waiver."
            ),
        })
        text = text[:depth.start()] + " " + text[depth.end():]
        depth = _DEPTH.search(text)
    text = re.sub(rf"±\s*{NUMBER}\s*[′'″\"]?", " ", text)
    text = re.sub(rf"{NUMBER}\s*\^\s*{NUMBER}", " ", text)
    text = re.sub(rf"\+\s*{NUMBER}\s*/\s*[-+]?{NUMBER}", " ", text)
    text = re.sub(r"^\s*\d+\s*[×xX*]\s*", " ", text)
    text = re.sub(rf"[ØøΦφ]\s*{NUMBER}", " ", text)
    text = re.sub(rf"(?<![A-Za-z])R\s*{NUMBER}", " ", text)
    text = re.sub(rf"{NUMBER}\s*(?:°|′|″|deg|mm)?", " ", text, flags=re.IGNORECASE)
    leftover = re.sub(r"[\s,，;；:：()（）\-–—/^ØøΦφ]+", "", text)
    if leftover:
        residues.append({
            "code": "unparsed_callout",
            "token": leftover,
            "message": (
                "Callout content is not represented by the normalized quantity, kind "
                "or thread fields; split it into sourced dimensions or record a waiver."
            ),
        })
    return residues


def scan_text_residue(content: str) -> list[dict]:
    """Scan a free text annotation only when it looks like a dimensional callout."""
    cleaned = clean_callout(content)
    if not cleaned or len(cleaned) > _CALLOUT_MAX_LENGTH or "\n" in cleaned:
        return []
    if re.search(r"[。；，、]", cleaned):
        return []
    if not _CALLOUT_ANCHOR.search(cleaned) or not re.search(r"\d", cleaned):
        return []
    words = re.findall(r"[A-Za-z]+", cleaned)
    if any(word.upper() not in _CALLOUT_WORDS for word in words):
        return []
    reference = bool(re.fullmatch(r"\(\s*.*\s*\)", cleaned))
    core = cleaned[1:-1].strip() if reference else cleaned
    return _residue(core, thread=bool(_THREAD_PATTERN.match(core)))


def normalize_callout(
    raw: str,
    measured: float,
    unit: str,
    dimension_kind: str | None = None,
    *,
    metric_sheet: bool = True,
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
    elif unit == "mm" and _ACROSS_FLATS.fullmatch(core):
        kind = "across_flats"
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
    depth_mm = None
    raw_core = cleaned[1:-1].strip() if reference else cleaned
    if metric_sheet and unit == "mm" and kind == "diameter" and (
        match := _DIAMETER_AND_DEPTH.fullmatch(raw_core)
    ):
        diameter = measured if match[1] == PLACEHOLDER else float(match[1])
        depth = float(match[2])
        if all(math.isfinite(value) and value > 0 for value in (diameter, depth)):
            depth_mm = depth
    return {
        "display": display,
        "quantity": quantity,
        "kind": kind,
        "reference": reference,
        "tolerance": tolerance,
        "thread": thread,
        "depth_mm": depth_mm,
        "role_hint": role_hint,
        "issues": issues,
        "residue": [] if kind == "across_flats" or depth_mm is not None else _residue(
            core, thread=thread_match is not None,
        ),
    }
