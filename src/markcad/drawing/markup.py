"""Build normalized 2D markup from raw drawing evidence."""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Any

from .. import __version__
from ..errors import ValidationError
from ..jsonio import read_json
from .callouts import clean_callout, kind_from_subtypes, normalize_callout, scan_text_residue
from .geometry import build_view_geometry, is_finite_number

INSUNITS_LENGTH = {4: "mm", 1: "inch"}

_ISSUE_MESSAGES = {
    "encoding_loss": (
        "Callout contains U+FFFD; re-extract the drawing with the file-based "
        "extractor or verify the drawing code page."
    ),
    "unexpanded_code": "Callout still contains unresolved %% control codes.",
}


def load_views_profile(path: Path | str) -> dict:
    content = read_json(path)
    if not isinstance(content, dict) or not isinstance(content.get("views"), list):
        raise ValidationError("A views profile must be an object with a 'views' array.")
    return content


def _first(pairs: list[list], code: int, default: Any = None) -> Any:
    for pair_code, value in pairs:
        if pair_code == code:
            return value
    return default


def _text_content(pairs: list[list], kind: str) -> str:
    if kind == "MULTILEADER":
        return next((value for code, value in pairs
                     if code == 304 and isinstance(value, str) and value != "LEADER_LINE{"), "")
    return "".join(
        value for code, value in pairs
        if code in (1, 3) and isinstance(value, str)
    )


def _subtypes(pairs: list[list]) -> list[str]:
    return [
        value for code, value in pairs
        if code == 100
        and isinstance(value, str)
        and value != "AcDbDimension"
        and value.endswith("Dimension")
    ]


def _diagnostic(code: str, severity: str, message: str, handles: list[str] | None = None) -> dict:
    result = {"code": code, "severity": severity, "message": message}
    if handles:
        result["handles"] = handles
    return result


def _dimension(record: dict, length_unit: str) -> tuple[dict | None, list[dict]]:
    pairs = record["dxf"]
    handle = str(record["handle"])
    layout = record.get("layout") or _first(pairs, 410) or "Model"
    flags = _first(pairs, 70, 0) or 0
    angular = (flags & 15) in (2, 5)
    raw_measurement = _first(pairs, 42)
    if raw_measurement is None:
        return None, [_diagnostic(
            "dimension_without_measurement", "error",
            f"Dimension {handle} has no group 42 measurement.",
            [handle],
        )]
    measured = math.degrees(float(raw_measurement)) if angular else float(raw_measurement)
    unit = "deg" if angular else "mm"
    subtypes = _subtypes(pairs)
    callout = normalize_callout(
        str(_first(pairs, 1, "") or ""),
        measured,
        unit,
        dimension_kind=kind_from_subtypes(subtypes),
        metric_sheet=length_unit == "mm",
    )
    diagnostics = [
        _diagnostic(code, "warning", _ISSUE_MESSAGES.get(code, code), [handle])
        for code in callout["issues"]
    ]
    if callout["residue"]:
        diagnostics.append(_diagnostic(
            "callout_residue", "warning",
            f"Dimension {handle} has callout content not represented by normalized "
            f"fields: {', '.join(item['token'] for item in callout['residue'])}.",
            [handle],
        ))
    dimension = {
        "id": f"dwg:{layout}:{handle}",
        "raw_entity": {
            "layout": str(layout),
            "handle": handle,
            "type": record.get("type", "DIMENSION"),
            "block": _first(pairs, 2),
            "subtypes": subtypes,
        },
        "measured_value": {"value": round(measured, 6), "unit": unit},
        "drawing_callout": callout["display"],
        "raw_callout": str(_first(pairs, 1, "") or ""),
        "normalized": {
            "quantity": callout["quantity"],
            "kind": callout["kind"],
            "reference": callout["reference"],
            "tolerance": callout["tolerance"],
            "thread": callout["thread"],
        },
        "role_hint": callout["role_hint"],
        "residue": callout["residue"],
        "views": [],
        "status": "needs_review" if diagnostics else "interpreted",
    }
    if callout["depth_mm"] is not None:
        dimension["normalized"]["depth_mm"] = callout["depth_mm"]
    definition_points = {
        str(code): value for code, value in pairs
        if 10 <= code <= 16 and isinstance(value, list) and len(value) == 3
        and all(map(is_finite_number, value))
    }
    if definition_points:
        dimension["raw_entity"]["definition_points"] = definition_points
    if diagnostics:
        dimension["diagnostics"] = diagnostics
    return dimension, diagnostics


