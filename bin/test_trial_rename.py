"""End to end over a real `tasks rename` (evals/trial-identity.md and docs/trials.md).

The real tasks CLI, a scratch registry and state, and two scratch checkouts, tack and obs.
The tack rename rehearsal runs this file as it stands: `just test-one bin/test_trial_rename.py`.
"""

import contextlib
import datetime as dt
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).with_name("trial-verdict")
loader = importlib.machinery.SourceFileLoader("trial_verdict", str(SCRIPT))
tv = importlib.util.module_from_spec(importlib.util.spec_from_loader("trial_verdict", loader))
sys.modules["trial_verdict"] = tv
loader.exec_module(tv)
ta = tv.ta

T = "flow-trial-1"
GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
       "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid"]


def suffix(task_id):
    return task_id.partition("-")[2]


def trial_text(today):
    """flow-trial-1's id and projects, with a window around the run: tasks stamps the real clock."""
    close_by = today + dt.timedelta(days=2)
    follow = close_by + dt.timedelta(days=ta.FOLLOW_UP_DAYS)
    return (f"---\nid: {T}\nfactor: flow\narms: [\"on\", \"off\"]\nprojects: [tack, obs]\n"
            f"enroll: {today - dt.timedelta(days=1)}..{today + dt.timedelta(days=1)}\n"
            f"close_by: {close_by}\nfollow_up_to: {follow}\nread_on: {follow + dt.timedelta(days=1)}\n"
            "---\n\nFixture.\n")


