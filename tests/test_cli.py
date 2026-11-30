import json
import os
from pathlib import Path

import pytest

from markcad.cli import main
from markcad.jsonio import read_json, sha256_file, validate_json, write_json

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "archive" / "fh8277-01"
EVIDENCE = CASE / "输出" / "FH 8277-01.evidence.json"
VIEWS = ROOT / "designs" / "fh-8277-01.views.json"
DESIGN = ROOT / "designs" / "fh-8277-01.nominal.json"
DETAILED = ROOT / "designs" / "fh-8277-01.detailed.json"


def test_version_exits_zero(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert "markcad 0.2.0" in capsys.readouterr().out


def test_markup_and_check_commands(tmp_path):
    drawing = tmp_path / "drawing.json"
    assert main([
        "markup", str(EVIDENCE), "--views", str(VIEWS), "--output", str(drawing),
    ]) == 0
    assert len(read_json(drawing)["dimensions"]) == 49
    report = tmp_path / "check.json"
    assert main([
        "check", str(DESIGN), "--markup", str(drawing), "--report", str(report),
    ]) == 0
    content = read_json(report)
    assert content["ok"] is True
    assert content["summary"]["driving_dimensions"] == 12


def test_check_command_reports_failure(tmp_path, capsys):
    drawing = tmp_path / "drawing.json"
    assert main([
        "markup", str(EVIDENCE), "--views", str(VIEWS), "--output", str(drawing),
    ]) == 0
    design = read_json(DESIGN)
    design["dimensions"]["OverallHeight"]["nominal"] = 84.0
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(design, ensure_ascii=False), encoding="utf-8")
    assert main(["check", str(broken), "--markup", str(drawing)]) == 1
    assert "dimension_value_mismatch" in capsys.readouterr().out


def test_archive_check_command(capsys):
    assert main(["archive-check"]) == 0
    output = capsys.readouterr().out
    assert "19/19 entries verified" in output


