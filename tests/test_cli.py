import json
import os
from pathlib import Path

import pytest

from markcad.cli import main
from markcad.jsonio import read_json, validate_json

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "CAD重建与设计语言" / "01_FH8277-01重建案例"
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
