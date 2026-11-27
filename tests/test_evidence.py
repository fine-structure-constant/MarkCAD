from pathlib import Path

import pytest

from markcad.drawing.evidence import (
    _decode_console,
    dxf_pairs,
    extract_drawing,
    read_records,
)
from markcad.errors import ExtractionError


def _record_file(tmp_path: Path, body: str, encoding: str = "gb18030") -> Path:
    settings = (
        'CW_SETTINGS (("INSUNITS" . 4) ("MEASUREMENT" . 1) '
        '("DIMASSOC" . 1) ("DWGCODEPAGE" . "ANSI_936"))\n'
    )
    path = tmp_path / "records.txt"
    path.write_bytes((settings + body + "CW_DONE\n").encode(encoding))
    return path


def test_records_use_drawing_code_page(tmp_path):
    body = (
        'CW_ENTITY ((0 . "TEXT") (5 . "A1") (8 . "标注") (410 . "Model") (1 . "外壳"))\n'
        'CW_ENTITY ((0 . "DIMENSION") (5 . "A2") (410 . "Model") (42 . 83.0) (1 . ""))\n'
    )
    settings, records, encoding, diagnostics = read_records(_record_file(tmp_path, body))
    assert settings["DWGCODEPAGE"] == "ANSI_936"
    assert encoding == "gb18030"
    assert diagnostics == []
    assert records[0]["layer"] == "标注"
    assert dict(records[0]["dxf"])[1] == "外壳"
    assert records[1]["type"] == "DIMENSION"
    assert dict(records[1]["dxf"])[42] == 83.0


def test_explicit_encoding_overrides_code_page(tmp_path):
    body = 'CW_ENTITY ((0 . "TEXT") (5 . "A1") (1 . "外壳"))\n'
    path = tmp_path / "records.txt"
    settings = 'CW_SETTINGS (("DWGCODEPAGE" . "ANSI_936"))\n'
    path.write_bytes((settings + body + "CW_DONE\n").encode("utf-8"))
    _, records, encoding, diagnostics = read_records(path, encoding="utf-8")
    assert encoding == "utf-8"
    assert dict(records[0]["dxf"])[1] == "外壳"
    assert diagnostics == []


def test_missing_done_marker_is_rejected(tmp_path):
    path = tmp_path / "records.txt"
    path.write_text(
        'CW_SETTINGS (("DWGCODEPAGE" . "ANSI_936"))\n'
        'CW_ENTITY ((0 . "TEXT") (5 . "A1"))\n',
        encoding="ascii",
    )
    with pytest.raises(ExtractionError, match="CW_DONE"):
        read_records(path)


def test_missing_handle_is_rejected(tmp_path):
    path = tmp_path / "records.txt"
    path.write_text(
        'CW_SETTINGS (("DWGCODEPAGE" . "ANSI_936"))\n'
        'CW_ENTITY ((0 . "TEXT"))\n'
        "CW_DONE\n",
        encoding="ascii",
    )
    with pytest.raises(ExtractionError, match="group 5"):
        read_records(path)


def test_empty_records_are_rejected(tmp_path):
    path = tmp_path / "records.txt"
    path.write_text(
        'CW_SETTINGS (("DWGCODEPAGE" . "ANSI_936"))\nCW_DONE\n', encoding="ascii"
    )
    with pytest.raises(ExtractionError, match="no entities"):
        read_records(path)


def test_dxf_pairs_parse_vectors_and_escapes():
    pairs = dxf_pairs('((0 . "TEXT") (5 . "A1") (10 1.5 2.5 3.5) (1 . "a\\"b"))')
    assert pairs == [[0, "TEXT"], [5, "A1"], [10, [1.5, 2.5, 3.5]], [1, 'a"b']]


def test_console_decode_handles_utf16_and_ansi():
    text = "CW_DONE\nNo user profile found\n"
    assert _decode_console(text.encode("utf-16-le")) == text
    assert _decode_console(b"Command: CW_DONE\n") == "Command: CW_DONE\n"


def test_extract_drawing_validates_paths(tmp_path):
    drawing = tmp_path / "missing.dwg"
    console = tmp_path / "missing.exe"
    with pytest.raises(ExtractionError, match="Drawing not found"):
        extract_drawing(drawing, console)
    drawing.write_bytes(b"AC1027")
    with pytest.raises(ExtractionError, match="AutoCAD console not found"):
        extract_drawing(drawing, console)