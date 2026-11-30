import copy
import math

import pytest

from markcad.drawing.markup import build_markup
from markcad.design import (
    check_design,
    evaluate_expression,
    freecad_expression,
)
from markcad.errors import ValidationError
from markcad.jsonio import validate_json


def _report(design, markup):
    return check_design(design, markup)


def test_design_check_passes(design, markup):
    report = _report(design, markup)
    assert report["ok"], report["errors"]
    assert report["summary"]["driving_dimensions"] == 12
    assert report["summary"]["features"] == 13
    assert report["summary"]["views"] == 4
    assert report["summary"]["source_dimensions"] == 49
    assert report["reference_checks"][0]["passed"] is True
    assert report["reference_checks"][0]["measured"] == 28.5


def test_dimensions_bind_to_drawing_values(design, markup):
    for name, spec in design["dimensions"].items():
        source = next(
            item for item in markup["dimensions"] if item["id"] == spec["source_dimension"]
        )
        assert math.isclose(spec["nominal"], source["measured_value"]["value"], abs_tol=1e-3)
        assert spec["unit"] == source["measured_value"]["unit"], name


def test_schema_rejects_unknown_operation(design, markup):
    broken = copy.deepcopy(design)
    broken["features"][0]["operation"] = "loft"
    report = _report(broken, markup)
    assert not report["ok"]
    assert report["errors"][0]["code"] == "schema"


def test_dimension_value_mismatch(design, markup):
    broken = copy.deepcopy(design)
    broken["dimensions"]["OverallHeight"]["nominal"] = 84.0
    report = _report(broken, markup)
    assert not report["ok"]
    assert any(item["code"] == "dimension_value_mismatch" for item in report["errors"])


def test_callout_depth_requires_its_own_binding(evidence, views_profile, design):
    evidence = copy.deepcopy(evidence)
    design = copy.deepcopy(design)
    source_id = design["dimensions"]["SideHoleDiameter"]["source_dimension"]
    handle = source_id.rsplit(":", 1)[1]
    entity = next(item for item in evidence["entities"] if item["handle"] == handle)
    for pair in entity["dxf"]:
        if pair[0] == 1:
            pair[1] = "2×%%C<>深5"
            break
    markup = build_markup(evidence, views_profile)
    validate_json(markup, "drawing-markup")
    source = next(item for item in markup["dimensions"] if item["id"] == source_id)
    assert source["normalized"]["depth_mm"] == 5.0
    assert source["measured_value"]["value"] == 26.5

    report = _report(design, markup)
    entry = next(item for item in report["coverage"]["dimensions"] if item["id"] == source_id)
    assert report["ok"]
    assert entry["status"] == "unresolved"
    assert entry["residue"][0]["code"] == "unbound_depth"

    depth = {"nominal": 5.0, "unit": "mm", "role": "reference",
             "source_dimension": source_id, "source_field": "depth"}
    design["dimensions"]["SideHoleDepth"] = depth
    report = _report(design, markup)
    entry = next(item for item in report["coverage"]["dimensions"] if item["id"] == source_id)
    assert report["ok"], report["errors"]
    assert entry["status"] == "used"

    depth["nominal"] = 6.0
    assert any(item["code"] == "dimension_value_mismatch" for item in _report(design, markup)["errors"])
    source["normalized"].pop("depth_mm")
    assert any(item["code"] == "invalid_source_depth" for item in _report(design, markup)["errors"])


def test_unknown_source_dimension(design, markup):
    broken = copy.deepcopy(design)
    broken["dimensions"]["OverallHeight"]["source_dimension"] = "dwg:Model:ZZZZ"
    report = _report(broken, markup)
    assert any(item["code"] == "unknown_source_dimension" for item in report["errors"])


def test_unit_mismatch(design, markup):
    broken = copy.deepcopy(design)
    broken["dimensions"]["OverallHeight"]["unit"] = "deg"
    report = _report(broken, markup)
    assert any(item["code"] == "unit_mismatch" for item in report["errors"])


def test_drawing_hash_mismatch(design, markup):
    broken = copy.deepcopy(design)
    broken["source_provenance"]["drawing_sha256"] = "b" * 64
    report = _report(broken, markup)
    assert any(item["code"] == "drawing_hash_mismatch" for item in report["errors"])


def test_unknown_parameter_in_expression(design, markup):
    broken = copy.deepcopy(design)
    broken["features"][0]["height"] = "OverallHeight - MissingParameter"
    report = _report(broken, markup)
    assert any(item["code"] == "expression_error" for item in report["errors"])


