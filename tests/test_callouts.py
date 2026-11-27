import math

import pytest

from markcad.drawing.callouts import (
    clean_callout,
    kind_from_subtypes,
    normalize_callout,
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