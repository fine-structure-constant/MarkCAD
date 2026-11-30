"""Compile a cad-part-design into FCStd, STEP and a validation report.

This module runs inside FreeCAD's own Python interpreter. The command-line
interface launches it as a subprocess so the main environment does not need
FreeCAD installed:

    python -m markcad.backends.freecad --design ... --markup ... --output ...
"""

from __future__ import annotations

import argparse
import hashlib
import math
import os
from pathlib import Path
import sys
from zipfile import ZipFile

import FreeCAD as App
import Part

from ..design import check_design, evaluate_expression, freecad_expression
from ..errors import CompileError, MarkcadError
from ..jsonio import read_json, sha256_file, write_json

UP = App.Vector(0, 0, 1)
Z = UP
_qt_app = None


def initialize_gui():
    """Start the GUI so the saved FCStd carries GuiDocument.xml.

    The native Qt platform is used on purpose: the offscreen plugin has no
    OpenGL context on this FreeCAD build and recompute then fails with
    "device or resource busy". Use --headless on machines without a desktop.
    """
    import FreeCADGui as Gui
    from PySide import QtWidgets

    global _qt_app
    _qt_app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    Gui.showMainWindow()
    return Gui


def checked(shape, label):
    if shape.isNull() or not shape.isValid() or len(shape.Solids) != 1:
        raise CompileError(f"{label}: expected one valid solid.")
    return shape


def _design_values(design):
    return {name: float(spec["nominal"]) for name, spec in design["dimensions"].items()}


def _parameter_values(parameters, design):
    values = {}
    for name, spec in design["dimensions"].items():
        values[name] = _parameter_get(parameters, name, spec["unit"])
    return values


def _parameter_get(parameters, name, unit):
    prop = getattr(parameters, name)
    if unit == "deg":
        return float(prop.getValueAs("deg"))
    if unit == "mm":
        return float(prop.getValueAs("mm"))
    return float(prop)


def _parameter_set(parameters, name, unit, value):
    if unit == "deg":
        setattr(parameters, name, App.Units.Quantity(f"{value} deg"))
    elif unit == "mm":
        setattr(parameters, name, App.Units.Quantity(f"{value} mm"))
    else:
        setattr(parameters, name, int(round(value)))


def _property_description(source, spec):
    kind = source.get("kind")
    if kind in ("dimension", "text"):
        return f"DWG {source.get('handle', '')} {source.get('callout', '')}".strip()
    if kind == "derived":
        return f"Derived: {spec.get('derived_from', '')}"
    return f"Assumption: {spec.get('note', '')}"


def bind_dimensions(document, design, sources):
    parameters = document.addObject("App::FeaturePython", "Parameters")
    parameters.Label = "Drawing dimensions"
    trace = {}
    for name, spec in design["dimensions"].items():
        unit = spec["unit"]
        property_type = {
            "mm": "App::PropertyLength",
            "deg": "App::PropertyAngle",
            "count": "App::PropertyInteger",
        }[unit]
        source = sources.get(name, {})
        parameters.addProperty(property_type, name, "Drawing", _property_description(source, spec))
        value = float(spec["nominal"])
        _parameter_set(parameters, name, unit, value)
        if spec["role"] != "driving":
            parameters.setEditorMode(name, 1)
        trace[name] = {
            "handle": source.get("handle", ""),
            "nominal": value,
            "unit": unit,
            "role": spec["role"],
            "source_kind": source.get("kind", ""),
            "source_field": source.get("field"),
            "measured": source.get("measured"),
            "views": list(source.get("views") or []),
        }
    return parameters, trace


def _add_read_only(obj, property_type, name, group, value):
    obj.addProperty(property_type, name, group)
    setattr(obj, name, value)
    obj.setEditorMode(name, 1)