class Scratch:
    def __init__(self, root, monkeypatch):
        for name, value in {"XDG_CONFIG_HOME": root / "config", "XDG_STATE_HOME": root / "state",
                            "TASKS_SESSION": "trial-rename-test", "TASKS_SESSION_PID": os.getpid(),
                            "TASKS_FORMAT": "json"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.delenv("TRIAL_ARM_TASKS", raising=False)
        self.tack, self.obs, self.neutral = root / "tack", root / "obs", root / "elsewhere"
        self.neutral.mkdir()
        for checkout, prefix in ((self.tack, "tack"), (self.obs, "obs")):
            checkout.mkdir()
            subprocess.run([*GIT, "init", "-q"], cwd=checkout, check=True)
            self.tasks(checkout, "init", "--prefix", prefix)
        monkeypatch.chdir(self.neutral)

    def tasks(self, cwd, *args):
        r = subprocess.run(["tasks", *args], cwd=cwd, text=True, capture_output=True)
        assert r.returncode == 0, f"tasks {' '.join(args)}: {r.stderr or r.stdout}"
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def add(self, checkout, title, *, parent=None, process="direct"):
        return self.tasks(checkout, "add", title, "--process", process,
                          *(["--parent", parent] if parent else []))["id"]

    def commit(self, checkout):
        subprocess.run([*GIT, "add", "-A"], cwd=checkout, check=True)
        subprocess.run([*GIT, "commit", "-qm", "fixture"], cwd=checkout, check=True)

    def resolve(self, *inputs):
        return {row["input"]: row for row in self.tasks(self.neutral, "resolve", *inputs)["results"]}


def arm(argv, trials, today):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = ta.main(argv, tasks=ta.Tasks(), trials_dir=trials, today=today)
    assert code == 0, err.getvalue()
    return out.getvalue()


def work(scratch, checkout, task_id, trials, today):
    """What a session does: start, follow trial-arm, close. Returns trial-arm's line."""
    scratch.tasks(checkout, "start", task_id)
    line = arm([task_id], trials, today).strip()
    scratch.tasks(checkout, "done", task_id, "fixture")
    return line


def ms(stamp):
    return int(dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp() * 1000)


def row(member, defects=0):
    return {"task": member["task"], "first_start_ms": ms(member["first_start"]),
            "first_close_ms": ms(member["first_done"]), "defects": defects, "changes": 0,
            "extensions": 0, "reopens": 0, "output_tokens": 1000}


def report(rows):
    return {"units": rows, "unvalidated": {"measures": {}}}


def members(census):
    return {m["task"]: u for u in census["units"] for m in u["members"]}


def join(census, rep):
    rows = {r["task"]: r for r in rep["units"]}
    return {task: rows[task] for task in members(census) if task in rows}


def unknown(trial, census, rep):
    rows = tv.read_inputs(trial, census, rep)
    return {u["unit"] for u in census["units"] if tv._defect_state(trial, u, rows) == "unknown"}


def verdict(trial_file, census, rep, tmp, args):
    path = tmp / "census.json"
    path.write_text(json.dumps(census))
    out = io.StringIO()
    assert tv.main([str(trial_file), "--census", str(path), *args],
                   stdin=io.StringIO(json.dumps(rep)), stdout=out) == 0
    return out.getvalue().splitlines()


def comparable(lines):
    """Verdict lines with the stratum's project read through the rename and its order dropped."""
    out = []
    for line in lines:
        line = line.replace("tack/", "hq/")
        if line.startswith("strata "):
            head, _, body = line.partition(": ")
            line = head + ": " + "; ".join(sorted(body.split("; ")))
        out.append(line)
    return out


def test_the_trial_survives_a_rename(tmp_path, monkeypatch):
    s = Scratch(tmp_path, monkeypatch)
    today = dt.datetime.now(dt.timezone.utc).date()
    trials = tmp_path / "trials"
    trials.mkdir()
    trial_file = trials / "flow-trial-1.md"
    trial_file.write_text(trial_text(today))
    trial = ta.parse_trial(trial_file.read_text(), "fixture")
    read_on = ["--as-of", trial.read_on.isoformat()]

    # Before the rename: a root with a child, a single unit in each arm, a planted unit whose
    # two spellings hash apart, a unit whose obs row will be missing, and an obs unit.
    root = s.add(s.tack, "root", process="planned")
    child = s.add(s.tack, "child", parent=root)
    singles = {}
    while set(singles) != {"on", "off"}:
        tid = s.add(s.tack, "single")
        singles.setdefault(ta.arm_of(T, tid), tid)
    planted = s.add(s.tack, "planted")
    while ta.arm_of(T, planted) == ta.arm_of(T, "hq-" + suffix(planted)):
        planted = s.add(s.tack, "planted")
    missing = s.add(s.tack, "closed without an obs row")
    obs_unit = s.add(s.obs, "obs unit")
    unit_of = {child: root, root: root, planted: planted, missing: missing, obs_unit: obs_unit,
               **{tid: tid for tid in singles.values()}}
    for task_id, checkout in [(child, s.tack), (root, s.tack), *[(t, s.tack) for t in singles.values()],
                              (planted, s.tack), (missing, s.tack), (obs_unit, s.obs)]:
        assert work(s, checkout, task_id, trials, today) == \
            f"{T}: flow {ta.arm_of(T, unit_of[task_id])} (unit {unit_of[task_id]})"

    census_a = json.loads(arm(["census", T], trials, today))
    assert sorted(members(census_a)) == sorted(unit_of)
    rows_a = [row(m, defects=1 if m["task"] == child else 0)
              for u in census_a["units"] for m in u["members"] if m["task"] != missing]
    report_a = report(rows_a)

    # The rename, committed on both sides as the cutover does.
    s.commit(s.tack)
    s.tasks(s.tack, "rename", "tack", "hq")
    s.commit(s.tack)
    canon = {tid: r["id"] for tid, r in s.resolve(*unit_of).items()}
    assert canon[root] == "hq-" + suffix(root) and canon[obs_unit] == obs_unit

    # B: right after the rename, nothing added; the report now keyed by hq- ids.
    census_b = json.loads(arm(["census", T], trials, today))
    report_b = report([{**r, "task": canon[r["task"]]} for r in rows_a])

    valid_a = verdict(trial_file, census_a, report_a, tmp_path, ["--validate"])
    valid_b = verdict(trial_file, census_b, report_b, tmp_path, ["--validate"])
    assert valid_a == valid_b and " 0 obs rows" not in valid_a[0]
    for tid, unit in unit_of.items():
        assert arm([canon[tid]], trials, today).strip() == f"{T}: flow {ta.arm_of(T, unit)} (unit {unit})"
    assert {canon[t]: u["arm"] for t, u in members(census_a).items()} == \
        {t: u["arm"] for t, u in members(census_b).items()}
    join_a, join_b = join(census_a, report_a), join(census_b, report_b)
    assert {canon[t]: {**r, "task": canon[t]} for t, r in join_a.items()} == join_b
    assert missing not in join_a and canon[missing] not in join_b
    assert unknown(trial, census_a, report_a) == unknown(trial, census_b, report_b) == {missing}
    assert comparable(verdict(trial_file, census_b, report_b, tmp_path, read_on)) == \
        comparable(verdict(trial_file, census_a, report_a, tmp_path, read_on))
    units_b = {u["unit"]: u for u in census_b["units"]}
    assert units_b[planted]["root"] == canon[planted]
    assert units_b[planted]["arm"] == ta.arm_of(T, planted) != ta.arm_of(T, canon[planted])

    # C: a child under a pre-rename root and a new unit, both after the rename.
    new_child = s.add(s.tack, "child after the rename", parent=canon[root])
    new_unit = s.add(s.tack, "unit after the rename", process="planned")
    trial_new = "tack-" + suffix(new_unit)
    assert work(s, s.tack, new_child, trials, today) == f"{T}: flow {ta.arm_of(T, root)} (unit {root})"
    assert work(s, s.tack, new_unit, trials, today) == f"{T}: flow {ta.arm_of(T, trial_new)} (unit {trial_new})"
    census_c = json.loads(arm(["census", T], trials, today))
    added = [row(m) for u in census_c["units"] for m in u["members"] if m["task"] in (new_child, new_unit)]
    report_c = report(report_b["units"] + added)

    join_c = join(census_c, report_c)
    assert set(join_c) == set(join_b) | {new_child, new_unit}
    assert all(join_c[t] == join_b[t] for t in join_b)
    count = lambda lines: int(lines[0].split(", ")[1].split()[0])
    assert count(verdict(trial_file, census_c, report_c, tmp_path, ["--validate"])) == count(valid_b) + 2
    by_task = members(census_c)
    assert (by_task[new_child]["unit"], by_task[new_child]["arm"]) == (root, ta.arm_of(T, root))
    notes = [n["text"] for n in s.tasks(s.tack, "show", new_child)["task"]["notes"]]
    assert f"arm: {T} — unit {root} — flow {ta.arm_of(T, root)}" in notes
    assert (by_task[new_unit]["unit"], by_task[new_unit]["root"], by_task[new_unit]["arm"]) == \
        (trial_new, new_unit, ta.arm_of(T, trial_new))
    assert canon[missing] not in join_c and unknown(trial, census_c, report_c) == {missing}
    verdict(trial_file, census_c, report_c, tmp_path, read_on)
