"""Extract DWG entities through the AutoCAD Core Console.

The console replaces non-ANSI characters on stdout with U+FFFD. The AutoLISP
script therefore writes records to a file using the drawing's ANSI code page,
and the reader decodes that file with ``DWGCODEPAGE``. This preserves Chinese
labels that earlier console-only extraction lost.
"""

from __future__ import annotations

from collections import Counter
import json
import locale
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .. import __version__
from ..errors import ExtractionError
from ..jsonio import sha256_file

LISP_TEMPLATE = r'''
(setvar "CMDECHO" 0)
(setq out (open "__OUTPUT__" "w"))
(defun cad-record (en / item keep)
  (setq item (entget en))
  (setq keep '(0 1 2 3 5 6 7 8 10 11 12 13 14 15 16 40 41 42 43 50 51 62 66 70 71 72 73 74 100 210 300 301 302 304 410))
  (write-line (strcat "CW_ENTITY " (vl-prin1-to-string (vl-remove-if-not '(lambda (pair) (member (car pair) keep)) item))) out))
(write-line (strcat "CW_SETTINGS " (vl-prin1-to-string (mapcar '(lambda (key) (cons key (getvar key))) '("INSUNITS" "MEASUREMENT" "DIMASSOC" "DWGCODEPAGE")))) out)
(setq ss (ssget "_X") i 0)
(while (and ss (< i (sslength ss)))
  (setq en (ssname ss i) data (entget en) i (1+ i))
  (cad-record en)
  (if (and (= "INSERT" (cdr (assoc 0 data))) (= 1 (cdr (assoc 66 data))))
    (progn
      (setq att (entnext en))
      (while (and att (= "ATTRIB" (cdr (assoc 0 (entget att)))))
        (cad-record att)
        (setq att (entnext att))))))
(write-line "CW_DONE" out)
(close out)
(princ "\nCW_DONE\n")
_.QUIT
_Y

'''

TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]|[^\s()]+')
ESCAPE = re.compile(r'\\(["\\nrt])')

CODE_PAGE_ENCODINGS = {
    "ANSI_936": "gb18030",
    "ANSI_950": "cp950",
    "ANSI_932": "cp932",
    "ANSI_949": "cp949",
    "ANSI_1252": "cp1252",
    "UTF-8": "utf-8",
}


def dxf_pairs(serialized: str) -> list[list]:
    tokens = iter(TOKEN.findall(serialized))

    def read(token: str):
        if token == "(":
            values = []
            for next_token in tokens:
                if next_token == ")":
                    return values
                values.append(read(next_token))
            raise ValueError("Unterminated DXF record")
        if token.startswith('"'):
            escapes = {"n": "\n", "r": "\r", "t": "\t"}
            return ESCAPE.sub(lambda match: escapes.get(match[1], match[1]), token[1:-1])
        try:
            return int(token)
        except ValueError:
            try:
                return float(token)
            except ValueError:
                return token

    parsed = read(next(tokens))
    return [
        [pair[0], pair[2] if len(pair) == 3 and pair[1] == "." else pair[1:]]
        for pair in parsed
    ]


def _decode_console(raw: bytes) -> str:
    if raw.count(b"\0") > len(raw) / 4:
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode(locale.getpreferredencoding(False), errors="replace")


def _encoding_for(code_page: str | None, override: str | None) -> str:
    if override:
        return override
    if code_page:
        return CODE_PAGE_ENCODINGS.get(str(code_page).upper(), "gb18030")
    return "gb18030"