def _profile_wire(profile, values, make_point):
    def entry_values(entry):
        return [evaluate_expression(item, values) for item in entry]

    first_fields = entry_values(profile[0])
    if len(first_fields) != 2:
        raise CompileError("The first profile entry must be a two-coordinate point.")
    first = previous = make_point(*first_fields)
    edges = []
    for entry in profile[1:]:
        fields = entry_values(entry)
        if len(fields) == 2:
            start = end = make_point(*fields)
            is_arc = False
        elif len(fields) == 5:
            center_x, center_y, fillet, start_angle, end_angle = fields

            def arc_point(angle):
                angle = math.radians(angle)
                return make_point(
                    center_x + fillet * math.cos(angle),
                    center_y + fillet * math.sin(angle),
                )

            start = arc_point(start_angle)
            middle = arc_point((start_angle + end_angle) / 2)
            end = arc_point(end_angle)
            is_arc = True
        else:
            raise CompileError("Profile entries must have 2 coordinates or 5 arc fields.")
        if (start - previous).Length > 1e-8:
            edges.append(Part.makeLine(previous, start))
        if is_arc:
            edges.append(Part.Arc(start, middle, end).toShape())
        previous = end
    if (previous - first).Length > 1e-8:
        edges.append(Part.makeLine(previous, first))
    return Part.Wire(edges)


def _radial_wire(profile, values):
    return _profile_wire(profile, values, lambda radius, height: App.Vector(radius, 0, height))


def _planar_wire(profile, values):
    return _profile_wire(profile, values, lambda x, y: App.Vector(x, y, 0))


def _profile_face(wire, label):
    try:
        face = Part.Face(wire)
    except Exception as exc:
        raise CompileError(f"{label}: cannot build a face from the closed profile: {exc}") from exc
    if not face.isValid():
        raise CompileError(f"{label}: the closed profile produced an invalid face.")
    return face


def _serration_wire(count, pitch, tip_diameter, corner_radius, flank_angle_deg):
    """One tangent flank and two rounded corners, repeated at the tooth pitch."""
    if not math.isclose(count, round(count), abs_tol=1e-9) or count < 3:
        raise CompileError(f"Tooth count must be an integer of at least 3, got {count}.")
    count = int(round(count))
    if pitch <= 0:
        raise CompileError("Tooth pitch must be positive.")
    if not math.isclose(count * pitch, 360.0, abs_tol=1e-6, rel_tol=0):
        raise CompileError(f"Tooth count {count} × pitch {pitch:g}° does not close a revolution.")
    tip = tip_diameter / 2 - corner_radius
    if tip <= 0 or corner_radius <= 0:
        raise CompileError("Tooth tip diameter and corner radius are inconsistent.")
    half_pitch = math.radians(pitch / 2)
    tangent_angle = math.radians(flank_angle_deg)
    root = (2 * corner_radius + tip * math.sin(tangent_angle)) / math.sin(
        tangent_angle + half_pitch
    )
    valley_center = App.Vector(root * math.sin(half_pitch), root * math.cos(half_pitch), 0)
    tip_center = App.Vector(0, tip, 0)
    normal = App.Vector(math.cos(tangent_angle), math.sin(tangent_angle), 0)
    reflected = math.pi - 2 * half_pitch - tangent_angle
    tip_in = tip_center + App.Vector(-normal.x, normal.y, 0) * corner_radius
    tip_out = tip_center + normal * corner_radius
    valley_in = valley_center - normal * corner_radius
    valley_out = valley_center - App.Vector(
        math.cos(reflected), math.sin(reflected), 0
    ) * corner_radius
    valley_middle = valley_center - App.Vector(
        math.sin(half_pitch), math.cos(half_pitch), 0
    ) * corner_radius
    points = (
        tip_in,
        App.Vector(0, tip + corner_radius, 0),
        tip_out,
        valley_in,
        valley_middle,
        valley_out,
    )
    edges = []
    for index in range(count):
        rotate = App.Rotation(Z, -index * pitch)
        next_rotate = App.Rotation(Z, -((index + 1) % count) * pitch)
        a, b, c, d, e, f = (rotate.multVec(point) for point in points)
        edges.extend((
            Part.Arc(a, b, c).toShape(),
            Part.makeLine(c, d),
            Part.Arc(d, e, f).toShape(),
            Part.makeLine(f, next_rotate.multVec(tip_in)),
        ))
    wire = Part.Wire(edges)
    if not wire.isClosed() or len(wire.Edges) != count * 4:
        raise CompileError("The tooth profile did not close with the expected edge count.")
    return wire, 2 * (root - corner_radius)


