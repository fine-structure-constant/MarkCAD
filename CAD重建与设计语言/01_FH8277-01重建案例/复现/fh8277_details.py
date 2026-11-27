"""Drawing-linked detailed reconstruction of the FH 8277-01 housing."""

import argparse
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import FreeCAD as App
import Part

from build_model import bind_dimensions, expression, measured_geometry
from visible_fcstd import initialize_gui, save_visible


V = App.Vector
Z = V(0, 0, 1)
TOOTH_COUNT = 180
TIP_DIAMETER = 42.7
TOOTH_RADIUS = 0.1

# Coordinates are (radius, height above the underside), in mm. Arc entries
# contain the center, radius and endpoint angles in the section plane.
OUTER = [
    (19.6, 0), (19.9, 0.3), (19.9, 1.5), (21, 1.5),
    (21.25, 1.85 + 0.1 * (math.sqrt(2) - 1), 0.1, -45, 0),
    (21.25, 53.65 - 0.1 * (math.sqrt(2) - 1), 0.1, 0, 45),
    (21, 54), (21, 66), (20.5, 66, 0.5, 0, 90),
    (11.1, 66.5), (11.1, 67, 0.5, -90, -180), (10.6, 83),
]
RELIEF_ANGLE = math.degrees(math.acos(0.97))
INNER = [
    (8.6, 83), (8.6, 82.2, 0.8, 90, 180),
    (-1.9, 75.8, 10, RELIEF_ANGLE, -RELIEF_ANGLE),
    (7.8, 71), (8.3, 71, 0.5, 180, 270), (8.85, 70.5), (8.85, 67),
    (11.35, 67, 2.5, 180, 270), (18.5, 64.5), (18.5, 64, 0.5, 90, 0),
    (19, 23), (18.5, 23), (18.5, 16.75), (19.25, 16),
    (19.25, 3), (18.9, 2.65), (18.9, 0.3), (19.2, 0),
]


def radial_wire(section):
    def point(radius, height):
        return V(radius, 0, height)

    first = previous = point(*section[0])
    edges = []
    for entry in section[1:]:
        if len(entry) == 2:
            start = end = point(*entry)
        else:
            radius, height, fillet, start_angle, end_angle = entry
            def arc_point(angle):
                angle = math.radians(angle)
                return point(radius + fillet * math.cos(angle), height + fillet * math.sin(angle))
            start = arc_point(start_angle)
            middle = arc_point((start_angle + end_angle) / 2)
            end = arc_point(end_angle)
        if (start - previous).Length > 1e-8:
            edges.append(Part.makeLine(previous, start))
        if len(entry) == 5:
            edges.append(Part.Arc(start, middle, end).toShape())
        previous = end
    edges.append(Part.makeLine(previous, first))
    return Part.Wire(edges)


def serration_wire():
    """One tangent flank and two rounded corners, repeated at 2 degrees."""
    pitch = 360 / TOOTH_COUNT
    corner = TOOTH_RADIUS
    tip = TIP_DIAMETER / 2 - corner
    half_pitch = math.radians(pitch / 2)
    tangent_angle = math.radians(49)
    root = (2 * corner + tip * math.sin(tangent_angle)) / math.sin(tangent_angle + half_pitch)
    valley_center = V(root * math.sin(half_pitch), root * math.cos(half_pitch), 0)
    tip_center = V(0, tip, 0)
    normal = V(math.cos(tangent_angle), math.sin(tangent_angle), 0)
    reflected = math.pi - 2 * half_pitch - tangent_angle
    tip_in = tip_center + V(-normal.x, normal.y, 0) * corner
    tip_out = tip_center + normal * corner
    valley_in = valley_center - normal * corner
    valley_out = valley_center - V(math.cos(reflected), math.sin(reflected), 0) * corner
    valley_middle = valley_center - V(math.sin(half_pitch), math.cos(half_pitch), 0) * corner
    points = (tip_in, V(0, tip + corner, 0), tip_out, valley_in, valley_middle, valley_out)
    edges = []
    for index in range(TOOTH_COUNT):
        rotate = App.Rotation(Z, -index * pitch)
        next_rotate = App.Rotation(Z, -((index + 1) % TOOTH_COUNT) * pitch)
        a, b, c, d, e, f = (rotate.multVec(point) for point in points)
        edges.extend((Part.Arc(a, b, c).toShape(), Part.makeLine(c, d),
                      Part.Arc(d, e, f).toShape(), Part.makeLine(f, next_rotate.multVec(tip_in))))
    return Part.Wire(edges), 2 * (root - corner)


