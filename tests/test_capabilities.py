from copy import deepcopy

from markcad.capabilities import capability_manifest
from markcad.design import check_design


def test_manifest_declares_revolve_limits():
    manifest = capability_manifest()
    assert manifest["backend"] == "freecad"
    revolve = manifest["operations"]["revolve"]
    assert revolve["executed"] == ["axis", "profile"]
    assert {"sweep_angle_deg", "start_angle_deg"} <= set(revolve["unsupported"])
    cylinder = manifest["operations"]["cylinder"]
    assert cylinder["ignored"] == ["base", "tool"]


def test_partial_revolve_fields_are_rejected(markup, detailed):
    design = deepcopy(detailed)
    profile = design["features"][0]
    assert profile["name"] == "BodyProfile"
    profile["sweep_angle_deg"] = 240
    profile["start_angle_deg"] = 30
    report = check_design(design, markup)
    assert not report["ok"]
    paths = {
        item["path"] for item in report["errors"]
        if item["code"] == "unsupported_feature_field"
    }
    assert "features/0/BodyProfile/sweep_angle_deg" in paths
    assert "features/0/BodyProfile/start_angle_deg" in paths
    message = next(
        item["message"] for item in report["errors"]
        if item["path"] == "features/0/BodyProfile/sweep_angle_deg"
    )
    assert "360°" in message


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