def _helical_tool(major, pilot, pitch, length):
    """Cutting shape with nominal 60-degree flanks and crest truncation."""
    overlap = 0.04
    flat_half = pitch / 16
    embedded = pilot - overlap
    inner_half = flat_half + (major - embedded) / math.sqrt(3)
    if inner_half >= pitch / 2:
        raise CompileError("Helical cutter profile would overlap the next turn.")
    guide = Part.makeHelix(pitch, length + 2 * pitch, (major + pilot) / 2)
    points = [
        App.Vector(embedded, 0, -inner_half),
        App.Vector(major, 0, -flat_half),
        App.Vector(major, 0, flat_half),
        App.Vector(embedded, 0, inner_half),
    ]
    profile = Part.makePolygon(points + [points[0]])
    solid = Part.Wire(guide.Edges).makePipeShell([profile], True, True)
    solid.translate(-pitch * Z)
    return solid.common(Part.makeCylinder(major + 1, length))


def _placement_values(feature, values):
    origin = [evaluate_expression(item, values) for item in feature.get("origin", [0, 0, 0])]
    rotation = feature.get("rotation") or {"axis": [0, 0, 1]}
    axis = [evaluate_expression(item, values) for item in rotation["axis"]]
    angle = evaluate_expression(rotation.get("angle_deg", 0), values)
    return origin, axis, angle


def _feature_placement(feature, values):
    origin, axis, angle = _placement_values(feature, values)
    return App.Placement(App.Vector(*origin), App.Rotation(App.Vector(*axis), angle))


def _optional_feature_placement(feature, values):
    if "origin" not in feature and "rotation" not in feature:
        return None
    return _feature_placement(feature, values)


def _thread_shape(feature, values):
    major = evaluate_expression(feature["major_diameter"], values) / 2
    pilot = evaluate_expression(feature["pilot_diameter"], values) / 2
    pitch = evaluate_expression(feature["pitch"], values)
    length = evaluate_expression(feature["length"], values)
    pilot_start = evaluate_expression(feature.get("pilot_start", 0), values)
    pilot_length = evaluate_expression(feature.get("pilot_length", 0), values)
    entry_chamfer = evaluate_expression(feature.get("entry_chamfer", 0), values)
    shape = _helical_tool(major, pilot, pitch, length)
    parts = []
    if pilot_length > 0:
        parts.append(
            Part.makeCylinder(pilot, pilot_length, App.Vector(0, 0, pilot_start))
        )
    if entry_chamfer > 0:
        parts.append(Part.makeCone(pilot + entry_chamfer, pilot, entry_chamfer))
    if parts:
        shape = shape.fuse(tuple(parts)).removeSplitter()
    shape.Placement = _feature_placement(feature, values)
    return shape


