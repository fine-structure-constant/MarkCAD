"""Read native DWG annotations with the installed AutoCAD Core Console."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


SCRIPT = r'''
(setvar "CMDECHO" 0)
(defun cad-record (en / item keep)
  (setq item (entget en))
  (setq keep '(0 1 2 3 5 6 7 8 10 11 12 13 14 15 16 40 41 42 43 50 51 62 66 70 71 72 73 74 100 210 300 301 302 304 410))
  (princ "\nCW_ENTITY ")
  (prin1 (vl-remove-if-not '(lambda (pair) (member (car pair) keep)) item))
  (terpri))
(princ (strcat "\nCW_SETTINGS " (vl-prin1-to-string (mapcar '(lambda (key) (cons key (getvar key))) '("INSUNITS" "MEASUREMENT" "DIMASSOC" "DWGCODEPAGE"))) "\n"))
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
(princ "\nCW_DONE\n")
_.QUIT
_Y

'''

TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]|[^\s()]+')
ESCAPE = re.compile(r'\\(["\\nrt])')


def dxf_pairs(serialized):
    tokens = iter(TOKEN.findall(serialized))

    def read(token):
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

    pairs = read(next(tokens))
    return [[pair[0], pair[2] if len(pair) == 3 and pair[1] == "." else pair[1:]] for pair in pairs]


def parse_console(log):
    if "\nCW_DONE\n" not in log.replace("\r\n", "\n"):
        raise RuntimeError(f"AutoCAD extraction did not complete. Console tail:\n{log[-3000:]}")
    settings = {}
    records = []
    counts = Counter()
    for line in log.splitlines():
        if line.startswith("CW_SETTINGS ("):
            settings = dict(dxf_pairs(line.removeprefix("CW_SETTINGS ")))
        if not line.startswith("CW_ENTITY ("):
            continue
        pairs = dxf_pairs(line.removeprefix("CW_ENTITY "))
        groups = dict(pairs)
        counts[groups[0]] += 1
        # Retain repeated groups, including long MTEXT chunks and entity coordinates.
        records.append({
            "handle": groups[5], "type": groups[0], "layer": groups.get(8),
            "layout": groups.get(410), "dxf": pairs,
        })
    if not settings or not records:
        raise RuntimeError("AutoCAD completed without emitting drawing settings or entities.")
    return {"settings": settings, "entity_counts": dict(sorted(counts.items())), "entities": records}


def extract(drawing, console, language):
    with tempfile.TemporaryDirectory(prefix="cad-workflow-") as scratch:
        scratch = Path(scratch)
        copy = scratch / "source.dwg"
        script = scratch / "extract.scr"
        shutil.copyfile(drawing, copy)
        digest = hashlib.sha256(copy.read_bytes()).hexdigest()
        script.write_text(SCRIPT, encoding="ascii")
        run = subprocess.run(
            [str(console), "/i", str(copy), "/s", str(script), "/l", language],
            cwd=scratch, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60,
        )
    encoding = "utf-16-le" if run.stdout.count(b"\0") > len(run.stdout) / 4 else "utf-8"
    log = run.stdout.decode(encoding, errors="replace")
    if run.returncode:
        raise RuntimeError(f"AutoCAD exited with code {run.returncode}. Console tail:\n{log[-3000:]}")
    evidence = parse_console(log)
    evidence["source"] = {"file": drawing.name, "sha256": digest}
    return evidence


def annotation_summary(evidence):
    dimensions = []
    text = []
    for record in evidence["entities"]:
        groups = dict(record["dxf"])
        kind = record["type"]
        if kind == "DIMENSION":
            angular = (groups.get(70, 0) & 15) in (2, 5)
            measurement = groups.get(42)
            dimensions.append({
                "handle": record["handle"], "block": groups.get(2), "flags": groups.get(70),
                "measurement": round(math.degrees(measurement), 6) if angular and measurement is not None else measurement,
                "measurement_unit": "deg" if angular else "drawing_units",
                "text_override": groups.get(1, ""), "anchor": groups.get(10),
            })
        elif kind in ("ATTRIB", "TEXT", "MTEXT", "MULTILEADER"):
            content = "".join(value for code, value in record["dxf"] if code in (1, 3, 304) and isinstance(value, str))
            if content:
                text.append({"handle": record["handle"], "type": kind, "tag": groups.get(2), "content": content})
    return {"source": evidence["source"], "settings": evidence["settings"], "dimensions": dimensions, "text": text}


def save_json(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("drawing", type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--annotations", type=Path, help="Write a smaller annotation-only file for drawing review.")
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    evidence = extract(args.drawing, Path(config["autocad_console"]), config["autocad_language"])
    save_json(args.output, evidence)
    if args.annotations:
        save_json(args.annotations, annotation_summary(evidence))
    print(f"Read {len(evidence['entities'])} entities, including {evidence['entity_counts'].get('DIMENSION', 0)} dimensions.")


if __name__ == "__main__":
    main()
