"""Build an editable FreeCAD part from a reviewed, drawing-linked feature plan."""

import argparse
import ast
import hashlib
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import FreeCAD as App
import Part


NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*\Z")
OPERATORS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.UAdd, ast.USub)
UP = App.Vector(0, 0, 1)


def expression(value, parameters):
    tokens = ast.walk(ast.parse(str(value), mode="eval"))
    for token in tokens:
        if isinstance(token, ast.Name) and token.id in parameters:
            continue
        if isinstance(token, ast.Constant) and type(token.value) in (int, float) and math.isfinite(token.value):
            continue
        if not isinstance(token, (ast.Expression, ast.Load, ast.BinOp, ast.UnaryOp, *OPERATORS)):
            raise ValueError(f"Unsupported expression or parameter: {value!r}")
    replacements = {name: f"Parameters.{name}" for name in parameters}
    if type(value) in (int, float):
        return str(value)
    # Rewrite only variable references, keeping numeric literals intact.
    return ast.unparse(_ParameterReferences(replacements).visit(ast.parse(value, mode="eval")))


class _ParameterReferences(ast.NodeTransformer):
    def __init__(self, replacements):
        self.replacements = replacements

    def visit_Name(self, node):
        return ast.Name(id=self.replacements[node.id], ctx=node.ctx)


def bind_dimensions(document, plan, evidence):
    if plan["units"] != "mm" or evidence["settings"]["INSUNITS"] != 4:
        raise ValueError("Expected a plan and DWG with millimeter insertion units.")
    if evidence["source"]["file"] != plan["drawing"]:
        raise ValueError("The drawing evidence does not match this feature plan.")
    dimensions = {
        dict(entity["dxf"]).get(2): entity
        for entity in evidence["entities"] if entity["type"] == "DIMENSION"
    }
    parameters = document.addObject("App::FeaturePython", "Parameters")
    parameters.Label = "Drawing dimensions"
    trace = {}
    for name, dimension in plan["dimensions"].items():
        if not NAME.fullmatch(name):
            raise ValueError(f"Invalid parameter name: {name}")
        source = dimensions[dimension["dimension_block"]]
        data = dict(source["dxf"])
        unit = dimension.get("unit", "mm")
        if unit not in ("mm", "deg"):
            raise ValueError(f"Unsupported dimensional unit: {unit}")
        raw_value = math.degrees(data[42]) if unit == "deg" else data[42]
        if not math.isclose(raw_value, dimension["nominal"], abs_tol=0.001):
            raise ValueError(f"{name}: plan nominal {dimension['nominal']} differs from DWG {raw_value}.")
        property_type = "App::PropertyAngle" if unit == "deg" else "App::PropertyLength"
        parameters.addProperty(property_type, name, "Drawing", f"DWG {source['handle']} {data.get(1, '')}")
        setattr(parameters, name, dimension["nominal"])
        trace[name] = {"handle": source["handle"], "measurement": raw_value, "display_override": data.get(1, "")}
    return parameters, trace


def add_features(doc, plan):
    parameters = plan["dimensions"]
    nodes = {}
    for feature in plan["features"]:
        name = feature["name"]
        if not NAME.fullmatch(name) or name in nodes or name == "Parameters":
            raise ValueError(f"Invalid or duplicate feature name: {name}")
        kind = feature["operation"]
        if kind == "cylinder":
            node = doc.addObject("Part::Cylinder", name)
            node.setExpression("Radius", f"({expression(feature['diameter'], parameters)}) / 2")
            node.setExpression("Height", expression(feature["height"], parameters))
            node.setExpression("Placement.Base.z", expression(feature.get("z", 0), parameters))
            if "rotation_y" in feature:
                angle = expression(feature["rotation_y"], parameters)
                node.setExpression("Placement.Rotation.Angle", angle)
                node.Placement = App.Placement(App.Vector(), App.Rotation(App.Vector(0, 1, 0), 1))
        elif kind in ("fuse", "cut"):
            node = doc.addObject({"fuse": "Part::Fuse", "cut": "Part::Cut"}[kind], name)
            node.Base = nodes[feature["base"]]
            node.Tool = nodes[feature["tool"]]
            node.Refine = True
        else:
            raise ValueError(f"Unsupported operation: {kind}")
        node.Label = feature["label"]
        node.Visibility = False
        nodes[name] = node
        doc.recompute()
        if node.Shape.isNull() or not node.Shape.isValid():
            raise ValueError(f"Invalid geometry at feature {name}.")
    result = nodes[plan["result"]]
    result.Visibility = True
    return result


