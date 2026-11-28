"""Declare which design fields each CAD backend actually executes.

`markcad check` uses this manifest to reject geometry fields that would be
silently ignored by the compiler. The backend must implement every field
listed as executed; fields listed as unsupported produce a hard error, and
known-but-unused fields produce a warning.
"""

from __future__ import annotations

from typing import Any

BACKEND_NAME = "freecad"

# Provenance and display fields never affect geometry; every operation accepts them.
COMMON_METADATA = {"name", "label", "operation", "evidence", "note", "visibility"}

OPERATIONS: dict[str, dict[str, Any]] = {
    "cylinder": {
        "executed": {"diameter", "height", "z", "rotation_y"},
        "metadata": set(),
        "ignored": {
            "base": "the backend builds a primitive cylinder and does not use a base object",
            "tool": "the backend builds a primitive cylinder and does not use a tool object",
        },
        "unsupported": {},
    },
    "fuse": {
        "executed": {"base", "tool"},
        "metadata": set(),
        "ignored": {},
        "unsupported": {},
    },
    "cut": {
        "executed": {"base", "tool"},
        "metadata": set(),
        "ignored": {},
        "unsupported": {},
    },
    "revolve": {
        "executed": {"profile", "axis"},
        "metadata": {"profile_note"},
        "ignored": {},
        "unsupported": {
            "start_angle_deg": (
                "the backend revolves the full profile 360° about Z and has no "
                "start-angle support; model a partial revolve only after the backend "
                "implements it, or record the simplification in omissions"
            ),
            "sweep_angle_deg": (
                "the backend always revolves 360° about Z; a partial sweep would "
                "silently become a closed ring, so it must not be ignored"
            ),
            "angle_deg": "the backend always revolves 360° about Z",
            "angle": "the backend always revolves 360° about Z",
        },
    },
    "serrate": {
        "executed": {
            "base", "count", "pitch", "tip_diameter", "corner_radius",
            "flank_angle_deg", "start_z", "height",
        },
        "metadata": set(),
        "ignored": {},
        "unsupported": {},
    },
    "thread_cut": {
        "executed": {
            "major_diameter", "pilot_diameter", "pitch", "length", "origin",
            "rotation", "pilot_start", "pilot_length", "entry_chamfer",
        },
        "metadata": {"callout"},
        "ignored": {},
        "unsupported": {},
    },
}


def feature_audit(feature: dict) -> list[dict]:
    """Return field-level issues for one feature; no issues means fully executed."""
    operation = feature.get("operation")
    spec = OPERATIONS.get(operation)
    if spec is None:
        return []
    name = feature.get("name", "<unnamed>")
    issues = []
    for field in feature:
        if field in COMMON_METADATA or field in spec["executed"] or field in spec["metadata"]:
            continue
        if field in spec["ignored"]:
            issues.append({
                "severity": "warning",
                "code": "unused_feature_field",
                "field": field,
                "message": (
                    f"Feature {name!r} sets {operation}.{field}, but the "
                    f"{BACKEND_NAME} backend does not use it: {spec['ignored'][field]}."
                ),
            })
            continue
        reason = spec["unsupported"].get(field)
        if reason is None:
            reason = (
                f"the {BACKEND_NAME} backend has no declared capability for this field; "
                "remove it or record the simplification in omissions"
            )
        issues.append({
            "severity": "error",
            "code": "unsupported_feature_field",
            "field": field,
            "message": (
                f"Feature {name!r} sets {operation}.{field}, but {reason}."
            ),
        })
    return issues


def capability_manifest() -> dict:
    """Serializable view of the backend contract for check reports."""
    return {
        "backend": BACKEND_NAME,
        "operations": {
            operation: {
                "executed": sorted(spec["executed"]),
                "ignored": sorted(spec["ignored"]),
                "unsupported": sorted(spec["unsupported"]),
            }
            for operation, spec in OPERATIONS.items()
        },
    }