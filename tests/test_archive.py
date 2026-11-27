import json
from pathlib import Path

from markcad.cli import verify_archive
from markcad.jsonio import read_json, sha256_file


def test_archive_matches_manifest(root):
    manifest = root / "CAD重建与设计语言" / "01_FH8277-01重建案例" / "档案清单.json"
    result = verify_archive(manifest)
    assert result["ok"], result["errors"]
    assert result["entries"] == 19
    assert result["verified"] == 19
    assert result["errors"] == []
    paths = {Path(item["path"]).name for item in result["files"]}
    for expected in (
        "FH 8277-01.dwg",
        "FH 8277-01.SLDPRT",
        "FH 8277-01 - nominal prototype.FCStd",
        "FH 8277-01.evidence.json",
    ):
        assert expected in paths


def test_manifest_hashes_match_project_provenance(root):
    case = root / "CAD重建与设计语言" / "01_FH8277-01重建案例"
    manifest = read_json(case / "档案清单.json")
    design = read_json(root / "designs" / "fh-8277-01.nominal.json")
    drawing = next(item for item in manifest["entries"] if item["role"] == "input"
                   and item["path"].endswith(".dwg"))
    assert drawing["sha256"] == design["source_provenance"]["drawing_sha256"]
    evidence = next(item for item in manifest["entries"]
                    if item["path"].endswith("FH 8277-01.evidence.json"))
    assert sha256_file(case / "输出" / "FH 8277-01.evidence.json") == evidence["sha256"]


def test_archive_detects_tampering(tmp_path):
    manifest_dir = tmp_path / "case"
    manifest_dir.mkdir()
    payload = manifest_dir / "a.txt"
    payload.write_text("archive\n", encoding="utf-8")
    manifest = {
        "case": "test",
        "entries": [{
            "path": "case/a.txt",
            "role": "artifact",
            "bytes": payload.stat().st_size,
            "sha256": sha256_file(payload),
        }],
    }
    manifest_path = manifest_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert verify_archive(manifest_path)["ok"] is True
    payload.write_text("tampered\n", encoding="utf-8")
    result = verify_archive(manifest_path)
    assert result["ok"] is False
    assert result["errors"]