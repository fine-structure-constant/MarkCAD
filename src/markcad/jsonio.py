"""JSON I/O, hashing and schema validation helpers."""

from __future__ import annotations

import hashlib
import json
from importlib import resources
from pathlib import Path
from typing import Any

from .errors import ValidationError


def read_json(path: Path | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: Path | str, content: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(content, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def sha256_file(path: Path | str, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_schema(name: str) -> dict[str, Any]:
    if not name.endswith(".schema.json"):
        name += ".schema.json"
    resource = resources.files("markcad.schemas").joinpath(name)
    return json.loads(resource.read_text(encoding="utf-8"))


def validate_json(instance: Any, schema_name: str) -> None:
    """Validate against a bundled schema and raise one readable error."""
    try:
        import jsonschema
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise ValidationError(
            "jsonschema is required for schema validation; install markcad with its dependencies"
        ) from exc
    validator = jsonschema.Draft202012Validator(load_schema(schema_name))
    errors = sorted(validator.iter_errors(instance), key=lambda error: list(error.absolute_path))
    if not errors:
        return
    lines = []
    for error in errors[:20]:
        location = "/".join(str(part) for part in error.absolute_path) or "<root>"
        lines.append(f"{location}: {error.message}")
    if len(errors) > 20:
        lines.append(f"... and {len(errors) - 20} more")
    raise ValidationError(f"{schema_name} validation failed:\n" + "\n".join(lines))