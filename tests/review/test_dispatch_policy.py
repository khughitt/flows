"""Both protected trial arms keep the ordinary launcher regardless of Band routes."""

from datetime import date, datetime, timezone
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import json
import sys

import pytest

from review_fixtures import REPO


def tool(name):
    spec = spec_from_loader(name, SourceFileLoader(name, str(REPO / "bin" / name)))
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Records:
    def __init__(self, tasks, aliases=None):
        self.tasks = tasks
        self.aliases = aliases or {}

    def resolve(self, names):
        return {name: {"status": "resolved", "prefix": self.aliases.get(name, name)} for name in names}

    def show(self, task):
        return self.tasks[task]

    def records(self, prefix):
        return {task: value for task, value in self.tasks.items() if task.startswith(prefix + "-")}


@pytest.mark.parametrize("suffix", ["000001", "000002"])
def test_effort_protection_does_not_resolve_a_harness_or_draw(suffix, capsys):
    mod = tool("review-effort")
    original = f"flows-{suffix}"
    task = f"fixture-{suffix}"
    notes = [{"text": "review: impl round 1", "at": "2026-11-30T00:00:00Z"}]
    records = Records({task: {"id": task, "status": "todo", "notes": notes}},
                      {original: task, "flows": "fixture"})
    assert mod.main(["protect", task], tasks=records, now=datetime(2026, 11, 30, tzinfo=timezone.utc)) == 0
    assert json.loads(capsys.readouterr().out)["protected"] is True
    notes[0]["at"] = "2026-11-29T23:59:59Z"
    assert mod.main(["protect", task], tasks=records, now=datetime(2026, 11, 30, tzinfo=timezone.utc)) == 0
    assert json.loads(capsys.readouterr().out)["protected"] is False


@pytest.mark.parametrize("arm", ["on", "off"])
def test_flow_protection_holds_moved_member_after_close_by(arm, capsys):
    mod = tool("trial-arm")
    current = "flows-000002"
    root = next(f"obs-{n:06x}" for n in range(1, 10)
                if mod.arm_of("flow-trial-1", f"obs-{n:06x}") == arm)
    original = "obs-000010"
    tasks = {
        root: {"id": root, "status": "doing", "process": "direct",
               "notes": [{"text": f"trial: flow-trial-1 — enrolled — flow {arm}", "at": "2026-10-10T00:00:00Z"}]},
        original: {"id": original, "status": "moved", "moved_to": current},
        current: {"id": current, "status": "todo", "moved_from": original,
                  "notes": [{"text": f"arm: flow-trial-1 — unit {root} — flow {arm}", "at": "2026-10-10T00:00:01Z"}]},
    }
    assert mod.main(["protect", current], tasks=Records(tasks), today=date(2027, 1, 15)) == 0
    assert json.loads(capsys.readouterr().out)["protected"] is True
    assert mod.main(["protect", current], tasks=Records(tasks), today=date(2027, 2, 7)) == 0
    assert json.loads(capsys.readouterr().out)["protected"] is False


class Flow:
    """flow-state's answer for an ungated task."""

    def judge(self, task_id):
        return FlowWork("outside", False)


@pytest.mark.parametrize("arm", ["on", "off"])
def test_ordinary_lookup_keeps_a_moved_members_arm_through_read_on(arm, tmp_path, capsys):
    mod = tool("trial-arm")
    global FlowWork
    FlowWork = mod.FlowWork
    current = "flows-000002"
    root = next(f"obs-{n:06x}" for n in range(1, 10)
                if mod.arm_of("flow-trial-1", f"obs-{n:06x}") == arm)
    original = "obs-000010"
    tasks = {
        root: {"id": root, "status": "doing", "process": "direct",
               "notes": [{"text": f"trial: flow-trial-1 — enrolled — flow {arm}", "at": "2026-10-10T00:00:00Z"}]},
        original: {"id": original, "status": "moved", "moved_to": current},
        current: {"id": current, "status": "todo", "moved_from": original,
                  "notes": [{"text": f"arm: flow-trial-1 — unit {root} — flow {arm}", "at": "2026-10-10T00:00:01Z"}]},
    }
    other = "off" if arm == "on" else "on"
    default = tmp_path / "default-arm.toml"
    default.write_text(f'default = "{other}"\nscope = "code"\n')

    def lookup(today):
        assert mod.main([current], tasks=Records(tasks), flow=Flow(), default_file=default, today=today) == 0
        return capsys.readouterr().out.strip()

    assert lookup(date(2026, 12, 31)) == f"flow-trial-1: flow {arm} (unit {root})"
    assert lookup(date(2027, 1, 15)) == f"flow-trial-1: flow {arm} (unit {root})"
    assert lookup(date(2027, 2, 6)) == f"flow-trial-1: flow {arm} (unit {root})"
    assert lookup(date(2027, 2, 7)) == f"not enrolled: no trial for flows — flow {other} (default; scope: code)"
