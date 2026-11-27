"""Normalize explicitly selected planar drafting geometry."""

from __future__ import annotations

import math

from ..errors import ValidationError


def is_finite_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _xy(point) -> list:
    if (isinstance(point, list) and len(point) in (2, 3)
            and all(is_finite_number(value) for value in point)
            and (len(point) == 2 or point[2] == 0)):
        return point[:2]
    raise ValueError("Expected a finite XY point in the Z=0 plane.")


def _geometry(record: dict, origin: list, factor: float) -> tuple[dict, dict]:
    dxf = dict(record["dxf"])
    if dxf.get(210, [0, 0, 1]) != [0, 0, 1] or dxf.get(39, 0) != 0:
        raise ValueError("Expected a planar entity with +Z normal and zero thickness.")

    kind = record["type"]
    if kind == "LINE":
        drawing = {"start": _xy(dxf.get(10)), "end": _xy(dxf.get(11))}
        if drawing["start"] == drawing["end"]:
            raise ValueError("Line endpoints coincide.")
    elif kind in ("ARC", "CIRCLE"):
        center = _xy(dxf.get(10))
        radius = dxf.get(40)
        if not is_finite_number(radius) or radius <= 0:
            raise ValueError("Expected a positive radius.")
        drawing = {"center": center, "radius": radius}
        if kind == "ARC":
            angles = [dxf.get(50), dxf.get(51)]
            if not all(is_finite_number(angle) for angle in angles):
                raise ValueError("Expected both arc angles in radians.")
            drawing["start_angle_rad"], drawing["end_angle_rad"] = angles
    else:
        raise ValueError(f"Unsupported contour entity type {kind!r}.")

    actual = {}
    for name, value in drawing.items():
        if isinstance(value, list):
            actual[name] = _xy([(axis - datum) * factor for axis, datum in zip(value, origin)])
        elif name == "radius":
            actual[name] = value * factor
            if not is_finite_number(actual[name]) or actual[name] <= 0:
                raise ValueError("Scaled radius is out of range.")
        else:
            actual[name] = value
    return drawing, actual


def _handles(value) -> bool:
    return (isinstance(value, list) and bool(value)
            and all(isinstance(handle, str) and handle.strip() for handle in value)
            and len(set(value)) == len(value))


def build_view_geometry(
    configured: dict, scale: list, length_unit: str, records: dict, annotations: dict,
) -> tuple[dict, list[dict]]:
    view_id = configured["id"]
    profile = configured["geometry"]
    if not isinstance(profile, dict):
        raise ValidationError(f"View {view_id} needs a geometry object.")
    origin = profile.get("origin")
    layout = profile.get("layout", "Model")
    handles = profile.get("entity_handles")
    links = profile.get("links", [])
    if not isinstance(origin, list) or len(origin) != 2 or not all(map(is_finite_number, origin)):
        raise ValidationError(f"View {view_id} needs a finite [x, y] geometry origin.")
    if not isinstance(layout, str) or not layout.strip() or not _handles(handles):
        raise ValidationError(f"View {view_id} needs a layout and distinct contour handles.")
    if not isinstance(links, list):
        raise ValidationError(f"View {view_id} geometry links must be an array.")

    factor = scale[1] / scale[0]
    if not is_finite_number(factor) or factor <= 0:
        raise ValidationError(f"View {view_id} has an out-of-range geometry scale.")
    diagnostics = []
    entities = {}
    for handle in handles:
        record = records.get(handle)
        try:
            if record is None:
                raise ValueError("Handle is absent from the evidence.")
            if (record.get("layout") or "Model") != layout:
                raise ValueError(f"Entity is outside layout {layout!r}.")
            drawing, actual = _geometry(record, origin, factor)
        except ValueError as exc:
            diagnostics.append({
                "code": "invalid_view_geometry", "severity": "warning", "handles": [handle],
                "message": f"View {view_id}, contour {handle}: {exc}",
            })
            continue
        entities[handle] = {
            "id": f"dwg:{layout}:{handle}", "handle": handle, "type": record["type"],
            "layer": record.get("layer"), "drawing": drawing, "actual": actual,
        }

    resolved_links = []
    for link in links:
        if not isinstance(link, dict):
            raise ValidationError(f"View {view_id} has a non-object geometry link.")
        annotation = link.get("annotation_handle")
        targets = link.get("target_handles")
        basis = link.get("basis")
        if (not isinstance(annotation, str) or not annotation.strip() or not _handles(targets)
                or not isinstance(basis, str) or not basis.strip()):
            raise ValidationError(f"View {view_id} links require an annotation, distinct targets and a basis.")
        annotation_id = annotations.get(annotation)
        unresolved = [handle for handle in targets if handle not in entities]
        if annotation_id != f"dwg:{layout}:{annotation}" or unresolved:
            diagnostics.append({
                "code": "unresolved_geometry_link", "severity": "warning",
                "message": f"View {view_id} cannot link annotation {annotation} to its contour targets.",
                "handles": [annotation, *unresolved],
            })
            continue
        resolved_links.append({
            "annotation_id": annotation_id,
            "target_ids": [entities[handle]["id"] for handle in targets],
            "basis": basis,
        })

    return {
        "layout": layout, "origin": origin, "length_unit": length_unit,
        "entities": list(entities.values()), "links": resolved_links,
    }, diagnostics