def add_features(document, design, parameter_names):
    values = _design_values(design)
    nodes = {}
    details = {"serration": None, "threads": []}
    for feature in design["features"]:
        name = feature["name"]
        operation = feature["operation"]
        if operation == "cylinder":
            node = document.addObject("Part::Cylinder", name)
            node.setExpression(
                "Radius",
                f"({freecad_expression(feature['diameter'], parameter_names, 'mm')}) / 2",
            )
            node.setExpression(
                "Height", freecad_expression(feature["height"], parameter_names, "mm")
            )
            if "origin" in feature or "rotation" in feature:
                origin, axis, angle = _placement_values(feature, values)
                node.Placement = App.Placement(
                    App.Vector(*origin), App.Rotation(App.Vector(*axis), angle)
                )
                if "origin" in feature:
                    for axis_name, item in zip("xyz", feature["origin"]):
                        node.setExpression(
                            f"Placement.Base.{axis_name}",
                            freecad_expression(item, parameter_names, "mm"),
                        )
                if "rotation" in feature:
                    node.setExpression(
                        "Placement.Rotation.Angle",
                        freecad_expression(
                            feature["rotation"].get("angle_deg", 0), parameter_names, "deg"
                        ),
                    )
            else:
                node.setExpression(
                    "Placement.Base.z",
                    freecad_expression(feature.get("z", 0), parameter_names, "mm"),
                )
                if "rotation_y" in feature:
                    node.Placement = App.Placement(
                        App.Vector(), App.Rotation(App.Vector(0, 1, 0), 1)
                    )
                    node.setExpression(
                        "Placement.Rotation.Angle",
                        freecad_expression(feature["rotation_y"], parameter_names, "deg"),
                    )
        elif operation in ("fuse", "cut", "common"):
            node = document.addObject(
                {"fuse": "Part::Fuse", "cut": "Part::Cut", "common": "Part::Common"}[operation],
                name,
            )
            node.Base = nodes[feature["base"]]
            node.Tool = nodes[feature["tool"]]
            node.Refine = True
        elif operation == "hex_socket":
            base = nodes[feature["base"]].Shape
            across_flats = evaluate_expression(feature["across_flats"], values)
            depth = evaluate_expression(feature["depth"], values)
            radius = across_flats / math.sqrt(3)
            angles = [math.radians(30 + 60 * corner) for corner in range(6)]
            vertices = [App.Vector(radius * math.cos(angle), radius * math.sin(angle), 0) for angle in angles]
            wire = Part.makePolygon(vertices + [vertices[0]])
            tool = Part.Face(wire).extrude(depth * Z)
            tool.Placement = _feature_placement(feature, values)
            shape = checked(base.cut(tool).removeSplitter(), f"Feature {name}")
            if base.Volume - shape.Volume <= 1e-9:
                raise CompileError(f"Feature {name}: the hex socket did not remove material from its base.")
            node = document.addObject("Part::Feature", name)
            node.Shape = shape
            _add_read_only(node, "App::PropertyLength", "AcrossFlats", "Drawing", across_flats)
            _add_read_only(node, "App::PropertyLength", "PocketDepth", "Drawing", depth)
        elif operation == "extrude":
            wire = _planar_wire(feature["profile"], values)
            if not wire.isClosed():
                raise CompileError(f"Feature {name}: the planar profile is not closed.")
            face = _profile_face(wire, f"Feature {name}")
            length = evaluate_expression(feature["length"], values)
            if length <= 0:
                raise CompileError(f"Feature {name}: the extrusion length must be positive.")
            start = evaluate_expression(feature.get("start", 0), values)
            shape = face.extrude(App.Vector(0, 0, length))
            placement = _feature_placement(feature, values)
            if start:
                placement = placement.multiply(
                    App.Placement(App.Vector(0, 0, start), App.Rotation())
                )
            shape.Placement = placement
            node = document.addObject("Part::Feature", name)
            node.Shape = checked(shape, f"Feature {name}")
            _add_read_only(node, "App::PropertyLength", "ExtrudeLength", "Drawing", length)
            _add_read_only(node, "App::PropertyLength", "ExtrudeStart", "Drawing", start)
            _add_read_only(node, "App::PropertyString", "ProfileNote", "Drawing",
                           feature.get("profile_note", ""))
        elif operation == "revolve":
            wire = _radial_wire(feature["profile"], values)
            if not wire.isClosed():
                raise CompileError(f"Feature {name}: the radial profile is not closed.")
            sweep = evaluate_expression(feature.get("sweep_angle_deg", 360), values)
            start = evaluate_expression(feature.get("start_angle_deg", 0), values) % 360
            face = _profile_face(wire, f"Feature {name}")
            shape = face.revolve(App.Vector(), Z) if sweep == 360 else face.revolve(App.Vector(), Z, sweep)
            placement = _feature_placement(feature, values)
            if start:
                placement = placement.multiply(
                    App.Placement(App.Vector(), App.Rotation(Z, start))
                )
            shape.Placement = placement
            node = document.addObject("Part::Feature", name)
            node.Shape = checked(shape, f"Feature {name}")
            _add_read_only(node, "App::PropertyAngle", "SweepAngle", "Drawing", sweep)
            _add_read_only(node, "App::PropertyAngle", "StartAngle", "Drawing", start)
            _add_read_only(node, "App::PropertyString", "ProfileNote", "Drawing",
                           feature.get("profile_note", ""))
        elif operation == "serrate":
            base = nodes[feature["base"]]
            count = evaluate_expression(feature["count"], values)
            pitch = evaluate_expression(feature["pitch"], values)
            tip_diameter = evaluate_expression(feature["tip_diameter"], values)
            corner_radius = evaluate_expression(feature["corner_radius"], values)
            flank = evaluate_expression(feature["flank_angle_deg"], values)
            start_z = evaluate_expression(feature.get("start_z", 0), values)
            height = evaluate_expression(feature["height"], values)
            if height <= 0:
                raise CompileError(f"Feature {name}: the serration envelope height must be positive.")
            wire, root_diameter = _serration_wire(
                count, pitch, tip_diameter, corner_radius, flank,
            )
            envelope = Part.Face(wire).extrude(height * Z)
            envelope.translate(start_z * Z)
            node = document.addObject("Part::Feature", name)
            node.Shape = checked(
                base.Shape.common(envelope).removeSplitter(), f"Feature {name}",
            )
            _add_read_only(node, "App::PropertyInteger", "ToothCount", "Drawing", int(round(count)))
            _add_read_only(node, "App::PropertyAngle", "Pitch", "Drawing", pitch)
            _add_read_only(node, "App::PropertyLength", "TipDiameter", "Drawing", tip_diameter)
            _add_read_only(node, "App::PropertyLength", "RootDiameter", "Drawing", root_diameter)
            _add_read_only(node, "App::PropertyLength", "CornerRadius", "Drawing", corner_radius)
            _add_read_only(node, "App::PropertyAngle", "FlankAngle", "Drawing", flank)
            details["serration"] = {
                "feature": name,
                "count": int(round(count)),
                "pitch_deg": pitch,
                "tip_diameter_mm": tip_diameter,
                "corner_radius_mm": corner_radius,
                "flank_angle_deg": flank,
                "root_diameter_mm": root_diameter,
                "start_z_mm": start_z,
                "height_mm": height,
            }
        elif operation == "thread_cut":
            node = document.addObject("Part::Feature", name)
            node.Shape = checked(_thread_shape(feature, values), f"Feature {name}")
            major = evaluate_expression(feature["major_diameter"], values)
            pilot = evaluate_expression(feature["pilot_diameter"], values)
            pitch = evaluate_expression(feature["pitch"], values)
            length = evaluate_expression(feature["length"], values)
            pilot_start = evaluate_expression(feature.get("pilot_start", 0), values)
            pilot_length = evaluate_expression(feature.get("pilot_length", 0), values)
            entry = evaluate_expression(feature.get("entry_chamfer", 0), values)
            origin = [evaluate_expression(item, values) for item in feature["origin"]]
            rotation = feature.get("rotation") or {"axis": [0, 0, 1], "angle_deg": 0}
            callout = feature.get("callout", "")
            _add_read_only(node, "App::PropertyString", "DrawingCallout", "Drawing", callout)
            _add_read_only(node, "App::PropertyLength", "MajorDiameter", "Drawing", major)
            _add_read_only(node, "App::PropertyLength", "PilotDiameter", "Drawing", pilot)
            _add_read_only(node, "App::PropertyLength", "Pitch", "Drawing", pitch)
            _add_read_only(node, "App::PropertyLength", "CutterSpan", "Drawing", length)
            _add_read_only(node, "App::PropertyLength", "PilotLength", "Drawing", pilot_length)
            _add_read_only(node, "App::PropertyLength", "EntryChamfer", "Drawing", entry)
            details["threads"].append({
                "feature": name,
                "callout": callout,
                "major_diameter_mm": major,
                "pilot_diameter_mm": pilot,
                "pitch_mm": pitch,
                "length_mm": length,
                "origin_mm": origin,
                "rotation_axis": [
                    evaluate_expression(item, values) for item in rotation["axis"]
                ],
                "rotation_deg": evaluate_expression(rotation.get("angle_deg", 0), values),
                "pilot_start_mm": pilot_start,
                "pilot_length_mm": pilot_length,
                "entry_chamfer_mm": entry,
                "evidence": list(feature.get("evidence", [])),
            })
        else:
            raise CompileError(f"Unsupported operation {operation!r}.")
        node.Label = feature["label"]
        node.Visibility = False
        nodes[name] = node
        document.recompute()
        checked(node.Shape, f"Feature {name}")
        if operation == "cut":
            if nodes[feature["base"]].Shape.Volume - node.Shape.Volume <= 1e-9:
                raise CompileError(f"Feature {name}: the cut removed no material from its base.")
        elif operation == "common" and node.Shape.Volume <= 1e-9:
            raise CompileError(f"Feature {name}: the common intersection is empty.")
    result = nodes[design["result"]]
    result.Visibility = True
    return result, details


