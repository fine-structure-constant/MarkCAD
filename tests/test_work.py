from copy import deepcopy

import pytest

from markcad.cli import main
from markcad.errors import CompileError, ValidationError
from markcad.jsonio import read_json, sha256_file, write_json
from markcad.work import WorkOrder


@pytest.fixture
def pilot(tmp_path, markup):
    def stage(key, dimension, parents=()):
        return {
            "id": key, "depends_on": list(parents), "intent": f"Build {key}",
            "requirements": [{"id": key, "intent": f"Keep {key}", "evidence": [dimension["id"]]}],
            "checks": {"probes": [{"name": key, "point": [1, 1, 1], "expect": "material"}]},
        }

    plan = {
        "format": "markcad-work-order", "version": 1, "part": "Pilot",
        "drawing_sha256": markup["source"]["sha256"],
        "coordinates": {"origin": "Origin", "axial_direction": "+Z", "length_unit": "mm"},
        "final_stage": "join", "stages": [
            stage("body", markup["dimensions"][0]),
            stage("boss", markup["dimensions"][1]),
            stage("join", markup["dimensions"][2], ("body", "boss")),
        ],
    }
    plan["stages"][0]["publishes"] = ["Height"]
    plan_path = write_json(tmp_path / "plan.json", plan)
    markup_path = write_json(tmp_path / "drawing.json", markup)
    return plan_path, markup_path, tmp_path / "work"


def fragment(task, height=10):
    key = task["stage"]
    result = key.title()
    feature = {"name": result, "label": result, "operation": "cylinder", "diameter": 20, "height": height}
    parameters = {}
    if key == "body":
        feature["height"] = "Height"
        parameters = {"Height": {"nominal": height, "unit": "mm", "role": "assumption", "note": "Fixture"}}
    elif key == "join":
        feature = {"name": result, "label": result, "operation": "fuse", "base": "Body", "tool": "Boss"}
    elif key == "boss":
        parameters = {"BossHeight": {"nominal": height, "unit": "mm", "role": "assumption", "note": "Fixture"}}
    return {
        "format": "markcad-work-fragment", "version": 1, "stage": key, "task_revision": task["task_revision"],
        "dimensions": parameters, "features": [feature], "result": result, "implements": {key: [result]},
    }


def successful_build(design, markup, output):
    model = output / "Pilot.step"
    model.write_bytes(b"fixture")
    return {
        "ok": True, "inputs": {"design_sha256": sha256_file(design), "markup_sha256": sha256_file(markup)},
        "measurements": {"volume_mm3": 123},
    }, [model]


def test_work_resumes_and_revalidates_only_descendants(pilot):
    work = WorkOrder(*pilot)
    first = work.next()["task"]
    assert first["stage"] == "body" and len(first["annotations"]) == 1
    assert work.accept(fragment(first), successful_build)["ok"]

    restarted = WorkOrder(*pilot)
    second = restarted.next()["task"]
    assert second["stage"] == "boss"
    assert second["accepted_inputs"] == []
    assert restarted.accept(fragment(second), successful_build)["ok"]
    third = restarted.next()["task"]
    assert {item["result"] for item in third["accepted_inputs"]} == {"Body", "Boss"}
    assert third["accepted_inputs"][0]["datums"]["Height"]["nominal"] == 10
    joined = fragment(third)
    lint = restarted.lint(joined)
    assert lint["ok"] and lint["probe_owners"] == {key: key for key in ("body", "boss", "join")}
    assert restarted.accept(joined, successful_build)["ok"]
    assert restarted.next()["status"] == "complete"
    assert restarted.finish(successful_build)["ok"]

    revision = fragment(restarted.next("body")["task"], height=11)
    report = restarted.accept(revision, successful_build)
    assert report["stale_stages"] == ["join"]
    replacement = restarted.next()
    assert replacement["stages"]["boss"]["status"] == "accepted"
    assert replacement["task"]["stage"] == "join"
    with pytest.raises(ValidationError, match="stale task revision"):
        restarted.lint(joined)
    with pytest.raises(ValidationError, match="Unaccepted work stages: join"):
        restarted.finish(successful_build)


def test_failed_build_preserves_prior_checkpoint_and_leaves_diagnostic(pilot):
    work = WorkOrder(*pilot)
    task = work.next()["task"]
    assert work.accept(fragment(task), successful_build)["ok"]

    def fail_build(*args):
        raise CompileError("Measured wrong body face")

    failed = work.accept(fragment(task, height=11), fail_build)
    assert not failed["ok"]
    resumed = WorkOrder(*pilot).next("body")
    assert resumed["stages"]["body"]["status"] == "accepted"
    assert resumed["task"]["last_failure"]["errors"] == ["Measured wrong body face"]


def test_work_rejects_missing_requirement_and_bypassed_accepted_results(pilot):
    work = WorkOrder(*pilot)
    first = fragment(work.next()["task"])
    missing = deepcopy(first)
    missing["implements"] = {}
    with pytest.raises(ValidationError, match="omitted requirements: body"):
        work.lint(missing)
    work.accept(first, successful_build)
    work.accept(fragment(work.next()["task"]), successful_build)
    orphan = fragment(work.next()["task"])
    orphan["features"][0] = {"name": "Join", "label": "unrelated", "operation": "cylinder",
                            "diameter": 10, "height": 10}
    with pytest.raises(ValidationError, match="bypasses the accepted result Body"):
        work.lint(orphan)


def test_work_reports_blocked_evidence_and_schedules_other_ready_branch(pilot, tmp_path):
    plan, markup, state = pilot
    updated = read_json(plan)
    updated["stages"][0]["requirements"][0]["evidence"].append("dwg:Model:missing")
    write_json(plan, updated)
    report_path = tmp_path / "next.json"
    assert main(["work", "next", str(plan), "--markup", str(markup), "--state-dir", str(state),
                 "--report", str(report_path)]) == 0
    report = read_json(report_path)
    assert report["stages"]["body"]["blockers"] == ["Missing evidence dwg:Model:missing in the drawing markup."]
    assert report["task"]["stage"] == "boss"


def test_work_rejects_revision_changed_during_build(pilot):
    work = WorkOrder(*pilot)

    def concurrent_edit(design, markup, output):
        current = read_json(pilot[0])
        current["stages"][0]["intent"] = "Changed during build"
        write_json(pilot[0], current)
        return successful_build(design, markup, output)

    result = work.accept(fragment(work.next()["task"]), concurrent_edit)
    assert not result["ok"] and "Inputs changed during build" in result["errors"][0]
    assert WorkOrder(*pilot).next()["stages"]["body"]["status"] == "ready"
