import copy

import pytest

from markcad.cli import main
from markcad.drawing.markup import build_markup
from markcad.drawing.views import infer_views
from markcad.jsonio import read_json, validate_json, write_json


def test_archived_shell_recovers_the_four_views_and_local_scales(evidence, views_profile):
    profile = infer_views(evidence)
    expected = {frozenset(view["dimension_handles"]): view["scale"] for view in views_profile["views"]}
    inferred = {frozenset(view["dimension_handles"]): view["scale"] for view in profile["views"]}
    assert len(profile["views"]) == 4
    assert inferred == expected
    assert sum(view["kind"] == "section" for view in profile["views"]) == 3
    markup = build_markup(evidence, profile)
    assert len(markup["dimensions"]) == 49
    assert any("锻造" in item["plain_text"] for item in markup["texts"])
    assert any(item["code"] == "auto_view_unsupported_curves" for item in markup["diagnostics"])
    validate_json(markup, "drawing-markup.schema.json")


def test_sleeve_auto_view_keeps_scaled_geometry_and_dimension_links(sleeve_evidence):
    profile = infer_views(sleeve_evidence)
    section, = build_markup(sleeve_evidence, profile)["views"]
    assert section["scale"] == [2, 1]
    assert len(section["dimension_ids"]) == 11
    geometry = section["geometry"]
    by_handle = {item["handle"]: item for item in geometry["entities"]}
    links = {item["annotation_id"]: item["target_ids"] for item in geometry["links"]}
    assert {"dwg:Model:21467", "dwg:Model:2148F"} <= set(links["dwg:Model:21EEE"])
    assert links["dwg:Model:21917"] == ["dwg:Model:2146B"]
    assert by_handle["2146B"]["actual"]["radius"] == pytest.approx(0.3)
    assert any(item["handle"] == "21462" for item in geometry["auxiliary"])


def test_conflicting_scale_keeps_only_unscaled_coordinates(sleeve_evidence):
    modified = copy.deepcopy(sleeve_evidence)
    modified["entities"] = [item for item in modified["entities"]
                            if item["type"] != "DIMENSION" or item["handle"] == "21EEE"]
    scale_label = next(item for item in modified["entities"] if item["handle"] == "221C5")
    for pair in scale_label["dxf"]:
        if pair[0] == 1:
            pair[1] = "3:1"
    profile = infer_views(modified)
    view, = profile["views"]
    assert view["scale"] is None
    assert view["status"] == "needs_review"
    issue, = profile["diagnostics"]
    assert issue["code"] == "auto_view_scale_conflict"
    assert set(issue["handles"]) == {"221C5", "21EEE"}
    markup = build_markup(modified, profile)
    geometry = markup["views"][0]["geometry"]
    assert geometry["length_unit"] == "drawing_units"
    assert all(item["drawing"] and item["actual"] is None for item in geometry["entities"])
    validate_json(markup, "drawing-markup.schema.json")


def test_views_cli_profile_can_be_replayed_by_markup(tmp_path, sleeve_evidence):
    evidence_path = write_json(tmp_path / "part.evidence.json", sleeve_evidence)
    profile_path = tmp_path / "part.views.json"
    drawing_path = tmp_path / "part.drawing.json"
    assert main(["views", str(evidence_path), "--output", str(profile_path)]) == 0
    assert main(["markup", str(evidence_path), "--views", str(profile_path), "--output", str(drawing_path)]) == 0
    profile = read_json(profile_path)
    assert profile["drawing_sha256"] == sleeve_evidence["source"]["sha256"]
    assert read_json(drawing_path) == build_markup(sleeve_evidence, profile)


def test_small_extraction_z_noise_is_accepted_but_out_of_plane_geometry_is_reported(sleeve_evidence):
    modified = copy.deepcopy(sleeve_evidence)
    offsets = {"21465": 2.3e-13, "21491": 0.01}
    for item in modified["entities"]:
        if item["handle"] in offsets:
            for code, point in item["dxf"]:
                if code in (10, 11):
                    point[2] = offsets[item["handle"]]
    profile = infer_views(modified)
    invalid = next(item for item in profile["diagnostics"] if item["code"] == "auto_view_invalid_contours")
    assert invalid["handles"] == ["21491"]
    view, = build_markup(modified, profile)["views"]
    assert "21465" in {entity["handle"] for entity in view["geometry"]["entities"]}
