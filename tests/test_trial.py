import json
from pathlib import Path

import pytest

import markcad.trial as trial_module
from markcad.jsonio import read_json, write_json
from markcad.trial import run_trial

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "trials" / "fh-8277-01.trial.json"


def _manifest(tmp_path: Path, mutate=None, **changes) -> Path:
    content = read_json(MANIFEST)
    if mutate:
        mutate(content)
    content.update(changes)
    for key in ("drawing", "evidence", "views", "design"):
        if content.get(key):
            content[key] = str((MANIFEST.parent / content[key]).resolve())
    path = tmp_path / "trial.json"
    write_json(path, content)
    return path


def _fake_report() -> dict:
    return {
        "ok": True,
        "measurements": {
            "body_diameter_mm": 42.7000002,
            "overall_height_mm": 83.0000001,
            "side_hole_count": 2,
            "side_hole_diameter_mm": 26.5,
            "axes_included_angle_deg": 90.0,
            "axes_intersection_z_mm": 28.5,
            "root_diameter_mm": 42.193306878180614,
            "volume_mm3": 18427.37281836216,
        },
        "detail_probes": {
            "teeth_and_valleys": True,
            "M38x1_helix": True,
        },
        "step_reopen": {"valid_solids": 1, "volume_delta_mm3": 0.9356542836067092},
    }


def test_offline_trial_passes_and_skips_compilation(tmp_path):
    result = run_trial(MANIFEST, output_dir=tmp_path / "out")
    assert result["ok"]
    assert result["first_failure_stage"] is None
    assert {stage: data["status"] for stage, data in result["stages"].items()} == {
        "extraction": "passed",
        "reading": "passed",
        "design": "passed",
        "compilation": "skipped",
    }
    assert result["summary"]["failed_checks"] == 0


def test_live_trial_runs_extraction_and_infers_views(tmp_path):
    content = read_json(MANIFEST)
    evidence = read_json(MANIFEST.parent / content["evidence"])

    def configure(manifest):
        manifest.pop("evidence")
        manifest.pop("views")
        manifest["agent"] = "test agent"
        manifest["acceptance"].append({"name": "first view has 1:1 scale", "stage": "reading",
                                       "kind": "markup", "field": "views.0.scale.0", "expect": 1})

    manifest = _manifest(tmp_path, configure)
    seen = []

    def extract(path):
        seen.append(path.name)
        return evidence

    output = tmp_path / "out"
    result = run_trial(manifest, output_dir=output, extract_runner=extract)
    assert result["ok"], result["stages"]
    assert result["extraction_mode"] == "live"
    assert result["agent"] == "test agent"
    assert seen == ["FH 8277-01.dwg"]
    assert len(read_json(output / "views.json")["views"]) == 4
    assert read_json(output / "check.json")["ok"]
    assert (output / "evidence.json").is_file()
    assert (output / "markup.json").is_file()


def test_failed_reading_check_stops_before_design(tmp_path):
    def change(content):
        for item in content["acceptance"]:
            if item["name"] == "overall height measures 83":
                item["expect"] = 84.0

    manifest = _manifest(tmp_path, change)
    result = run_trial(manifest, output_dir=tmp_path / "out")
    assert not result["ok"]
    assert result["first_failure_stage"] == "reading"
    assert result["stages"]["design"]["status"] == "skipped"
    assert result["stages"]["compilation"]["status"] == "skipped"


def test_drawing_hash_mismatch_is_an_extraction_failure(tmp_path):
    drawing = tmp_path / "wrong.dwg"
    drawing.write_text("not the archived drawing", encoding="utf-8")
    manifest = _manifest(tmp_path, drawing=str(drawing))
    result = run_trial(manifest, output_dir=tmp_path / "out")
    assert not result["ok"]
    assert result["first_failure_stage"] == "extraction"
    assert "SHA-256" in result["stages"]["extraction"]["errors"][0]


def test_negative_feature_assertion_fails_design_stage(tmp_path):
    def change(content):
        for item in content["acceptance"]:
            if item["name"] == "no separate M4 drill point":
                item["expect"] = "present"

    manifest = _manifest(tmp_path, change)
    result = run_trial(manifest, output_dir=tmp_path / "out")
    assert not result["ok"]
    assert result["first_failure_stage"] == "design"
    failed = [check for check in result["stages"]["design"]["checks"] if not check["ok"]]
    assert failed[0]["name"] == "no separate M4 drill point"


def test_invalid_design_reports_the_schema_error(tmp_path):
    content = read_json(MANIFEST)
    design = read_json(MANIFEST.parent / content["design"])
    del design["omissions"]
    path = write_json(tmp_path / "invalid-design.json", design)
    result = run_trial(_manifest(tmp_path, design=str(path)), output_dir=tmp_path / "out")
    assert result["first_failure_stage"] == "design"
    assert any("'omissions' is a required property" in error for error in result["stages"]["design"]["errors"])


def test_unresolved_markup_content_fails_reading(tmp_path, monkeypatch):
    synthetic = {
        "format": "cad-drawing-markup",
        "version": 1,
        "source": {"file": "FH 8277-01.dwg"},
        "dimensions": [{
            "id": "dwg:Model:UNKNOWN",
            "raw_entity": {"layout": "Model", "handle": "UNKNOWN", "type": "DIMENSION"},
            "drawing_callout": "G1/2",
            "measured_value": {"value": 20.955, "unit": "mm"},
            "normalized": {"quantity": 1, "kind": "linear", "reference": False},
            "views": [],
            "residue": [{
                "code": "pipe_thread_designation",
                "token": "G1/2",
                "message": "unstructured pipe thread",
            }],
            "status": "needs_review",
        }],
        "texts": [],
        "views": [],
        "diagnostics": [],
    }
    monkeypatch.setattr(trial_module, "build_markup", lambda evidence, views: synthetic)
    result = run_trial(MANIFEST, output_dir=tmp_path / "out")
    assert not result["ok"]
    assert result["first_failure_stage"] == "reading"
    assert any("Unresolved markup content" in error
               for error in result["stages"]["reading"]["errors"])


def test_build_assertions_use_the_injected_runner(tmp_path):
    calls = []

    def fake_build(design_path, markup_path, output_dir):
        calls.append((Path(design_path), Path(markup_path), Path(output_dir)))
        assert Path(markup_path).is_file()
        return _fake_report()

    result = run_trial(
        MANIFEST, output_dir=tmp_path / "out", build=True, build_runner=fake_build
    )
    assert result["ok"], json.dumps(result, ensure_ascii=False)
    assert result["stages"]["compilation"]["status"] == "passed"
    assert all(check["ok"] for check in result["stages"]["compilation"]["checks"])
    assert calls and calls[0][1] == tmp_path / "out" / "markup.json"


def test_build_without_runner_is_reported(tmp_path):
    result = run_trial(MANIFEST, output_dir=tmp_path / "out", build=True)
    assert not result["ok"]
    assert result["first_failure_stage"] == "compilation"
    assert "no build runner" in result["stages"]["compilation"]["errors"][0]