def helical_tool(major, pilot, pitch, length):
    """Cutting shape with nominal 60-degree flanks and crest truncation."""
    overlap = 0.04
    flat_half = pitch / 16
    embedded = pilot - overlap
    inner_half = flat_half + (major - embedded) / math.sqrt(3)
    if inner_half >= pitch / 2:
        raise ValueError("Helical cutter profile would overlap the next turn.")
    guide = Part.makeHelix(pitch, length + 2 * pitch, (major + pilot) / 2)
    points = [V(embedded, 0, -inner_half), V(major, 0, -flat_half),
              V(major, 0, flat_half), V(embedded, 0, inner_half)]
    profile = Part.makePolygon(points + [points[0]])
    solid = Part.Wire(guide.Edges).makePipeShell([profile], True, True)
    solid.translate(-pitch * Z)
    return solid.common(Part.makeCylinder(major + 1, length))


def checked(shape, label):
    if shape.isNull() or not shape.isValid() or len(shape.Solids) != 1:
        raise RuntimeError(f"{label}: expected one valid solid.")
    return shape


def feature(doc, name, label, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Label = label
    obj.Shape = checked(shape, label)
    return obj


def cut(doc, name, label, base, tool):
    result = doc.addObject("Part::Cut", name)
    result.Label = label
    result.Base = base
    result.Tool = tool
    result.Refine = True
    doc.recompute()
    checked(result.Shape, label)
    return result


def thread_properties(tool, callout, pitch, length, trace):
    tool.addProperty("App::PropertyString", "DrawingCallout", "Drawing", trace)
    tool.addProperty("App::PropertyLength", "Pitch", "Drawing")
    tool.addProperty("App::PropertyLength", "CutterSpan", "Drawing")
    tool.DrawingCallout = callout
    tool.Pitch = pitch
    tool.CutterSpan = length
    for name in ("DrawingCallout", "Pitch", "CutterSpan"):
        tool.setEditorMode(name, 1)


def probe_details(shape):
    def material(x, y, z):
        return bool(shape.isInside(V(x, y, z), 1e-6, False))

    def tooth_material(angle):
        angle = math.radians(angle)
        return material(21.26 * math.sin(angle), 21.26 * math.cos(angle), 5)

    probes = {
        "teeth_and_valleys": all(tooth_material(angle) and not tooth_material(angle + 1)
                                 for angle in (0, 30, 90, 182, 280)),
        "outer_base_chamfer": not material(19.75, 0, 0.10) and material(19.75, 0, 0.20),
        "inner_base_chamfer": not material(19.02, 0, 0.10) and material(19.02, 0, 0.25),
        "radial_entry_chamfer": not material(0, -10.52, 77.84) and material(0, -9.96, 77.84),
    }
    lower = [material(18.78, 0, 17.013 + index / 8) for index in range(16)]
    radial = [material(1.85, -9.89 + 0.7 * index / 8, 75.8) for index in range(16)]
    for name, samples in (("M38x1_helix", lower), ("M4x0.7_helix", radial)):
        probes[name] = any(samples) and not all(samples) and samples[:8] == samples[8:]
    if not all(probes.values()):
        failed = [key for key, passed in probes.items() if not passed]
        raise RuntimeError(f"Detail probes failed: {failed}; axial={lower}, radial={radial}.")
    return probes


def build_details(doc, plan, evidence):
    parameters, trace = bind_dimensions(doc, plan, evidence)
    # Only the input dimensions used by the native angled cuts drive edits in
    # this document. Other dimensions belong to the regenerated profile.
    for name in plan["dimensions"]:
        if name not in ("SideHoleDiameter", "AxesAngle", "AxesBelowDatumB"):
            parameters.setEditorMode(name, 1)
    print("Revolving section and constructing the 180-tooth outline", flush=True)
    blank = Part.Face(radial_wire(OUTER + INNER)).revolve(V(), Z)
    toothed_wire, root_diameter = serration_wire()
    if not toothed_wire.isClosed() or len(toothed_wire.Edges) != 720:
        raise RuntimeError("The tooth profile did not close as 180 teeth.")
    envelope = Part.Face(toothed_wire).extrude(85 * Z)
    envelope.translate(-Z)
    print("Intersecting the tooth prism with the revolved section", flush=True)
    teeth = feature(doc, "SerratedBlank", "轴向剖面和 A 向 180 齿", blank.common(envelope).removeSplitter())
    after_teeth = teeth.Shape.Volume

    source_tools = {f["name"]: f for f in plan["features"] if f["name"] in ("LeftTool", "RightTool")}
    base = teeth
    for name, label in (("LeftTool", "左斜孔"), ("RightTool", "右斜孔")):
        spec = source_tools[name]
        tool = doc.addObject("Part::Cylinder", name)
        tool.Label = label + "刀体"
        tool.Placement = App.Placement(V(), App.Rotation(V(0, 1, 0), 1))
        tool.setExpression("Radius", expression(spec["diameter"], plan["dimensions"]) + " / 2")
        tool.setExpression("Height", expression(spec["height"], plan["dimensions"]))
        tool.setExpression("Placement.Base.z", expression(spec["z"], plan["dimensions"]))
        tool.setExpression("Placement.Rotation.Angle", expression(spec["rotation_y"], plan["dimensions"]))
        print(label, flush=True)
        base = cut(doc, "Cut" + name, label, base, tool)
    print("M38x1 axial helical cut", flush=True)
    lower = helical_tool(19, 18.5, 1, 5)
    lower.translate(16 * Z)
    tool = feature(doc, "BaseThreadTool", "M38×1 螺旋刀体", lower)
    thread_properties(tool, "M38×1", 1, 5, "DWG handles 26415 and 27F2D")
    threaded = cut(doc, "BaseThread", "底部 M38×1 内螺纹", base, tool)

    print("M4 radial drill, entry chamfer and helical cut", flush=True)
    hole_location = V(0, -10.6, 75.8)
    pilot = Part.makeCylinder(1.65, 5.2, -Z)
    entry = Part.makeCone(2.15, 1.65, 0.5)
    helix = helical_tool(2, 1.65, 0.7, 3.8)
    # Fuse the pilot, cone, and helix before cutting the housing. Applying
    # the groove in a second cut can lose it at the pilot's shared boundary.
    radial = pilot.fuse((helix, entry)).removeSplitter()
    radial.rotate(V(), V(1, 0, 0), -90)
    radial.translate(hole_location)
    tool = feature(doc, "RadialThreadTool", "M4×0.7 螺旋、Ø3.3 底孔与 C0.5", radial)
    thread_properties(tool, "M4", 0.7, 3.8, "DWG handles 21E1F and 21E48; tool span crosses the wall")
    result = cut(doc, "Housing", "FH 8277-01 外壳", threaded, tool)

    expected = plan["checks"]["expected"]
    expected["body_diameter_mm"] = TIP_DIAMETER
    # A facet or fillet can subdivide a cylindrical wall; check distinct axes.
    plan["checks"]["allow_split_hole_faces"] = True
    report = {
        "source": evidence["source"],
        "dimensions": trace,
        "detail_evidence": {
            "serration": ["258E1", "254FB", "2549D", "25719", "26F3D", "2230D"],
            "base_thread": ["26415", "27F2D", "27C40", "2148F"],
            "radial_thread": ["21E1F", "21E48", "21F26", "21895", "21892"],
            "lower_chamfers": ["26118", "26103", "26243", "26241"],
            "lower_corner_radii": ["260EF", "2623F", "24EED"],
        },
        "serration": {"count": TOOTH_COUNT, "pitch_deg": 360 / TOOTH_COUNT, "tip_diameter_mm": TIP_DIAMETER,
                       "derived_root_diameter_mm": root_diameter, "tip_and_root_radius_mm": TOOTH_RADIUS},
        "base_thread": {"pitch_mm": 1, "axial_range_mm": [16, 21]},
        "radial_thread": {"pitch_mm": 0.7, "axis_height_mm": 75.8, "pilot_diameter_mm": 3.3, "entry_chamfer_mm": 0.5},
        "volume_after_serration_mm3": after_teeth,
    }
    report["nominal_model"] = measured_geometry(result, parameters, plan, doc)
    report["native_detail_probes"] = probe_details(result.Shape)
    return result, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--headless", action="store_true", help="Build scratch geometry without GUI persistence.")
    args = parser.parse_args()
    plan = json.loads(Path(__file__).with_name("fh-8277-01.plan.json").read_text(encoding="utf-8"))
    evidence = json.loads(args.evidence.read_bytes())
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    gui = None if args.headless else initialize_gui()
    doc = App.newDocument("FH8277")
    try:
        result, report = build_details(doc, plan, evidence)
        with TemporaryDirectory(prefix="fh-8277-export-", dir=output) as temp:
            temp = Path(temp)
            native = temp / "FH 8277-01 - detailed.FCStd"
            step = native.with_suffix(".step")
            if gui:
                save_visible(doc, result.Name, native, gui)
            else:
                doc.saveAs(str(native))
            print("Exporting and reopening STEP", flush=True)
            Part.export([result], str(step))
            imported = checked(Part.read(str(step)), "STEP reload")
            native_shape = result.Shape
            bbox = imported.optimalBoundingBox(False, False)
            original_box = native_shape.optimalBoundingBox(False, False)
            bounds = ("XMin", "XMax", "YMin", "YMax", "ZMin", "ZMax")
            bound_error = max(abs(getattr(bbox, key) - getattr(original_box, key)) for key in bounds)
            volume_error = abs(imported.Volume - native_shape.Volume)
            if bound_error > 0.005 or volume_error / native_shape.Volume > 0.001:
                raise RuntimeError(f"STEP round-trip mismatch: envelope {bound_error}, volume {volume_error}.")
            report["step_reopen"] = {
                "valid_solids": len(imported.Solids), "faces": len(imported.Faces),
                "envelope_max_delta_mm": bound_error, "volume_delta_mm3": volume_error,
                "detail_probes": probe_details(imported),
            }
            report["native_faces"] = len(native_shape.Faces)
            if gui:
                App.closeDocument(doc.Name)
                doc = None
                doc = App.openDocument(str(native))
                shown = doc.getObject("Housing")
                if not shown.ViewObject.Visibility:
                    raise RuntimeError("The detailed result reopened hidden in the FreeCAD GUI.")
                checked(shown.Shape, "native GUI reload")
                report["native_gui_reopen"] = {"result_visible": True}
                App.closeDocument(doc.Name)
                doc = None
            report["sha256"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (native, step)}
            validation = native.with_suffix(".validation.json")
            validation.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            for path in (native, step, validation):
                path.replace(output / path.name)
    finally:
        if doc is not None:
            App.closeDocument(doc.Name)


if __name__ == "__main__":
    main()
