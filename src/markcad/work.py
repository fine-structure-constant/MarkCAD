"""Schedule, validate and checkpoint one modeling stage at a time."""

from __future__ import annotations

from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .capabilities import OPERATIONS
from .design import check_design
from .errors import MarkcadError, ValidationError
from .jsonio import read_json, sha256_file, validate_json, write_json


def _read(path: Path) -> dict:
    try:
        return read_json(path)
    except (OSError, ValueError) as exc:
        raise ValidationError(f"Cannot read {path}: {exc}") from exc


def _digest(value) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _references(stage: dict) -> set[str]:
    return {source for item in stage["requirements"] for source in item["evidence"]}


class WorkOrder:
    def __init__(self, plan_path: Path, markup_path: Path, state_dir: Path):
        self.plan_path = plan_path
        self.markup_path = markup_path
        self.state_dir = state_dir.resolve()
        self.plan = _read(plan_path)
        self.markup = _read(markup_path)
        validate_json(self.plan, "work-order")
        validate_json(self.markup, "drawing-markup")
        self.source = self.markup["source"]
        if self.source.get("sha256") != self.plan["drawing_sha256"]:
            raise ValidationError("Work order and drawing markup refer to different DWG hashes.")
        self.input_revision = _digest({
            "markup": self.markup, "part": self.plan["part"], "coordinates": self.plan["coordinates"],
        })
        self.stages = {stage["id"]: stage for stage in self.plan["stages"]}
        self.dependencies = {sid: stage.get("depends_on", []) for sid, stage in self.stages.items()}
        self.final = self.plan["final_stage"]
        if len(self.stages) != len(self.plan["stages"]) or self.final not in self.stages:
            raise ValidationError("Work orders need unique stage IDs and an existing final stage.")
        for sid, parents in self.dependencies.items():
            if missing := set(parents) - self.stages.keys():
                raise ValidationError(f"Stage {sid} has unknown dependencies: {', '.join(sorted(missing))}.")
        try:
            self.order = list(TopologicalSorter(self.dependencies).static_order())
        except CycleError as exc:
            raise ValidationError(f"Stage dependency cycle: {' -> '.join(exc.args[1])}.") from exc

        self.ancestors: dict[str, set[str]] = {}
        for sid in self.order:
            parents = self.dependencies[sid]
            self.ancestors[sid] = set(parents).union(*(self.ancestors[parent] for parent in parents))
        if self.ancestors[self.final] | {self.final} != self.stages.keys():
            raise ValidationError("Every stage must contribute to the final stage through its dependencies.")

        self.views = {view["id"]: view for view in self.markup.get("views", [])}
        self.annotations = {item["id"]: item for key in ("dimensions", "texts") for item in self.markup[key]}
        self.geometry: dict[str, list[dict]] = defaultdict(list)
        for vid, view in self.views.items():
            geometry = view.get("geometry", {})
            for item in geometry.get("entities", []) + geometry.get("auxiliary", []):
                self.geometry[item["id"]].append({"view": vid, **item})

        requirements, probes = set(), set()
        for sid, stage in self.stages.items():
            for item in stage["requirements"]:
                if item["id"] in requirements:
                    raise ValidationError(f"Duplicate work requirement {item['id']} in {sid}.")
                requirements.add(item["id"])
            checks = stage["checks"]
            if not (checks.get("expected") or checks.get("probes") or stage.get("blocked_by")):
                raise ValidationError(f"Stage {sid} needs a predeclared geometry check or a blocker.")
            for probe in checks.get("probes", []):
                if probe["name"] in probes:
                    raise ValidationError(f"Duplicate work probe {probe['name']} in {sid}.")
                probes.add(probe["name"])

    def _pointer(self, sid: str) -> Path:
        return self.state_dir / f"accepted-{sid}.json"

    def _last_attempt(self, sid: str, task_revision: str) -> dict | None:
        pointer = self.state_dir / f"latest-{sid}.json"
        if not pointer.is_file():
            return None
        report = _read(pointer)
        if report["task_revision"] == task_revision and not report["ok"]:
            return {key: report[key] for key in ("attempt", "errors")}
        return None

    def _blockers(self, sid: str) -> list[str]:
        stage = self.stages[sid]
        notes = list(stage.get("blocked_by", []))
        view_ids = set(stage.get("views", []))
        for source in sorted(_references(stage) - self.annotations.keys()):
            entries = self.geometry.get(source, [])
            if not entries:
                notes.append(f"Missing evidence {source} in the drawing markup.")
            elif not any(item["actual"] is not None and (not view_ids or item["view"] in view_ids)
                         for item in entries):
                notes.append(f"Evidence {source} has no calibrated geometry in the selected views.")
        for vid in sorted(view_ids):
            if vid not in self.views:
                notes.append(f"Missing drawing view {vid}.")
            elif self.views[vid].get("scale") is None:
                notes.append(f"Drawing view {vid} has no usable scale.")
        return notes

    def _state(self) -> dict[str, dict]:
        states = {}
        for sid in self.order:
            parents = self.dependencies[sid]
            waiting = [parent for parent in parents if states[parent]["status"] != "accepted"]
            blockers = self._blockers(sid)
            task = _digest([self.input_revision, self.stages[sid], [states[p].get("revision") for p in parents]])
            pointer = self._pointer(sid)
            record = _read(pointer) if pointer.is_file() else None
            valid = (
                record is not None and not waiting and not blockers and record["task_revision"] == task
                and (self.state_dir / record["attempt"] / "fragment.json").is_file()
                and (self.state_dir / record["attempt"] / "validation.json").is_file()
                and all((self.state_dir / record["attempt"] / name).is_file() for name in record["artifacts"])
                and sha256_file(self.state_dir / record["attempt"] / "validation.json") == record["validation_sha256"]
                and _digest(_read(self.state_dir / record["attempt"] / "fragment.json")) == record["fragment_revision"]
            )
            if valid:
                status = "accepted"
            elif record is not None:
                status = "stale"
            else:
                status = "blocked" if waiting or blockers else "ready"
            states[sid] = {
                "status": status, "waiting_for": waiting, "blockers": blockers,
                "task_revision": task, "record": record, "revision": record["revision"] if valid else None,
            }
        return states

    def _fragment(self, state: dict) -> dict:
        return _read(self.state_dir / state["record"]["attempt"] / "fragment.json")

    def _task(self, sid: str, states: dict) -> dict:
        stage = self.stages[sid]
        references = _references(stage)
        views = []
        related = set(references)
        for vid in stage.get("views", []):
            if vid not in self.views:
                continue
            view = self.views[vid]
            geometry = view.get("geometry", {})
            links = [link for link in geometry.get("links", []) if link["annotation_id"] in references]
            related.update(target for link in links for target in link["target_ids"])
            views.append({
                **{key: view.get(key) for key in ("id", "label", "kind", "scale", "status")},
                "origin": geometry.get("origin"), "links": links,
            })
        view_ids = {view["id"] for view in views}
        accepted = []
        for parent in self.order:
            if parent not in self.ancestors[sid] or states[parent]["status"] != "accepted":
                continue
            fragment = self._fragment(states[parent])
            parameters = fragment.get("dimensions", {})
            accepted.append({
                "stage": parent, "result": fragment["result"],
                "datums": {key: parameters[key] for key in self.stages[parent].get("publishes", [])},
            })
        return {
            "stage": sid, "task_revision": states[sid]["task_revision"], "intent": stage["intent"],
            "requirements": stage["requirements"], "coordinates": self.plan["coordinates"],
            "datum_notes": stage.get("datum_notes", []), "publishes": stage.get("publishes", []),
            "accepted_inputs": accepted, "checks": stage["checks"], "views": views,
            "annotations": [self.annotations[key] for key in sorted(references & self.annotations.keys())],
            "geometry": [item for key in sorted(related) for item in self.geometry.get(key, [])
                         if not view_ids or item["view"] in view_ids],
            "fragment_schema": "work-fragment.schema.json",
            "last_failure": self._last_attempt(sid, states[sid]["task_revision"]),
        }

    def next(self, stage_id: str | None = None) -> dict:
        states = self._state()
        if stage_id is not None and stage_id not in states:
            raise ValidationError(f"Unknown work stage {stage_id!r}.")
        selected = next((sid for sid in self.order if states[sid]["status"] != "accepted"
                         and not (states[sid]["waiting_for"] or states[sid]["blockers"])), None)
        if stage_id is not None:
            selected = stage_id if not (states[stage_id]["waiting_for"] or states[stage_id]["blockers"]) else None
        return {
            "format": "markcad-work-next", "version": 1, "part": self.plan["part"],
            "status": "ready" if selected else ("complete" if all(
                state["status"] == "accepted" for state in states.values()) else "blocked"),
            "stages": {sid: {key: state[key] for key in ("status", "waiting_for", "blockers")}
                       for sid, state in states.items()},
            "task": self._task(selected, states) if selected else None,
        }

    def _assemble(self, fragment: dict, *, finish: bool = False) -> tuple[dict, dict]:
        validate_json(fragment, "work-fragment")
        sid = fragment["stage"]
        if sid not in self.stages:
            raise ValidationError(f"Unknown work stage {sid!r}.")
        states = self._state()
        state = states[sid]
        if state["blockers"] or state["waiting_for"]:
            raise ValidationError(f"Stage {sid} is blocked: {', '.join(state['blockers'] + state['waiting_for'])}.")
        if fragment["task_revision"] != state["task_revision"]:
            raise ValidationError(f"Stage {sid} has a stale task revision. Run work next again.")

        dimensions, features, implemented, waivers, omissions = {}, {}, {}, [], []
        probes, probe_owners, measurements, results = [], {}, {}, {}
        for other in self.order:
            if other != sid and other not in self.ancestors[sid]:
                continue
            item = fragment if other == sid else self._fragment(states[other])
            stage = self.stages[other]
            new_parameters = item.get("dimensions", {})
            if duplicate := dimensions.keys() & new_parameters.keys():
                raise ValidationError(f"Stage {other} cannot redefine dimensions: {', '.join(sorted(duplicate))}.")
            if unpublished := set(stage.get("publishes", [])) - new_parameters.keys():
                raise ValidationError(f"Stage {other} does not publish {', '.join(sorted(unpublished))}.")
            dimensions.update(new_parameters)

            new_names = {feature["name"] for feature in item["features"]}
            if len(new_names) != len(item["features"]) or new_names & features.keys():
                raise ValidationError(f"Duplicate feature name in stage {other}.")
            if item["result"] not in new_names:
                raise ValidationError(f"Stage {other} must produce its own result feature.")
            expected = {requirement["id"] for requirement in stage["requirements"]}
            if missing := expected - item["implements"].keys():
                raise ValidationError(f"Stage {other} omitted requirements: {', '.join(sorted(missing))}.")
            if extra := item["implements"].keys() - expected:
                raise ValidationError(f"Stage {other} claims unknown requirements: {', '.join(sorted(extra))}.")
            for key, names in item["implements"].items():
                if not set(names) <= new_names:
                    raise ValidationError(f"Requirement {key} must be implemented by features in its own stage.")
            for feature in item["features"]:
                features[feature["name"]] = feature
            results[other] = item["result"]
            implemented.update(item["implements"])
            omissions.extend(item.get("omissions", []))
            waivers.extend(item.get("waivers", []))
            if other == sid or stage.get("retain_probes", True):
                for probe in stage["checks"].get("probes", []):
                    probes.append(probe)
                    probe_owners[probe["name"]] = other
            if other == sid or stage.get("retain_expected", False):
                tolerances = stage["checks"].get("tolerances", {})
                for key, value in stage["checks"].get("expected", {}).items():
                    test = (value, tolerances.get(key, 1e-6))
                    if key in measurements and measurements[key] != test:
                        raise ValidationError(f"Retained measurement {key!r} conflicts with stage {other}.")
                    measurements[key] = test

        checks = {
            **self.stages[sid]["checks"], "recompute": [], "probes": probes,
            "expected": {name: value for name, (value, _) in measurements.items()},
            "tolerances": {name: tolerance for name, (_, tolerance) in measurements.items()},
        }
        design = {
            "format": "cad-part-design", "version": 2, "part": self.plan["part"],
            "source_provenance": {
                "drawing": self.source["file"], "drawing_sha256": self.source["sha256"],
                "markup_format": "cad-drawing-markup", "markup_version": 1,
            },
            "coordinates": self.plan["coordinates"], "dimensions": dimensions,
            "features": list(features.values()), "result": fragment["result"],
            "checks": checks, "omissions": omissions, "waivers": waivers,
        }
        report = check_design(design, self.markup)
        report["stage"] = sid
        report["probe_owners"] = probe_owners
        report["implements"] = implemented
        if not report["ok"]:
            return design, report

        reachable = {fragment["result"]}
        for name, feature in reversed(features.items()):
            if name in reachable:
                executed = OPERATIONS[feature["operation"]]["executed"]
                reachable.update(feature[key] for key in ("base", "tool") if key in executed and key in feature)
        for other, result in results.items():
            if result not in reachable:
                raise ValidationError(f"Stage {sid} bypasses the accepted result {result} of {other}.")
        for requirement, names in implemented.items():
            if not set(names) <= reachable:
                raise ValidationError(f"Result does not include the features implementing {requirement}.")
        if finish and report["summary"]["coverage_unresolved"]:
            raise ValidationError("Final design has unresolved drawing markup. See the stage lint coverage.")
        return design, report

    def lint(self, fragment: dict) -> dict:
        return self._assemble(fragment)[1]

    def _run(self, fragment, build, *, finish=False) -> dict:
        design, lint = self._assemble(fragment, finish=finish)
        sid = fragment["stage"]
        attempt = self.state_dir / f"{sid}-{uuid4().hex[:8]}"
        attempt.mkdir(parents=True)
        write_json(attempt / "fragment.json", fragment)
        design_path = write_json(attempt / "design.json", design)
        write_json(attempt / "lint.json", lint)
        output = {"stage": sid, "task_revision": fragment["task_revision"], "ok": False, "attempt": str(attempt)}

        def save_report() -> dict:
            write_json(attempt / "stage-report.json", output)
            if not finish:
                write_json(attempt / "latest.json", output).replace(self.state_dir / f"latest-{sid}.json")
            return output

        if not lint["ok"]:
            output["errors"] = lint["errors"]
            return save_report()
        try:
            validation, artifacts = build(design_path, self.markup_path, attempt)
        except MarkcadError as exc:
            output["errors"] = [str(exc)]
            output["probe_owners"] = lint["probe_owners"]
            return save_report()
        if not validation.get("ok") or validation["inputs"]["design_sha256"] != sha256_file(design_path):
            output["errors"] = ["Build did not validate the staged design."]
            return save_report()
        fresh = WorkOrder(self.plan_path, self.markup_path, self.state_dir)
        now = fresh._state().get(sid)
        if (now is None or now["task_revision"] != fragment["task_revision"]
                or now["blockers"] or now["waiting_for"]
                or validation["inputs"]["markup_sha256"] != sha256_file(self.markup_path)
                or (finish and fresh.final != sid)):
            output["errors"] = ["Inputs changed during build. Request a fresh task before retrying."]
            return save_report()
        validation_path = write_json(attempt / "validation.json", validation)
        output.update(ok=True, artifacts=[str(path) for path in artifacts], measurements=validation["measurements"])
        if not finish:
            record = {
                "task_revision": fragment["task_revision"], "fragment_revision": _digest(fragment),
                "revision": _digest(fragment), "attempt": attempt.name,
                "validation_sha256": sha256_file(validation_path), "artifacts": [path.name for path in artifacts],
            }
            write_json(attempt / "accepted.json", record).replace(self._pointer(sid))
            updated = self._state()
            output["stale_stages"] = [key for key in self.order if updated[key]["status"] == "stale"]
        return save_report()

    def accept(self, fragment: dict, build) -> dict:
        return self._run(fragment, build)

    def finish(self, build) -> dict:
        states = self._state()
        if pending := [sid for sid in self.order if states[sid]["status"] != "accepted"]:
            raise ValidationError(f"Unaccepted work stages: {', '.join(pending)}.")
        return self._run(self._fragment(states[self.final]), build, finish=True)
