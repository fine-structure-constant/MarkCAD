"""Load and validate 3D part-design markup against 2D drawing markup."""

from __future__ import annotations

import ast
import math
from pathlib import Path
from typing import Any

from .errors import ValidationError
from .jsonio import read_json, validate_json

_NAME_PATTERN = None  # kept implicit; schema enforces feature names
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
_KNOWN_EXPECTED = {
    "body_diameter_mm",
    "overall_height_mm",
    "side_hole_diameter_mm",
    "side_hole_count",
    "axes_included_angle_deg",
    "axes_intersection_z_mm",
    "volume_mm3",
}
_KNOWN_ASSERTS = {"volume_decreases", "included_angle_changes"}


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


def freecad_expression(value: str | int | float, parameter_names: set[str]) -> str:
    """Qualify parameter names for FreeCAD expressions: Name -> Parameters.Name."""
    tree = ast.parse(str(value), mode="eval")
    _validate_expression_tree(tree, set(parameter_names), value)

    class Qualifier(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.AST:
            return ast.copy_location(
                ast.Name(id=f"Parameters.{node.id}", ctx=node.ctx),
                node,
            )

    return ast.unparse(Qualifier().visit(tree))


def load_design(path: Path | str) -> dict:
    return read_json(path)


def _error(code: str, path: str, message: str) -> dict:
    return {"code": code, "path": path, "message": message}


def _warning(code: str, path: str, message: str) -> dict:
    return {"code": code, "path": path, "message": message}


def check_design(design: dict, markup: dict, *, schema: bool = True) -> dict:
    """Validate structure, provenance, dimension bindings and the feature graph."""
    report = {
        "format": "markcad-design-check",
        "version": 1,
        "ok": False,
        "errors": [],
        "warnings": [],
        "summary": {},
    }
    if schema:
        try:
            validate_json(design, "part-design.schema.json")
        except ValidationError as exc:
            report["errors"].append(_error("schema", "", str(exc)))
            return report

    errors = report["errors"]
    warnings = report["warnings"]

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

    parameters: dict[str, float] = {}
    source_views = {
        dimension["id"]: set(dimension.get("views") or [])
        for dimension in markup.get("dimensions", [])
    }
    for name, spec in design["dimensions"].items():
        path = f"dimensions/{name}"
        if not name.isidentifier() or name == "Parameters":
            errors.append(_error(
                "invalid_parameter_name", path,
                "Parameter names must be identifiers and cannot be 'Parameters'.",
            ))
            continue
        source_id = spec["source_dimension"]
        source = markup_dimensions.get(source_id)
        if source is None:
            errors.append(_error(
                "unknown_source_dimension", path,
                f"Dimension {name} references missing markup dimension {source_id!r}.",
            ))
            continue
        measured = source["measured_value"]
        if measured.get("unit") != spec["unit"]:
            errors.append(_error(
                "unit_mismatch", path,
                f"Dimension {name} expects {spec['unit']} but markup has {measured.get('unit')}.",
            ))
            continue
        if not math.isclose(spec["nominal"], measured["value"], abs_tol=1e-3, rel_tol=1e-6):
            errors.append(_error(
                "dimension_value_mismatch", path,
                f"Dimension {name} nominal {spec['nominal']} differs from drawing value "
                f"{measured['value']} ({source_id}).",
            ))
        if spec["role"] == "driving" and source.get("normalized", {}).get("reference"):
            warnings.append(_warning(
                "reference_dimension_driving", path,
                f"Dimension {name} uses the reference dimension {source_id} as a driving parameter.",
            ))
        if not source_views.get(source_id):
            warnings.append(_warning(
                "dimension_without_view", path,
                f"Dimension {name} ({source_id}) has no configured view attribution.",
            ))
        parameters[name] = float(spec["nominal"])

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
        reference_results.append({
            "name": check["name"],
            "source_dimension": check["source_dimension"],
            "nominal": check["nominal"],
            "measured": measured["value"],
            "unit": check["unit"],
            "passed": passed,
        })

    feature_names: set[str] = set()
    feature_index: dict[str, int] = {}
    references: dict[str, list[str]] = {}
    for index, feature in enumerate(design["features"]):
        path = f"features/{index}/{feature['name']}"
        name = feature["name"]
        if name in feature_names:
            errors.append(_error(
                "duplicate_feature", path, f"Feature name {name!r} appears more than once.",
            ))
            continue
        if name == "Parameters":
            errors.append(_error(
                "reserved_feature_name", path, "Feature name 'Parameters' is reserved.",
            ))
        operation = feature["operation"]
        if operation == "cylinder":
            for key in ("diameter", "height"):
                if key not in feature:
                    errors.append(_error(
                        "missing_feature_field", path, f"Cylinder feature requires {key!r}.",
                    ))
                    continue
                try:
                    evaluated = evaluate_expression(feature[key], parameters)
                except ValidationError as exc:
                    errors.append(_error("expression_error", f"{path}/{key}", str(exc)))
                    continue
                if evaluated <= 0:
                    errors.append(_error(
                        "non_positive_dimension", f"{path}/{key}",
                        f"{key} must be positive, got {evaluated}.",
                    ))
            for key in ("z", "rotation_y"):
                if key in feature:
                    try:
                        evaluate_expression(feature[key], parameters)
                    except ValidationError as exc:
                        errors.append(_error("expression_error", f"{path}/{key}", str(exc)))
            if "base" in feature or "tool" in feature:
                warnings.append(_warning(
                    "unused_cylinder_field", path,
                    "Cylinder feature declares base/tool, which the backend ignores.",
                ))
        elif operation in ("fuse", "cut"):
            dependencies = []
            for key in ("base", "tool"):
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
            references[name] = dependencies
        feature_names.add(name)
        feature_index[name] = index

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
    if checks["side_hole_diameter"] not in design["dimensions"]:
        errors.append(_error(
            "unknown_check_parameter", "checks/side_hole_diameter",
            f"Unknown parameter {checks['side_hole_diameter']!r}.",
        ))
    for tool in checks["side_hole_tools"]:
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
        if field not in _KNOWN_EXPECTED:
            warnings.append(_warning(
                "unknown_expected_field", f"checks/expected/{field}",
                f"Compiler has no measurement named {field!r}.",
            ))
        if not math.isfinite(float(expected)):
            errors.append(_error(
                "non_finite_expected", f"checks/expected/{field}",
                f"Expected value for {field!r} must be finite.",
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
        if recompute["delta"] == 0:
            errors.append(_error(
                "empty_recompute_delta", path, "Recompute delta must be non-zero.",
            ))

    if not design.get("omissions"):
        warnings.append(_warning(
            "no_omissions", "omissions",
            "Design claims no omitted features; confirm the model is complete for its scope.",
        ))

    report["ok"] = not errors
    report["summary"] = {
        "part": design["part"],
        "drawing": markup_source.get("file"),
        "drawing_sha256": markup_source.get("sha256"),
        "driving_dimensions": len(design["dimensions"]),
        "reference_checks": len(reference_results),
        "features": len(design["features"]),
        "views": len(markup.get("views", [])),
        "source_dimensions": len(markup_dimensions),
    }
    report["reference_checks"] = reference_results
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
            "checked {part}: {driving_dimensions} driving dimensions, "
            "{reference_checks} reference checks, {features} features, {views} views".format(**summary)
        )
    return "\n".join(lines)


def ensure_valid(report: dict) -> None:
    if report["ok"]:
        return
    details = "\n".join(
        f"{item['path']}: {item['message']}" for item in report["errors"]
    )
    raise ValidationError(f"Design check failed:\n{details}")