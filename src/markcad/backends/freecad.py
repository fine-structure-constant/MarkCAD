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

from ..design import check_design, freecad_expression
from ..errors import CompileError, MarkcadError
from ..jsonio import read_json, sha256_file, write_json

UP = App.Vector(0, 0, 1)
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


def bind_dimensions(document, design, markup):
    lookup = {dimension["id"]: dimension for dimension in markup["dimensions"]}
    parameters = document.addObject("App::FeaturePython", "Parameters")
    parameters.Label = "Drawing dimensions"
    trace = {}
    for name, spec in design["dimensions"].items():
        source = lookup.get(spec["source_dimension"])
        if source is None:
            raise CompileError(f"Dimension {name} references missing {spec['source_dimension']}.")
        unit = spec["unit"]
        property_type = "App::PropertyAngle" if unit == "deg" else "App::PropertyLength"
        parameters.addProperty(
            property_type, name, "Drawing",
            f"DWG {source['raw_entity']['handle']} {source.get('drawing_callout', '')}",
        )
        setattr(parameters, name, spec["nominal"])
        trace[name] = {
            "handle": source["raw_entity"]["handle"],
            "nominal": spec["nominal"],
            "unit": unit,
            "measured": source["measured_value"]["value"],
            "role": spec["role"],
            "views": list(source.get("views") or []),
        }
    return parameters, trace


def add_features(document, design, parameter_names):
    nodes = {}
    for feature in design["features"]:
        name = feature["name"]
        operation = feature["operation"]
        if operation == "cylinder":
            node = document.addObject("Part::Cylinder", name)
            node.setExpression(
                "Radius", f"({freecad_expression(feature['diameter'], parameter_names)}) / 2"
            )
            node.setExpression("Height", freecad_expression(feature["height"], parameter_names))
            node.setExpression(
                "Placement.Base.z", freecad_expression(feature.get("z", 0), parameter_names)
            )
            if "rotation_y" in feature:
                node.Placement = App.Placement(App.Vector(), App.Rotation(App.Vector(0, 1, 0), 1))
                node.setExpression(
                    "Placement.Rotation.Angle",
                    freecad_expression(feature["rotation_y"], parameter_names),
                )
        else:
            node = document.addObject(
                {"fuse": "Part::Fuse", "cut": "Part::Cut"}[operation], name
            )
            node.Base = nodes[feature["base"]]
            node.Tool = nodes[feature["tool"]]
            node.Refine = True
        node.Label = feature["label"]
        node.Visibility = False
        nodes[name] = node
        document.recompute()
        checked(node.Shape, f"Feature {name}")
    result = nodes[design["result"]]
    result.Visibility = True
    return result


def measure_shape(result, parameters, design, document, *, validate_expected=False):
    shape = checked(result.Shape, design["result"])
    checks = design["checks"]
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
    bounds = shape.optimalBoundingBox(False, False)
    actual = {
        "body_diameter_mm": bounds.XLength,
        "overall_height_mm": bounds.ZLength,
        "side_hole_diameter_mm": 2 * radius,
        "side_hole_count": len(wall_counts),
        "axes_included_angle_deg": math.degrees(axes[0].getAngle(axes[1])),
        "axes_intersection_z_mm": left.Base.z,
        "volume_mm3": shape.Volume,
    }
    if validate_expected:
        for field, expected in checks["expected"].items():
            measured = actual.get(field)
            if measured is None:
                raise CompileError(f"No measurement named {field!r}.")
            if field in ("side_hole_count",):
                if measured != int(expected):
                    raise CompileError(f"{field}: measured {measured}, expected {expected}")
            elif not math.isclose(measured, expected, abs_tol=1e-6, rel_tol=1e-9):
                raise CompileError(f"{field}: measured {measured:.9g}, expected {expected}")
    return actual


def run_recompute(design, parameters, result, document, nominal):
    entries = []
    try:
        for check in design["checks"]["recompute"]:
            name = check["parameter"]
            delta = check["delta"]
            assertion = check["assert"]
            before = getattr(parameters, name).Value
            setattr(parameters, name, before + delta)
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
            setattr(parameters, name, design["dimensions"][name]["nominal"])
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
    visible = None
    if gui:
        visible = bool(result.ViewObject.Visibility)
        if not visible:
            raise CompileError("The saved native document reopened with a hidden result.")
    return document, measured, visible


def export_step(result, native_shape, step):
    Part.export([result], str(step))
    imported = Part.read(str(step))
    if not imported.isValid() or len(imported.Solids) != 1:
        raise CompileError(
            f"STEP reload failed: valid={imported.isValid()}, solids={len(imported.Solids)}."
        )
    volume_delta = abs(imported.Volume - native_shape.Volume)
    symmetric = abs(imported.cut(native_shape).Volume) + abs(native_shape.cut(imported).Volume)
    if symmetric > 1e-4:
        raise CompileError(f"STEP round-trip changed the solid by {symmetric:g} mm³.")
    return {
        "valid_solids": len(imported.Solids),
        "faces": len(imported.Faces),
        "volume_delta_mm3": volume_delta,
        "boolean_symmetric_difference_mm3": symmetric,
    }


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
        parameters, trace = bind_dimensions(document, design, markup)
        result = add_features(document, design, set(design["dimensions"]))
        nominal = measure_shape(result, parameters, design, document, validate_expected=True)
        recompute = run_recompute(design, parameters, result, document, nominal)
        nominal = measure_shape(result, parameters, design, document, validate_expected=True)

        output.mkdir(parents=True, exist_ok=True)
        native = output / (part_name + ".FCStd")
        step = output / (part_name + ".step")
        save_native(document, result, native, gui)
        native_shape = result.Shape
        step_report = export_step(result, native_shape, step)
        if screenshot and gui:
            screenshot = Path(screenshot)
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            _qt_app.processEvents()
            gui.activeDocument().activeView().saveImage(
                str(screenshot), 980, 820, "Current"
            )
        App.closeDocument(document.Name)
        document = None

        reopened, reopen_measured, visible = reopen_native(native, design, gui)
        try:
            native_report = {
                "valid_solids": len(reopened.getObject(design["result"]).Shape.Solids),
                "faces": len(reopened.getObject(design["result"]).Shape.Faces),
                "measurements": reopen_measured,
            }
            if visible is not None:
                native_report["visible"] = visible
        finally:
            App.closeDocument(reopened.Name)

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