import math

import pytest

from markcad.drawing.callouts import (
    clean_callout,
    kind_from_subtypes,
    normalize_callout,
    scan_text_residue,
)


def test_clean_callout_unwraps_mtext_codes():
    raw = r"{\H0.504x;\S+0.10^  0;}"
    assert clean_callout(raw) == "+0.10^0"
    assert clean_callout("%%C<>%%P0.10") == "Ø<>±0.10"
    assert clean_callout(r"A{\fFangSong|b0;向}") == "A向"


def test_quantity_and_diameter_tolerance():
    result = normalize_callout(
        r"2×%%C<>{\H0.504x;\S+0.10^  0;}",
        26.5,
        "mm",
        dimension_kind="diameter",
    )
    assert result["display"] == "2×Ø26.5 +0.10/0"
    assert result["quantity"] == 2
    assert result["kind"] == "diameter"
    assert result["tolerance"] == {"upper": 0.1, "lower": 0.0, "unit": "mm"}
    assert result["issues"] == []


def test_stacked_tolerance_starts_at_zero():
    result = normalize_callout(r"<>{\H0.504x;\S  0^ -0.10;}", 16.5, "mm")
    assert result["display"] == "16.5 +0/-0.10"
    assert result["tolerance"] == {"upper": 0.0, "lower": -0.1, "unit": "mm"}


def test_angular_tolerance_in_arcminutes():
    result = normalize_callout("<>%%P10'", 90.00021, "deg")
    assert result["display"] == "90.00021° ±10′"
    assert result["kind"] == "angle"
    assert result["tolerance"]["upper"] == pytest.approx(10 / 60, abs=1e-9)
    assert result["tolerance"]["lower"] == pytest.approx(-10 / 60, abs=1e-9)
    assert result["tolerance"]["unit"] == "deg"


def test_plain_angle_gets_degree_symbol():
    result = normalize_callout("<>", 2.0, "deg")
    assert result["display"] == "2°"
    assert result["kind"] == "angle"


def test_quantity_angle_and_reference():
    result = normalize_callout("180×<>", 100.0, "deg")
    assert result["display"] == "180×100°"
    assert result["quantity"] == 180
    reference = normalize_callout("(180×<>)", 98.0, "deg")
    assert reference["display"] == "(180×98°)"
    assert reference["reference"] is True
    assert reference["role_hint"] == "reference"


def test_radial_dimension_without_glyph_uses_subtype():
    result = normalize_callout("360×<>", 0.1, "mm", dimension_kind="radius")
    assert result["display"] == "360×0.1"
    assert result["kind"] == "radius"
    assert result["quantity"] == 360


def test_thread_callout():
    result = normalize_callout("M<>×1", 38.0, "mm")
    assert result["display"] == "M38×1"
    assert result["kind"] == "thread"
    assert result["thread"] == {"designation": "M38×1", "pitch_mm": 1.0}
    assert result["role_hint"] == "thread"


def test_across_flats_dimension_preserves_unrecognized_suffixes():
    result = normalize_callout("S<>", 7.0, "mm")
    assert result["display"] == "S7"
    assert result["kind"] == "across_flats"
    assert result["residue"] == []
    unresolved = normalize_callout("S<> 深5", 7.0, "mm")
    assert unresolved["kind"] == "linear"
    assert [item["code"] for item in unresolved["residue"]] == ["depth_annotation", "unparsed_callout"]


def test_reference_dimension():
    result = normalize_callout("(<>)", 28.5, "mm")
    assert result["display"] == "(28.5)"
    assert result["reference"] is True
    assert result["kind"] == "linear"


def test_encoding_loss_is_reported():
    result = normalize_callout("M<>\ufffd1", 38.0, "mm")
    assert "encoding_loss" in result["issues"]


def test_unexpanded_percent_code_is_reported():
    result = normalize_callout("%%X<>", 10.0, "mm")
    assert "unexpanded_code" in result["issues"]


@pytest.mark.parametrize(
    ("raw", "code", "token"),
    [
        ("1.5×Ø14.8", "non_integer_multiplier", "1.5×"),
        ("4-Ø6.6", "dash_quantity", "4-"),
        ("4×Ø6.6 深0", "depth_annotation", "深0"),
        ("G1/2", "pipe_thread_designation", "G1/2"),
        ("2×M18×1.5左", "unparsed_callout", "M×左"),
    ],
)
def test_residue_reports_unstructured_callout_content(raw, code, token):
    result = normalize_callout(raw, 14.8, "mm")
    assert [(item["code"], item["token"]) for item in result["residue"]] == [(code, token)]


@pytest.mark.parametrize(
    ("raw", "quantity", "depth"),
    [
        (r"3×%%C<>{\fFangSong|b0;深}5", 3, 5.0),
        ("4×Ø6.6 深10", 4, 10.0),
        ("Ø12 DEPTH .5 mm", 1, 0.5),
    ],
)
def test_diameter_and_depth_are_separate_fields(raw, quantity, depth):
    result = normalize_callout(raw, 12.0, "mm")
    assert result["kind"] == "diameter"
    assert result["quantity"] == quantity
    assert result["depth_mm"] == depth
    assert result["residue"] == []


@pytest.mark.parametrize("raw", ["Ø12深<>", "Ø12深5或贯通", "3×G3/4(螺纹深9)", "Ø12深5/8"])
def test_ambiguous_depth_is_not_structured(raw):
    result = normalize_callout(raw, 12.0, "mm")
    assert result["depth_mm"] is None
    assert any(item["code"] == "depth_annotation" for item in result["residue"])


def test_residue_is_empty_for_fully_structured_callouts():
    for raw in ("2×Ø26.5 +0.10/0", "Ø39.8 +0/-0.10", "M38×1", "R5", "(48°)"):
        assert normalize_callout(raw, 10.0, "mm")["residue"] == []


def test_tolerance_callout_does_not_leave_diameter_glyph():
    result = normalize_callout(r"%%C<>{\H0.504x;\S  0^ -0.10;}", 39.8, "mm")
    assert result["display"] == "Ø39.8 +0/-0.10"
    assert result["residue"] == []


def test_scan_text_residue_ignores_prose_and_titles():
    assert scan_text_residue("HPb59-1 φ30") == []
    assert scan_text_residue(
        "技术要求：未注尺寸公差按GB/T 1804-m，未注圆角R2，表面镀铬。"
    ) == []


def test_scan_text_residue_reports_short_callout_notes():
    codes = [item["code"] for item in scan_text_residue("1.5×Ø14.8 深2")]
    assert codes == ["non_integer_multiplier", "depth_annotation"]


@pytest.mark.parametrize(
    ("subtypes", "expected"),
    [
        (["AcDbRadialDimension"], "radius"),
        (["AcDbDiametricDimension"], "diameter"),
        (["AcDb2LineAngularDimension"], "angle"),
        (["AcDbAlignedDimension"], None),
        (None, None),
    ],
)
def test_kind_from_subtypes(subtypes, expected):
    assert kind_from_subtypes(subtypes) == expected


def test_angles_are_finite_and_numeric():
    for value in (0.0, 1.0, 90.0, 360.0):
        result = normalize_callout("<>", value, "deg")
        assert math.isfinite(result["tolerance"] or 0.0)
