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


def test_closed_straight_polyline_keeps_order_scale_and_dimension_link(sleeve_evidence):
    evidence = copy.deepcopy(sleeve_evidence)
    outer_line = next(item for item in evidence["entities"] if item["handle"] == "21467")
    vertices = [[72.8639, 186.202], [125.264, 186.202], [125.264, 184], [72.8639, 184]]
    polygon = {
        "handle": "AA001", "type": "LWPOLYLINE", "layer": outer_line["layer"], "layout": "Model",
        "dxf": [[0, "LWPOLYLINE"], [70, 1], *[[10, vertex] for vertex in vertices]],
    }
    evidence["entities"].append(polygon)
    markup = build_markup(evidence, infer_views(evidence))
    validate_json(markup, "drawing-markup.schema.json")
    section, = markup["views"]
    geometry = section["geometry"]
    contour = next(item for item in geometry["entities"] if item["handle"] == "AA001")
    assert contour["drawing"] == {"vertices": vertices, "closed": True}
    first, second, *_ = contour["actual"]["vertices"]
    assert second[0] - first[0] == pytest.approx(26.20005)
    link = next(item for item in geometry["links"] if item["annotation_id"] == "dwg:Model:21EEE")
    assert contour["id"] in link["target_ids"]

    polygon["dxf"].insert(3, [42, 0.25])
    unsupported = infer_views(evidence)["diagnostics"]
    assert any(item["code"] == "auto_view_unsupported_curves" and "AA001" in item["handles"]
               for item in unsupported)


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


def test_local_scale_between_views_follows_corroborating_dimensions(sleeve_evidence):
    def record(handle, kind, dxf, layer="粗"):
        return {"handle": handle, "type": kind, "layer": layer, "layout": "Model", "dxf": dxf}

    entities = [
        record("A", "LWPOLYLINE", [[70, 1], [10, [0, 35]], [10, [20, 35]],
                                   [10, [20, 65]], [10, [0, 65]]]),
        record("B", "LWPOLYLINE", [[70, 1], [10, [0, -5]], [10, [38, -5]],
                                   [10, [38, 5]], [10, [0, 5]]]),
        record("C", "TEXT", [[1, "C向 局部"], [10, [8, 67]], [40, 3.5]], "文"),
        record("D", "TEXT", [[1, "Ⅰ"], [10, [8, 21]], [40, 3.5]], "文"),
        record("E", "TEXT", [[1, "2:1"], [10, [12, 21]], [40, 3.5]], "文"),
        record("F", "ATTRIB", [[1, "1:1"], [2, "比例"]], "文"),
    ]
    for handle, start, end, value in [
        ("D1", [0, 35], [20, 35], 20), ("D2", [0, 65], [20, 65], 20),
        ("D3", [0, -5], [38, -5], 19), ("D4", [0, 5], [38, 5], 19),
    ]:
        entities.append(record(handle, "DIMENSION", [[70, 1], [42, value],
                                                       [13, start], [14, end]]))
    evidence = {"source": sleeve_evidence["source"], "entities": entities}
    upper, lower = infer_views(evidence)["views"]
    assert (upper["label"], upper["scale"], upper["label_handles"]) == ("C向 局部", [1, 1], ["C", "F"])
    assert (lower["label"], lower["scale"], lower["label_handles"]) == ("Ⅰ", [2, 1], ["D", "E"])


def test_dimensions_and_leaders_link_to_auxiliary_geometry(sleeve_evidence):
    def line(handle, start, end, layer="粗"):
        return {"handle": handle, "type": "LINE", "layer": layer, "layout": "Model",
                "dxf": [[10, start], [11, end]]}

    evidence = {**sleeve_evidence, "entities": [
        line("A", [20, 0], [20, 30]),
        line("B", [20, 0], [0, 0]),
        line("C", [0, 0], [0, 30]),
        line("D", [0, 30], [20, 30]),
        line("E", [8, 12], [20, 12], "双"),
        line("F", [8, 22], [20, 22], "双"),
        {"handle": "10", "type": "DIMENSION", "layer": "标", "layout": "Model",
         "dxf": [[70, 0], [1, "%%C<>"], [42, 10], [50, 1.5708], [13, [20, 12]], [14, [20, 22]]]},
        {"handle": "11", "type": "MULTILEADER", "layer": "标", "layout": "Model",
         "dxf": [[304, "刀具轨迹"], [304, "LEADER_LINE{"], [10, [12, 12, 0]]]},
    ]}
    markup = build_markup(evidence, infer_views(evidence))
    validate_json(markup, "drawing-markup")
    view, = markup["views"]
    links = {item["annotation_id"]: item["target_ids"] for item in view["geometry"]["links"]}
    assert links["dwg:Model:10"] == ["dwg:Model:E", "dwg:Model:F"]
    assert links["dwg:Model:11"] == ["dwg:Model:E"]
    text, = markup["texts"]
    assert text["plain_text"] == "刀具轨迹"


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
