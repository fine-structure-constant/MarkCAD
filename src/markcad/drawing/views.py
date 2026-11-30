"""Infer reviewable drawing views from DWG entity positions and annotations."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
import math
import re
from statistics import median

from ..errors import ValidationError
from .callouts import clean_callout
from .geometry import drawing_geometry, is_finite_number, planar_xy

Point = tuple[float, float]
Bounds = tuple[float, float, float, float]
_PRIMITIVES = {"LINE", "ARC", "CIRCLE"}
_OTHER_CURVES = {"ELLIPSE", "SPLINE", "LWPOLYLINE", "POLYLINE"}
_NON_CONTOUR_LAYERS = {"标", "文", "块", "剖", "中", "粗点划", "defpoints"}
_SCALE_LABEL = re.compile(r"(?:比例\s*)?(\d+\.?\d*)\s*[:：∶]\s*(\d+\.?\d*)")
_VIEW_LABEL = re.compile(r"(?:[A-Z]\s*[-－–]\s*[A-Z]|[A-Z]\s*向(?:\s*局\s*部)?|[ⅠⅡⅢⅣⅤⅥ]+)")


def _point(data) -> Point | None:
    try:
        x, y = planar_xy(data)
        return x, y
    except ValueError:
        return None


def _bounds(points) -> Bounds:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _midpoint(box: Bounds) -> Point:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _span(box: Bounds) -> float:
    return max(box[2] - box[0], box[3] - box[1])


def _distance_to_box(point: Point, box: Bounds) -> float:
    x, y = point
    return math.hypot(max(box[0] - x, x - box[2], 0), max(box[1] - y, y - box[3], 0))


def _boxes_touch(a: Bounds, b: Bounds, gap: float) -> bool:
    return (a[0] <= b[2] + gap and b[0] <= a[2] + gap
            and a[1] <= b[3] + gap and b[1] <= a[3] + gap)


def _angle_in_arc(angle: float, start: float, end: float) -> bool:
    return (angle - start) % math.tau <= (end - start) % math.tau + 1e-10


def _curve_bounds(center, major, minor, start=None, end=None) -> Bounds:
    if start is None:
        dx, dy = (math.hypot(a, b) for a, b in zip(major, minor))
        return center[0] - dx, center[1] - dy, center[0] + dx, center[1] + dy
    angles = [start, end]
    for a, b in zip(major, minor):
        extremum = math.atan2(b, a)
        angles.extend(t for t in (extremum, extremum + math.pi) if _angle_in_arc(t, start, end))
    return _bounds([
        tuple(c + a * math.cos(t) + b * math.sin(t) for c, a, b in zip(center, major, minor))
        for t in angles
    ])


@dataclass
class _Shape:
    handle: str
    kind: str
    bounds: Bounds
    geometry: dict | None


def _shape(record: dict) -> _Shape | None:
    kind = record["type"]
    geometry = None
    if kind in _PRIMITIVES:
        try:
            geometry = drawing_geometry(record)
        except ValueError:
            return None
        if kind == "LINE":
            bounds = _bounds([geometry["start"], geometry["end"]])
        else:
            r = geometry["radius"]
            bounds = _curve_bounds(geometry["center"], (r, 0), (0, r),
                                   geometry.get("start_angle_rad"), geometry.get("end_angle_rad"))
    elif kind == "ELLIPSE":
        data = dict(record["dxf"])
        center, major = _point(data.get(10)), _point(data.get(11))
        ratio, start, end = (data.get(code) for code in (40, 41, 42))
        if center is None or major is None or not all(map(is_finite_number, (ratio, start, end))):
            return None
        minor = -major[1] * ratio, major[0] * ratio
        bounds = (_curve_bounds(center, major, minor) if end - start >= math.tau - 1e-5
                  else _curve_bounds(center, major, minor, start, end))
    elif kind in _OTHER_CURVES:
        if kind == "LWPOLYLINE":
            try:
                geometry = drawing_geometry(record)
            except ValueError:
                pass
        if geometry is not None:
            bounds = _bounds(geometry["vertices"])
        else:
            vertices = [value for code, value in record["dxf"] if code == 10]
            points = [point for value in vertices if (point := _point(value)) is not None]
            if len(set(points)) < 2:
                return None
            bounds = _bounds(points)
    else:
        return None
    return _Shape(str(record["handle"]), kind, bounds, geometry)


def _layer_role(record: dict) -> str:
    layer = (record.get("layer") or "").strip().casefold()
    linetype = next((value.casefold() for code, value in record["dxf"]
                    if code == 6 and isinstance(value, str)), "")
    if layer == "中" or "center" in layer or "center" in linetype or "中心" in layer:
        return "centerline"
    if (layer in _NON_CONTOUR_LAYERS or any(word in layer for word in
            ("图框", "尺寸", "标注", "边框", "defpoint", "border", "title", "dimension", "annotation", "viewport"))):
        return "annotation"
    if layer in {"细", "双"} or "hidden" in layer or "hidden" in linetype or "辅助" in layer:
        return "secondary"
    return "outline"


def _components(boxes: list[Bounds]) -> list[list[int]]:
    """Join overlapping contour boxes and close gaps from drafted endpoints."""
    if not boxes:
        return []
    extent = _bounds([box[i:i + 2] for box in boxes for i in (0, 2)])
    gap = max(1e-6, min(_span(extent) * 0.006, median(map(_span, boxes)) * 0.2))
    parent = list(range(len(boxes)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    active = []
    for index in sorted(range(len(boxes)), key=boxes.__getitem__):
        box = boxes[index]
        active = [other for other in active if boxes[other][2] + gap >= box[0]]
        for other in active:
            if _boxes_touch(box, boxes[other], gap):
                parent[root(other)] = root(index)
        active.append(index)
    groups = defaultdict(list)
    for index in range(len(boxes)):
        groups[root(index)].append(index)
    return list(groups.values())


def _group_bounds(shapes: list[_Shape]) -> Bounds:
    return _bounds([shape.bounds[i:i + 2] for shape in shapes for i in (0, 2)])


@dataclass
class _Dimension:
    handle: str
    kind: int
    points: list[Point]
    ratio: float | None
    direction: Point | None
    text_point: Point | None
    radius_center: Point | None


def _dimension(record: dict) -> _Dimension | None:
    data = dict(record["dxf"])
    flags, measured = data.get(70, 0), data.get(42)
    if type(flags) is not int or not is_finite_number(measured):
        return None
    kind = flags & 15
    codes = {0: (13, 14), 1: (13, 14), 2: (13, 14, 15, 10),
             3: (10, 15), 4: (15,), 5: (13, 14), 6: (13,)}.get(kind, ())
    points = [_point(data.get(code)) for code in codes]
    if not points or any(point is None for point in points):
        return None
    direction = None
    distance = None
    center = _point(data.get(10)) if kind == 4 else None
    angle = data.get(50, 0)
    if kind == 0 and is_finite_number(angle):
        direction = math.cos(angle), math.sin(angle)
        distance = abs(sum((b - a) * unit for a, b, unit in zip(*points, direction)))
    elif kind in (1, 3):
        distance = math.dist(*points)
    elif center is not None:
        distance = math.dist(center, points[0])
    ratio = distance / measured if distance and measured > 0 else None
    if ratio is not None and (not math.isfinite(ratio) or ratio <= 0):
        ratio = None
    return _Dimension(str(record["handle"]), kind, points, ratio, direction,
                      _point(data.get(11)), center)


@dataclass
class _View:
    bounds: Bounds
    shapes: list[_Shape]
    dimensions: list[_Dimension] = field(default_factory=list)
    auxiliary: list[_Shape] = field(default_factory=list)
    labels: list[tuple[str, str, list[float] | None]] = field(default_factory=list)
    hatches: list[str] = field(default_factory=list)


def _nearest_view(views: list[_View], points: list[Point], text_point: Point | None = None,
                  reach: float = 0.16) -> _View | None:
    """Require spatial evidence and abstain when two groups fit equally well."""
    ranked = []
    for view in views:
        size = max(_span(view.bounds), 1e-6)
        distances = sorted(_distance_to_box(point, view.bounds) / size for point in points)
        if not distances or distances[0] > reach:
            continue
        # One end of a dimension can reference a remote center or projected point.
        score = distances[0] + sum(min(distance, 1) for distance in distances) / len(distances)
        tie_point = text_point if text_point is not None else points[0]
        score += 0.05 * min(_distance_to_box(tie_point, view.bounds) / size, 2)
        ranked.append((score, view))
    ranked.sort(key=lambda item: item[0])
    if not ranked or (len(ranked) > 1 and ranked[1][0] - ranked[0][0] <= 0.035):
        return None
    return ranked[0][1]


def _label_view(views: list[_View], point: Point) -> _View | None:
    candidates = sorted(((_distance_to_box(point, view.bounds), view) for view in views),
                        key=lambda item: item[0])
    if not candidates:
        return None
    distance, view = candidates[0]
    if distance > _span(view.bounds) * 0.6 or (
        len(candidates) > 1 and candidates[1][0] - distance <= _span(view.bounds) * 0.025
    ):
        return None
    return view


def _scale_label_view(views: list[_View], point: Point, scale: list[float], height: float) -> _View | None:
    nearest = _label_view(views, point)
    if nearest is None:
        return None
    distance = _distance_to_box(point, nearest.bounds)
    ratio = scale[0] / scale[1]
    _, closest_consensus, _ = _dimension_ratios(nearest)
    if distance == 0 or closest_consensus is None or _matching_ratio(closest_consensus, ratio):
        return nearest

    # Between views, a nearby alternative must independently corroborate a scale label.
    reach = distance + max(3 * height, _span(nearest.bounds) * 0.1)
    alternatives = []
    for view in views:
        if view is nearest or _distance_to_box(point, view.bounds) > min(reach, _span(view.bounds) * 0.6):
            continue
        _, candidate, _ = _dimension_ratios(view)
        if candidate is not None and _matching_ratio(candidate, ratio):
            alternatives.append(view)
    return alternatives[0] if len(alternatives) == 1 else nearest


def _assign_labels(views: list[_View], labels) -> None:
    scale_positions = []
    for handle, text, scale, point, height in labels:
        if scale is None or point is None:
            continue
        if (view := _scale_label_view(views, point, scale, height)) is not None:
            view.labels.append((handle, text, scale))
            scale_positions.append((point, view))
    for handle, text, scale, point, height in labels:
        if point is None or scale is not None:
            continue
        nearest = min(scale_positions, key=lambda item: math.dist(item[0], point), default=None)
        view = nearest[1] if nearest and math.dist(nearest[0], point) <= 3 * height else _label_view(views, point)
        if view is not None:
            view.labels.append((handle, text, None))


def _assign_hatch(views: list[_View], record: dict) -> None:
    # A hatch stores arc centers and other points outside its drawn region.
    # Assign by boundary points that land on existing views, without growing a view with them.
    raw_points = [value for code, value in record["dxf"] if code in (10, 11)][1:]
    points = {point for value in raw_points if (point := _point(value)) is not None}
    hits = [(sum(_distance_to_box(point, view.bounds) <= _span(view.bounds) * 0.01 for point in points), view)
            for view in views]
    hits.sort(key=lambda item: item[0], reverse=True)
    if hits and hits[0][0] >= 2 and (len(hits) == 1 or hits[0][0] > hits[1][0]):
        hits[0][1].hatches.append(str(record["handle"]))


def _scale_pair(text: str) -> list[float] | None:
    match = _SCALE_LABEL.fullmatch(text.strip())
    if not match:
        return None
    parts = [float(value) for value in match.groups()]
    if not all(is_finite_number(value) and value > 0 for value in parts):
        return None
    ratios = parts[0] / parts[1], parts[1] / parts[0]
    return parts if all(math.isfinite(ratio) and ratio > 0 for ratio in ratios) else None


def _matching_ratio(first: float, second: float) -> bool:
    return math.isclose(first, second, rel_tol=0.005)


def _diagnostic(code: str, message: str, handles=()) -> dict:
    diagnostic = {"code": code, "severity": "warning", "message": message}
    if handles:
        diagnostic["handles"] = list(handles)
    return diagnostic


def _dimension_ratios(view: _View) -> tuple[list[tuple[str, float]], float | None, int]:
    votes = [(dim.handle, dim.ratio) for dim in view.dimensions if dim.ratio is not None]
    groups = []
    for _, ratio in sorted(votes, key=lambda vote: vote[1]):
        if not groups or not _matching_ratio(groups[-1][0], ratio):
            groups.append([])
        groups[-1].append(ratio)
    groups.sort(key=len, reverse=True)
    consensus = median(groups[0]) if groups and len(groups[0]) >= 2 and (
        len(groups) == 1 or len(groups[0]) > len(groups[1])
    ) else None
    return votes, consensus, len(groups)


def _infer_scale(view: _View, defaults: list[tuple[str, list]], view_id: str):
    local = [(handle, scale) for handle, _, scale in view.labels if scale is not None]
    votes, consensus, group_count = _dimension_ratios(view)

    labels = local or defaults
    ratios = [scale[0] / scale[1] for _, scale in labels]
    label_handles = [handle for handle, _ in labels]
    if ratios and all(_matching_ratio(ratios[0], ratio) for ratio in ratios):
        matching = [handle for handle, ratio in votes if _matching_ratio(ratio, ratios[0])]
        if (not votes or len(matching) > len(votes) / 2) and (
            consensus is None or _matching_ratio(consensus, ratios[0])
        ):
            basis = f"{'Local' if local else 'Title-block'} scale label(s) {', '.join(label_handles)}"
            if matching:
                basis += f" corroborated by dimension(s) {', '.join(matching)}"
            return labels[0][1], label_handles, basis + ".", None

    if consensus is not None and not local:
        rational = Fraction(consensus).limit_denominator(20)
        scale = ([rational.numerator, rational.denominator] if rational > 0
                 and _matching_ratio(float(rational), consensus) else [consensus, 1])
        matching = [handle for handle, ratio in votes if _matching_ratio(ratio, consensus)]
        basis = f"Ratio of drawn extension-point distances to measurements in {', '.join(matching)}."
        if not labels and len(matching) == len(votes):
            return scale, [], basis, None
        reason = "Dimension ratios disagree with the sheet scale" if labels else "Dimension ratios disagree"
        issue = _diagnostic(
            "auto_view_scale_conflict", f"{view_id}: {reason}. The inferred scale needs review.",
            label_handles + [handle for handle, _ in votes],
        )
        return scale, [], basis, issue

    handles = label_handles + [handle for handle, _ in votes]
    code = "auto_view_scale_conflict" if labels or group_count > 1 else "auto_view_scale_unknown"
    return None, label_handles, "Scale could not be established from the available evidence.", _diagnostic(
        code, f"{view_id}: scale is unresolved. Coordinates are in drawing units.", handles,
    )


def _segments(geometry: dict):
    if "start" in geometry:
        return [(geometry["start"], geometry["end"])]
    vertices = geometry.get("vertices", [])
    return list(zip(vertices, vertices[1:] + vertices[:1]))


def _distance_to_segment(point, start, end) -> float:
    delta = end[0] - start[0], end[1] - start[1]
    fraction = sum((p - s) * d for p, s, d in zip(point, start, delta)) / sum(d * d for d in delta)
    return math.dist(point, [s + min(1, max(0, fraction)) * d for s, d in zip(start, delta)])


def _distance_to_geometry(point: Point, geometry: dict) -> float:
    segments = _segments(geometry)
    if segments:
        return min(_distance_to_segment(point, a, b) for a, b in segments)
    center, radius = geometry["center"], geometry["radius"]
    if "start_angle_rad" in geometry:
        angle = math.atan2(point[1] - center[1], point[0] - center[0])
        start, end = geometry["start_angle_rad"], geometry["end_angle_rad"]
        if not _angle_in_arc(angle, start, end):
            return min(math.dist(point, (center[0] + radius * math.cos(t), center[1] + radius * math.sin(t)))
                       for t in (start, end))
    return abs(math.dist(point, center) - radius)


def _point_targets(point: Point, geometry: dict[str, dict], tolerance: float, direction=None,
                   *, perpendicular_only: bool = False) -> set[str]:
    hits = {handle for handle, shape in geometry.items() if _distance_to_geometry(point, shape) <= tolerance}
    perpendicular = set()
    if direction is not None:
        for handle in hits:
            for start, end in _segments(geometry[handle]):
                if _distance_to_segment(point, start, end) > tolerance:
                    continue
                delta = [b - a for a, b in zip(start, end)]
                if abs(sum(a * b for a, b in zip(delta, direction))) <= 1e-4 * math.hypot(*delta):
                    perpendicular.add(handle)
                    break
    return perpendicular if perpendicular_only else perpendicular or hits


def _dimension_targets(dim: _Dimension, geometry: dict[str, dict], tolerance: float,
                       *, perpendicular_only: bool = False) -> set[str]:
    if dim.kind == 2:
        # The two definition-point pairs are the angular dimension's two sides.
        sides = [_point_targets(a, geometry, tolerance) & _point_targets(b, geometry, tolerance)
                 for a, b in zip(dim.points[::2], dim.points[1::2])]
        return set.union(*sides) if all(sides) else set()
    if dim.radius_center is not None:
        return {handle for handle in _point_targets(dim.points[0], geometry, tolerance)
                if "center" in geometry[handle]
                and math.dist(geometry[handle]["center"], dim.radius_center) <= tolerance}
    targets = [_point_targets(point, geometry, tolerance, dim.direction,
                              perpendicular_only=perpendicular_only) for point in dim.points]
    return set.union(*targets) if all(targets) else set()


def _link(handle: str, targets: set[str], basis: str) -> dict:
    return {"annotation_handle": handle, "target_handles": sorted(targets), "basis": basis}


def _leader_points(record: dict) -> list[Point]:
    if record["type"] == "LEADER":
        tip = next((value for code, value in record["dxf"] if code == 10), None)
        point = _point(tip)
        return [point] if point is not None else []
    points = []
    at_arrow = False
    for code, value in record["dxf"]:
        if code == 304 and value == "LEADER_LINE{":
            at_arrow = True
        elif code == 10 and at_arrow:
            if (point := _point(value)) is not None:
                points.append(point)
            at_arrow = False
    return points


def _view_profile(view: _View, layout: str, view_id: str, scales, diagnostics, leaders) -> dict:
    scale, scale_handles, basis, scale_issue = _infer_scale(view, scales, view_id)
    tolerance = max(1e-5, _span(view.bounds) * 2e-5, max(map(abs, view.bounds)) * 2e-6)
    geometry = {shape.handle: shape.geometry for shape in view.shapes if shape.geometry is not None}
    auxiliary = {shape.handle: shape.geometry for shape in view.auxiliary
                 if shape.geometry is not None and shape.handle not in geometry}
    all_geometry = geometry | auxiliary
    unsupported = [shape.handle for shape in view.shapes if shape.geometry is None]
    evidence = {shape.handle for shape in view.auxiliary if shape.handle not in geometry}
    evidence.update(unsupported)
    evidence.update(view.hatches)
    links = []
    unlinked = []
    for dim in view.dimensions:
        targets = _dimension_targets(dim, geometry, tolerance)
        if dim.direction is not None and len(targets) == 1 and "start" in geometry[next(iter(targets))]:
            # A single straight edge through both points can just be a coincident projection.
            edges = _dimension_targets(dim, all_geometry, tolerance, perpendicular_only=True)
            if len(edges) > 1:
                targets = edges
        if not targets:
            targets = _dimension_targets(dim, all_geometry, tolerance)
        if targets:
            links.append(_link(dim.handle, targets, "DWG dimension definition points coincide with this geometry."))
        else:
            unlinked.append(dim.handle)
    for handle, kind, points in leaders:
        evidence.add(handle)
        if kind == "MULTILEADER":
            targets = set().union(*(
                _point_targets(point, geometry, tolerance) or _point_targets(point, auxiliary, tolerance)
                for point in points
            ))
            if targets:
                links.append(_link(handle, targets, "DWG multileader arrow touches this geometry."))

    hatch = bool(view.hatches)
    named = [(handle, text) for handle, text, _ in view.labels if _VIEW_LABEL.fullmatch(text)]
    label = named[0][1] if named else ("Section candidate" if hatch else "Projection candidate")
    status = "confirmed"
    if scale_issue:
        diagnostics.append(scale_issue)
        status = "needs_review"
    if unsupported:
        diagnostics.append(_diagnostic("auto_view_unsupported_curves",
                                       f"{view_id}: some curves are available only in the raw evidence.", unsupported))
        status = "needs_review"
    if unlinked:
        diagnostics.append(_diagnostic("auto_view_unlinked_dimensions",
                                       f"{view_id}: some dimensions have no reliable contour match.", unlinked))
        status = "needs_review"
    if len(view.shapes) == 1 and view.shapes[0].kind == "LINE" and not view.dimensions:
        diagnostics.append(_diagnostic("auto_view_isolated_line", f"{view_id}: isolated line may belong to another view.",
                                       [view.shapes[0].handle]))
        status = "needs_review"

    origin = list(view.bounds[:2])
    profile = {
        "id": view_id, "label": label, "kind": "section" if hatch else "projection",
        "drawing_bounds": list(view.bounds), "scale": scale,
        "basis": "Grouped by overlapping contour bounds. " + basis,
        "status": status,
        "label_handles": sorted(set(scale_handles + [handle for handle, _ in named])),
        "dimension_handles": sorted(dim.handle for dim in view.dimensions),
        "evidence_handles": sorted(evidence),
    }
    if geometry:
        profile["geometry"] = {"layout": layout, "origin": origin,
                               "entity_handles": sorted(geometry), "links": links}
        if auxiliary:
            profile["geometry"]["auxiliary_handles"] = sorted(auxiliary)
    return profile


def infer_views(evidence: dict) -> dict:
    """Generate a views profile from evidence alone, retaining unresolved cases."""
    source = evidence.get("source") or {}
    if not source.get("file") or not source.get("sha256"):
        raise ValidationError("Evidence must include source.file and source.sha256.")
    layouts = defaultdict(list)
    for record in evidence.get("entities", []):
        layouts[record.get("layout") or "Model"].append(record)
    profiles, diagnostics = [], []
    for layout, records in sorted(layouts.items()):
        outlines, secondary, dimensions, scales, labels, leaders, hatches = [], [], [], [], [], [], []
        invalid = []
        for record in sorted(records, key=lambda item: str(item["handle"])):
            kind, handle = record["type"], str(record["handle"])
            if kind == "HATCH":
                hatches.append(record)
            elif kind in _PRIMITIVES | _OTHER_CURVES:
                role = _layer_role(record)
                if role == "annotation":
                    continue
                shape = _shape(record)
                if shape is None:
                    if role == "outline":
                        invalid.append(handle)
                elif role == "outline":
                    outlines.append(shape)
                else:
                    secondary.append(shape)
            elif kind == "DIMENSION":
                if (dim := _dimension(record)) is not None:
                    dimensions.append(dim)
            elif kind in ("LEADER", "MULTILEADER"):
                if points := _leader_points(record):
                    leaders.append((handle, kind, points))
            elif kind in ("ATTRIB", "TEXT", "MTEXT"):
                data = dict(record["dxf"])
                text_codes = (1, 3) if kind == "MTEXT" else (1,)
                text = clean_callout("".join(value for code, value in record["dxf"]
                                             if code in text_codes and isinstance(value, str)))
                scale = _scale_pair(text)
                if scale is not None and kind == "ATTRIB" and str(data.get(2, "")).casefold() in ("比例", "scale"):
                    scales.append((handle, scale))
                elif scale is not None or _VIEW_LABEL.fullmatch(text):
                    aligned = _point(data.get(11)) if kind == "TEXT" and data.get(72) else None
                    point = aligned or _point(data.get(10))
                    height = data.get(40, 0)
                    labels.append((handle, text, scale, point, height if is_finite_number(height) else 0))

        if invalid:
            diagnostics.append(_diagnostic("auto_view_invalid_contours", f"{layout}: unusable contour entities.", invalid))
        shapes = outlines or secondary
        groups = [[shapes[index] for index in group] for group in _components([shape.bounds for shape in shapes])]
        # Detached holes and other interior geometry belong with the outer contour.
        combined_groups = [[shape for index in group for shape in groups[index]]
                           for group in _components([_group_bounds(group) for group in groups])]
        views = [_View(_group_bounds(group), group) for group in combined_groups]
        views.sort(key=lambda view: (-_midpoint(view.bounds)[1], view.bounds[0]))
        unassigned = []
        for dim in dimensions:
            reach = 0.35 if dim.kind == 3 else 0.16
            if (view := _nearest_view(views, dim.points, dim.text_point, reach)) is not None:
                view.dimensions.append(dim)
            else:
                unassigned.append(dim.handle)
        if unassigned:
            diagnostics.append(_diagnostic("auto_view_unassigned_dimensions",
                                           f"{layout}: dimensions could not be placed in a unique view.", unassigned))
        _assign_labels(views, labels)
        for hatch in hatches:
            _assign_hatch(views, hatch)
        for shape in secondary:
            if (view := _nearest_view(views, [_midpoint(shape.bounds)])) is not None:
                view.auxiliary.append(shape)

        for view in views:
            view_id = f"view-{len(profiles) + 1}"
            assigned_leaders = [leader for leader in leaders if _nearest_view(views, leader[2]) is view]
            profiles.append(_view_profile(view, layout, view_id, scales, diagnostics, assigned_leaders))
    if not profiles:
        diagnostics.append(_diagnostic("auto_views_missing", "No supported DWG view groups were found."))
    return {"format": "markcad-views-profile", "version": 1, "drawing": source["file"],
            "drawing_sha256": source["sha256"], "views": profiles, "diagnostics": diagnostics}