def _measure_side_holes(shape, parameters, checks, document):
    radius = getattr(parameters, checks["side_hole_diameter"]).Value / 2
    surfaces = [
        face.Surface for face in shape.Faces
        if isinstance(face.Surface, Part.Cylinder)
        and math.isclose(face.Surface.Radius, radius, abs_tol=1e-7)
    ]
    left, right = (document.getObject(name).Placement for name in checks["side_hole_tools"])
    axes = [placement.Rotation.multVec(UP) for placement in (left, right)]
    if (left.Base - right.Base).Length > 1e-7:
        raise CompileError("The two side-hole construction axes do not start at the same point.")
    if not all(
        abs((left.Base - surface.Center).cross(surface.Axis).Length) < 1e-6
        for surface in surfaces
    ):
        raise CompileError("A cylindrical wall axis misses the side-hole construction point.")
    wall_counts = [
        sum(abs(surface.Axis.dot(axis)) > 1 - 1e-8 for surface in surfaces) for axis in axes
    ]
    if min(wall_counts) < 1 or (
        not checks.get("allow_split_hole_faces") and wall_counts != [1, 1]
    ):
        raise CompileError(
            f"Expected wall faces on both Ø{2 * radius:g} mm hole axes, found {wall_counts}."
        )
    return {
        "side_hole_diameter_mm": 2 * radius,
        "side_hole_count": len(wall_counts),
        "axes_included_angle_deg": math.degrees(axes[0].getAngle(axes[1])),
        "axes_intersection_z_mm": left.Base.z,
    }