def test_missing_config_for_build_is_reported(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    code = main([
        "build", str(DESIGN), "--markup", str(EVIDENCE),
        "--config", str(config), "--output", str(tmp_path),
    ])
    assert code == 1
    assert "FreeCAD Python" in capsys.readouterr().err


def _freecad_python() -> Path | None:
    candidates = [
        os.environ.get("MARKCAD_FREECAD_PYTHON"),
        r"D:/FreeCAD 1.0/bin/python.exe",
    ]
    for value in candidates:
        if value and Path(value).is_file():
            return Path(value)
    return None


@pytest.mark.integration
def test_build_end_to_end(tmp_path):
    freecad = _freecad_python()
    if freecad is None:
        pytest.skip("FreeCAD Python is not available.")
    drawing = tmp_path / "drawing.json"
    assert main([
        "markup", str(EVIDENCE), "--views", str(VIEWS), "--output", str(drawing),
    ]) == 0
    output = tmp_path / "build"
    assert main([
        "build", str(DESIGN), "--markup", str(drawing),
        "--freecad-python", str(freecad), "--output", str(output), "--headless",
    ]) == 0
    report = read_json(output / "FH 8277-01 - nominal prototype.validation.json")
    validate_json(report, "validation-report.schema.json")
    assert report["ok"] is True
    assert report["measurements"]["body_diameter_mm"] == pytest.approx(42.0, abs=1e-6)
    assert report["measurements"]["overall_height_mm"] == pytest.approx(83.0, abs=1e-6)
    assert report["measurements"]["side_hole_diameter_mm"] == pytest.approx(26.5, abs=1e-6)
    assert report["measurements"]["axes_included_angle_deg"] == pytest.approx(90.0, abs=1e-6)
    assert report["measurements"]["axes_intersection_z_mm"] == pytest.approx(28.5, abs=1e-6)
    assert report["native_reopen"]["valid_solids"] == 1
    assert report["step_reopen"]["valid_solids"] == 1
    assert (output / "FH 8277-01 - nominal prototype.FCStd").is_file()
    assert (output / "FH 8277-01 - nominal prototype.step").is_file()


@pytest.mark.integration
def test_sleeve_build_end_to_end(tmp_path):
    freecad = _freecad_python()
    if freecad is None:
        pytest.skip("FreeCAD Python is not available.")
    drawing = tmp_path / "sleeve.drawing.json"
    assert main([
        "markup", str(ROOT / "tests" / "fixtures" / "fh-7128-06.evidence.json"),
        "--views", str(ROOT / "designs" / "fh-7128-06.views.json"), "--output", str(drawing),
    ]) == 0
    assert main([
        "build", str(ROOT / "designs" / "fh-7128-06.design.json"), "--markup", str(drawing),
        "--freecad-python", str(freecad), "--output", str(tmp_path), "--timeout", "180",
    ]) == 0
    report = read_json(tmp_path / "FH 7128-06.validation.json")
    validate_json(report, "validation-report.schema.json")
    assert report["measurements"]["body_diameter_mm"] == pytest.approx(29.0, abs=1e-6)
    assert report["measurements"]["overall_height_mm"] == pytest.approx(12.0, abs=1e-6)
    assert "side_hole_count" not in report["measurements"]
    assert report["recompute"] == []
    assert report["native_reopen"]["visible"] is True
    for key in ("native_reopen", "step_reopen"):
        reopened = report[key]
        assert reopened["valid_solids"] == 1
        assert len(reopened["detail_probes"]) == 15
        assert all(reopened["detail_probes"].values())


@pytest.mark.integration
def test_detailed_build_end_to_end(tmp_path):
    freecad = _freecad_python()
    if freecad is None:
        pytest.skip("FreeCAD Python is not available.")
    drawing = tmp_path / "drawing.json"
    assert main([
        "markup", str(EVIDENCE), "--views", str(VIEWS), "--output", str(drawing),
    ]) == 0
    output = tmp_path / "build"
    assert main([
        "build", str(DETAILED), "--markup", str(drawing),
        "--freecad-python", str(freecad), "--output", str(output), "--headless",
        "--timeout", "2400",
    ]) == 0
    report = read_json(output / "FH 8277-01 - detailed.validation.json")
    validate_json(report, "validation-report.schema.json")
    measurements = report["measurements"]
    assert measurements["body_diameter_mm"] == pytest.approx(42.7, abs=1e-5)
    assert measurements["overall_height_mm"] == pytest.approx(83.0, abs=1e-6)
    assert measurements["side_hole_diameter_mm"] == pytest.approx(26.5, abs=1e-6)
    assert measurements["axes_included_angle_deg"] == pytest.approx(90.0, abs=1e-6)
    assert measurements["axes_intersection_z_mm"] == pytest.approx(28.5, abs=1e-6)
    assert measurements["root_diameter_mm"] == pytest.approx(42.193306878, abs=1e-6)
    assert measurements["volume_mm3"] == pytest.approx(18427.37, abs=0.01)
    assert report["detail"]["serration"]["count"] == 180
    assert report["detail"]["serration"]["pitch_deg"] == pytest.approx(2.0)
    assert [item["pitch_mm"] for item in report["detail"]["threads"]] == pytest.approx([1.0, 0.7])
    assert all(report["detail_probes"].values())
    assert report["native_reopen"]["valid_solids"] == 1
    assert all(report["native_reopen"]["detail_probes"].values())
    assert report["step_reopen"]["valid_solids"] == 1
    assert report["step_reopen"]["volume_delta_mm3"] <= 2.0
    assert report["step_reopen"]["envelope_max_delta_mm"] <= 1e-3
    assert all(report["step_reopen"]["detail_probes"].values())


@pytest.mark.integration
def test_capability_regression_end_to_end(tmp_path):
    freecad = _freecad_python()
    if freecad is None:
        pytest.skip("FreeCAD Python is not available.")
    drawing_file = tmp_path / "synthetic.dwg"
    drawing_file.write_bytes(b"Synthetic phase-1 capability regression drawing.\n")
    markup = {
        "format": "cad-drawing-markup",
        "version": 1,
        "source": {"file": drawing_file.name, "sha256": sha256_file(drawing_file)},
        "dimensions": [],
        "texts": [],
        "views": [],
    }
    markup_path = tmp_path / "synthetic.drawing.json"
    write_json(markup_path, markup)

    def assumption(name, nom):
        return {
            "role": "assumption", "unit": "mm", "nominal": nom,
            "note": "Synthetic regression dimension; no drawing content.",
        }

    design = {
        "format": "cad-part-design",
        "version": 2,
        "part": "Synthetic bracket",
        "coordinates": {
            "origin": "Synthetic plate corner", "axial_direction": "+Z", "length_unit": "mm",
        },
        "source_provenance": {
            "drawing": drawing_file.name,
            "drawing_sha256": markup["source"]["sha256"],
            "markup_format": "cad-drawing-markup",
            "markup_version": 1,
        },
        "dimensions": {
            "PlateLength": assumption("PlateLength", 40.0),
            "PlateWidth": assumption("PlateWidth", 20.0),
            "PlateHeight": assumption("PlateHeight", 6.0),
            "BossDiameter": assumption("BossDiameter", 10.0),
            "BossHeight": assumption("BossHeight", 9.0),
            "BossRawHeight": assumption("BossRawHeight", 25.0),
            "PinDiameter": assumption("PinDiameter", 6.0),
            "PinLength": assumption("PinLength", 30.0),
        },
        "features": [
            {
                "name": "Plate", "label": "Base plate", "operation": "extrude",
                "profile": [
                    [0, 0], ["PlateLength", 0],
                    ["PlateLength", "PlateWidth"], [0, "PlateWidth"],
                ],
                "length": "PlateHeight", "origin": [0, 0, 0],
            },
            {
                "name": "BossRaw", "label": "Boss blank", "operation": "cylinder",
                "diameter": "BossDiameter", "height": "BossRawHeight",
                "origin": ["PlateLength / 2", "PlateWidth / 2", "PlateHeight"],
            },
            {
                "name": "Ceiling", "label": "Boss height limit", "operation": "extrude",
                "profile": [[-10, -10], [50, -10], [50, 30], [-10, 30]],
                "start": "PlateHeight", "length": "BossHeight", "origin": [0, 0, 0],
            },
            {
                "name": "Boss", "label": "Trimmed boss", "operation": "common",
                "base": "BossRaw", "tool": "Ceiling",
            },
            {
                "name": "Body", "label": "Plate and boss", "operation": "fuse",
                "base": "Plate", "tool": "Boss",
            },
            {
                "name": "PinHole", "label": "Cross pin hole", "operation": "cylinder",
                "diameter": "PinDiameter", "height": "PinLength",
                "origin": [
                    "PlateLength / 2", "PlateWidth / 2 - PinLength / 2",
                    "PlateHeight + BossHeight / 2",
                ],
                "rotation": {"axis": [1, 0, 0], "angle_deg": -90},
            },
            {
                "name": "Result", "label": "Finished bracket", "operation": "cut",
                "base": "Body", "tool": "PinHole",
            },
        ],
        "result": "Result",
        "checks": {
            "expected": {"body_diameter_mm": 40.0, "overall_height_mm": 15.0},
            "recompute": [],
            "probes": [
                {"name": "plate_material", "point": [2, 2, 3], "expect": "material"},
                {"name": "plate_top_void", "point": [2, 2, 7], "expect": "void"},
                {"name": "boss_material", "point": [20, 10, 14], "expect": "material"},
                {"name": "boss_trimmed_void", "point": [20, 10, 16], "expect": "void"},
                {"name": "pin_hole_void", "point": [20, 10, 10.5], "expect": "void"},
            ],
        },
        "omissions": ["Synthetic regression part; no drawing content to omit."],
    }
    design_path = tmp_path / "synthetic.design.json"
    write_json(design_path, design)
    output = tmp_path / "build"
    assert main([
        "build", str(design_path), "--markup", str(markup_path),
        "--freecad-python", str(freecad), "--output", str(output),
        "--headless", "--timeout", "300",
    ]) == 0
    report = read_json(output / "Synthetic bracket.validation.json")
    validate_json(report, "validation-report.schema.json")
    assert report["ok"] is True
    assert report["measurements"]["body_diameter_mm"] == pytest.approx(40.0, abs=1e-5)
    assert report["measurements"]["overall_height_mm"] == pytest.approx(15.0, abs=1e-5)
    assert report["measurements"]["volume_mm3"] > 5000
    assert all(report["detail_probes"].values())
    assert report["native_reopen"]["valid_solids"] == 1
    assert all(report["native_reopen"]["detail_probes"].values())
    assert report["step_reopen"]["valid_solids"] == 1
    assert all(report["step_reopen"]["detail_probes"].values())
    assert report["step_reopen"]["envelope_max_delta_mm"] <= 1e-3


def _autocad_console() -> Path | None:
    candidates = [
        os.environ.get("MARKCAD_AUTOCAD_CONSOLE"),
        r"D:/Autodesk/AutoCAD 2025/accoreconsole.exe",
    ]
    for value in candidates:
        if value and Path(value).is_file():
            return Path(value)
    return None


@pytest.mark.integration
def test_extract_end_to_end(tmp_path):
    console = _autocad_console()
    if console is None:
        pytest.skip("AutoCAD console is not available.")
    assert main([
        "extract", str(CASE / "输入" / "FH 8277-01.dwg"),
        "--console", str(console), "--views", str(VIEWS),
        "--output-dir", str(tmp_path),
    ]) == 0
    evidence = read_json(tmp_path / "FH 8277-01.evidence.json")
    markup = read_json(tmp_path / "FH 8277-01.drawing.json")
    assert evidence["format"] == "cad-drawing-evidence"
    assert len(evidence["entities"]) == 754
    assert evidence["source"]["encoding"] == "gb18030"
    assert len(markup["dimensions"]) == 49
    titles = [text["plain_text"] for text in markup["texts"]]
    assert any("外" in text and "壳" in text for text in titles)
