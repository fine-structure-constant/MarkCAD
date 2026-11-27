import copy
import math

import pytest

from markcad.design import (
    check_design,
    evaluate_expression,
    freecad_expression,
)
from markcad.errors import ValidationError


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