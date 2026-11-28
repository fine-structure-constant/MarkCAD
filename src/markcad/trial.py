"""Run one pre-registered sample trial and attribute the first failing stage."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable

from .coverage import build_coverage
from .design import check_design
from .drawing.markup import build_markup, load_views_profile
from .errors import MarkcadError, TrialError
from .jsonio import read_json, sha256_file, validate_json, write_json

STAGES = ("extraction", "reading", "design", "compilation")
_KINDS = {
    "evidence", "markup", "coverage", "design", "feature",
    "measurement", "probe", "step",
}
_COMPILATION_KINDS = {"measurement", "probe", "step"}


def _resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (base / path)


def _lookup(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise KeyError(path)
    return current


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return float(value)


def _compare(actual: Any, expected: Any, tolerance: float | None) -> bool:
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual is expected
    expected_number = _as_number(expected)
    actual_number = _as_number(actual)
    if expected_number is not None and actual_number is not None:
        return math.isclose(actual_number, expected_number, abs_tol=tolerance or 0.0, rel_tol=0.0)
    return actual == expected


def _markup_actual(item: dict, field: str) -> Any:
    measured = item.get("measured_value") or {}
    normalized = item.get("normalized") or {}
    thread = normalized.get("thread") or {}
    fields = {
        "value": measured.get("value"),
        "unit": measured.get("unit"),
        "quantity": normalized.get("quantity"),
        "kind": normalized.get("kind"),
        "callout": item.get("drawing_callout"),
        "reference": normalized.get("reference"),
        "thread_designation": thread.get("designation"),
        "thread_pitch": thread.get("pitch_mm"),
        "tolerance_upper": (normalized.get("tolerance") or {}).get("upper"),
        "tolerance_lower": (normalized.get("tolerance") or {}).get("lower"),
        "residue_count": len(item.get("residue") or []),
    }
    if field not in fields:
        raise TrialError(f"Unsupported markup field {field!r}.")
    return fields[field]


def _evaluate(item: dict, context: dict) -> dict:
    kind = item["kind"]
    field = item.get("field")
    tolerance = item.get("tolerance")
    actual: Any = None
    message = None
    try:
        if kind == "evidence":
            evidence = context.get("evidence")
            if evidence is None:
                raise TrialError("Evidence is unavailable.")
            if not field:
                raise TrialError("Evidence assertions require a dotted field path.")
            actual = _lookup(evidence, field)
        elif kind == "markup":
            source = (context.get("markup") or {}).get("by_id", {}).get(item.get("source"))
            if source is None:
                raise TrialError(f"Markup source {item.get('source')!r} was not found.")
            actual = _markup_actual(source, field or "value")
        elif kind == "coverage":
            coverage = context.get("coverage")
            if coverage is None:
                raise TrialError("Coverage is unavailable.")
            entries = {
                entry["id"]: entry
                for entry in coverage["dimensions"] + coverage["texts"]
            }
            entry = entries.get(item.get("source"))
            if entry is None:
                raise TrialError(f"Coverage source {item.get('source')!r} was not found.")
            actual = entry["status"]
        elif kind == "design":
            design = context.get("design")
            if design is None:
                raise TrialError("Design is unavailable.")
            dimension = (design.get("dimensions") or {}).get(item.get("dimension"))
            if dimension is None:
                raise TrialError(f"Design dimension {item.get('dimension')!r} was not found.")
            actual = dimension.get(field or "nominal")
        elif kind == "feature":
            design = context.get("design")
            if design is None:
                raise TrialError("Design is unavailable.")
            names = {feature.get("name") for feature in design.get("features") or []}
            actual = "present" if item.get("feature") in names else "absent"
        elif kind == "measurement":
            report = context.get("validation")
            if report is None:
                raise TrialError("Validation report is unavailable.")
            actual = (report.get("measurements") or {}).get(item.get("measurement"))
        elif kind == "probe":
            report = context.get("validation")
            if report is None:
                raise TrialError("Validation report is unavailable.")
            actual = (report.get("detail_probes") or {}).get(item.get("probe"))
        elif kind == "step":
            report = context.get("validation")
            if report is None:
                raise TrialError("Validation report is unavailable.")
            actual = (report.get("step_reopen") or {}).get(item.get("measurement"))
        else:
            raise TrialError(f"Unsupported acceptance kind {kind!r}.")
    except TrialError as exc:
        return {
            "name": item["name"], "stage": item["stage"], "kind": kind,
            "expected": item.get("expect"), "actual": None, "ok": False,
            "message": str(exc),
        }
    except KeyError:
        message = f"Path {field!r} was not found."
    return {
        "name": item["name"], "stage": item["stage"], "kind": kind,
        "expected": item.get("expect"), "actual": actual,
        "tolerance": tolerance,
        "ok": message is None and _compare(actual, item.get("expect"), tolerance),
        **({"message": message} if message else {}),
    }


def _stage(status: str, checks: list[dict] | None = None, errors: list[str] | None = None) -> dict:
    return {"status": status, "checks": checks or [], "errors": errors or []}


def _fail(stage: dict, message: str) -> None:
    stage["errors"].append(message)
    stage["status"] = "failed"


def _finish(stage: dict) -> None:
    if stage["status"] == "skipped":
        return
    if stage["errors"] or any(not check["ok"] for check in stage["checks"]):
        stage["status"] = "failed"
    else:
        stage["status"] = "passed"


def run_trial(
    manifest_path: Path | str,
    *,
    output_dir: Path | str | None = None,
    build: bool = False,
    build_runner: Callable[[Path, Path, Path], dict] | None = None,
) -> dict:
    """Execute a trial manifest and return a stage-attributed report."""
    manifest_path = Path(manifest_path).resolve()
    manifest = read_json(manifest_path)
    validate_json(manifest, "trial-manifest.schema.json")
    base = manifest_path.parent
    output = Path(output_dir).resolve() if output_dir else base / "trial-output"

    acceptance = manifest["acceptance"]
    for item in acceptance:
        if item["kind"] not in _KINDS:
            raise TrialError(f"Unsupported acceptance kind {item['kind']!r}.")
        if item["stage"] == "compilation" and item["kind"] not in _COMPILATION_KINDS:
            raise TrialError(
                f"Compilation assertion {item['name']!r} must use measurement, probe or step."
            )

    paths = {
        name: _resolve(base, manifest[name])
        for name in ("evidence", "views", "design")
    }
    drawing = _resolve(base, manifest["drawing"]) if manifest.get("drawing") else None
    stages = {stage: _stage("pending") for stage in STAGES}
    context: dict[str, Any] = {"markup": None, "design": None, "coverage": None,
                               "validation": None, "evidence": None}

    def run_stage(stage: str, payload) -> bool:
        try:
            payload()
        except (MarkcadError, KeyError, ValueError, OSError) as exc:
            _fail(stages[stage], str(exc))
        _finish(stages[stage])
        return stages[stage]["status"] != "failed"

    def extraction() -> None:
        stage = stages["extraction"]
        if not paths["evidence"].is_file():
            _fail(stage, f"Evidence not found: {paths['evidence']}")
            return
        context["evidence"] = read_json(paths["evidence"])
        expected_hash = (context["evidence"].get("source") or {}).get("sha256")
        if drawing is not None:
            if not drawing.is_file():
                _fail(stage, f"Drawing not found: {drawing}")
                return
            if expected_hash != sha256_file(drawing):
                _fail(stage, f"Drawing SHA-256 does not match the evidence: {drawing}")
                return
        stage["checks"] = [
            _evaluate(item, context) for item in acceptance if item["stage"] == "extraction"
        ]

    def reading() -> None:
        stage = stages["reading"]
        if not paths["views"].is_file():
            _fail(stage, f"Views profile not found: {paths['views']}")
            return
        markup = build_markup(context["evidence"], load_views_profile(paths["views"]))
        context["markup"] = {
            "document": markup,
            "by_id": {item["id"]: item for item in markup["dimensions"]}
                     | {item["id"]: item for item in markup["texts"]},
        }
        for diagnostic in markup.get("diagnostics") or []:
            if diagnostic.get("severity") == "error":
                stage["errors"].append(diagnostic.get("message", "Markup error."))
        if paths["design"].is_file():
            context["design"] = read_json(paths["design"])
            context["coverage"] = build_coverage(context["design"], markup)
            for entry in context["coverage"]["dimensions"] + context["coverage"]["texts"]:
                if entry["status"] == "unresolved":
                    stage["errors"].append(
                        f"Unresolved markup content {entry['id']} "
                        f"({entry['callout']}): "
                        + ", ".join(item["token"] for item in entry["residue"])
                    )
        stage["checks"] = [
            _evaluate(item, context) for item in acceptance if item["stage"] == "reading"
        ]

    def design_stage() -> None:
        stage = stages["design"]
        if context["markup"] is None or context["design"] is None:
            _fail(stage, "Markup or design is unavailable.")
            return
        report = check_design(context["design"], context["markup"]["document"])
        context["check"] = report
        context["coverage"] = report["coverage"]
        if not report["ok"]:
            for error in report["errors"]:
                stage["errors"].append(f"{error['path']}: {error['message']}")
        stage["checks"] = [
            _evaluate(item, context) for item in acceptance if item["stage"] == "design"
        ]

    def compilation() -> None:
        stage = stages["compilation"]
        if not build:
            stage["status"] = "skipped"
            return
        if build_runner is None:
            _fail(stage, "Build requested but no build runner is configured.")
            return
        output.mkdir(parents=True, exist_ok=True)
        markup_path = output / "markup.json"
        write_json(markup_path, context["markup"]["document"])
        report = build_runner(paths["design"], markup_path, output)
        context["validation"] = report
        if not report.get("ok", False):
            _fail(stage, "Validation report is not ok.")
        stage["checks"] = [
            _evaluate(item, context) for item in acceptance if item["stage"] == "compilation"
        ]

    if not run_stage("extraction", extraction):
        for stage in ("reading", "design", "compilation"):
            stages[stage] = _stage("skipped")
    elif not run_stage("reading", reading):
        for stage in ("design", "compilation"):
            stages[stage] = _stage("skipped")
    else:
        run_stage("design", design_stage)
        if stages["design"]["status"] == "failed":
            stages["compilation"] = _stage("skipped")
        else:
            run_stage("compilation", compilation)

    first_failure = next(
        (stage for stage in STAGES if stages[stage]["status"] == "failed"), None
    )
    checks = [check for stage in STAGES for check in stages[stage]["checks"]]
    return {
        "format": "markcad-trial-report",
        "version": 1,
        "sample": manifest["sample"],
        "manifest": str(manifest_path),
        "ok": first_failure is None,
        "first_failure_stage": first_failure,
        "stages": stages,
        "inputs": {name: str(path) for name, path in paths.items()}
                  | ({"drawing": str(drawing)} if drawing else {}),
        "summary": {
            "checks": len(checks),
            "failed_checks": sum(1 for check in checks if not check["ok"]),
            "stages_failed": sum(
                1 for stage in STAGES if stages[stage]["status"] == "failed"
            ),
        },
    }