def measure_shape(result, parameters, design, document, *, validate_expected=False):
    shape = checked(result.Shape, design["result"])
    checks = design["checks"]
    bounds = shape.optimalBoundingBox(False, False)
    actual = {
        "body_diameter_mm": bounds.XLength,
        "overall_height_mm": bounds.ZLength,
        "volume_mm3": shape.Volume,
    }
    if "side_hole_tools" in checks:
        actual.update(_measure_side_holes(shape, parameters, checks, document))
    for feature in design["features"]:
        if feature["operation"] != "serrate":
            continue
        node = document.getObject(feature["name"])
        if node is None or not hasattr(node, "RootDiameter"):
            raise CompileError("The serrated feature lost its root-diameter property.")
        actual["root_diameter_mm"] = float(node.RootDiameter.Value)
        break
    if validate_expected:
        tolerances = checks.get("tolerances") or {}
        for field, expected in checks["expected"].items():
            measured = actual.get(field)
            if measured is None:
                raise CompileError(f"No measurement named {field!r}.")
            if field == "side_hole_count":
                if measured != int(expected):
                    raise CompileError(f"{field}: measured {measured}, expected {expected}")
            else:
                abs_tol = float(tolerances.get(field, 1e-6))
                if not math.isclose(measured, expected, abs_tol=abs_tol, rel_tol=1e-9):
                    raise CompileError(
                        f"{field}: measured {measured:.9g}, expected {expected} "
                        f"(tolerance {abs_tol:g})"
                    )
    return actual


def _material(shape, point):
    return bool(shape.isInside(point, 1e-6, False))


def run_probes(shape, design, values):
    checks = design["checks"]
    results = {}
    failures = []
    for probe in checks.get("probes") or []:
        point = App.Vector(*(evaluate_expression(item, values) for item in probe["point"]))
        inside = _material(shape, point)
        passed = inside if probe["expect"] == "material" else not inside
        results[probe["name"]] = passed
        if not passed:
            failures.append(probe["name"])
    tooth = checks.get("tooth_probe")
    if tooth:
        z = evaluate_expression(tooth["z"], values)
        radius = evaluate_expression(tooth["radius"], values)
        offset = tooth["offset_deg"]
        samples = []
        for angle in tooth["angles_deg"]:
            radians = math.radians(angle)
            tooth_point = App.Vector(radius * math.sin(radians), radius * math.cos(radians), z)
            offset_radians = math.radians(angle + offset)
            valley_point = App.Vector(
                radius * math.sin(offset_radians), radius * math.cos(offset_radians), z,
            )
            samples.append(_material(shape, tooth_point) and not _material(shape, valley_point))
        passed = all(samples)
        results["teeth_and_valleys"] = passed
        if not passed:
            failures.append("teeth_and_valleys")
    for probe in checks.get("helix_probes") or []:
        start = [evaluate_expression(item, values) for item in probe["start"]]
        step = [evaluate_expression(item, values) for item in probe["step"]]
        samples = [
            _material(
                shape,
                App.Vector(*(start[axis] + index * step[axis] for axis in range(3))),
            )
            for index in range(probe["count"])
        ]
        half = probe["count"] // 2
        passed = any(samples) and not all(samples) and samples[:half] == samples[half:]
        results[probe["name"]] = passed
        if not passed:
            failures.append(f"{probe['name']} ({samples})")
    if failures:
        raise CompileError(f"Detail probes failed: {failures}.")
    return results


