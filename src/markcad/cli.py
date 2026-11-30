"""Command-line interface for the MarkCAD pipeline."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from . import __version__
from .design import check_design, format_report
from .drawing.evidence import extract_drawing, load_evidence
from .drawing.markup import build_markup, load_views_profile
from .drawing.views import infer_views
from .errors import ArchiveError, CompileError, ConfigError, MarkcadError
from .jsonio import read_json, sha256_file, validate_json, write_json
from .trial import run_trial
from .work import WorkOrder

CASE_RELATIVE = Path("archive") / "fh8277-01"


def _repo_root(start: Path | None = None) -> Path:
    start = (start or Path.cwd()).resolve()
    candidates = [start, *start.parents, Path(__file__).resolve().parents[2]]
    for candidate in candidates:
        if (candidate / "pyproject.toml").is_file():
            return candidate
    raise ConfigError("Could not locate the MarkCAD repository root (pyproject.toml).")


def _default_manifest() -> Path:
    manifest = _repo_root() / CASE_RELATIVE / "档案清单.json"
    if not manifest.is_file():
        raise ArchiveError(f"Archive manifest not found: {manifest}")
    return manifest


def _load_config(path: Path | None) -> dict:
    if path is None:
        configured = os.environ.get("MARKCAD_CONFIG")
        path = Path(configured) if configured else Path("config.json")
        if not path.is_file():
            return {}
    if not path.is_file():
        raise ConfigError(f"Configuration file not found: {path}")
    content = read_json(path)
    if not isinstance(content, dict):
        raise ConfigError("Configuration must be a JSON object.")
    return content


def _path_from_config(
    config: dict, key: str, override: str | None, label: str, option: str | None = None
) -> Path:
    value = override or config.get(key)
    if not value:
        flag = option or "--" + key.replace("_", "-")
        raise ConfigError(
            f"No {label} configured; pass {flag} or add {key!r} to config.json."
        )
    path = Path(value)
    if not path.is_file():
        raise ConfigError(f"{label} not found: {path}")
    return path


def verify_archive(manifest_path: Path) -> dict:
    manifest = read_json(manifest_path)
    case_dir = manifest_path.parent
    entries = manifest.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ArchiveError("The archive manifest has no entries.")
    actual = []
    for path in sorted(case_dir.rglob("*")):
        if path.is_file():
            actual.append({
                "path": path,
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            })
    by_hash: dict[str, list[dict]] = {}
    by_name: dict[str, list[dict]] = {}
    for item in actual:
        by_hash.setdefault(item["sha256"], []).append(item)
        by_name.setdefault(item["path"].name, []).append(item)
    errors = []
    warnings = []
    verified = []
    matched_by_hash = 0
    for index, entry in enumerate(entries):
        stored = entry.get("path", "")
        expected_hash = entry.get("sha256")
        expected_bytes = entry.get("bytes")
        if not expected_hash or expected_bytes is None:
            errors.append(f"entry {index}: manifest entry is missing bytes/sha256")
            continue
        direct = case_dir / stored
        candidates = []
        if direct.is_file() and sha256_file(direct) == expected_hash:
            candidates = [next(item for item in actual if item["path"] == direct)]
        else:
            name_matches = [
                item for item in by_name.get(Path(stored).name, [])
                if item["sha256"] == expected_hash and item["bytes"] == expected_bytes
            ]
            candidates = name_matches or [
                item for item in by_hash.get(expected_hash, [])
                if item["bytes"] == expected_bytes
            ]
        if not candidates:
            errors.append(f"entry {index}: no archived file matches {stored!r} ({expected_hash[:12]})")
            continue
        match = candidates[0]
        if match["bytes"] != expected_bytes:
            errors.append(f"entry {index}: size mismatch for {stored!r}")
            continue
        if match["path"] != direct:
            matched_by_hash += 1
            warnings.append(
                f"entry {index}: stored path is legacy-encoded; matched by SHA-256 to "
                f"{match['path'].relative_to(case_dir)}"
            )
        verified.append({
            "stored_path": stored,
            "path": str(match["path"].relative_to(case_dir)),
            "bytes": match["bytes"],
            "sha256": expected_hash,
            "role": entry.get("role"),
        })
    return {
        "ok": not errors,
        "manifest": str(manifest_path),
        "manifest_sha256": sha256_file(manifest_path),
        "case": manifest.get("case"),
        "entries": len(entries),
        "verified": len(verified),
        "matched_by_hash": matched_by_hash,
        "errors": errors,
        "warnings": warnings,
        "files": verified,
    }


def _print_archive(result: dict) -> None:
    print(
        f"archive {result['case']}: {result['verified']}/{result['entries']} entries verified"
    )
    for warning in result["warnings"]:
        print(f"warning: {warning}")
    for error in result["errors"]:
        print(f"error: {error}")
    print(f"manifest sha256: {result['manifest_sha256']}")


def command_extract(args) -> int:
    config = _load_config(args.config)
    console = _path_from_config(
        config, "autocad_console", args.console, "AutoCAD console", "--console"
    )
    drawing = args.drawing.resolve()
    if not drawing.is_file():
        raise ConfigError(f"Drawing not found: {drawing}")
    language = args.language or config.get("autocad_language", "zh-CN")
    print(f"extracting {drawing.name} with {console.name}")
    evidence = extract_drawing(drawing, console, language, encoding=args.encoding)
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence_path = output_dir / f"{drawing.stem}.evidence.json"
    write_json(evidence_path, evidence)
    print(
        f"wrote {evidence_path} ({len(evidence['entities'])} records, "
        f"{evidence['source']['encoding']})"
    )
    for diagnostic in evidence.get("diagnostics", []):
        print(f"{diagnostic['severity']}: {diagnostic['message']}")
    profile = None
    if args.auto_views:
        profile = infer_views(evidence)
        profile_path = output_dir / f"{drawing.stem}.views.json"
        write_json(profile_path, profile)
        print(f"wrote {profile_path} ({len(profile['views'])} inferred views)")
    elif args.views:
        profile = load_views_profile(args.views)
    if profile is not None:
        markup = build_markup(evidence, profile)
        markup_path = output_dir / f"{drawing.stem}.drawing.json"
        write_json(markup_path, markup)
        print(
            f"wrote {markup_path} ({len(markup['dimensions'])} dimensions, "
            f"{len(markup['views'])} views)"
        )
        if args.auto_views:
            for diagnostic in markup["diagnostics"]:
                if diagnostic["severity"] != "info":
                    print(f"{diagnostic['severity']}: {diagnostic['message']}")
    return 0


def command_views(args) -> int:
    profile = infer_views(load_evidence(args.evidence))
    write_json(args.output, profile)
    print(f"wrote {args.output} ({len(profile['views'])} inferred views)")
    for diagnostic in profile["diagnostics"]:
        print(f"{diagnostic['severity']}: {diagnostic['message']}")
    return 0


def command_markup(args) -> int:
    evidence = load_evidence(args.evidence)
    profile = load_views_profile(args.views) if args.views else None
    markup = build_markup(evidence, profile)
    write_json(args.output, markup)
    warnings = [item for item in markup["diagnostics"] if item["severity"] != "info"]
    print(
        f"wrote {args.output}: {len(markup['dimensions'])} dimensions, "
        f"{len(markup['texts'])} texts, {len(markup['views'])} views, "
        f"{len(warnings)} warnings"
    )
    for diagnostic in warnings:
        print(f"{diagnostic['severity']}: {diagnostic['message']}")
    return 0


def command_check(args) -> int:
    design = read_json(args.design)
    markup = read_json(args.markup)
    report = check_design(design, markup)
    if args.report:
        write_json(args.report, report)
        print(f"wrote {args.report}")
    text = format_report(report)
    if text:
        print(text)
    if not report["ok"]:
        return 1
    print("design check passed")
    return 0


def build_design(
    design_path: Path,
    markup_path: Path,
    *,
    config: dict,
    freecad_python: str | None = None,
    output: Path | None = None,
    headless: bool = False,
    screenshot: Path | None = None,
    timeout: int = 1800,
) -> tuple[dict, list[Path]]:
    """Compile a design and move the artifacts into ``output``."""
    executable = _path_from_config(
        config, "freecad_python", freecad_python, "FreeCAD Python"
    )
    design_path = design_path.resolve()
    markup_path = markup_path.resolve()
    for path in (design_path, markup_path):
        if not path.is_file():
            raise ConfigError(f"Input not found: {path}")
    if screenshot and headless:
        raise ConfigError("--screenshot requires the GUI; do not combine it with --headless.")
    output = (output or Path("build") / design_path.stem).resolve()
    output.mkdir(parents=True, exist_ok=True)
    source_root = Path(__file__).resolve().parents[1]
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(source_root), environment.get("PYTHONPATH")) if item
    )
    print(f"building {design_path.name} with {executable} (this may take several minutes)")
    with tempfile.TemporaryDirectory(prefix=".markcad-build-", dir=output) as scratch:
        scratch = Path(scratch)
        report_path = scratch / "validation.json"
        command = [
            str(executable), "-m", "markcad.backends.freecad",
            "--design", str(design_path),
            "--markup", str(markup_path),
            "--output", str(scratch),
            "--report", str(report_path),
        ]
        if headless:
            command.append("--headless")
        if screenshot:
            command.extend(["--screenshot", str(screenshot.resolve())])
        try:
            run = subprocess.run(
                command, env=environment, cwd=str(output),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise CompileError(
                f"FreeCAD backend exceeded the {timeout}s timeout. "
                "Use --timeout with a larger value for detailed models."
            ) from exc
        log = run.stdout.decode("utf-8", errors="replace")
        if run.returncode:
            raise CompileError(
                f"FreeCAD backend failed with exit code {run.returncode}.\n{log[-4000:]}"
            )
        if not report_path.is_file():
            raise CompileError(f"FreeCAD backend wrote no report.\n{log[-4000:]}")
        report = read_json(report_path)
        validate_json(report, "validation-report.schema.json")
        moved = []
        for artifact in (scratch / (report["part"] + ".FCStd"),
                         scratch / (report["part"] + ".step")):
            if not artifact.is_file():
                raise CompileError(f"Missing build artifact: {artifact.name}")
            destination = output / artifact.name
            artifact.replace(destination)
            moved.append(destination)
        validation_path = output / (report["part"] + ".validation.json")
        report_path.replace(validation_path)
        moved.append(validation_path)
    return report, moved


def command_build(args) -> int:
    config = _load_config(args.config)
    output = args.output.resolve() if args.output else None
    report, moved = build_design(
        args.design,
        args.markup,
        config=config,
        freecad_python=args.freecad_python,
        output=output,
        headless=args.headless,
        screenshot=args.screenshot,
        timeout=args.timeout,
    )
    measurements = report["measurements"]
    print(
        f"built {report['part']}: Ø{measurements['body_diameter_mm']:.3f} × "
        f"{measurements['overall_height_mm']:.3f} mm, "
        f"volume {measurements['volume_mm3']:.2f} mm³"
    )
    if "side_hole_count" in measurements:
        print(
            f"side holes: {measurements['side_hole_count']}×"
            f"Ø{measurements['side_hole_diameter_mm']:.2f} at "
            f"{measurements['axes_included_angle_deg']:.3f}°, "
            f"axes at Z={measurements['axes_intersection_z_mm']:.3f} mm"
        )
    for check in report["recompute"]:
        print(
            f"recompute {check['parameter']} +{check['delta']}: {check['assert']} "
            f"({check['before']:.4f} -> {check['after']:.4f})"
        )
    for path in moved:
        print(f"wrote {path}")
    return 0


def command_trial(args) -> int:
    output_dir = args.output_dir.resolve()
    extract_runner = None
    build_runner = None
    config = _load_config(args.config) if args.extract or args.build else {}
    if args.extract:
        def extract_runner(drawing: Path) -> dict:
            console = _path_from_config(config, "autocad_console", None, "AutoCAD console")
            language = config.get("autocad_language", "zh-CN")
            return extract_drawing(drawing, console, language)

    if args.build:
        def build_runner(design_path: Path, markup_path: Path, output: Path) -> dict:
            report, _moved = build_design(
                design_path,
                markup_path,
                config=config,
                freecad_python=args.freecad_python,
                output=output,
                headless=not args.gui,
                timeout=args.timeout,
            )
            return report

    result = run_trial(
        args.manifest,
        output_dir=output_dir,
        build=args.build,
        extract_runner=extract_runner,
        build_runner=build_runner,
    )
    report_path = (args.report or (output_dir / "trial.json")).resolve()
    write_json(report_path, result)
    state = "passed" if result["ok"] else f"failed at {result['first_failure_stage']}"
    print(
        f"trial {result['sample']}: {state} "
        f"({result['summary']['checks']} checks, "
        f"{result['summary']['failed_checks']} failed)"
    )
    for name, stage in result["stages"].items():
        print(f"{name}: {stage['status']}")
        for error in stage["errors"]:
            print(f"  error: {error}")
        for check in stage["checks"]:
            if not check["ok"]:
                print(
                    f"  failed: {check['name']}: expected {check['expected']!r}, "
                    f"got {check['actual']!r}"
                )
    print(f"wrote {report_path}")
    return 0 if result["ok"] else 1


def command_work(args) -> int:
    work = WorkOrder(args.plan, args.markup, args.state_dir)
    if args.work_action in ("lint", "accept"):
        try:
            fragment = read_json(args.fragment)
        except (OSError, ValueError) as exc:
            raise ConfigError(f"Cannot read stage fragment {args.fragment}: {exc}") from exc
    if args.work_action == "next":
        report = work.next(args.stage)
    elif args.work_action == "lint":
        report = work.lint(fragment)
    else:
        def compiler(design, markup, output):
            return build_design(
                design, markup, config=_load_config(args.config),
                freecad_python=args.freecad_python, output=output,
                headless=not args.gui, timeout=args.timeout,
            )

        if args.work_action == "accept":
            report = work.accept(fragment, compiler)
        else:
            report = work.finish(compiler)
    if args.report:
        write_json(args.report, report)
    visible = report
    if args.work_action == "lint":
        visible = {key: report[key] for key in ("stage", "ok", "errors", "summary")}
        visible["warnings"] = [warning for warning in report["warnings"]
                               if warning["code"] != "unresolved_markup_content"]
        if args.report:
            visible["report"] = str(args.report)
    print(json.dumps(visible, ensure_ascii=False, indent=2))
    return 0 if report.get("ok", True) else 1


def command_archive_check(args) -> int:
    manifest = args.manifest.resolve() if args.manifest else _default_manifest()
    result = verify_archive(manifest)
    _print_archive(result)
    return 0 if result["ok"] else 1


def command_doctor(args) -> int:
    config = _load_config(args.config)
    print(f"markcad {__version__} on Python {sys.version.split()[0]}")
    print(f"repository root: {_repo_root()}")
    status = 0
    for key, label in (("freecad_python", "FreeCAD Python"), ("autocad_console", "AutoCAD console")):
        value = config.get(key)
        if not value:
            print(f"warning: {label} is not configured")
            continue
        path = Path(value)
        if not path.is_file():
            print(f"error: {label} not found: {path}")
            status = 1
        else:
            print(f"{label}: {path}")
    freecad = config.get("freecad_python")
    if freecad and Path(freecad).is_file():
        try:
            probe = subprocess.run(
                [freecad, "-c", "import FreeCAD, Part; print('.'.join(FreeCAD.Version()[:3]))"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
            )
            version = probe.stdout.decode("utf-8", errors="replace").strip().splitlines()
            if probe.returncode == 0 and version:
                print(f"FreeCAD version: {version[-1]}")
            else:
                print(f"error: FreeCAD Python probe failed: {version[-1] if version else probe.returncode}")
                status = 1
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"error: FreeCAD Python probe failed: {exc}")
            status = 1
    try:
        archive = verify_archive(_default_manifest())
        _print_archive(archive)
        if not archive["ok"]:
            status = 1
    except MarkcadError as exc:
        print(f"warning: archive check unavailable: {exc}")
    return status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="markcad", description="Traceable drawing markup to CAD reconstruction."
    )
    parser.add_argument("--version", action="version", version=f"markcad {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    extract = subparsers.add_parser("extract", help="Read a DWG through the AutoCAD console.")
    extract.add_argument("drawing", type=Path)
    extract.add_argument("--config", type=Path)
    extract.add_argument("--console", help="Override the AutoCAD console executable.")
    extract.add_argument("--language", help="AutoCAD console language, default zh-CN.")
    extract.add_argument("--encoding", help="Force the record-file encoding instead of DWGCODEPAGE.")
    extract_views = extract.add_mutually_exclusive_group()
    extract_views.add_argument("--views", type=Path, help="Also build markup with this views profile.")
    extract_views.add_argument("--auto-views", action="store_true",
                               help="Infer a views profile and use it to build markup.")
    extract.add_argument("--output-dir", required=True, type=Path)
    extract.set_defaults(handler=command_extract)

    views = subparsers.add_parser("views", help="Infer a views profile from drawing evidence.")
    views.add_argument("evidence", type=Path)
    views.add_argument("--output", required=True, type=Path)
    views.set_defaults(handler=command_views)

    markup = subparsers.add_parser("markup", help="Normalize evidence into drawing markup.")
    markup.add_argument("evidence", type=Path)
    markup.add_argument("--views", type=Path)
    markup.add_argument("--output", required=True, type=Path)
    markup.set_defaults(handler=command_markup)

    check = subparsers.add_parser("check", help="Validate a design against drawing markup.")
    check.add_argument("design", type=Path)
    check.add_argument("--markup", required=True, type=Path)
    check.add_argument("--report", type=Path, help="Write the machine-readable check report.")
    check.set_defaults(handler=command_check)

    build = subparsers.add_parser("build", help="Compile a design through FreeCAD.")
    build.add_argument("design", type=Path)
    build.add_argument("--markup", required=True, type=Path)
    build.add_argument("--config", type=Path)
    build.add_argument("--freecad-python", help="Override the FreeCAD Python executable.")
    build.add_argument("--output", type=Path, help="Artifact directory, default build/<design>.")
    build.add_argument("--headless", action="store_true",
                       help="Skip GUI visibility state, for CI or machines without Qt.")
    build.add_argument("--screenshot", type=Path)
    build.add_argument("--timeout", type=int, default=1800)
    build.set_defaults(handler=command_build)

    trial = subparsers.add_parser(
        "trial", help="Run a pre-registered single-sample trial."
    )
    trial.add_argument("manifest", type=Path)
    trial.add_argument("--output-dir", type=Path, default=Path("build") / "trial")
    trial.add_argument("--report", type=Path,
                       help="Trial report path, default <output-dir>/trial.json.")
    trial.add_argument("--config", type=Path)
    trial.add_argument("--freecad-python", help="Override the FreeCAD Python executable.")
    trial.add_argument("--extract", action="store_true",
                       help="Read the manifest DWG through AutoCAD instead of using saved evidence.")
    trial.add_argument("--build", action="store_true",
                       help="Compile with FreeCAD and evaluate compilation assertions.")
    trial.add_argument("--gui", action="store_true",
                       help="Use the FreeCAD GUI for build and native visibility verification.")
    trial.add_argument("--timeout", type=int, default=1800)
    trial.set_defaults(handler=command_trial)

    work = subparsers.add_parser("work", help="Guide and checkpoint staged CAD modeling.")
    actions = work.add_subparsers(dest="work_action", required=True)
    for action, description in (
        ("next", "Show the next task with local evidence and accepted inputs."),
        ("lint", "Check one stage fragment without starting FreeCAD."),
        ("accept", "Build and accept a stage only if its checks pass."),
        ("finish", "Rebuild the complete work order and run its final checks."),
    ):
        step = actions.add_parser(action, help=description)
        step.add_argument("plan", type=Path)
        step.add_argument("--markup", type=Path, required=True)
        step.add_argument("--state-dir", type=Path, required=True)
        step.add_argument("--report", type=Path)
        if action == "next":
            step.add_argument("--stage", help="Request a specific stage, including an accepted stage for revision.")
        if action in ("lint", "accept"):
            step.add_argument("--fragment", type=Path, required=True)
        if action in ("accept", "finish"):
            step.add_argument("--config", type=Path)
            step.add_argument("--freecad-python")
            step.add_argument("--gui", action="store_true")
            step.add_argument("--timeout", type=int, default=1800)
        step.set_defaults(handler=command_work)

    archive = subparsers.add_parser("archive-check", help="Verify archived files against the manifest.")
    archive.add_argument("manifest", nargs="?", type=Path)
    archive.set_defaults(handler=command_archive_check)

    doctor = subparsers.add_parser("doctor", help="Report local tool and archive status.")
    doctor.add_argument("--config", type=Path)
    doctor.set_defaults(handler=command_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except MarkcadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