def test_forward_reference_is_rejected(design, markup):
    broken = copy.deepcopy(design)
    cut = next(item for item in broken["features"] if item["name"] == "CutLowerBore")
    cut["base"] = "Housing"
    report = _report(broken, markup)
    assert any(item["code"] == "unknown_feature_reference" for item in report["errors"])


def test_result_must_be_final(design, markup):
    broken = copy.deepcopy(design)
    broken["result"] = "CutLeft"
    report = _report(broken, markup)
    assert any(item["code"] == "result_not_final" for item in report["errors"])


def test_duplicate_feature_is_rejected(design, markup):
    broken = copy.deepcopy(design)
    broken["features"].append(copy.deepcopy(broken["features"][0]))
    report = _report(broken, markup)
    assert any(item["code"] == "duplicate_feature" for item in report["errors"])


def test_recompute_requires_driving_parameter(design, markup):
    broken = copy.deepcopy(design)
    broken["dimensions"]["SideHoleDiameter"]["role"] = "reference"
    report = _report(broken, markup)
    assert any(item["code"] == "non_driving_recompute_parameter" for item in report["errors"])


def test_unknown_recompute_assertion(design, markup):
    broken = copy.deepcopy(design)
    broken["checks"]["recompute"][0]["assert"] = "volume_increases"
    report = _report(broken, markup)
    assert not report["ok"]


def test_omissions_are_required_for_review(design, markup):
    broken = copy.deepcopy(design)
    broken["omissions"] = []
    report = _report(broken, markup)
    assert report["ok"]
    assert any(item["code"] == "no_omissions" for item in report["warnings"])


def test_expression_evaluation_and_whitelist():
    parameters = {"A": 2.0, "B": 3.0}
    assert evaluate_expression("A * B + 1", parameters) == 7.0
    assert evaluate_expression("-A + B", parameters) == 1.0
    assert evaluate_expression(4, parameters) == 4.0
    with pytest.raises(ValidationError):
        evaluate_expression("C + 1", parameters)
    with pytest.raises(ValidationError):
        evaluate_expression("A ** 2", parameters)
    with pytest.raises(ValidationError):
        evaluate_expression("__import__('os')", parameters)
    with pytest.raises(ValidationError):
        evaluate_expression("A.real", parameters)
    with pytest.raises(ValidationError):
        evaluate_expression("True", parameters)
    with pytest.raises(ValidationError):
        evaluate_expression("A / 0", parameters)


def test_freecad_expression_qualifies_parameters():
    assert freecad_expression("AxesAngle / 2", {"AxesAngle"}) == "Parameters.AxesAngle / 2"
    assert freecad_expression("OverallHeight - BossHeight", {"OverallHeight", "BossHeight"}) == (
        "Parameters.OverallHeight - Parameters.BossHeight"
    )
    with pytest.raises(ValidationError):
        freecad_expression("Unknown + 1", {"Known"})


def test_freecad_expression_carries_units_on_literals():
    names = {"PadTopZ", "BossTopZ", "M6BoreDia", "M6OuterChamfer", "AxesAngle"}
    assert freecad_expression("PadTopZ - 0.5", names, "mm") == "Parameters.PadTopZ - 0.5 mm"
    assert freecad_expression("BossTopZ - PadTopZ + 0.5", names, "mm") == (
        "Parameters.BossTopZ - Parameters.PadTopZ + 0.5 mm"
    )
    assert freecad_expression("M6BoreDia + 2 * M6OuterChamfer", names, "mm") == (
        "Parameters.M6BoreDia + 2 * Parameters.M6OuterChamfer"
    )
    assert freecad_expression("-AxesAngle / 2", names, "deg") == "-Parameters.AxesAngle / 2"
    assert freecad_expression(5.7, names, "mm") == "5.7 mm"
    assert freecad_expression("PadTopZ - 0.5", names) == "Parameters.PadTopZ - 0.5"

def test_detailed_design_check_passes(detailed, markup):
    report = _report(detailed, markup)
    assert report["ok"], report["errors"]
    summary = report["summary"]
    assert summary["driving_dimensions"] == 28
    assert summary["derived_dimensions"] == 3
    assert summary["assumption_dimensions"] == 3
    assert summary["reference_dimensions"] == 2
    assert summary["reference_checks"] == 2
    assert summary["features"] == 10
    assert summary["probes"] == 9