def measured_geometry(result, parameters, plan, document):
    shape = result.Shape
    if not shape.isValid() or len(shape.Solids) != 1:
        raise ValueError("Expected a single valid solid.")
    checks = plan["checks"]
    radius = getattr(parameters, checks["side_hole_diameter"]).Value / 2
    faces = [face.Surface for face in shape.Faces
             if isinstance(face.Surface, Part.Cylinder) and math.isclose(face.Surface.Radius, radius, abs_tol=1e-7)]
    left, right = (document.getObject(name).Placement for name in checks["side_hole_tools"])
    axes = [placement.Rotation.multVec(UP) for placement in (left, right)]
    if (left.Base - right.Base).Length > 1e-7:
        raise ValueError("The two hole construction axes do not start at the same point.")
    if not all(abs((left.Base - surface.Center).cross(surface.Axis).Length) < 1e-7 for surface in faces):
        raise ValueError("The resulting cylindrical wall axes miss the construction point.")
    wall_counts = [sum(abs(surface.Axis.dot(axis)) > 1 - 1e-8 for surface in faces) for axis in axes]
    if min(wall_counts) < 1 or (not checks.get("allow_split_hole_faces") and wall_counts != [1, 1]):
        raise ValueError(f"Expected walls on both Ø{2 * radius:g} mm hole axes, found {wall_counts}.")
    bounds = shape.optimalBoundingBox(False, False)
    diameter = bounds.YLength
    total_height = bounds.ZLength
    included_angle = math.degrees(axes[0].getAngle(axes[1]))
    actual = {
        "body_diameter_mm": diameter, "overall_height_mm": total_height,
        "side_hole_diameter_mm": 2 * radius, "side_hole_count": len(wall_counts),
        "axes_included_angle_deg": included_angle,
        "axes_intersection_z_mm": left.Base.z, "volume_mm3": shape.Volume,
    }
    for field, expected in checks["expected"].items():
        if field == "side_hole_diameter_mm":
            expected = 2 * radius
        if not math.isclose(actual[field], expected, abs_tol=1e-6):
            raise ValueError(f"{field}: measured {actual[field]}, expected {expected}")
    return actual


def build(plan, evidence, output, gui=None):
    if plan["version"] != 1:
        raise ValueError("Unsupported feature-plan version.")
    part_name = plan["part"]
    if not part_name or Path(part_name).name != part_name:
        raise ValueError("The part name must be a file name without a directory.")
    doc = App.newDocument("DrawingReconstruction")
    try:
        doc.Label = part_name
        parameters, trace = bind_dimensions(doc, plan, evidence)
        result = add_features(doc, plan)
        report = {
            "drawing": evidence["source"], "scope": plan["scope"],
            "omissions": plan["omissions"], "dimension_trace": trace,
            "nominal_model": measured_geometry(result, parameters, plan, doc),
        }
        name = plan["checks"]["side_hole_diameter"]
        nominal = getattr(parameters, name).Value
        setattr(parameters, name, nominal + 0.1)
        doc.recompute()
        changed = measured_geometry(result, parameters, plan, doc)
        if changed["volume_mm3"] >= report["nominal_model"]["volume_mm3"]:
            raise ValueError("Increasing the side-hole diameter did not remove additional material.")
        report["recompute_check"] = {"parameter": name, "before_mm": nominal, "after_mm": nominal + 0.1}
        setattr(parameters, name, nominal)
        doc.recompute()

        output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="cad-export-", dir=output) as scratch:
            scratch = Path(scratch)
            native = scratch / (part_name + ".FCStd")
            step = scratch / (part_name + ".step")
            if gui:
                from visible_fcstd import save_visible
                save_visible(doc, result.Name, native, gui)
            else:
                doc.saveAs(str(native))
            Part.export([result], str(step))
            App.closeDocument(doc.Name)
            doc = App.openDocument(str(native))
            doc.recompute()
            report["native_reopen"] = measured_geometry(
                doc.getObject(plan["result"]), doc.getObject("Parameters"), plan, doc
            )
            if gui and not doc.getObject(plan["result"]).ViewObject.Visibility:
                raise RuntimeError("The result reopened hidden in the FreeCAD GUI.")
            exchange_shape = Part.read(str(step))
            volume_error = abs(exchange_shape.Volume - report["nominal_model"]["volume_mm3"])
            native_shape = doc.getObject(plan["result"]).Shape
            if not exchange_shape.isValid() or len(exchange_shape.Solids) != 1:
                raise ValueError(
                    f"STEP reload failed: valid={exchange_shape.isValid()}, "
                    f"solids={len(exchange_shape.Solids)}, volume delta={volume_error:g} mm³."
                )
            exchange_only = exchange_shape.cut(native_shape)
            native_only = native_shape.cut(exchange_shape)
            difference = abs(exchange_only.Volume) + abs(native_only.Volume)
            if difference > 1e-4:
                raise ValueError(f"STEP round-trip changed the solid by {difference:g} mm³.")
            report["step_reopen"] = {
                "valid_solids": 1, "volume_delta_mm3": volume_error,
                "boolean_symmetric_difference_mm3": difference,
            }
            App.closeDocument(doc.Name)
            doc = None
            report["file_sha256"] = {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (native, step)
            }
            pending_report = scratch / (part_name + ".validation.json")
            pending_report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            native.replace(output / native.name)
            step.replace(output / step.name)
            return pending_report.replace(output / pending_report.name)
    finally:
        if doc is not None and doc.Name in App.listDocuments():
            App.closeDocument(doc.Name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--headless", action="store_true", help="Skip GUI visibility and camera persistence.")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text(encoding="utf-8"))
    evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
    if args.headless:
        gui = None
    else:
        from visible_fcstd import initialize_gui
        gui = initialize_gui()
    print(build(plan, evidence, args.output, gui))


if __name__ == "__main__":
    main()
