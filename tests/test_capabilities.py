from copy import deepcopy

import pytest

from markcad.capabilities import capability_manifest
from markcad.design import check_design


def test_manifest_declares_revolve_limits():
    manifest = capability_manifest()
    assert manifest["backend"] == "freecad"
    revolve = manifest["operations"]["revolve"]
    assert revolve["executed"] == [
        "axis", "origin", "profile", "rotation", "start_angle_deg", "sweep_angle_deg",
    ]
    assert {"angle", "angle_deg"} <= set(revolve["unsupported"])
    cylinder = manifest["operations"]["cylinder"]
    assert cylinder["ignored"] == ["base", "tool"]
    assert {"origin", "rotation"} <= set(cylinder["executed"])
    assert manifest["operations"]["extrude"]["executed"] == [
        "length", "origin", "profile", "rotation", "start",
    ]
    assert manifest["operations"]["common"]["executed"] == ["base", "tool"]


def test_partial_revolve_fields_are_validated(markup, detailed):
    design = deepcopy(detailed)
    profile = design["features"][0]
    assert profile["name"] == "BodyProfile"
    profile["sweep_angle_deg"] = 240
    profile["start_angle_deg"] = 30
    assert check_design(design, markup)["ok"]
    profile["start_angle_deg"] = "UnknownParameter"
    assert any(error["code"] == "expression_error" for error in check_design(design, markup)["errors"])


@pytest.mark.parametrize("sweep", [0, -1, 360.001])
def test_revolve_rejects_sweep_outside_valid_range(markup, detailed, sweep):
    design = deepcopy(detailed)
    design["features"][0]["sweep_angle_deg"] = sweep
    report = check_design(design, markup)
    assert any(error["code"] == "invalid_revolve_sweep" for error in report["errors"])


def test_revolve_rejects_an_unimplemented_angle_alias(markup, detailed):
    design = deepcopy(detailed)
    design["features"][0]["angle_deg"] = 270
    error, = check_design(design, markup)["errors"]
    assert error["code"] == "unsupported_feature_field"
    assert error["path"] == "features/0/BodyProfile/angle_deg"
    assert "sweep_angle_deg" in error["message"]


def test_ignored_cylinder_field_warns_but_checks_ok(markup, detailed):
    design = deepcopy(detailed)
    tool = design["features"][2]
    assert tool["name"] == "LeftTool"
    tool["base"] = "BodyProfile"
    report = check_design(design, markup)
    assert report["ok"]
    warning = next(
        item for item in report["warnings"]
        if item["code"] == "unused_feature_field"
    )
    assert warning["path"] == "features/2/LeftTool/base"
    assert "does not use it" in warning["message"]


def test_check_report_embeds_backend_manifest(markup, design):
    report = check_design(design, markup)
    assert report["backend"]["backend"] == "freecad"
    assert "revolve" in report["backend"]["operations"]


@pytest.mark.parametrize(("field", "value", "code"), [
    ("depth", 0, "non_positive_dimension"),
    ("across_flats", "Unbound", "expression_error"),
    ("base", "Later", "unknown_feature_reference"),
    ("origin", [0, "Unbound", 0], "expression_error"),
    ("rotation", {"axis": [0, 0, 0], "angle_deg": 30}, "invalid_socket_geometry"),
])
def test_hex_socket_validates_geometry_inputs(markup, detailed, field, value, code):
    design = deepcopy(detailed)
    socket = {
        "name": "Socket", "label": "Blind hex socket", "operation": "hex_socket",
        "base": design["result"], "across_flats": 7, "depth": 5, "origin": [0, 0, 0],
    }
    design["features"].append(socket)
    design["result"] = "Socket"
    assert check_design(design, markup)["ok"]

    socket[field] = value
    assert any(error["code"] == code for error in check_design(design, markup)["errors"])


def _extrude(**overrides):
    feature = {
        "name": "Patch", "label": "Extruded patch", "operation": "extrude",
        "profile": [[0, 0], [10, 0], [10, 5], [0, 5]],
        "length": 4, "origin": [0, 0, 0],
    }
    feature.update(overrides)
    return feature


def test_cylinder_accepts_explicit_placement(detailed, markup):
    design = deepcopy(detailed)
    tool = design["features"][2]
    assert tool["name"] == "LeftTool"
    del tool["z"]
    del tool["rotation_y"]
    tool["origin"] = ["BodyDiameter / 2", 0, "OverallHeight / 2"]
    tool["rotation"] = {"axis": [1, 0, 0], "angle_deg": 90}
    report = check_design(design, markup)
    assert report["ok"], report["errors"]


@pytest.mark.parametrize(("field", "value", "code"), [
    ("origin", [0, 0, 0], "conflicting_placement"),
    ("rotation", {"axis": [1, 0, 0], "angle_deg": 0}, "conflicting_placement"),
])
def test_cylinder_placement_conflicts(detailed, markup, field, value, code):
    design = deepcopy(detailed)
    tool = design["features"][2]
    assert tool["name"] == "LeftTool"
    tool[field] = value
    assert any(error["code"] == code for error in check_design(design, markup)["errors"])


def test_cylinder_rejects_zero_rotation_axis(detailed, markup):
    design = deepcopy(detailed)
    tool = design["features"][2]
    del tool["rotation_y"]
    tool["rotation"] = {"axis": [0, 0, 0], "angle_deg": 30}
    assert any(error["code"] == "invalid_placement" for error in check_design(design, markup)["errors"])


def test_extrude_validates_geometry_inputs(detailed, markup):
    design = deepcopy(detailed)
    design["features"].append(_extrude())
    assert check_design(design, markup)["ok"]

    for overrides, code in (
        ({"length": 0}, "non_positive_dimension"),
        ({"origin": [0, "Unbound", 0]}, "expression_error"),
        ({"profile": [[0, 0, 5, 0, 90], [10, 0], [10, 5]]}, "invalid_profile_entry"),
    ):
        broken = deepcopy(detailed)
        broken["features"].append(_extrude(**overrides))
        assert any(error["code"] == code for error in check_design(broken, markup)["errors"])


def test_extrude_requires_origin_and_rejects_unexecuted_fields(detailed, markup):
    design = deepcopy(detailed)
    feature = _extrude()
    del feature["origin"]
    design["features"].append(feature)
    assert any(
        error["code"] == "missing_feature_field" and error["path"].endswith("/origin")
        for error in check_design(design, markup)["errors"]
    )

    design = deepcopy(detailed)
    design["features"].append(_extrude(start_z=2))
    report = check_design(design, markup)
    error = next(item for item in report["errors"] if item["code"] == "unsupported_feature_field")
    assert error["path"] == "features/10/Patch/start_z"


def test_common_requires_two_earlier_features(detailed, markup):
    design = deepcopy(detailed)
    intersection = {
        "name": "Intersection", "label": "Intersection", "operation": "common",
        "base": "LeftTool", "tool": "RightTool",
    }
    design["features"].append(intersection)
    assert check_design(design, markup)["ok"]

    intersection["base"] = "UnknownBody"
    assert any(
        error["code"] == "unknown_feature_reference"
        for error in check_design(design, markup)["errors"]
    )
    del intersection["tool"]
    assert any(
        error["code"] == "missing_feature_field"
        for error in check_design(design, markup)["errors"]
    )