def test_detailed_dimension_sources(detailed, markup):
    report = _report(detailed, markup)
    sources = report["dimension_sources"]
    assert sources["ToothCount"]["field"] == "quantity"
    assert sources["ToothCount"]["measured"] == 180
    assert sources["ThreadPitch"]["field"] == "thread_pitch"
    assert sources["ThreadPitch"]["measured"] == 1.0
    assert sources["M4EntryChamfer"]["kind"] == "text"
    assert sources["M4EntryChamfer"]["measured"] == 0.5
    assert sources["M4AxisHeight"]["kind"] == "derived"
    assert sources["M4AxisHeight"]["measured"] == pytest.approx(75.8)
    assert sources["M4Pitch"]["kind"] == "assumption"
    assert sources["ToothFlankAngle"]["measured"] == pytest.approx(49.0)


def test_detailed_quantity_mismatch(detailed, markup):
    broken = copy.deepcopy(detailed)
    broken["dimensions"]["ToothCount"]["nominal"] = 179
    report = _report(broken, markup)
    assert any(item["code"] == "dimension_value_mismatch" for item in report["errors"])


def test_detailed_thread_pitch_mismatch(detailed, markup):
    broken = copy.deepcopy(detailed)
    broken["dimensions"]["ThreadPitch"]["nominal"] = 1.25
    report = _report(broken, markup)
    assert any(item["code"] == "dimension_value_mismatch" for item in report["errors"])


def test_detailed_text_mismatch(detailed, markup):
    broken = copy.deepcopy(detailed)
    broken["dimensions"]["M4EntryChamfer"]["nominal"] = 0.6
    report = _report(broken, markup)
    assert any(item["code"] == "dimension_value_mismatch" for item in report["errors"])


def test_detailed_derived_value_mismatch(detailed, markup):
    broken = copy.deepcopy(detailed)
    broken["dimensions"]["M4AxisHeight"]["nominal"] = 75.0
    report = _report(broken, markup)
    assert any(item["code"] == "derived_value_mismatch" for item in report["errors"])


def test_detailed_derived_syntax_error(detailed, markup):
    broken = copy.deepcopy(detailed)
    broken["dimensions"]["M4AxisHeight"]["derived_from"] = "OverallHeight -"
    report = _report(broken, markup)
    assert any(item["code"] == "derived_dimension_error" for item in report["errors"])


def test_detailed_assumption_requires_note(detailed, markup):
    broken = copy.deepcopy(detailed)
    broken["dimensions"]["M4Pitch"]["note"] = ""
    report = _report(broken, markup)
    assert any(item["code"] == "assumption_without_note" for item in report["errors"])


def test_detailed_tooth_pitch_must_close(detailed, markup):
    broken = copy.deepcopy(detailed)
    feature = next(item for item in broken["features"] if item["name"] == "SerratedBody")
    feature["count"] = "ToothCount + 1"
    report = _report(broken, markup)
    assert any(item["code"] == "tooth_pitch_closure" for item in report["errors"])


def test_detailed_thread_requires_pilot_clearance(detailed, markup):
    broken = copy.deepcopy(detailed)
    feature = next(item for item in broken["features"] if item["name"] == "M38Cutter")
    feature["pilot_diameter"] = "ThreadMajorDiameter"
    report = _report(broken, markup)
    assert any(item["code"] == "invalid_thread_geometry" for item in report["errors"])


def test_contract_version_is_enforced_without_schema(detailed, markup):
    broken = copy.deepcopy(detailed)
    broken["version"] = 1
    report = check_design(broken, markup, schema=False)
    assert report["errors"][0]["code"] == "design_contract"


def test_axisymmetric_sleeve_check(sleeve_design, sleeve_evidence, sleeve_views):
    markup = build_markup(sleeve_evidence, sleeve_views)
    report = check_design(sleeve_design, markup)
    assert report["ok"], report["errors"]
    assert report["summary"]["probes"] == 15
    assert report["dimension_sources"]["EntryChamfer"]["measured"] == 0.3
    assert report["reference_checks"][0]["measured"] == 12.0


def test_side_hole_expectation_requires_tools(sleeve_design, sleeve_evidence, sleeve_views):
    sleeve_design["checks"]["expected"]["side_hole_count"] = 2
    report = check_design(sleeve_design, build_markup(sleeve_evidence, sleeve_views))
    assert not report["ok"]
    assert any(item["code"] == "missing_side_hole_checks" for item in report["errors"])


def test_half_configured_side_hole_pair_is_rejected(design, markup):
    design = copy.deepcopy(design)
    del design["checks"]["side_hole_diameter"]
    assert check_design(design, markup)["errors"][0]["code"] == "schema"
    report = check_design(design, markup, schema=False)
    assert any(item["code"] == "invalid_side_hole_checks" for item in report["errors"])