def build_markup(evidence: dict, views_profile: dict | None = None) -> dict:
    """Turn raw evidence into dimensions, texts and configured views with geometry."""
    source = evidence.get("source") or {}
    if not source.get("file") or not source.get("sha256"):
        raise ValidationError("Evidence must include source.file and source.sha256.")
    profile = views_profile or {}
    if "drawing_sha256" in profile and profile["drawing_sha256"] != source["sha256"]:
        raise ValidationError("Views profile drawing_sha256 does not match the drawing evidence.")
    settings = evidence.get("settings") or {}
    entities = evidence.get("entities") or []
    if not entities:
        raise ValidationError("Evidence contains no entities.")

    profile_diagnostics = profile.get("diagnostics", [])
    if not isinstance(profile_diagnostics, list) or any(
        not isinstance(item, dict) or not {"code", "severity", "message"} <= item.keys()
        for item in profile_diagnostics
    ):
        raise ValidationError("Views profile diagnostics must contain code, severity and message.")
    diagnostics: list[dict] = list(profile_diagnostics)
    if evidence.get("format") != "cad-drawing-evidence":
        diagnostics.append(_diagnostic(
            "legacy_evidence", "info",
            "Evidence has no cad-drawing-evidence format marker; read as a legacy archive.",
        ))

    length_unit = INSUNITS_LENGTH.get(settings.get("INSUNITS"))
    if length_unit is None:
        length_unit = "drawing_units"
        diagnostics.append(_diagnostic(
            "unknown_insunits", "warning",
            f"INSUNITS={settings.get('INSUNITS')!r}; dimensional values remain drawing units.",
        ))
    elif length_unit == "inch":
        diagnostics.append(_diagnostic(
            "non_millimeter_units", "warning",
            "Drawing insertion units are inches; the first-phase design contract expects mm.",
        ))

    dimensions: list[dict] = []
    texts: list[dict] = []
    text_ids: dict[str, str] = {}
    handle_index: dict[str, dict] = {}
    garbled_handles: list[str] = []

    for record in entities:
        handle = str(record.get("handle"))
        handle_index[handle] = record
        pairs = record.get("dxf") or []
        if any("\ufffd" in value for _, value in pairs if isinstance(value, str)):
            garbled_handles.append(handle)
        kind = record.get("type")
        if kind == "DIMENSION":
            dimension, dimension_diagnostics = _dimension(record, length_unit)
            if dimension:
                dimensions.append(dimension)
            diagnostics.extend(dimension_diagnostics)
        elif kind in ("ATTRIB", "TEXT", "MTEXT", "MULTILEADER"):
            content = _text_content(pairs, kind)
            if not content:
                continue
            text_id = f"dwg:{record.get('layout') or 'Model'}:{handle}"
            text_ids[handle] = text_id
            texts.append({
                "id": text_id,
                "type": kind,
                "tag": _first(pairs, 2),
                "content": content,
                "plain_text": clean_callout(content),
                "residue": scan_text_residue(content),
                "layer": record.get("layer"),
            })

    if garbled_handles:
        diagnostics.append(_diagnostic(
            "encoding_loss", "warning",
            f"{len(garbled_handles)} entities contain U+FFFD; text from this evidence is not trustworthy.",
            garbled_handles[:20],
        ))

    views = []
    dimension_by_handle = {
        dim["raw_entity"]["handle"]: dim for dim in dimensions
    }
    seen_views: set[str] = set()
    for configured in profile.get("views", []):
        view_id = configured.get("id")
        if not view_id or view_id in seen_views:
            raise ValidationError(f"View id is missing or duplicated: {view_id!r}")
        seen_views.add(view_id)
        scale = configured.get("scale")
        if "scale" not in configured or (scale is not None and not (
            isinstance(scale, list) and len(scale) == 2
            and all(is_finite_number(value) and value > 0 for value in scale)
        )):
            raise ValidationError(f"View {view_id} needs a positive [drawn, actual] scale or null.")
        label_handles = [str(handle) for handle in configured.get("label_handles", [])]
        dimension_handles = [str(handle) for handle in configured.get("dimension_handles", [])]
        evidence_handles = [str(handle) for handle in configured.get("evidence_handles", [])]
        missing = [
            handle for handle in label_handles + dimension_handles + evidence_handles
            if handle not in handle_index
        ]
        not_dimensions = [
            handle for handle in dimension_handles if handle not in dimension_by_handle
        ]
        dimension_ids = []
        for handle in dimension_handles:
            dimension = dimension_by_handle.get(handle)
            if dimension:
                dimension_ids.append(dimension["id"])
                if view_id not in dimension["views"]:
                    dimension["views"].append(view_id)
        if missing:
            diagnostics.append(_diagnostic(
                "view_handle_missing", "warning",
                f"View {view_id} references handles absent from the evidence.",
                missing,
            ))
        if not_dimensions:
            diagnostics.append(_diagnostic(
                "view_handle_not_dimension", "warning",
                f"View {view_id} lists non-dimension handles as dimensions.",
                not_dimensions,
            ))
        view = {
            "id": view_id,
            "label": str(configured.get("label", view_id)),
            "label_handles": label_handles,
            "scale": scale,
            "basis": str(configured.get("basis", "configured")),
            "dimension_ids": dimension_ids,
            "evidence_handles": evidence_handles,
            "status": "needs_review" if (
                missing or not_dimensions or scale is None or configured.get("status") == "needs_review"
            ) else "confirmed",
        }
        for key in ("kind", "drawing_bounds"):
            if key in configured:
                view[key] = configured[key]
        if "geometry" in configured:
            annotations = text_ids | {
                handle: dimension_by_handle[handle]["id"]
                for handle in dimension_handles if handle in dimension_by_handle
            }
            view["geometry"], geometry_diagnostics = build_view_geometry(
                configured, scale, length_unit, handle_index, annotations,
            )
            if geometry_diagnostics:
                diagnostics.extend(geometry_diagnostics)
                view["status"] = "needs_review"
        views.append(view)

    reported_unassigned = {
        handle for item in profile_diagnostics if item["code"] == "auto_view_unassigned_dimensions"
        for handle in item.get("handles", [])
    }
    unassigned = [dim for dim in dimensions if not dim["views"]
                  and dim["raw_entity"]["handle"] not in reported_unassigned]
    if unassigned:
        diagnostics.append(_diagnostic(
            "unassigned_dimensions", "info",
            f"{len(unassigned)} dimensions have no configured view attribution.",
            [dimension["raw_entity"]["handle"] for dimension in unassigned],
        ))

    return {
        "format": "cad-drawing-markup",
        "version": 1,
        "generated_by": f"markcad {__version__}",
        "source": {
            key: source[key]
            for key in ("file", "sha256", "bytes", "format_code")
            if key in source
        },
        "length_unit": length_unit,
        "settings": settings,
        "entity_summary": {
            "total": len(entities),
            "by_type": evidence.get("entity_counts")
            or dict(sorted(Counter(record.get("type") for record in entities).items())),
        },
        "dimensions": dimensions,
        "texts": texts,
        "views": views,
        "diagnostics": diagnostics,
    }
