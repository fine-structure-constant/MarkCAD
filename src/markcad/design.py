"""Load and validate 3D part-design markup against 2D drawing markup."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

from .capabilities import capability_manifest, feature_audit
from .coverage import build_coverage
from .errors import ValidationError
from .jsonio import read_json, validate_json

_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Name,
    ast.Constant,
    ast.Load,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.UAdd,
    ast.USub,
)
_SIDE_HOLE_EXPECTED = {
    "side_hole_diameter_mm",
    "side_hole_count",
    "axes_included_angle_deg",
    "axes_intersection_z_mm",
}
_KNOWN_EXPECTED = _SIDE_HOLE_EXPECTED | {
    "body_diameter_mm",
    "overall_height_mm",
    "root_diameter_mm",
    "volume_mm3",
}
_KNOWN_ASSERTS = {"volume_decreases", "included_angle_changes"}
_SOURCE_FIELDS = {
    "value", "quantity", "depth", "thread_pitch", "tolerance_upper", "tolerance_lower",
}
_ROLES = ("driving", "reference", "assumption", "derived")


class _DeferredDimension(Exception):
    pass


def _validate_expression_tree(tree: ast.AST, parameter_names: set[str], source: Any) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in parameter_names:
                raise ValidationError(
                    f"Unknown parameter {node.id!r} in expression {source!r}."
                )
        elif isinstance(node, ast.Constant):
            if type(node.value) not in (int, float) or not math.isfinite(node.value):
                raise ValidationError(
                    f"Unsupported constant {node.value!r} in expression {source!r}."
                )
        elif not isinstance(node, _ALLOWED_NODES):
            raise ValidationError(
                f"Unsupported syntax {type(node).__name__} in expression {source!r}."
            )


def evaluate_expression(value: str | int | float, parameters: dict[str, float]) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(float(value)):
            raise ValidationError(f"Non-finite numeric value: {value!r}")
        return float(value)
    try:
        tree = ast.parse(str(value), mode="eval")
    except SyntaxError as exc:
        raise ValidationError(f"Invalid expression {value!r}: {exc.msg}") from exc
    _validate_expression_tree(tree, set(parameters), value)
    try:
        result = eval(compile(tree, "<expression>", "eval"), {"__builtins__": {}}, dict(parameters))
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise ValidationError(f"Expression {value!r} could not be evaluated: {exc}") from exc
    if not isinstance(result, (int, float)) or not math.isfinite(float(result)):
        raise ValidationError(f"Expression {value!r} did not evaluate to a finite number.")
    return float(result)


def _expression_has_name(node: ast.AST) -> bool:
    return any(isinstance(item, ast.Name) for item in ast.walk(node))


def freecad_expression(
    value: str | int | float, parameter_names: set[str], unit: str | None = None
) -> str:
    """Qualify parameter names for FreeCAD expressions: Name -> Parameters.Name.

    FreeCAD rejects bare numbers mixed with unit-bearing parameters in additive
    expressions ("Quantity - Number" is a unit mismatch), so when ``unit`` is
    given, literals in additive position carry that unit while pure factors and
    divisors stay dimensionless.
    """
    tree = ast.parse(str(value), mode="eval")
    _validate_expression_tree(tree, set(parameter_names), value)

    def qualify(node: ast.AST, unit: str | None) -> ast.AST:
        if isinstance(node, ast.Name):
            return ast.copy_location(
                ast.Name(id=f"Parameters.{node.id}", ctx=node.ctx), node
            )
        if isinstance(node, ast.Constant):
            text = str(node.value) if unit is None else f"{node.value} {unit}"
            return ast.copy_location(ast.Name(id=text, ctx=ast.Load()), node)
        if isinstance(node, ast.UnaryOp):
            assert isinstance(node.op, (ast.UAdd, ast.USub))
            node.operand = qualify(node.operand, unit)
            return node
        assert isinstance(node, ast.BinOp)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            node.left = qualify(node.left, unit)
            node.right = qualify(node.right, unit)
        elif isinstance(node.op, ast.Mult):
            left_named = _expression_has_name(node.left)
            right_named = _expression_has_name(node.right)
            node.left = qualify(node.left, unit if left_named and not right_named else None)
            node.right = qualify(node.right, unit if right_named and not left_named else None)
        else:
            assert isinstance(node.op, ast.Div)
            node.left = qualify(node.left, unit)
            node.right = qualify(node.right, None)
        return node

    return ast.unparse(qualify(tree.body, unit))


def load_design(path: Path | str) -> dict:
    return read_json(path)


def _error(code: str, path: str, message: str) -> dict:
    return {"code": code, "path": path, "message": message}


def _warning(code: str, path: str, message: str) -> dict:
    return {"code": code, "path": path, "message": message}


def _number(value: Any, path: str, errors: list[dict], label: str) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(_error("non_numeric", path, f"{label} must be a number, got {value!r}."))
        return None
    if not math.isfinite(float(value)):
        errors.append(_error("non_finite", path, f"{label} must be finite."))
        return None
    return float(value)


def _dimension_source(
    source: dict, field: str, path: str, errors: list[dict]
) -> tuple[float, str, dict] | None:
    measured = source.get("measured_value") or {}
    normalized = source.get("normalized") or {}
    handle = (source.get("raw_entity") or {}).get("handle", "")
    if field == "value":
        value, unit = measured.get("value"), measured.get("unit")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(_error("invalid_source_dimension", path, "Dimension has no numeric measured value."))
            return None
        record = {
            "kind": "dimension", "handle": handle, "field": field,
            "measured": float(value), "callout": source.get("drawing_callout", ""),
            "views": list(source.get("views") or []),
        }
        return float(value), str(unit), record
    if field == "quantity":
        quantity = normalized.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)):
            errors.append(_error("invalid_source_quantity", path, "Dimension has no numeric quantity."))
            return None
        record = {
            "kind": "dimension", "handle": handle, "field": field,
            "measured": float(quantity), "callout": source.get("drawing_callout", ""),
            "views": list(source.get("views") or []),
        }
        return float(quantity), "count", record
    if field in ("depth", "thread_pitch"):
        if field == "depth":
            value = normalized.get("depth_mm")
            error_code, message = "invalid_source_depth", "Dimension has no positive depth in mm."
        else:
            value = (normalized.get("thread") or {}).get("pitch_mm")
            error_code, message = "invalid_source_pitch", "Thread dimension has no numeric pitch."
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (
            field == "depth" and (not math.isfinite(value) or value <= 0)
        ):
            errors.append(_error(error_code, path, message))
            return None
        record = {
            "kind": "dimension", "handle": handle, "field": field,
            "measured": float(value), "callout": source.get("drawing_callout", ""),
            "views": list(source.get("views") or []),
        }
        return float(value), "mm", record
    if field in ("tolerance_upper", "tolerance_lower"):
        tolerance = normalized.get("tolerance") or {}
        key = "upper" if field == "tolerance_upper" else "lower"
        value = tolerance.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(_error("invalid_source_tolerance", path, "Dimension has no numeric tolerance."))
            return None
        record = {
            "kind": "dimension", "handle": handle, "field": field,
            "measured": float(value), "callout": source.get("drawing_callout", ""),
            "views": list(source.get("views") or []),
        }
        return float(value), str(tolerance.get("unit", "mm")), record
    errors.append(_error("unknown_source_field", path, f"Unsupported source field {field!r}."))
    return None


def _resolve_dimensions(
    design: dict, markup: dict, errors: list[dict], warnings: list[dict]
) -> tuple[dict[str, float], dict[str, dict]]:
    markup_dimensions = {dimension.get("id"): dimension for dimension in markup.get("dimensions", [])}
    markup_texts = {text.get("id"): text for text in markup.get("texts", [])}
    values: dict[str, float] = {}
    sources: dict[str, dict] = {}
    derived: dict[str, dict] = {}
    all_names = set(design["dimensions"])

    for name, spec in design["dimensions"].items():
        path = f"dimensions/{name}"
        if not name.isidentifier() or name == "Parameters":
            errors.append(_error(
                "invalid_parameter_name", path,
                "Parameter names must be identifiers and cannot be 'Parameters'.",
            ))
            continue
        nominal = _number(spec["nominal"], f"{path}/nominal", errors, "Nominal")
        unit = spec["unit"]
        role = spec["role"]
        if unit not in ("mm", "deg", "count"):
            errors.append(_error("invalid_unit", path, f"Unsupported dimension unit {unit!r}."))
            continue
        if role not in _ROLES:
            errors.append(_error("invalid_role", path, f"Unsupported dimension role {role!r}."))
            continue
        if nominal is None:
            continue

        if role == "derived":
            if not spec.get("derived_from"):
                errors.append(_error(
                    "missing_derivation", path, "Derived dimensions require 'derived_from'.",
                ))
                continue
            if "source_dimension" in spec or "source_text" in spec:
                errors.append(_error(
                    "derived_with_source", path,
                    "Derived dimensions cannot also declare a drawing source.",
                ))
            derived[name] = {"spec": spec, "nominal": nominal, "unit": unit}
            continue

        source_dimension = spec.get("source_dimension")
        source_text = spec.get("source_text")
        if role == "assumption":
            if not spec.get("note"):
                errors.append(_error(
                    "assumption_without_note", path,
                    "Assumption dimensions must explain their basis in 'note'.",
                ))
            if spec.get("source_field"):
                errors.append(_error(
                    "assumption_source_field", path,
                    "Assumption dimensions cannot select a numeric source field.",
                ))
            record = {
                "kind": "assumption", "handle": "assumption", "field": None,
                "measured": nominal, "callout": spec.get("note", ""), "views": [],
            }
            if source_dimension:
                source = markup_dimensions.get(source_dimension)
                if source is None:
                    errors.append(_error(
                        "unknown_source_dimension", path,
                        f"Dimension {name} references missing markup dimension {source_dimension!r}.",
                    ))
                else:
                    record.update({
                        "handle": (source.get("raw_entity") or {}).get("handle", ""),
                        "callout": source.get("drawing_callout", ""),
                        "views": list(source.get("views") or []),
                    })
            else:
                if source_text and source_text not in markup_texts:
                    errors.append(_error(
                        "unknown_source_text", path,
                        f"Dimension {name} references missing markup text {source_text!r}.",
                    ))
            values[name] = nominal
            sources[name] = record
            continue

        if source_dimension and source_text:
            errors.append(_error(
                "ambiguous_source", path,
                "Dimensions must use either source_dimension or source_text, not both.",
            ))
            continue
        if not source_dimension and not source_text:
            errors.append(_error(
                "missing_source", path,
                "Driving and reference dimensions require a drawing source.",
            ))
            continue

        if source_dimension:
            source = markup_dimensions.get(source_dimension)
            if source is None:
                errors.append(_error(
                    "unknown_source_dimension", path,
                    f"Dimension {name} references missing markup dimension {source_dimension!r}.",
                ))
                continue
            field = spec.get("source_field", "value")
            if field not in _SOURCE_FIELDS:
                errors.append(_error(
                    "unknown_source_field", path, f"Unsupported source field {field!r}.",
                ))
                continue
            resolved = _dimension_source(source, field, path, errors)
            if resolved is None:
                continue
            measured, source_unit, record = resolved
            if spec["unit"] != source_unit:
                errors.append(_error(
                    "unit_mismatch", path,
                    f"Dimension {name} expects {spec['unit']} but source {source_dimension} provides "
                    f"{source_unit}.",
                ))
                continue
            if not math.isclose(nominal, measured, abs_tol=1e-3, rel_tol=1e-6):
                errors.append(_error(
                    "dimension_value_mismatch", path,
                    f"Dimension {name} nominal {nominal} differs from drawing value {measured} "
                    f"({source_dimension}, {field}).",
                ))
                continue
            if role == "driving" and (source.get("normalized") or {}).get("reference"):
                warnings.append(_warning(
                    "reference_dimension_driving", path,
                    f"Dimension {name} uses the reference dimension {source_dimension} as a driving parameter.",
                ))
            if not record["views"]:
                warnings.append(_warning(
                    "dimension_without_view", path,
                    f"Dimension {name} ({source_dimension}) has no configured view attribution.",
                ))
            values[name] = nominal
            sources[name] = record
            continue

        text = markup_texts.get(source_text)
        if text is None:
            errors.append(_error(
                "unknown_source_text", path,
                f"Dimension {name} references missing markup text {source_text!r}.",
            ))
            continue
        plain = str(text.get("plain_text") or text.get("content") or "").strip()
        try:
            measured = float(plain)
        except ValueError:
            errors.append(_error(
                "non_numeric_text", path,
                f"Text {source_text} is not numeric: {plain!r}.",
            ))
            continue
        if not math.isfinite(measured):
            errors.append(_error("non_numeric_text", path, f"Text {source_text} is not finite."))
            continue
        if spec["unit"] not in ("mm", "deg"):
            errors.append(_error(
                "unit_mismatch", path,
                "Text-sourced dimensions must use mm or deg.",
            ))
            continue
        if not math.isclose(nominal, measured, abs_tol=1e-3, rel_tol=1e-6):
            errors.append(_error(
                "dimension_value_mismatch", path,
                f"Dimension {name} nominal {nominal} differs from text value {measured} "
                f"({source_text}).",
            ))
            continue
        values[name] = nominal
        sources[name] = {
            "kind": "text", "handle": source_text.rsplit(":", 1)[-1], "field": "plain_text",
            "measured": measured, "callout": plain, "views": [],
        }

    pending = dict(derived)
    while pending:
        progressed = False
        for name, entry in list(pending.items()):
            spec = entry["spec"]
            try:
                tree = ast.parse(str(spec["derived_from"]), mode="eval")
                _validate_expression_tree(tree, all_names, spec["derived_from"])
                result = eval(
                    compile(tree, "<expression>", "eval"),
                    {"__builtins__": {}},
                    dict(values),
                )
            except NameError as exc:
                if name in str(exc):
                    errors.append(_error(
                        "derived_dimension_cycle", f"dimensions/{name}",
                        f"Dimension {name} depends on itself.",
                    ))
                    del pending[name]
                    progressed = True
                continue
            except SyntaxError as exc:
                errors.append(_error(
                    "derived_dimension_error", f"dimensions/{name}",
                    f"Derived expression {spec['derived_from']!r} is invalid: {exc.msg}.",
                ))
                del pending[name]
                progressed = True
                continue
            except ValidationError as exc:
                errors.append(_error(
                    "derived_dimension_error", f"dimensions/{name}", str(exc),
                ))
                del pending[name]
                progressed = True
                continue
            except (ArithmeticError, TypeError, ValueError) as exc:
                errors.append(_error(
                    "derived_dimension_error", f"dimensions/{name}",
                    f"Derived expression {spec['derived_from']!r} failed: {exc}.",
                ))
                del pending[name]
                progressed = True
                continue
            if isinstance(result, bool) or not isinstance(result, (int, float)) or not math.isfinite(float(result)):
                errors.append(_error(
                    "derived_dimension_error", f"dimensions/{name}",
                    f"Derived expression {spec['derived_from']!r} did not produce a finite number.",
                ))
                del pending[name]
                progressed = True
                continue
            result = float(result)
            if not math.isclose(entry["nominal"], result, abs_tol=1e-6, rel_tol=1e-9):
                errors.append(_error(
                    "derived_value_mismatch", f"dimensions/{name}",
                    f"Dimension {name} nominal {entry['nominal']} differs from derived value {result} "
                    f"({spec['derived_from']}).",
                ))
            values[name] = result
            sources[name] = {
                "kind": "derived", "handle": "derived", "field": "derived_from",
                "measured": result, "callout": spec["derived_from"], "views": [],
            }
            del pending[name]
            progressed = True
        if not progressed:
            for name, entry in pending.items():
                errors.append(_error(
                    "derived_dimension_error", f"dimensions/{name}",
                    f"Derived expression {entry['spec']['derived_from']!r} has unresolved or cyclic "
                    "dependencies.",
                ))
            break
    return values, sources


def _probe_value(
    value: Any, parameters: dict[str, float], path: str, errors: list[dict]
) -> float | None:
    try:
        return evaluate_expression(value, parameters)
    except ValidationError as exc:
        errors.append(_error("probe_expression_error", path, str(exc)))
        return None


def _validate_probes(design: dict, parameters: dict[str, float], errors: list[dict]) -> dict:
    checks = design["checks"]
    probes = checks.get("probes") or []
    helix_probes = checks.get("helix_probes") or []
    tooth_probe = checks.get("tooth_probe")
    names: set[str] = set()
    for index, probe in enumerate(probes):
        path = f"checks/probes/{index}"
        name = probe.get("name")
        if not isinstance(name, str) or not name:
            errors.append(_error("invalid_probe", path, "Point probes require a non-empty name."))
        elif name in names:
            errors.append(_error("duplicate_probe", path, f"Probe name {name!r} is duplicated."))
        else:
            names.add(name)
        point = probe.get("point")
        if not isinstance(point, list) or len(point) != 3:
            errors.append(_error("invalid_probe", path, "Point probes require three coordinates."))
        else:
            for axis, coordinate in enumerate(point):
                _probe_value(coordinate, parameters, f"{path}/point/{axis}", errors)
        if probe.get("expect") not in ("material", "void"):
            errors.append(_error("invalid_probe", path, "Point probe expect must be material or void."))
    for index, probe in enumerate(helix_probes):
        path = f"checks/helix_probes/{index}"
        name = probe.get("name")
        if not isinstance(name, str) or not name:
            errors.append(_error("invalid_probe", path, "Helix probes require a non-empty name."))
        elif name in names:
            errors.append(_error("duplicate_probe", path, f"Probe name {name!r} is duplicated."))
        else:
            names.add(name)
        for key in ("start", "step"):
            vector = probe.get(key)
            if not isinstance(vector, list) or len(vector) != 3:
                errors.append(_error("invalid_probe", path, f"Helix probe {key} requires three coordinates."))
            else:
                for axis, coordinate in enumerate(vector):
                    _probe_value(coordinate, parameters, f"{path}/{key}/{axis}", errors)
        count = probe.get("count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 4 or count % 2:
            errors.append(_error(
                "invalid_probe", path,
                "Helix probe count must be an even integer of at least 4.",
            ))
        if "expect" in probe and probe["expect"] != "periodic_half":
            errors.append(_error("invalid_probe", path, "Helix probe expect must be periodic_half."))
    if tooth_probe is not None:
        path = "checks/tooth_probe"
        for key in ("z", "radius"):
            if key not in tooth_probe:
                errors.append(_error("invalid_probe", path, f"Tooth probe requires {key!r}."))
            else:
                _probe_value(tooth_probe[key], parameters, f"{path}/{key}", errors)
        angles = tooth_probe.get("angles_deg")
        if not isinstance(angles, list) or not angles:
            errors.append(_error("invalid_probe", path, "Tooth probe requires a non-empty angles_deg list."))
        else:
            for index, angle in enumerate(angles):
                if isinstance(angle, bool) or not isinstance(angle, (int, float)) or not math.isfinite(angle):
                    errors.append(_error("invalid_probe", f"{path}/angles_deg/{index}", "Angle must be finite."))
        offset = tooth_probe.get("offset_deg")
        if isinstance(offset, bool) or not isinstance(offset, (int, float)) or not math.isfinite(offset) or offset <= 0:
            errors.append(_error("invalid_probe", path, "Tooth probe offset_deg must be positive and finite."))
    return {"point": len(probes), "helix": len(helix_probes), "tooth": 1 if tooth_probe else 0}


def _validate_feature(
    index: int, feature: dict, parameters: dict[str, float], feature_names: set[str],
    errors: list[dict], warnings: list[dict],
) -> list[str]:
    name = feature["name"]
    path = f"features/{index}/{name}"
    if name in feature_names:
        errors.append(_error(
            "duplicate_feature", path, f"Feature name {name!r} appears more than once.",
        ))
        return []
    if name == "Parameters":
        errors.append(_error(
            "reserved_feature_name", path, "Feature name 'Parameters' is reserved.",
        ))
    operation = feature["operation"]
    dependencies: list[str] = []

    def value(key: str, required: bool = True) -> float | None:
        if key not in feature:
            if required:
                errors.append(_error(
                    "missing_feature_field", path, f"{operation} feature requires {key!r}.",
                ))
            return None
        try:
            return evaluate_expression(feature[key], parameters)
        except ValidationError as exc:
            errors.append(_error("expression_error", f"{path}/{key}", str(exc)))
            return None

    def validate_placement(
        origin_message: str, geometry_code: str, *, required: bool = True,
    ) -> None:
        origin = feature.get("origin")
        if origin is None:
            if required:
                errors.append(_error(
                    "missing_feature_field", f"{path}/origin", origin_message,
                ))
        elif not isinstance(origin, list) or len(origin) != 3:
            errors.append(_error(
                geometry_code, f"{path}/origin",
                "Placement origin requires three coordinates.",
            ))
        else:
            for component, coordinate in enumerate(origin):
                try:
                    evaluate_expression(coordinate, parameters)
                except ValidationError as exc:
                    errors.append(_error("expression_error", f"{path}/origin/{component}", str(exc)))
        rotation = feature.get("rotation") or {"axis": [0, 0, 1]}
        axis = rotation.get("axis")
        if not isinstance(axis, list) or len(axis) != 3:
            errors.append(_error(
                geometry_code, f"{path}/rotation/axis",
                "Rotation axis requires three coordinates.",
            ))
        else:
            entries = []
            for component, coordinate in enumerate(axis):
                try:
                    entries.append(evaluate_expression(coordinate, parameters))
                except ValidationError as exc:
                    errors.append(_error("expression_error", f"{path}/rotation/axis/{component}", str(exc)))
            if len(entries) == 3 and not any(entries):
                errors.append(_error(
                    geometry_code, f"{path}/rotation/axis", "Rotation axis cannot be the zero vector.",
                ))
        try:
            evaluate_expression(rotation.get("angle_deg", 0), parameters)
        except ValidationError as exc:
            errors.append(_error("expression_error", f"{path}/rotation/angle_deg", str(exc)))

    def validate_profile(label: str) -> None:
        profile = feature.get("profile")
        if not isinstance(profile, list) or len(profile) < 3:
            errors.append(_error(
                "missing_feature_field", path,
                f"{label} requires a profile of at least 3 entries.",
            ))
            return
        for entry_index, entry in enumerate(profile):
            entry_path = f"{path}/profile/{entry_index}"
            if not isinstance(entry, list) or len(entry) not in (2, 5):
                errors.append(_error(
                    "invalid_profile_entry", entry_path,
                    "Profile entries must have 2 coordinates or 5 arc fields.",
                ))
                continue
            if entry_index == 0 and len(entry) != 2:
                errors.append(_error(
                    "invalid_profile_entry", entry_path,
                    "The first profile entry must be a two-coordinate point.",
                ))
            for field_index, item in enumerate(entry):
                try:
                    evaluate_expression(item, parameters)
                except ValidationError as exc:
                    errors.append(_error(
                        "expression_error", f"{entry_path}/{field_index}", str(exc),
                    ))
            if len(entry) == 5:
                try:
                    fillet = evaluate_expression(entry[2], parameters)
                except ValidationError:
                    continue
                if fillet <= 0:
                    errors.append(_error(
                        "non_positive_dimension", f"{entry_path}/2",
                        f"Arc fillet radius must be positive, got {fillet}.",
                    ))

    if operation == "cylinder":
        for key in ("diameter", "height"):
            result = value(key)
            if result is not None and result <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/{key}",
                    f"{key} must be positive, got {result}.",
                ))
        for key in ("z", "rotation_y"):
            if key in feature:
                value(key, required=False)
        if "origin" in feature and "z" in feature:
            errors.append(_error(
                "conflicting_placement", path,
                "Cylinder placement must use either 'origin' or 'z', not both.",
            ))
        if "rotation" in feature and "rotation_y" in feature:
            errors.append(_error(
                "conflicting_placement", path,
                "Cylinder rotation must use either 'rotation' or 'rotation_y', not both.",
            ))
        validate_placement(
            "Cylinder placement requires a three-coordinate origin.",
            "invalid_placement", required=False,
        )
    elif operation in ("fuse", "cut", "common", "hex_socket"):
        for key in (("base",) if operation == "hex_socket" else ("base", "tool")):
            if key not in feature:
                errors.append(_error(
                    "missing_feature_field", path, f"{operation} feature requires {key!r}.",
                ))
                continue
            dependency = feature[key]
            dependencies.append(dependency)
            if dependency not in feature_names:
                errors.append(_error(
                    "unknown_feature_reference", f"{path}/{key}",
                    f"Feature {name!r} references {dependency!r}, which is not an earlier feature.",
                ))
        if operation == "hex_socket":
            for key in ("across_flats", "depth"):
                result = value(key)
                if result is not None and result <= 0:
                    errors.append(_error(
                        "non_positive_dimension", f"{path}/{key}",
                        f"{key} must be positive, got {result}.",
                    ))
            validate_placement("Hex socket requires a three-coordinate origin.", "invalid_socket_geometry")
    elif operation == "extrude":
        validate_profile("Extrusion")
        length = value("length")
        if length is not None and length <= 0:
            errors.append(_error(
                "non_positive_dimension", f"{path}/length",
                f"Extrusion length must be positive, got {length}.",
            ))
        value("start", required=False)
        validate_placement(
            "Extrusion requires a three-coordinate origin.",
            "invalid_placement",
        )
    elif operation == "revolve":
        if feature.get("axis", "Z") != "Z":
            errors.append(_error("unsupported_axis", path, "Only the Z revolution axis is supported."))
        value("start_angle_deg", required=False)
        sweep = value("sweep_angle_deg", required=False)
        if sweep is not None and not 0 < sweep <= 360:
            errors.append(_error(
                "invalid_revolve_sweep", f"{path}/sweep_angle_deg",
                "Revolution sweep must be greater than 0 and at most 360 degrees.",
            ))
        validate_profile("Revolve")
        validate_placement(
            "Revolve placement requires a three-coordinate origin.",
            "invalid_placement", required=False,
        )
    elif operation == "serrate":
        if "base" not in feature:
            errors.append(_error("missing_feature_field", path, "Serrate feature requires 'base'."))
        else:
            dependencies.append(feature["base"])
            if feature["base"] not in feature_names:
                errors.append(_error(
                    "unknown_feature_reference", f"{path}/base",
                    f"Feature {name!r} references {feature['base']!r}, which is not an earlier feature.",
                ))
        values = {}
        for key in ("count", "pitch", "tip_diameter", "corner_radius", "flank_angle_deg", "height"):
            values[key] = value(key)
        if feature.get("start_z") is not None:
            values["start_z"] = value("start_z")
        if all(values.get(key) is not None for key in
               ("count", "pitch", "tip_diameter", "corner_radius", "flank_angle_deg", "height")):
            count = values["count"]
            pitch = values["pitch"]
            tip = values["tip_diameter"]
            corner = values["corner_radius"]
            flank = values["flank_angle_deg"]
            if not math.isclose(count, round(count), abs_tol=1e-9) or count < 3:
                errors.append(_error(
                    "invalid_tooth_count", f"{path}/count",
                    f"Tooth count must be an integer of at least 3, got {count}.",
                ))
            if pitch <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/pitch", f"Tooth pitch must be positive, got {pitch}.",
                ))
            elif not math.isclose(count * pitch, 360.0, abs_tol=1e-6, rel_tol=0):
                errors.append(_error(
                    "tooth_pitch_closure", f"{path}/pitch",
                    f"Tooth count {count:g} × pitch {pitch:g}° must close one revolution, got "
                    f"{count * pitch:g}°.",
                ))
            if tip <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/tip_diameter",
                    f"Tooth tip diameter must be positive, got {tip}.",
                ))
            if corner <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/corner_radius",
                    f"Tooth corner radius must be positive, got {corner}.",
                ))
            elif tip <= 2 * corner:
                errors.append(_error(
                    "invalid_tooth_geometry", path,
                    f"Tip diameter {tip:g} must exceed twice the corner radius {corner:g}.",
                ))
            if not 0 < flank < 90:
                errors.append(_error(
                    "invalid_tooth_geometry", f"{path}/flank_angle_deg",
                    f"Flank angle must be between 0 and 90 degrees, got {flank}.",
                ))
            if values["height"] <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/height",
                    f"Serration envelope height must be positive, got {values['height']}.",
                ))
    elif operation == "thread_cut":
        values = {}
        for key in ("major_diameter", "pilot_diameter", "pitch", "length"):
            values[key] = value(key)
        if all(item is not None for item in values.values()):
            major, pilot = values["major_diameter"], values["pilot_diameter"]
            pitch, length = values["pitch"], values["length"]
            if major <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/major_diameter",
                    f"Major diameter must be positive, got {major}.",
                ))
            if pilot <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/pilot_diameter",
                    f"Pilot diameter must be positive, got {pilot}.",
                ))
            elif pilot >= major:
                errors.append(_error(
                    "invalid_thread_geometry", path,
                    f"Pilot diameter {pilot:g} must be smaller than major diameter {major:g}.",
                ))
            if pitch <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/pitch", f"Thread pitch must be positive, got {pitch}.",
                ))
            if length <= 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/length", f"Cutter length must be positive, got {length}.",
                ))
        validate_placement("Thread cutter requires a three-coordinate origin.", "invalid_thread_geometry")
        for key in ("pilot_start", "pilot_length", "entry_chamfer"):
            if key not in feature:
                continue
            result = value(key, required=False)
            if result is not None and key in ("pilot_length", "entry_chamfer") and result < 0:
                errors.append(_error(
                    "non_positive_dimension", f"{path}/{key}",
                    f"{key} must be non-negative, got {result}.",
                ))
    else:
        errors.append(_error("unsupported_operation", path, f"Unsupported operation {operation!r}."))
    for issue in feature_audit(feature):
        field_path = f"{path}/{issue['field']}"
        if issue["severity"] == "error":
            errors.append(_error(issue["code"], field_path, issue["message"]))
        else:
            warnings.append(_warning(issue["code"], field_path, issue["message"]))
    return dependencies


def check_design(design: dict, markup: dict, *, schema: bool = True) -> dict:
    """Validate structure, provenance, dimension bindings and the feature graph."""
    report = {
        "format": "markcad-design-check",
        "version": 1,
        "ok": False,
        "errors": [],
        "warnings": [],
        "summary": {},
        "backend": capability_manifest(),
    }
    if schema:
        try:
            validate_json(design, "part-design.schema.json")
        except ValidationError as exc:
            report["errors"].append(_error("schema", "", str(exc)))
            return report

    errors = report["errors"]
    warnings = report["warnings"]

    if design.get("format") != "cad-part-design" or design.get("version") != 2:
        errors.append(_error(
            "design_contract", "",
            "Expected a cad-part-design version 2 document.",
        ))
        return report

    if markup.get("format") != "cad-drawing-markup" or markup.get("version") != 1:
        errors.append(_error(
            "markup_contract", "",
            "Expected a cad-drawing-markup version 1 document.",
        ))
        return report

    markup_source = markup.get("source") or {}
    provenance = design["source_provenance"]
    if provenance["drawing"] != markup_source.get("file"):
        errors.append(_error(
            "drawing_mismatch", "source_provenance/drawing",
            f"Design references {provenance['drawing']!r} but markup is {markup_source.get('file')!r}.",
        ))
    if provenance["drawing_sha256"] != markup_source.get("sha256"):
        errors.append(_error(
            "drawing_hash_mismatch", "source_provenance/drawing_sha256",
            "Design and markup disagree on the drawing SHA-256.",
        ))

    markup_dimensions = {}
    for dimension in markup.get("dimensions", []):
        dimension_id = dimension.get("id")
        if dimension_id in markup_dimensions:
            errors.append(_error(
                "duplicate_markup_dimension", "markup/dimensions",
                f"Markup dimension id {dimension_id!r} appears more than once.",
            ))
        markup_dimensions[dimension_id] = dimension

    markup_text_ids = {text.get("id") for text in markup.get("texts", [])}
    for index, waiver in enumerate(design.get("waivers") or []):
        path = f"waivers/{index}"
        source = waiver.get("source")
        if source not in markup_dimensions and source not in markup_text_ids:
            errors.append(_error(
                "unknown_waiver_source", path,
                f"Waiver references missing markup source {source!r}.",
            ))
        elif not str(waiver.get("reason") or "").strip():
            errors.append(_error(
                "waiver_without_reason", path,
                "Waivers must explain why the drawing content is not modeled.",
            ))

    parameters, sources = _resolve_dimensions(design, markup, errors, warnings)

    reference_results = []
    for index, check in enumerate(design.get("reference_checks", [])):
        path = f"reference_checks/{index}"
        source = markup_dimensions.get(check["source_dimension"])
        if source is None:
            errors.append(_error(
                "unknown_reference_dimension", path,
                f"Reference check {check['name']} references missing {check['source_dimension']!r}.",
            ))
            continue
        measured = source["measured_value"]
        if measured.get("unit") != check["unit"]:
            errors.append(_error(
                "unit_mismatch", path,
                f"Reference check {check['name']} expects {check['unit']} but markup has "
                f"{measured.get('unit')}.",
            ))
            continue
        passed = math.isclose(check["nominal"], measured["value"], abs_tol=1e-3, rel_tol=1e-6)
        if not passed:
            errors.append(_error(
                "reference_check_mismatch", path,
                f"Reference check {check['name']} nominal {check['nominal']} differs from "
                f"drawing value {measured['value']}.",
            ))
        try:
            relation = evaluate_expression(check["relation"], parameters)
        except ValidationError as exc:
            errors.append(_error(
                "reference_relation_error", f"{path}/relation", str(exc),
            ))
            relation = None
        if relation is not None and not math.isclose(
            check["nominal"], relation, abs_tol=1e-6, rel_tol=1e-9
        ):
            errors.append(_error(
                "reference_relation_mismatch", f"{path}/relation",
                f"Reference check {check['name']} nominal {check['nominal']} differs from "
                f"relation value {relation} ({check['relation']}).",
            ))
        reference_results.append({
            "name": check["name"],
            "source_dimension": check["source_dimension"],
            "nominal": check["nominal"],
            "measured": measured["value"],
            "unit": check["unit"],
            "relation_value": relation,
            "passed": passed and relation is not None and math.isclose(
                check["nominal"], relation, abs_tol=1e-6, rel_tol=1e-9
            ),
        })

    probe_summary = _validate_probes(design, parameters, errors)

    feature_names: set[str] = set()
    references: dict[str, list[str]] = {}
    for index, feature in enumerate(design["features"]):
        dependencies = _validate_feature(
            index, feature, parameters, feature_names, errors, warnings,
        )
        if dependencies:
            references[feature["name"]] = dependencies
        feature_names.add(feature["name"])

    result = design["result"]
    if result not in feature_names:
        errors.append(_error(
            "unknown_result", "result", f"Result feature {result!r} does not exist.",
        ))
    else:
        referrers = [name for name, deps in references.items() if result in deps]
        if referrers:
            errors.append(_error(
                "result_not_final", "result",
                f"Result feature {result!r} is used by {referrers}; the design has no single final body.",
            ))
        reachable: set[str] = set()
        stack = [result]
        while stack:
            current = stack.pop()
            if current in reachable:
                continue
            reachable.add(current)
            stack.extend(references.get(current, []))
        unused = sorted(name for name in feature_names if name not in reachable)
        if unused:
            warnings.append(_warning(
                "unreachable_features", "features",
                f"Features not contributing to the result: {', '.join(unused)}.",
            ))

    checks = design["checks"]
    hole_parameter = checks.get("side_hole_diameter")
    hole_tools = checks.get("side_hole_tools", [])
    if "side_hole_diameter" in checks or "side_hole_tools" in checks:
        if hole_parameter is None or len(hole_tools) != 2 or hole_tools[0] == hole_tools[1]:
            errors.append(_error(
                "invalid_side_hole_checks", "checks/side_hole_tools",
                "Side-hole checks require a diameter parameter and two distinct cylinder tools.",
            ))
    if hole_parameter is not None and hole_parameter not in design["dimensions"]:
        errors.append(_error(
            "unknown_check_parameter", "checks/side_hole_diameter",
            f"Unknown parameter {hole_parameter!r}.",
        ))
    for tool in hole_tools:
        feature = next((item for item in design["features"] if item["name"] == tool), None)
        if feature is None:
            errors.append(_error(
                "unknown_check_tool", "checks/side_hole_tools",
                f"Side-hole tool {tool!r} does not exist.",
            ))
        elif feature["operation"] != "cylinder":
            errors.append(_error(
                "invalid_check_tool", "checks/side_hole_tools",
                f"Side-hole tool {tool!r} is not a cylinder.",
            ))
    for field, expected in checks["expected"].items():
        if field in _SIDE_HOLE_EXPECTED and not hole_tools:
            errors.append(_error(
                "missing_side_hole_checks", f"checks/expected/{field}",
                f"Measurement {field!r} requires a configured pair of side-hole tools.",
            ))
        if field not in _KNOWN_EXPECTED:
            warnings.append(_warning(
                "unknown_expected_field", f"checks/expected/{field}",
                f"Compiler has no measurement named {field!r}.",
            ))
        if isinstance(expected, bool) or not isinstance(expected, (int, float)) or not math.isfinite(float(expected)):
            errors.append(_error(
                "non_finite_expected", f"checks/expected/{field}",
                f"Expected value for {field!r} must be finite.",
            ))
    for field, tolerance in (checks.get("tolerances") or {}).items():
        if field not in checks["expected"]:
            warnings.append(_warning(
                "unused_tolerance", f"checks/tolerances/{field}",
                f"Tolerance for {field!r} has no matching expected value.",
            ))
        if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or tolerance < 0 or not math.isfinite(float(tolerance)):
            errors.append(_error(
                "invalid_tolerance", f"checks/tolerances/{field}",
                "Tolerances must be finite and non-negative.",
            ))
    if "step_tolerance_mm3" in checks:
        tolerance = checks["step_tolerance_mm3"]
        if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)) or tolerance < 0 or not math.isfinite(float(tolerance)):
            errors.append(_error(
                "invalid_tolerance", "checks/step_tolerance_mm3",
                "STEP tolerance must be finite and non-negative.",
            ))
    for index, recompute in enumerate(checks["recompute"]):
        path = f"checks/recompute/{index}"
        if recompute["parameter"] not in design["dimensions"]:
            errors.append(_error(
                "unknown_recompute_parameter", path,
                f"Unknown recompute parameter {recompute['parameter']!r}.",
            ))
        elif design["dimensions"][recompute["parameter"]]["role"] != "driving":
            errors.append(_error(
                "non_driving_recompute_parameter", path,
                f"{recompute['parameter']!r} is not a driving dimension.",
            ))
        if recompute["assert"] not in _KNOWN_ASSERTS:
            errors.append(_error(
                "unknown_recompute_assert", path,
                f"Unsupported recompute assertion {recompute['assert']!r}.",
            ))
        elif recompute["assert"] == "included_angle_changes" and not hole_tools:
            errors.append(_error(
                "missing_side_hole_checks", path,
                "The included-angle assertion requires a configured pair of side-hole tools.",
            ))
        if recompute["delta"] == 0:
            errors.append(_error(
                "empty_recompute_delta", path, "Recompute delta must be non-zero.",
            ))

    if not design.get("omissions"):
        warnings.append(_warning(
            "no_omissions", "omissions",
            "Design claims no omitted features; confirm the model is complete for its scope.",
        ))

    roles = {role: 0 for role in _ROLES}
    for spec in design["dimensions"].values():
        roles[spec["role"]] = roles.get(spec["role"], 0) + 1

    coverage = build_coverage(design, markup)
    for entry in coverage["dimensions"] + coverage["texts"]:
        if entry["status"] == "unresolved":
            tokens = ", ".join(item["token"] for item in entry["residue"])
            warnings.append(_warning(
                "unresolved_markup_content", f"coverage/{entry['kind']}s/{entry['id']}",
                f"{entry['id']} ({entry['callout']}) has content not represented by the "
                f"design or a waiver: {tokens}.",
            ))
        elif entry["status"] == "used" and entry["id"] in {
            waiver.get("source") for waiver in design.get("waivers") or []
        }:
            warnings.append(_warning(
                "waiver_not_needed", f"coverage/{entry['kind']}s/{entry['id']}",
                f"{entry['id']} is already used by {', '.join(entry['used_by'])}; "
                "remove the waiver.",
            ))
    report["coverage"] = coverage

    report["ok"] = not errors
    report["summary"] = {
        "part": design["part"],
        "drawing": markup_source.get("file"),
        "drawing_sha256": markup_source.get("sha256"),
        "driving_dimensions": roles["driving"],
        "reference_dimensions": roles["reference"],
        "derived_dimensions": roles["derived"],
        "assumption_dimensions": roles["assumption"],
        "reference_checks": len(reference_results),
        "features": len(design["features"]),
        "views": len(markup.get("views", [])),
        "source_dimensions": len(markup_dimensions),
        "probes": probe_summary["point"] + probe_summary["helix"] + probe_summary["tooth"],
        "coverage_unresolved": coverage["summary"]["unresolved"],
    }
    report["reference_checks"] = reference_results
    report["dimension_sources"] = sources
    return report


def format_report(report: dict) -> str:
    lines = []
    for item in report["errors"]:
        lines.append(f"error [{item['code']}] {item['path']}: {item['message']}")
    for item in report["warnings"]:
        lines.append(f"warning [{item['code']}] {item['path']}: {item['message']}")
    summary = report.get("summary") or {}
    if summary:
        lines.append(
            "checked {part}: {driving_dimensions} driving, {derived_dimensions} derived, "
            "{assumption_dimensions} assumption and {reference_dimensions} reference dimensions, "
            "{reference_checks} reference checks, {features} features, {probes} probes, "
            "{views} views".format(**summary)
        )
    return "\n".join(lines)


def ensure_valid(report: dict) -> None:
    if report["ok"]:
        return
    details = "\n".join(
        f"{item['path']}: {item['message']}" for item in report["errors"]
    )
    raise ValidationError(f"Design check failed:\n{details}")
