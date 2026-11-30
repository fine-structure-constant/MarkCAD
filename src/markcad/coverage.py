"""Reconcile drawing-markup handles with the dimensions a design uses."""

from __future__ import annotations

STATUSES = ("used", "redundant", "waived", "unresolved")


def _handle(item: dict) -> str:
    handle = (item.get("raw_entity") or {}).get("handle") or item.get("handle")
    if handle:
        return str(handle)
    source_id = str(item.get("id") or "")
    return source_id.rsplit(":", 1)[-1]


def _handle_index(items: list[dict]) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for item in items:
        source_id = item.get("id")
        if source_id:
            index.setdefault(_handle(item), []).append(source_id)
    return index


def _usage(design: dict, markup: dict) -> dict[str, list[str]]:
    """Collect every markup id a design dimension, check or feature refers to."""
    by_handle = _handle_index(list(markup.get("dimensions") or []))
    by_handle.update(_handle_index(list(markup.get("texts") or [])))
    used: dict[str, list[str]] = {}

    def note(source_id: str, label: str) -> None:
        labels = used.setdefault(source_id, [])
        if label not in labels:
            labels.append(label)

    for name, spec in (design.get("dimensions") or {}).items():
        for field in ("source_dimension", "source_text"):
            if spec.get(field):
                note(str(spec[field]), f"dimension:{name}")
    for check in design.get("reference_checks") or []:
        if check.get("source_dimension"):
            note(str(check["source_dimension"]), f"reference_check:{check.get('name', '')}")
    for feature in design.get("features") or []:
        label = f"feature:{feature.get('name', '')}"
        for handle in feature.get("evidence") or []:
            for source_id in by_handle.get(str(handle), []):
                note(source_id, label)
    return used


def _waivers(design: dict) -> dict[str, str]:
    return {
        str(waiver["source"]): str(waiver.get("reason", ""))
        for waiver in design.get("waivers") or []
        if waiver.get("source")
    }


def _entry(item: dict, kind: str, used: dict[str, list[str]], waivers: dict[str, str],
           *, depth_bound: bool = False) -> dict:
    source_id = str(item.get("id"))
    residue = list(item.get("residue") or [])
    depth = (item.get("normalized") or {}).get("depth_mm")
    if depth is not None and not depth_bound:
        residue.append({
            "code": "unbound_depth",
            "token": f"{depth} mm depth",
            "message": "Bind a parameter to source_field depth, or record why the depth is waived.",
        })
    if source_id in waivers and (residue or source_id not in used):
        status = "waived"
    elif residue:
        status = "unresolved"
    elif source_id in used:
        status = "used"
    else:
        status = "redundant"
    entry = {
        "id": source_id,
        "kind": kind,
        "handle": _handle(item),
        "callout": str(item.get("drawing_callout") or item.get("plain_text") or ""),
        "views": list(item.get("views") or []),
        "status": status,
        "used_by": list(used.get(source_id, [])),
        "residue": residue,
    }
    if status == "waived":
        entry["waiver"] = waivers[source_id]
    return entry


def build_coverage(design: dict, markup: dict) -> dict:
    """Return a per-handle ledger of used, redundant, waived and unresolved evidence."""
    used = _usage(design, markup)
    waivers = _waivers(design)
    bound_depths = {
        spec["source_dimension"]
        for spec in (design.get("dimensions") or {}).values()
        if spec.get("source_field") == "depth" and spec.get("source_dimension")
    }
    dimensions = [
        _entry(item, "dimension", used, waivers, depth_bound=item.get("id") in bound_depths)
        for item in markup.get("dimensions") or []
    ]
    texts = []
    for item in markup.get("texts") or []:
        entry = _entry(item, "text", used, waivers)
        if entry["status"] != "redundant":
            texts.append(entry)
    summary = {status: 0 for status in STATUSES}
    for entry in dimensions + texts:
        summary[entry["status"]] += 1
    return {
        "summary": summary,
        "dimensions": dimensions,
        "texts": texts,
    }
