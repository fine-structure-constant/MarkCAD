from markcad.coverage import build_coverage
from markcad.design import check_design


def _dimension(handle: str, callout: str = "10", residue: list | None = None) -> dict:
    return {
        "id": f"dwg:Model:{handle}",
        "raw_entity": {"layout": "Model", "handle": handle, "type": "DIMENSION"},
        "drawing_callout": callout,
        "views": ["view-1"],
        "residue": residue or [],
    }


def _text(handle: str, plain: str, residue: list | None = None) -> dict:
    return {
        "id": f"dwg:Model:{handle}",
        "type": "TEXT",
        "content": plain,
        "plain_text": plain,
        "residue": residue or [],
    }


def _residue() -> list[dict]:
    return [{"code": "unparsed_callout", "token": "深10", "message": "unrepresented depth"}]


def test_ledger_statuses_follow_usage_residue_and_waivers():
    markup = {
        "dimensions": [
            _dimension("A"),
            _dimension("B"),
            _dimension("C", "4×Ø6.6 深10", _residue()),
            _dimension("D"),
            _dimension("E"),
            _dimension("F"),
        ],
        "texts": [_text("G", "12"), _text("H", "G1/2", _residue())],
    }
    design = {
        "dimensions": {
            "Used": {"source_dimension": "dwg:Model:A"},
            "FromText": {"source_text": "dwg:Model:G"},
        },
        "reference_checks": [{"name": "Derived", "source_dimension": "dwg:Model:E"}],
        "features": [{"name": "Hole", "evidence": ["F"]}],
        "waivers": [{"source": "dwg:Model:D", "reason": "Not modeled in this scope."}],
    }
    coverage = build_coverage(design, markup)
    status = {entry["id"]: entry["status"] for entry in coverage["dimensions"]}
    assert status["dwg:Model:A"] == "used"
    assert status["dwg:Model:B"] == "redundant"
    assert status["dwg:Model:C"] == "unresolved"
    assert status["dwg:Model:D"] == "waived"
    assert status["dwg:Model:E"] == "used"
    assert status["dwg:Model:F"] == "used"
    assert {entry["id"]: entry["status"] for entry in coverage["texts"]} == {
        "dwg:Model:G": "used",
        "dwg:Model:H": "unresolved",
    }
    assert coverage["summary"] == {
        "used": 4, "redundant": 1, "waived": 1, "unresolved": 2,
    }


def test_used_dimension_with_residue_stays_unresolved():
    markup = {"dimensions": [_dimension("A", "2×M18×1.5左", _residue())], "texts": []}
    design = {"dimensions": {"Thread": {"source_dimension": "dwg:Model:A"}}}
    coverage = build_coverage(design, markup)
    entry = coverage["dimensions"][0]
    assert entry["status"] == "unresolved"
    assert entry["used_by"] == ["dimension:Thread"]


def test_waiver_resolves_residue_on_used_dimension():
    markup = {"dimensions": [_dimension("A", "2.7(机加工)抛光后", _residue())], "texts": []}
    design = {
        "dimensions": {"Wall": {"source_dimension": "dwg:Model:A"}},
        "waivers": [{"source": "dwg:Model:A", "reason": "Process state only; final wall modeled."}],
    }
    coverage = build_coverage(design, markup)
    entry = coverage["dimensions"][0]
    assert entry["status"] == "waived"
    assert entry["used_by"] == ["dimension:Wall"]
    assert entry["waiver"] == "Process state only; final wall modeled."


def test_waiver_must_reference_markup(markup, design):
    waivered = design | {
        "waivers": [{"source": "dwg:Model:NOPE", "reason": "Not modeled."}]
    }
    report = check_design(waivered, markup)
    assert not report["ok"]
    assert any(item["code"] == "unknown_waiver_source" for item in report["errors"])


def test_valid_waiver_marks_dimension_waived(markup, design):
    waived_id = next(
        entry["id"] for entry in build_coverage(design, markup)["dimensions"]
        if entry["status"] == "redundant"
    )
    waivered = design | {
        "waivers": [{"source": waived_id, "reason": "Covered by the general tolerance."}]
    }
    report = check_design(waivered, markup)
    assert report["ok"]
    entry = next(item for item in report["coverage"]["dimensions"] if item["id"] == waived_id)
    assert entry["status"] == "waived"
    assert entry["waiver"] == "Covered by the general tolerance."