def run_recompute(design, parameters, result, document, nominal):
    entries = []
    try:
        for check in design["checks"]["recompute"]:
            name = check["parameter"]
            unit = design["dimensions"][name]["unit"]
            delta = check["delta"]
            assertion = check["assert"]
            before = _parameter_get(parameters, name, unit)
            _parameter_set(parameters, name, unit, before + delta)
            document.recompute()
            changed = measure_shape(result, parameters, design, document)
            if assertion == "volume_decreases":
                before_value = nominal["volume_mm3"]
                after_value = changed["volume_mm3"]
                passed = after_value < before_value - 1e-9
            elif assertion == "included_angle_changes":
                before_value = nominal["axes_included_angle_deg"]
                after_value = changed["axes_included_angle_deg"]
                passed = abs(after_value - before_value) > 1e-6
            else:
                raise CompileError(f"Unsupported recompute assertion {assertion!r}.")
            entries.append({
                "parameter": name,
                "delta": delta,
                "assert": assertion,
                "passed": passed,
                "before": before_value,
                "after": after_value,
            })
            if not passed:
                raise CompileError(
                    f"Recompute {name} +{delta} did not satisfy {assertion}: "
                    f"{before_value} -> {after_value}."
                )
    finally:
        for check in design["checks"]["recompute"]:
            name = check["parameter"]
            spec = design["dimensions"][name]
            _parameter_set(parameters, name, spec["unit"], float(spec["nominal"]))
        document.recompute()
    return entries


def save_native(document, result, native, gui):
    if gui:
        for obj in document.Objects:
            view = getattr(obj, "ViewObject", None)
            if view is not None:
                view.Visibility = obj.Name == result.Name
        view = result.ViewObject
        view.ShapeColor = (0.65, 0.76, 0.86)
        view.LineColor = (0.20, 0.25, 0.30)
        view.DisplayMode = "Flat Lines"
        active = gui.activeDocument().activeView()
        active.viewIsometric()
        active.fitAll()
    document.saveAs(str(native))
    if gui:
        with ZipFile(native) as archive:
            if "GuiDocument.xml" not in archive.namelist():
                raise CompileError("FreeCAD did not persist GuiDocument.xml.")


def reopen_native(native, design, gui):
    document = App.openDocument(str(native))
    document.recompute()
    result = document.getObject(design["result"])
    parameters = document.getObject("Parameters")
    if result is None or parameters is None:
        raise CompileError("The saved native document lost its result or parameters.")
    measured = measure_shape(result, parameters, design, document, validate_expected=True)
    probes = run_probes(result.Shape, design, _parameter_values(parameters, design))
    visible = None
    if gui:
        visible = bool(result.ViewObject.Visibility)
        if not visible:
            raise CompileError("The saved native document reopened with a hidden result.")
    return document, measured, visible, probes


def _envelope(shape):
    box = shape.optimalBoundingBox(False, False)
    return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)


def export_step(result, native_shape, step, tolerance=2.0):
    Part.export([result], str(step))
    imported = Part.read(str(step))
    if not imported.isValid() or len(imported.Solids) != 1:
        raise CompileError(
            f"STEP reload failed: valid={imported.isValid()}, solids={len(imported.Solids)}."
        )
    volume_delta = abs(imported.Volume - native_shape.Volume)
    envelope_delta = max(
        abs(before - after)
        for before, after in zip(_envelope(native_shape), _envelope(imported))
    )
    if volume_delta > tolerance + 1e-12:
        raise CompileError(
            f"STEP round-trip changed the volume by {volume_delta:g} mm³ "
            f"(tolerance {tolerance:g} mm³)."
        )
    if envelope_delta > 1e-3:
        raise CompileError(
            f"STEP round-trip moved the envelope by {envelope_delta:g} mm."
        )
    return {
        "valid_solids": len(imported.Solids),
        "faces": len(imported.Faces),
        "volume_delta_mm3": volume_delta,
        "envelope_max_delta_mm": envelope_delta,
        "tolerance_mm3": tolerance,
    }, imported