def read_records(path: Path, encoding: str | None = None) -> tuple[dict, list[dict], str, list[dict]]:
    """Read the AutoLISP record file and return settings, entities, encoding, diagnostics."""
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    lines = raw.splitlines()
    if not lines:
        raise ExtractionError("AutoCAD wrote an empty record file.")
    first_line = lines[0].decode("ascii", errors="replace").strip()
    if not first_line.startswith("CW_SETTINGS "):
        raise ExtractionError("The record file does not start with drawing settings.")
    try:
        settings = dict(dxf_pairs(first_line.removeprefix("CW_SETTINGS ")))
    except (ValueError, IndexError) as exc:
        raise ExtractionError(f"Could not parse drawing settings: {exc}") from exc

    chosen = _encoding_for(settings.get("DWGCODEPAGE"), encoding)
    try:
        text = raw.decode(chosen)
        encoding_used = chosen
        diagnostics: list[dict] = []
    except UnicodeDecodeError:
        text = raw.decode("gb18030", errors="replace")
        encoding_used = "gb18030"
        diagnostics = [{
            "code": "encoding_fallback",
            "severity": "warning",
            "message": f"Could not decode records as {chosen}; used gb18030 with replacement.",
        }]

    if "\ufffd" in text:
        diagnostics.append({
            "code": "encoding_loss",
            "severity": "warning",
            "message": "Extracted text contains U+FFFD; verify the drawing code page or console setup.",
        })
    if "CW_DONE" not in text.splitlines()[-1:]:
        raise ExtractionError("The AutoLISP extraction did not finish; the record file has no CW_DONE marker.")

    records = []
    counts: Counter[str] = Counter()
    for line in text.splitlines():
        if not line.startswith("CW_ENTITY "):
            continue
        try:
            pairs = dxf_pairs(line.removeprefix("CW_ENTITY "))
        except (ValueError, IndexError) as exc:
            raise ExtractionError(f"Could not parse an entity record: {exc}") from exc
        groups = dict(pairs)
        if 5 not in groups:
            raise ExtractionError(f"An entity record has no group 5 handle: {line[:120]}")
        counts[groups[0]] += 1
        records.append({
            "handle": str(groups[5]),
            "type": groups[0],
            "layer": groups.get(8),
            "layout": groups.get(410),
            "dxf": pairs,
        })
    if not records:
        raise ExtractionError("AutoCAD returned no entities.")
    return settings, records, encoding_used, diagnostics


def extract_drawing(
    drawing: Path | str,
    console: Path | str,
    language: str = "zh-CN",
    *,
    timeout: int = 120,
    encoding: str | None = None,
) -> dict:
    drawing = Path(drawing)
    console = Path(console)
    if not drawing.is_file():
        raise ExtractionError(f"Drawing not found: {drawing}")
    if not console.is_file():
        raise ExtractionError(f"AutoCAD console not found: {console}")

    scratch = Path(tempfile.mkdtemp(prefix="markcad-extract-"))
    try:
        copy = scratch / "source.dwg"
        script = scratch / "extract.scr"
        records_path = scratch / "records.txt"
        shutil.copyfile(drawing, copy)
        script.write_text(
            LISP_TEMPLATE.replace("__OUTPUT__", records_path.as_posix()),
            encoding="ascii",
        )
        try:
            run = subprocess.run(
                [str(console), "/i", str(copy), "/s", str(script), "/l", language],
                cwd=scratch,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise ExtractionError(
                f"AutoCAD console timed out after {timeout} s while reading {drawing.name}."
            ) from exc
        log = _decode_console(run.stdout)
        if run.returncode:
            raise ExtractionError(
                f"AutoCAD exited with code {run.returncode}.\nConsole tail:\n{log[-3000:]}"
            )
        if not records_path.is_file():
            raise ExtractionError(
                "AutoCAD finished without writing records. "
                f"Check that the console has a valid user profile.\nConsole tail:\n{log[-3000:]}"
            )
        settings, records, encoding_used, diagnostics = read_records(records_path, encoding)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    with drawing.open("rb") as stream:
        header = stream.read(6).decode("ascii", errors="replace")
    source = {
        "file": drawing.name,
        "sha256": sha256_file(drawing),
        "bytes": drawing.stat().st_size,
        "format_code": header,
        "encoding": encoding_used,
        "console": str(console),
        "language": language,
    }
    return {
        "format": "cad-drawing-evidence",
        "version": 1,
        "generated_by": f"markcad {__version__}",
        "source": source,
        "settings": settings,
        "entity_counts": dict(sorted(Counter(record["type"] for record in records).items())),
        "entities": records,
        "diagnostics": diagnostics,
    }


def load_evidence(path: Path | str) -> dict:
    content = json.loads(Path(path).read_text(encoding="utf-8"))
    if "entities" not in content or "source" not in content:
        raise ExtractionError(f"Not a drawing evidence file: {path}")
    return content