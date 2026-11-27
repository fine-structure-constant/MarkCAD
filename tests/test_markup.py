import copy
import json

import pytest

from markcad.drawing.markup import build_markup
from markcad.errors import ValidationError
from markcad.jsonio import validate_json

EXPECTED_VIEWS = {"main-section": 32, "view-a": 7, "detail-a": 6, "detail-i": 4}


def test_markup_covers_the_drawing(markup):
    assert markup["format"] == "cad-drawing-markup"
    assert markup["version"] == 1
    assert markup["length_unit"] == "mm"
    assert markup["source"]["sha256"] == (
        "0dbd215515b1a608a9a8938ad040cec7ef7900035b44018f3c9dd455c4c7796e"
    )
    assert len(markup["dimensions"]) == 49
    assert len(markup["texts"]) == 23
    assert len(markup["views"]) == 4
    validate_json(markup, "drawing-markup.schema.json")


def test_every_dimension_has_exactly_one_view(markup):
    seen = {}
    for view in markup["views"]:
        for dimension_id in view["dimension_ids"]:
            assert dimension_id not in seen
            seen[dimension_id] = view["id"]
    assert len(seen) == 49
    assert {view["id"]: len(view["dimension_ids"]) for view in markup["views"]} == EXPECTED_VIEWS
    assert all(view["status"] == "confirmed" for view in markup["views"])


def test_dimension_semantics(markup):
    by_handle = {item["raw_entity"]["handle"]: item for item in markup["dimensions"]}
    side_hole = by_handle["24FB2"]
    assert side_hole["id"] == "dwg:Model:24FB2"
    assert side_hole["measured_value"] == {"value": 26.5, "unit": "mm"}
    assert side_hole["normalized"]["quantity"] == 2
    assert side_hole["normalized"]["kind"] == "diameter"
    assert side_hole["normalized"]["tolerance"] == {"upper": 0.1, "lower": 0.0, "unit": "mm"}
    assert side_hole["views"] == ["view-a"]
    angle = by_handle["21CF4"]
    assert angle["normalized"]["kind"] == "angle"
    assert angle["normalized"]["tolerance"]["upper"] == pytest.approx(10 / 60)
    thread = by_handle["26415"]
    assert thread["normalized"]["kind"] == "thread"
    assert thread["normalized"]["thread"]["designation"] == "M38×1"
    reference = by_handle["21C3B"]
    assert reference["normalized"]["reference"] is True
    assert reference["measured_value"]["value"] == 28.5
    assert by_handle["23E3D"]["measured_value"] == {"value": 83.0, "unit": "mm"}


def test_texts_preserve_chinese(markup):
    plain = [item["plain_text"] for item in markup["texts"]]
    assert any("外" in text and "壳" in text for text in plain)
    assert any("锻造" in text for text in plain)
    assert any("A向" in text for text in plain)
    assert any("技术要求" in text for text in plain)


def test_legacy_evidence_is_flagged(markup):
    codes = [item["code"] for item in markup["diagnostics"]]
    assert codes == ["legacy_evidence"]
    assert not any(item["severity"] in ("warning", "error") for item in markup["diagnostics"])


def test_unknown_view_handles_are_diagnosed(evidence):
    profile = {
        "views": [{
            "id": "broken",
            "label": "broken",
            "scale": [1, 1],
            "label_handles": ["ZZZZZ"],
            "dimension_handles": ["TTTTT", "27FEC"],
        }]
    }
    markup = build_markup(evidence, profile)
    codes = {item["code"] for item in markup["diagnostics"]}
    assert {"view_handle_missing", "view_handle_not_dimension", "unassigned_dimensions"} <= codes
    assert markup["views"][0]["status"] == "needs_review"


def test_duplicate_view_ids_are_rejected(evidence):
    profile = {"views": [
        {"id": "same", "scale": [1, 1]},
        {"id": "same", "scale": [1, 1]},
    ]}
    with pytest.raises(ValidationError, match="missing or duplicated"):
        build_markup(evidence, profile)


def test_unknown_units_are_reported(evidence):
    legacy = copy.deepcopy(evidence)
    legacy["settings"]["INSUNITS"] = 0
    markup = build_markup(legacy)
    assert markup["length_unit"] == "drawing_units"
    assert any(item["code"] == "unknown_insunits" for item in markup["diagnostics"])


def test_missing_source_is_rejected():
    with pytest.raises(ValidationError, match="source.file"):
        build_markup({"entities": [{"handle": "A1", "type": "TEXT"}]})


def test_dimension_without_measurement_is_reported():
    evidence = {
        "format": "cad-drawing-evidence",
        "source": {"file": "x.dwg", "sha256": "a" * 64},
        "settings": {"INSUNITS": 4},
        "entities": [{
            "handle": "A1",
            "type": "DIMENSION",
            "layout": "Model",
            "dxf": [[0, "DIMENSION"], [5, "A1"], [1, "<>"]],
        }],
        "entity_counts": {"DIMENSION": 1},
    }
    markup = build_markup(evidence)
    assert markup["dimensions"] == []
    assert any(item["code"] == "dimension_without_measurement" for item in markup["diagnostics"])


def test_markup_is_json_serialisable(markup):
    text = json.dumps(markup, ensure_ascii=False)
    assert "外" in text and "壳" in text
    assert "M38×1" in text