def build(design, markup, design_path, markup_path, output, gui=None, screenshot=None):
    check = check_design(design, markup, schema=False)
    if not check["ok"]:
        details = "; ".join(item["message"] for item in check["errors"])
        raise CompileError(f"Design check failed: {details}")

    part_name = design["part"]
    if not part_name or Path(part_name).name != part_name:
        raise CompileError("The part name must be a plain file name without a directory.")
    document = App.newDocument("MarkcadBuild")
    try:
        document.Label = part_name
        parameters, trace = bind_dimensions(document, design, check["dimension_sources"])
        result, feature_details = add_features(document, design, set(design["dimensions"]))
        values = _design_values(design)
        nominal = measure_shape(result, parameters, design, document, validate_expected=True)
        nominal_probes = run_probes(result.Shape, design, values)
        recompute = run_recompute(design, parameters, result, document, nominal)
        nominal = measure_shape(result, parameters, design, document, validate_expected=True)

        output.mkdir(parents=True, exist_ok=True)
        native = output / (part_name + ".FCStd")
        step = output / (part_name + ".step")
        save_native(document, result, native, gui)
        native_shape = result.Shape
        step_tolerance = float(design["checks"].get("step_tolerance_mm3", 2.0))
        step_report, imported = export_step(
            result, native_shape, step, tolerance=step_tolerance,
        )
        if design["checks"].get("probes") or design["checks"].get("helix_probes") or design["checks"].get("tooth_probe"):
            step_report["detail_probes"] = run_probes(imported, design, values)
        if screenshot and gui:
            screenshot = Path(screenshot)
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            _qt_app.processEvents()
            gui.activeDocument().activeView().saveImage(
                str(screenshot), 980, 820, "Current"
            )
        App.closeDocument(document.Name)
        document = None

        reopened, reopen_measured, visible, reopen_probes = reopen_native(native, design, gui)
        try:
            native_report = {
                "valid_solids": len(reopened.getObject(design["result"]).Shape.Solids),
                "faces": len(reopened.getObject(design["result"]).Shape.Faces),
                "measurements": reopen_measured,
            }
            if reopen_probes:
                native_report["detail_probes"] = reopen_probes
            if visible is not None:
                native_report["visible"] = visible
        finally:
            App.closeDocument(reopened.Name)

        detail = {}
        if feature_details.get("serration"):
            detail["serration"] = feature_details["serration"]
        if feature_details.get("threads"):
            detail["threads"] = feature_details["threads"]
        report = {
            "format": "markcad-validation",
            "version": 1,
            "part": part_name,
            "ok": True,
            "inputs": {
                "design_sha256": sha256_file(design_path),
                "markup_sha256": sha256_file(markup_path),
                "drawing": {
                    "file": markup["source"]["file"],
                    "sha256": markup["source"]["sha256"],
                },
            },
            "tool": {
                "freecad": ".".join(str(part) for part in App.Version()[:3]),
                "python": sys.version.split()[0],
            },
            "dimension_trace": trace,
            "measurements": nominal,
            "recompute": recompute,
            "native_reopen": native_report,
            "step_reopen": step_report,
            "files": {
                path.name: {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
                for path in (native, step)
            },
        }
        if detail:
            report["detail"] = detail
        if nominal_probes:
            report["detail_probes"] = nominal_probes
        return report
    finally:
        if document is not None and document.Name in App.listDocuments():
            App.closeDocument(document.Name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design", required=True, type=Path)
    parser.add_argument("--markup", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--headless", action="store_true",
                        help="Skip GUI visibility and camera persistence.")
    parser.add_argument("--screenshot", type=Path,
                        help="Capture the GUI viewport before closing the document.")
    args = parser.parse_args()
    gui = None if args.headless else initialize_gui()
    try:
        report = build(
            read_json(args.design), read_json(args.markup),
            args.design.resolve(), args.markup.resolve(),
            args.output.resolve(), gui, args.screenshot,
        )
        write_json(args.report, report)
    except MarkcadError as exc:
        print(f"markcad FreeCAD backend: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
