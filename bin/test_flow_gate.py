import importlib.machinery
import importlib.util
import json
import os
import shutil
import shlex
import stat
import subprocess
import sys
import textwrap
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("isolated_process_env")

SCRIPT = Path(__file__).with_name("flow-gate")
loader = importlib.machinery.SourceFileLoader("flow_gate", str(SCRIPT))
spec = importlib.util.spec_from_loader("flow_gate", loader)
fg = importlib.util.module_from_spec(spec)
sys.modules["flow_gate"] = fg
loader.exec_module(fg)
FS = fg.FS
H = "a" * 40
QID = "6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f"
OWNER = "fl-0a0b0c"   # the open task a deferred finding names; the state fixture serves it as todo

FAKE_TASKS = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, shutil, sys
    from pathlib import Path
    state_path = Path(os.environ["FAKE_STATE"])
    state = json.loads(state_path.read_text())
    args = sys.argv[1:]
    state["calls"].append(["tasks", *args])
    def save(): state_path.write_text(json.dumps(state))
    if args[0] == "-C":   # an owner read in the registered checkout `root` names: the same records here
        assert args[1] == "/fl-root", args
        args = args[2:]
    cmd = args[0]
    if cmd == "root":
        save(); print(json.dumps({"prefix": "fl", "root": "/fl-root", "warnings": []})); sys.exit(0)
    if cmd == "show":
        tid = [a for a in args[1:] if not a.startswith("--")][0]
        if tid in state.get("children", {}) and state["children"][tid] is not None:
            save(); print(json.dumps({"task": state["children"][tid], "children": []})); sys.exit(0)
        if tid not in (state["record"]["id"], state.get("selector")):
            save()
            if state.get("owner_error"):   # like `tasks`, errors on stderr
                print(json.dumps({"error": {"kind": state["owner_error"], "detail": "injected"}}), file=sys.stderr); sys.exit(1)
            if tid not in state.get("owners", {}):
                print(json.dumps({"error": {"kind": "task_not_found", "detail": f"task {tid} not found"}}), file=sys.stderr); sys.exit(1)
            reads = len([c for c in state["calls"] if c[1] == "show" and tid in c])   # current-checkout reads: one per owner check
            closes = state.get("owner_done_after")
            status = "done" if closes is not None and reads > closes else state["owners"][tid]
            print(json.dumps({"task": {"id": tid, "status": status}, "children": []})); sys.exit(0)
        record = state["record"]
        children = [{"id": tid} for tid in state.get("children", {})]
        inventory = []
        for kind in ("spec", "plan"):
            if reference := record.get(kind):
                path = Path(state.get("records", Path.cwd())) / reference
                inventory.append({"origin": kind, "location": "path", "reference": reference,
                                  "path": str(path), "status": "present" if path.is_file() else "missing"})
        save()
        print(json.dumps({"task": record, "children": children, "files": state.get("files", []),
                          "inventory": state.get("inventory", inventory)}))
        sys.exit(0)
    if cmd == "where":
        import subprocess
        where = Path(args[1]) if len(args) > 1 and not args[1].startswith("--") else Path.cwd()
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=where if where.is_dir() else where.parent,
                             capture_output=True, text=True).stdout.strip()
        linked = state.get("linked", False)
        records = state.get("records")
        kind = "linked" if linked else "detached" if records else "in-tree"
        save(); print(json.dumps({"project": {"prefix": "fl", "kind": kind, "linked": linked,
                                              "registered": True, "records": records or top}})); sys.exit(0)
    if cmd == "note":
        if chr(10) in args[2]:
            save(); print(json.dumps({"error": "note text must be a single line"})); sys.exit(1)
        n = len([c for c in state["calls"] if c[1] == "note"])
        if state.get("fail_note_after") is not None and n > state["fail_note_after"]:
            save(); print(json.dumps({"error": "injected failure"})); sys.exit(1)
        state["record"].setdefault("notes", []).append({"at": f"2026-10-15T00:00:{len(state['record'].get('notes', [])):02d}Z", "by": "main", "text": args[2]})
        save(); print(json.dumps({"id": args[1], "warnings": []})); sys.exit(0)
    if cmd == "attach":   # the atomic form: files, then the caller's notes, all or none
        files, notes, i = [], [], 2
        while i < len(args):
            if args[i] == "--note":
                notes.append(args[i + 1]); i += 2
            elif args[i].startswith("--"):
                i += 1
            else:
                files.append(args[i]); i += 1
        held = {f["name"] for f in state.get("files", [])}
        taken = [Path(f).name for f in files if Path(f).name in held]
        if taken:
            save(); print(json.dumps({"error": {"kind": "attachment_exists", "detail": f"{args[1]} already has {taken[0]}"}}), file=sys.stderr); sys.exit(1)
        for f in files:
            dest = Path(state["files_root"]) / args[1] / Path(f).name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(f, dest)
            state["record"].setdefault("notes", []).append({"at": "2026-10-15T00:00:58Z", "by": "main", "text": f"attached: {dest.name} ({dest.stat().st_size} bytes)"})
            state.setdefault("files", []).append({"name": dest.name, "path": str(dest), "bytes": dest.stat().st_size})
        for text in notes:
            state["record"].setdefault("notes", []).append({"at": "2026-10-15T00:00:59Z", "by": "main", "text": text})
        save(); print(json.dumps({"id": args[1], "files": [], "warnings": []})); sys.exit(0)
    save(); print(json.dumps({"error": f"fake tasks: unknown command {cmd}"})); sys.exit(1)
    ''')

FAKE_RELAY = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys, uuid
    from pathlib import Path
    state_path = Path(os.environ["FAKE_STATE"])
    state = json.loads(state_path.read_text())
    args = [a for a in sys.argv[1:] if a != "--json"]
    state["calls"].append(["relay", *args])
    def save(): state_path.write_text(json.dumps(state))
    def fail(code, message, status=1):
        # relay's own --json error envelope: on stderr, the code leading the detail
        save(); print(json.dumps({"error": {"kind": f"{args[1] if len(args) > 1 else args[0]}_failed", "detail": f"{code}: {message}"}}), file=sys.stderr); sys.exit(status)
    if state.get("serve_down"):
        fail("SERVE_UNAVAILABLE", "relay serve is not running")
    if args[0] != "inbox":
        fail("USAGE", "fake relay serves inbox only")
    action = args[1]
    entries = state["entries"]
    if action == "ask":
        q = json.loads(Path(args[args.index("--file") + 1]).read_text())
        e = {"schema": 1, "id": q["id"], "seq": len(entries) + 1, "updatedAt": q["createdAt"], "log": [],
             "kind": "question", "question": q, "state": "pending", "presentation": "inbox",
             "route": {"handback": False, "waiter": None}, "answer": None, "handedAt": None,
             "observed": None, "withdrawal": None, "supersededBy": None, "messages": [], "observations": []}
        entries[q["id"]] = e; save(); print(json.dumps({"entry": e})); sys.exit(0)
    qid = args[2]
    e = entries.get(qid)
    if e is None:
        fail("NOT_FOUND", f"no entry {qid}")
    if action == "show":
        save(); print(json.dumps({"entry": e})); sys.exit(0)
    if action == "answer":
        if e["state"] != "pending": fail("ANSWERED", "already answered")
        values = {}
        for tok in args[3:]:
            if "=" not in tok: continue
            item, raw = tok.split("=", 1)
            values[item] = {"type": "text", "text": raw[5:]} if raw.startswith("text:") else {"type": "choice", "optionIds": raw.split(",")}
        surface = args[args.index("--surface") + 1] if "--surface" in args else "cli"
        e["answer"] = {"schema": 1, "id": str(uuid.uuid4()), "kind": "answer", "correlationId": qid,
                       "from": {"kind": "user"}, "to": e["question"]["from"], "createdAt": e["updatedAt"] + 1000,
                       "context": e["question"]["context"],
                       "body": {"answerId": str(uuid.uuid4()), "surface": surface, "outcome": "answered",
                                "artifactRevision": e["question"]["body"]["artifact"]["revision"], "values": values}}
        e["state"] = "answered"; save(); print(json.dumps({"entry": e})); sys.exit(0)
    if action == "withdraw":
        if e["state"] != "pending": fail("ANSWERED", "an answer arrived first")
        e["state"] = "withdrawn"; e["withdrawal"] = {"reason": args[args.index("--reason") + 1]}
        save(); print(json.dumps({"entry": e})); sys.exit(0)
    if action == "take":
        if e["state"] in ("answered", "undeliverable"): e["state"] = "consumed"
        elif e["state"] != "consumed": fail("NOT_TAKEABLE", f"entry is {e['state']}", 1)
        save(); print(json.dumps({"entry": e})); sys.exit(0)
    fail("USAGE", f"fake relay: unknown action {action}")
    ''')


def write_exe(path: Path, text: str):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def task_record(**extra):
    r = {"id": "fl-000001", "title": "Typed gates", "status": "doing", "priority": 2, "process": "planned",
         "spec": "docs/specs/x.md", "plan": None, "step": None, "parent": None, "notes": []}
    r.update(extra)
    return r


def notes(*texts):
    return [{"text": text, "at": f"2026-10-15T00:00:{i:02d}Z", "by": "main"} for i, text in enumerate(texts)]


@pytest.fixture
def state(tmp_path):
    """The fakes' shared state; tests seed it and read it back."""
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"record": task_record(notes=notes("gate: scoped")), "entries": {}, "calls": [], "files_root": str(tmp_path / "files"),
                                "owners": {OWNER: "todo"}}))
    return path


def read_state(state):
    return json.loads(state.read_text())


def seed(state, **changes):
    s = read_state(state)
    s.update(changes)
    state.write_text(json.dumps(s))


@pytest.fixture
def fake_bin(tmp_path, state, monkeypatch):
    d = tmp_path / "bin"
    d.mkdir()
    write_exe(d / "tasks", FAKE_TASKS)
    write_exe(d / "relay", FAKE_RELAY)
    monkeypatch.setenv("FAKE_STATE", str(state))
    monkeypatch.setenv("FLOW_GATE_TASKS", str(d / "tasks"))
    monkeypatch.setenv("FLOW_GATE_RELAY", str(d / "relay"))
    monkeypatch.setenv("FLOW_STATE_TASKS", str(d / "tasks"))
    monkeypatch.setenv("FLOW_GATE_AGENT", "claude-code:session-1")   # a harness relay accepts
    return d


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git repository with an in-tree tasks project and one committed artifact."""
    r = tmp_path / "repo"
    (r / "docs" / "specs").mkdir(parents=True)
    (r / "src.py").write_text("x = 1\n")          # a covered file: edits to it move the fingerprint
    (r / "tasks").mkdir()
    (r / "tasks" / ".config.toml").write_text('prefix = "fl"\n')
    (r / "docs" / "specs" / "x.md").write_text("# spec\n")
    init_repo(r)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init"], cwd=r, check=True)
    monkeypatch.chdir(r)
    return r


def assert_git_fixture(repo):
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=repo, check=True).stdout.strip()
    git_dir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=repo, check=True).stdout.strip()
    assert Path(top).resolve() == repo.resolve()
    assert Path(git_dir).resolve().is_relative_to(repo.resolve())


def init_repo(repo):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    assert_git_fixture(repo)


def run_gate(*args):
    r = subprocess.run([sys.executable, str(SCRIPT), *args])
    return r.returncode, r.stdout, r.stderr


def blob_of(repo, rel):
    return subprocess.run(["git", "hash-object", "--", rel], cwd=repo, text=True, capture_output=True, check=True).stdout.strip()


# --- ask ----------------------------------------------------------------------

def test_build_question_matches_the_schema_and_binds_the_revision(repo):
    rev = blob_of(repo, "docs/specs/x.md")
    q = fg.build_question(task_record(), "designed", "docs/specs/x.md", rev, "test:s", 1_000, 7)
    import jsonschema
    jsonschema.validate(q, json.loads((Path(SCRIPT).resolve().parents[1] / "flow" / "schemas" / "gate-question.schema.json").read_text()))
    assert q["body"]["artifact"] == {"ref": "docs/specs/x.md", "revision": rev}
    assert q["body"]["expiresAt"] == 1_000 + 7 * 86_400_000
    assert q["context"]["taskId"] == "fl-000001" and q["id"] == q["correlationId"]
    assert [i["id"] for i in q["body"]["items"]] == ["decision", "reason"]
    assert q["body"]["items"][0]["header"] == "designed"


def test_prompt_is_cut_to_1000_characters_title_first():
    q = fg.build_question(task_record(title="t" * 2000), "planned", "docs/plans/p.md", H, "test:s", 0, 7)
    prompt = q["body"]["items"][0]["prompt"]
    assert len(prompt) == 1000 and prompt.endswith("accept it, or request changes?")
    assert "Plan at docs/plans/p.md" in prompt


def test_ask_posts_the_question_and_prints_its_id(repo, fake_bin, state):
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/x.md")
    assert code == 0, err
    qid = out.split()[0]
    uuid.UUID(qid)
    s = read_state(state)
    assert s["entries"][qid]["state"] == "pending"
    assert s["entries"][qid]["question"]["body"]["artifact"]["revision"] == blob_of(repo, "docs/specs/x.md")
    assert s["entries"][qid]["question"]["from"]["agentId"] == "claude-code:session-1"
    assert ["relay", "inbox", "ask", "--file"] == s["calls"][-1][:4]
    assert f"flow-gate take fl-000001 {qid}" in out
    assert f"resume in {repo}" in out


def test_ask_prints_answer_forms_a_person_can_paste(repo, fake_bin, state):
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/x.md")
    assert code == 0, err
    qid = out.split()[0]
    bare = f"relay inbox answer {qid} decision=accept reason=text:"
    commented = f"relay inbox answer {qid} decision=request-changes 'reason=text:what to change'"
    assert f"`{bare}`" in out and f"`{commented}`" in out
    assert "always give the reason=text: token, with the comment (it may be empty) after the colon" in out
    for command in (bare, commented):
        tokens = shlex.split(command)[4:]
        assert [t.split("=", 1)[0] for t in tokens] == ["decision", "reason"]
        assert tokens[1].startswith("reason=text:")   # relay's form for a text item: item=text:<text>


@pytest.fixture
def linked_plan(repo):
    path = repo / "docs" / "plans" / "x.md"
    path.parent.mkdir()
    path.write_text("# plan\n")
    return path.relative_to(repo).as_posix()


def step(status="todo", *history):
    return task_record(id="fl-000002", parent="fl-000001", process="direct", status=status, notes=notes(*history))


def assert_ask_preserves_records(before, after, posts=0):
    for key in ("record", "children", "files"):
        assert before.get(key) == after.get(key)
    calls = after["calls"][len(before["calls"]):]
    assert all(call[1] in ("show", "where") for call in calls if call[0] == "tasks")
    assert [call[:3] for call in calls if call[0] == "relay"] == [["relay", "inbox", "ask"]] * posts
    assert len(after["entries"]) == len(before["entries"]) + posts


@pytest.mark.parametrize("gate,history,child,expected,detail", [
    ("designed", ["gate: scoped"], step("done"), 3, "child fl-000002 is done"),
    ("designed", ["gate: scoped — adopted"], "missing", 1, "tasks show fl-000002"),
    ("planned", ["gate: scoped"], step("todo", "gate: scoped"), 3, "predecessor designed"),
    ("planned", ["gate: scoped", "gate: designed x"], None, 3, "without step children"),
    ("planned", ["gate: scoped", "gate: designed x"], step(), 3, "child fl-000002 has no gate notes"),
    ("planned", ["gate: scoped", "gate: designed x"], step("dropped", "gate: implementing w"), 0, "planned"),
    ("planned", ["gate: scoped", "gate: designed x"], step("doing", "gate: scoped", "gate: implementing w"), 0, "implementing"),
])
@pytest.mark.parametrize("dry_run", [False, True], ids=["post", "dry-run"])
def test_ask_preflight_projects_the_record(repo, fake_bin, state, linked_plan, gate, history, child, expected, detail, dry_run):
    children = {} if child is None else {"fl-000002": None if child == "missing" else child}
    seed(state, record=task_record(plan=linked_plan, notes=notes(*history)), children=children)
    before = read_state(state)
    artifact = linked_plan if gate == "planned" else "docs/specs/x.md"
    args = ["ask", "fl-000001", gate, "--artifact", artifact]
    code, out, err = run_gate(*args, *(["--dry-run"] if dry_run else []))
    assert code == expected, (out, err)
    assert_ask_preserves_records(before, read_state(state), posts=int(code == 0 and not dry_run))
    if code:
        assert detail in out + err
    elif dry_run:
        assert out.split()[-1] == detail


@pytest.mark.parametrize("gate", ["designed", "planned"])
def test_ask_prediction_matches_take_using_the_canonical_receipt(repo, fake_bin, state, linked_plan, gate, monkeypatch):
    before_gates = ["gate: scoped — adopted", "review: spec round 2 — verdict: revise; findings: requested 1; reviewer: human"]
    children = {}
    if gate == "planned":
        before_gates += ["gate: designed spec.md", "review: plan round 2 — verdict: revise; findings: requested 1; reviewer: human"]
        children = {"fl-000002": step("todo", "gate: scoped")}
    seed(state, record=task_record(notes=notes(*before_gates), plan=linked_plan),
         children=children, selector="000001")
    before = read_state(state)
    # Both routes must use FLOW_GATE_TASKS, irrespective of the state override.
    monkeypatch.setenv("FLOW_STATE_TASKS", str(repo / "wrong-tasks"))
    artifact = linked_plan if gate == "planned" else "docs/specs/x.md"
    args = ["ask", "000001", gate, "--artifact", artifact]
    code, out, err = run_gate(*args, "--dry-run")
    assert code == 0, err
    assert out.split() == ["fl-000001", gate, blob_of(repo, artifact), gate]
    after_dry = read_state(state)
    assert_ask_preserves_records(before, after_dry)
    predicted = out.split()[-1]
    code, out, err = run_gate(*args)
    assert code == 0, err
    assert_ask_preserves_records(after_dry, read_state(state), posts=1)
    qid = out.split()[0]
    assert read_state(state)["entries"][qid]["question"]["context"]["taskId"] == "fl-000001"
    assert run_gate("answer", qid, "accept")[0] == 0
    monkeypatch.setenv("FLOW_STATE_TASKS", str(fake_bin / "tasks"))
    command = next(part for part in out.split("`") if part.startswith("flow-gate take "))
    code, out, err = run_gate(*shlex.split(command)[1:])
    assert code == 0, err
    assert out.splitlines()[-1].split()[0] == predicted
    after_take = read_state(state)
    assert after_take["entries"][qid]["state"] == "consumed"
    kind = "spec" if gate == "designed" else "plan"
    assert any(file["name"] == f"round-{kind}-3.json" for file in after_take["files"])


@pytest.mark.parametrize("case,expected,detail", [
    ("alias", 0, ""),
    ("detached", 0, ""),
    ("same-bytes", 3, "linked spec"),
    ("no-link", 3, "no spec link"),
    ("missing-linked-file", 1, "linked spec"),
    ("bad-inventory", 1, "inventory"),
    ("binding-error", 1, "cannot bind"),
])
@pytest.mark.parametrize("dry_run", [False, True], ids=["post", "dry-run"])
def test_ask_preflight_binds_the_inventory_path(repo, fake_bin, state, tmp_path, case, expected, detail, dry_run):
    original = repo / "docs/specs/x.md"
    artifact = "docs/specs/x.md"
    if case == "alias":
        alias = tmp_path / "worktree-alias"
        alias.symlink_to(repo, target_is_directory=True)
        artifact = str(alias / artifact)
    elif case == "detached":
        records = tmp_path / "records"
        path = records / artifact
        path.parent.mkdir(parents=True)
        init_repo(records)
        path.write_bytes(original.read_bytes())
        seed(state, records=str(records))
        artifact = str(path)
    elif case == "same-bytes":
        (repo / "copy.md").write_bytes(original.read_bytes())
        artifact = "copy.md"
    elif case in ("no-link", "missing-linked-file"):
        task = read_state(state)["record"]
        task["spec"] = None if case == "no-link" else "docs/specs/missing.md"
        seed(state, record=task)
    elif case == "bad-inventory":
        seed(state, inventory=[])
    else:
        # A linked path outside a Git repository cannot bind a live revision.
        records = tmp_path / "unversioned"
        path = records / artifact
        path.parent.mkdir(parents=True)
        path.write_bytes(original.read_bytes())
        seed(state, records=str(records))
        artifact = str(path)
    before = read_state(state)
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", artifact,
                              *(["--dry-run"] if dry_run else []))
    assert code == expected, (out, err)
    assert detail in out + err
    assert_ask_preserves_records(before, read_state(state), posts=int(code == 0 and not dry_run))


def test_in_process_tool_subprocesses_use_the_private_environment(repo, fake_bin, isolated_process_env, monkeypatch):
    monkeypatch.setattr(fg, "tasks_exe", lambda: sys.executable)
    result = fg.tasks("-c", '''
import json, os, sys
allowed = {"PATH", "HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "RELAY_INSTALL_ROOT",
           "FAKE_STATE", "FLOW_GATE_TASKS", "FLOW_STATE_TASKS", "FLOW_GATE_RELAY", "FLOW_GATE_AGENT", "LC_CTYPE"}
print(json.dumps({"private_home": os.environ.get("HOME") == sys.argv[1],
                  "private_git": os.environ.get("GIT_CONFIG_GLOBAL") == os.devnull and os.environ.get("GIT_CONFIG_NOSYSTEM") == "1",
                  "allowed_keys": set(os.environ) <= allowed}))
''', isolated_process_env["HOME"])
    assert result == {"private_home": True, "private_git": True, "allowed_keys": True}


def test_in_process_git_explicit_none_uses_private_env_and_preserves_explicit_mapping(tmp_path, isolated_process_env):
    native_home = tmp_path / "native-home"
    native_home.mkdir()
    probe_bin = tmp_path / "probe-bin"
    probe_bin.mkdir()
    write_exe(probe_bin / "git", '''#!/usr/bin/env python3
import json, os, sys
print(json.dumps({"private_home": os.environ.get("HOME") == sys.argv[1],
                  "secret_absent": "FLOW_GATE_TEST_NATIVE_SECRET" not in os.environ,
                  "index_matches": os.environ.get("GIT_INDEX_FILE") == (sys.argv[2] or None)}))
''')
    native_env = {
        "PATH": str(probe_bin) + os.pathsep + isolated_process_env["PATH"],
        "HOME": str(native_home), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "FLOW_GATE_TEST_NATIVE_SECRET": "fake-secret",
    }
    # The buggy explicit-None child inherits only this private outer process.
    result = subprocess.run([sys.executable, "-c", '''
import json, runpy, sys
from pathlib import Path
import pytest
root, script = Path(sys.argv[1]), Path(sys.argv[2])
root.mkdir()
fixture = runpy.run_path(str(script.with_name("conftest.py")))["isolated_process_env"]
fs = runpy.run_path(str(script))["FS"]
with pytest.MonkeyPatch.context() as patch:
    safe = fixture.__wrapped__(root, patch)
    index = str(root / "fingerprint-index")
    explicit = {"PATH": safe["PATH"], "HOME": safe["HOME"], "GIT_CONFIG_GLOBAL": safe["GIT_CONFIG_GLOBAL"],
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_INDEX_FILE": index}
    print(json.dumps({"none": json.loads(fs.git(root, safe["HOME"], "", env=None)),
                      "mapping": json.loads(fs.git(root, safe["HOME"], index, env=explicit))}))
''', str(tmp_path / "nested"), str(SCRIPT)], env=native_env, check=True)
    expected = {"private_home": True, "secret_absent": True, "index_matches": True}
    assert json.loads(result.stdout) == {"none": expected, "mapping": expected}


def test_ask_refuses_a_missing_artifact(repo, fake_bin):
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/nope.md")
    assert code == 1 and "nope.md" in err


def test_ask_refuses_a_path_with_whitespace(repo, fake_bin):
    (repo / "docs" / "specs" / "my spec.md").write_text("x\n")
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/my spec.md")
    assert code == 1 and "whitespace" in err


def test_ask_refuses_an_unknown_gate(repo, fake_bin):
    code, out, err = run_gate("ask", "fl-000001", "verified", "--artifact", "docs/specs/x.md")
    assert code == 2


@pytest.mark.parametrize(
    ("override", "codex", "expected"),
    [
        (None, None, "agy:antigravity-session"),
        ("agy:explicit-session", None, "agy:explicit-session"),
        ("pi:explicit-session", None, "pi:explicit-session"),
        (None, "codex-session", "codex:codex-session"),
    ],
)
def test_agent_id_with_antigravity_environment(monkeypatch, override, codex, expected):
    monkeypatch.delenv("FLOW_GATE_AGENT", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "antigravity-session")
    if override is not None:
        monkeypatch.setenv("FLOW_GATE_AGENT", override)
    if codex is not None:
        monkeypatch.setenv("CODEX_THREAD_ID", codex)
    assert fg.agent_id() == expected


def test_ask_refuses_an_identity_relay_would_reject(repo, fake_bin, state, monkeypatch):
    monkeypatch.setenv("FLOW_GATE_AGENT", "test:session-1")
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/x.md")
    assert code == 1 and "claude-code" in err and read_state(state)["entries"] == {}
    monkeypatch.delenv("FLOW_GATE_AGENT")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/x.md")
    assert code == 1 and "FLOW_GATE_AGENT" in err


def test_ask_reports_relay_down(repo, fake_bin, state):
    seed(state, serve_down=True)
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/x.md")
    assert code == 1 and "SERVE_UNAVAILABLE" in err


def test_ask_names_the_override_when_relay_is_missing(repo, fake_bin, state, monkeypatch, tmp_path):
    monkeypatch.setenv("FLOW_GATE_RELAY", str(tmp_path / "no-such-relay"))
    code, out, err = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/x.md")
    assert code == 1 and "FLOW_GATE_RELAY" in err and "Traceback" not in err
    assert read_state(state)["entries"] == {}


def test_a_missing_relay_is_not_read_as_a_pruned_entry(repo, fake_bin, monkeypatch, tmp_path):
    monkeypatch.setenv("FLOW_GATE_RELAY", str(tmp_path / "no-such-relay"))
    for args in (("wait", QID, "--minutes", "0"), ("take", "fl-000001", QID)):
        code, out, err = run_gate(*args)
        assert code == 1 and "FLOW_GATE_RELAY" in err and "Traceback" not in err
        assert not out.startswith("gone")


def test_a_missing_tasks_names_the_override(repo, fake_bin, monkeypatch, tmp_path):
    monkeypatch.setenv("FLOW_GATE_TASKS", str(tmp_path / "no-such-tasks"))
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 1 and "FLOW_GATE_TASKS" in err and "Traceback" not in err


# --- wait, answer, withdraw ------------------------------------------------------

def posted(repo, fake_bin):
    code, out, _ = run_gate("ask", "fl-000001", "designed", "--artifact", "docs/specs/x.md")
    assert code == 0
    return out.split()[0]


def test_wait_returns_0_once_an_answer_is_saved(repo, fake_bin, state):
    qid = posted(repo, fake_bin)
    assert run_gate("answer", qid, "accept")[0] == 0
    code, out, _ = run_gate("wait", qid, "--minutes", "0")
    assert (code, out.split()[0]) == (0, "answered")


def test_wait_returns_3_when_still_pending_at_the_limit(repo, fake_bin):
    qid = posted(repo, fake_bin)
    code, out, _ = run_gate("wait", qid, "--minutes", "0")
    assert (code, out.split()[0]) == (3, "waiting")


def test_wait_returns_1_when_the_entry_is_gone(repo, fake_bin):
    qid = posted(repo, fake_bin)
    assert run_gate("withdraw", qid)[0] == 0
    code, out, _ = run_gate("wait", qid, "--minutes", "0")
    assert (code, out.split()[0]) == (1, "gone")


def test_wait_stops_on_serve_unavailable(repo, fake_bin, state):
    qid = posted(repo, fake_bin)
    seed(state, serve_down=True)
    code, out, err = run_gate("wait", qid, "--minutes", "5")
    assert code == 1 and "SERVE_UNAVAILABLE" in err


def test_answer_relays_with_surface_terminal(repo, fake_bin, state):
    qid = posted(repo, fake_bin)
    code, out, err = run_gate("answer", qid, "request-changes", "--reason", "split task 4")
    assert code == 0, err
    e = read_state(state)["entries"][qid]
    assert e["state"] == "answered"
    assert e["answer"]["body"]["surface"] == "terminal"
    assert e["answer"]["body"]["values"] == {"decision": {"type": "choice", "optionIds": ["request-changes"]},
                                             "reason": {"type": "text", "text": "split task 4"}}
    call = read_state(state)["calls"][-1]
    assert call[:3] == ["relay", "inbox", "answer"] and "--surface" in call and "terminal" in call


def test_answer_accept_without_reason_sends_empty_text(repo, fake_bin, state):
    qid = posted(repo, fake_bin)
    assert run_gate("answer", qid, "accept")[0] == 0
    assert read_state(state)["entries"][qid]["answer"]["body"]["values"]["reason"] == {"type": "text", "text": ""}


def test_withdraw_sends_reason_asker(repo, fake_bin, state):
    qid = posted(repo, fake_bin)
    code, out, _ = run_gate("withdraw", qid)
    assert code == 0 and out.split()[0] == "withdrawn"
    assert read_state(state)["entries"][qid]["withdrawal"] == {"reason": "asker"}


def test_withdraw_after_an_answer_reports_answered(repo, fake_bin, state):
    qid = posted(repo, fake_bin)
    run_gate("answer", qid, "accept")
    code, out, err = run_gate("withdraw", qid)
    assert code == 1 and "ANSWERED" in err


# --- take ------------------------------------------------------------------------

MESSAGES = Path(__file__).resolve().parents[1] / "flow" / "gate-messages.jsonl"
U2 = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
OLD = "b" * 40


def message_cases():
    return [json.loads(l) for l in MESSAGES.read_text().splitlines() if l.strip()]


def fill(text, rev):
    return text.replace("<QID>", QID).replace("<REV>", rev).replace("<OLD>", OLD).replace("<U2>", U2)


def entry_for(case, rev, qid=QID, artifact="docs/specs/x.md"):
    """A relay entry built from a corpus case, its answer expanded to relay's shape."""
    if case["state"] is None:
        return None
    q = fg.build_question(task_record(), case["gate"], artifact, rev, "test:s", 1_000, 7)
    q["id"] = q["correlationId"] = qid
    e = {"schema": 1, "id": qid, "seq": 1, "updatedAt": 1_000, "log": [], "kind": "question", "question": q,
         "state": case["state"], "presentation": "inbox", "route": {"handback": False, "waiter": None},
         "answer": None, "handedAt": None, "observed": None, "withdrawal": None, "supersededBy": None,
         "messages": [], "observations": []}
    a = case["answer"]
    if a:
        values = {}
        if a["decision"] is not None:
            values["decision"] = {"type": "choice", "optionIds": [a["decision"]]}
        if a["reason"] is not None:
            values["reason"] = {"type": "text", "text": a["reason"]}
        e["answer"] = {"schema": 1, "id": U2, "kind": "answer", "correlationId": qid, "from": {"kind": "user"},
                       "to": q["from"], "createdAt": 2_000, "context": q["context"],
                       "body": {"answerId": U2, "surface": a["surface"], "outcome": a["outcome"],
                                "artifactRevision": fill(a["revision"], rev), "values": values}}
    return e


def seed_case(state, case, rev):
    s = read_state(state)
    s["calls"] = []          # the fake tasks' failure counter counts note calls since the seed
    rec = task_record()
    if case["notes"] is None:
        rec.pop("notes")
    else:
        rec["notes"] = [{"at": f"2026-10-15T00:00:{i:02d}Z", "by": "main", "text": fill(t, rev)} for i, t in enumerate(case["notes"])]
    s["record"] = rec
    e = entry_for(case, rev)
    s["entries"] = {QID: e} if e else {}
    state.write_text(json.dumps(s))


def written_since(state, before):
    """The notes take wrote, leaving out the attachment ledger lines tasks adds itself."""
    return [n["text"] for n in read_state(state)["record"].get("notes", [])[before:]
            if not n["text"].startswith("attached")]


def seed_partial(state, case, rev, k):
    """A bundle the pre-cutover take wrote note by note and stopped after k notes."""
    s = read_state(state)
    texts = [fill(text, rev) for text in case["expect"]["written"][:k]]
    if case["gate"] == "planned":   # a designed case replayed at the planned gate
        texts = [t.replace("gate: designed", "gate: planned").replace("spec", "plan") for t in texts]
    s["record"]["notes"] += [{"at": f"2026-10-15T00:01:{i:02d}Z", "by": "main", "text": text}
                             for i, text in enumerate(texts)]
    state.write_text(json.dumps(s))


@pytest.mark.parametrize("case", message_cases(), ids=lambda c: c["name"])
def test_take_matches_the_derivation_corpus(case, repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, case, rev)
    before = len(read_state(state)["record"].get("notes", []))
    code, out, err = run_gate("take", "fl-000001", QID)
    exp = case["expect"]
    assert code == exp["exit"], (out, err)
    if exp["outcome"]:
        assert out.split()[0] == exp["outcome"]
    assert written_since(state, before) == [fill(t, rev) for t in exp["written"]]
    s = read_state(state)
    if exp["outcome"] in ("accepted", "changes-requested"):
        round_ = next(w for w in exp["written"] if w.startswith("review: ")).split()[1:4:2]
        marker, = [f for f in s.get("files", []) if f["name"].startswith("round-")]
        assert marker["name"] == f"round-{round_[0]}-{round_[1]}.json"
        assert json.loads(Path(marker["path"]).read_text())["writer"] == {"command": "flow-gate", "question": QID}
    if exp["consumed"]:
        assert s["entries"][QID]["state"] == "consumed"
    elif QID in s["entries"]:
        assert s["entries"][QID]["state"] != "consumed"


def test_corpus_covers_every_outcome_word_and_both_gates():
    cases = message_cases()
    assert {c["expect"]["outcome"] for c in cases} >= {"accepted", "changes-requested", "declined", "stale", "waiting", "gone", None}
    assert {c["gate"] for c in cases} == {"designed", "planned"}


def accepted_case(reason=""):
    return next(c for c in message_cases() if c["name"] == ("accept-with-reason" if reason else "accept-empty-reason"))


def test_take_is_idempotent_for_every_outcome(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    for name in ("accept-with-reason", "request-changes-with-reason", "declined", "stale-at-take"):
        case = next(c for c in message_cases() if c["name"] == name)
        seed_case(state, case, rev)
        first = run_gate("take", "fl-000001", QID)
        n = len(read_state(state)["record"]["notes"])
        (repo / "docs" / "specs" / "x.md").write_text("# spec, edited after the decision\n")
        second = run_gate("take", "fl-000001", QID)
        assert (second[0], second[1].split()[0]) == (first[0], first[1].split()[0]), name
        assert len(read_state(state)["record"]["notes"]) == n, name
        (repo / "docs" / "specs" / "x.md").write_text("# spec\n")


@pytest.mark.parametrize("name, fail_after", [
    ("accept-with-reason", 1), ("accept-with-reason", 2), ("request-changes-with-reason", 1)])
def test_take_completes_a_partial_bundle(name, fail_after, repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    case = next(c for c in message_cases() if c["name"] == name)
    seed_case(state, case, rev)
    seed_partial(state, case, rev, fail_after)
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == case["expect"]["exit"]
    assert written_since(state, len(case["notes"])) == [fill(t, rev) for t in case["expect"]["written"]]
    assert read_state(state)["entries"][QID]["state"] == "consumed"
    code, out, err = run_gate("take", "fl-000001", QID)
    assert written_since(state, len(case["notes"])) == [fill(t, rev) for t in case["expect"]["written"]]


@pytest.mark.parametrize("name", ["accept-with-reason", "request-changes-with-reason"])
def test_take_completes_a_partial_bundle_after_the_entry_is_pruned(name, repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    case = next(c for c in message_cases() if c["name"] == name)
    seed_case(state, case, rev)
    seed_partial(state, case, rev, 1)
    seed(state, entries={})
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == case["expect"]["exit"]
    expected = [fill(t, rev) for t in case["expect"]["written"]]
    if name == "accept-with-reason":
        assert "comment lost: entry pruned" in err
        expected = expected[:2]
    assert written_since(state, len(case["notes"])) == expected
    assert "consume failed" in err


def test_take_keys_the_right_round_across_two_questions(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    a = next(c for c in message_cases() if c["name"] == "request-changes-with-reason")
    seed_case(state, a, rev)
    seed_partial(state, a, rev, 1)                             # A: changes requested (round spec 1) written, round note not
    s = read_state(state)
    s["entries"][U2] = entry_for(accepted_case(), rev, qid=U2)   # B: a re-ask, accepted whole
    state.write_text(json.dumps(s))
    assert run_gate("take", "fl-000001", U2)[0] == 0
    notes = read_state(state)["record"]["notes"]
    assert any(n["text"].startswith("gate: designed") and "round: spec 2" in n["text"] for n in notes)
    assert run_gate("take", "fl-000001", QID)[0] == 3           # A retried once: its round 1 note is written
    assert run_gate("take", "fl-000001", QID)[0] == 3           # A retried twice: nothing more
    texts = [n["text"] for n in read_state(state)["record"]["notes"]]
    assert texts.count("review: spec round 1 — verdict: revise; findings: requested 1; reviewer: human") == 1
    assert texts.count("review: spec round 2 — verdict: accept; findings: none; reviewer: human") == 1


@pytest.mark.parametrize("gate", ["designed", "planned"])
def test_pruned_recovery_knows_the_kind(gate, repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    for name in ("request-changes-with-reason", "accept-empty-reason"):
        case = dict(next(c for c in message_cases() if c["name"] == name), gate=gate)
        seed_case(state, case, rev)
        seed_partial(state, case, rev, 1)
        seed(state, entries={})
        run_gate("take", "fl-000001", QID)
        kind = "spec" if gate == "designed" else "plan"
        assert any(t.startswith(f"review: {kind} round 1 — ") for t in written_since(state, 1)), (gate, name)


def test_bundle_is_checked_before_anything_is_written(repo, fake_bin, state, monkeypatch):
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, accepted_case(), rev)
    monkeypatch.setattr(fg.FS, "check_note", lambda text: (3, "malformed: injected"))
    with pytest.raises(fg.GateError, match="fails check"):
        fg.cmd_take("fl-000001", QID)
    assert read_state(state)["record"]["notes"] == [{"at": "2026-10-15T00:00:00Z", "by": "main", "text": "gate: scoped"}]


def test_reason_with_newline_and_semicolon_is_one_note(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    case = dict(accepted_case("x"), answer=dict(accepted_case("x")["answer"], reason="fine; ship it\nreally"))
    seed_case(state, case, rev)
    assert run_gate("take", "fl-000001", QID)[0] == 0
    comment = [t for t in written_since(state, 2) if t.startswith("gate comment")]
    assert comment == [f"gate comment (message: {QID}, surface: desktop): fine; ship it really"]
    assert FS.check_note(comment[0]) == (0, "outcome gate comment")


def test_missing_reason_item_is_a_contract_break(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    case = next(c for c in message_cases() if c["name"] == "missing-reason-item-is-a-contract-break")
    seed_case(state, case, rev)
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 1 and "reason" in err and written_since(state, 1) == []


def test_take_on_a_record_without_notes(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, next(c for c in message_cases() if c["name"] == "record-without-notes-key"), rev)
    assert run_gate("take", "fl-000001", QID)[0] == 0


def test_take_refuses_another_tasks_question(repo, fake_bin, state):
    """`take A Q_B` must not write B's approval onto A nor consume B's answer."""
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, accepted_case(), rev)
    s = read_state(state)
    s["entries"][QID]["question"]["context"]["taskId"] = "fl-000002"
    state.write_text(json.dumps(s))
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 1 and "fl-000002" in err
    assert written_since(state, 1) == []
    assert read_state(state)["entries"][QID]["state"] == "answered"


def test_take_from_another_checkout_preserves_the_answer(repo, fake_bin, state, tmp_path, monkeypatch):
    qid = posted(repo, fake_bin)
    assert run_gate("answer", qid, "accept")[0] == 0
    other = tmp_path / "other"
    (other / "docs" / "specs").mkdir(parents=True)
    (other / "docs" / "specs" / "x.md").write_text("# older spec\n")
    init_repo(other)
    before = read_state(state)["record"]["notes"]
    monkeypatch.chdir(other)
    code, out, err = run_gate("take", "fl-000001", qid)
    assert code == 1 and "checkout" in err and str(repo) in err
    assert read_state(state)["record"]["notes"] == before
    assert read_state(state)["entries"][qid]["state"] == "answered"
    assert not any(c[:3] == ["relay", "inbox", "take"] for c in read_state(state)["calls"])
    monkeypatch.chdir(repo)
    code, out, err = run_gate("take", "fl-000001", qid)
    assert code == 0 and out.startswith(f"accepted {qid}"), err
    assert read_state(state)["entries"][qid]["state"] == "consumed"


@pytest.mark.parametrize("origin", [None, "missing", "relative"])
def test_take_requires_the_recorded_checkout(repo, fake_bin, state, tmp_path, origin):
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, accepted_case(), rev)
    s = read_state(state)
    if origin is None:
        s["entries"][QID]["question"]["context"].pop("cwd")
    else:
        s["entries"][QID]["question"]["context"]["cwd"] = str(tmp_path / "missing") if origin == "missing" else "."
    state.write_text(json.dumps(s))
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 1 and "checkout" in err and "Traceback" not in err
    assert written_since(state, 1) == []
    assert read_state(state)["entries"][QID]["state"] == "answered"


def test_take_accepts_checkout_symlinks_and_subdirectories(repo, fake_bin, state, tmp_path, monkeypatch):
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, accepted_case(), rev)
    alias = tmp_path / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    s = read_state(state)
    s["entries"][QID]["question"]["context"]["cwd"] = str(alias / "docs")
    state.write_text(json.dumps(s))
    monkeypatch.chdir(repo / "docs" / "specs")
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 0 and out.startswith(f"accepted {QID}"), err


def test_partial_pruned_recovery_still_uses_the_record_outside_checkout(repo, fake_bin, state, tmp_path, monkeypatch):
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, accepted_case(), rev)
    seed_partial(state, accepted_case(), rev, 1)
    seed(state, entries={})
    monkeypatch.chdir(tmp_path)
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 0 and out.startswith(f"accepted {QID}"), err
    assert "comment lost: entry pruned" in err


def test_take_ignores_prose_that_mentions_the_message_id(repo, fake_bin, state):
    """A diagnostic note quoting `message: <qid>` is not the bundle's keyed note."""
    rev = blob_of(repo, "docs/specs/x.md")
    case = dict(accepted_case(), notes=["gate: scoped", f"the phone showed message: {QID} as pending for an hour"])
    seed_case(state, case, rev)
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 0 and out.split()[0] == "accepted"
    assert len(written_since(state, 2)) == 2


def test_take_prints_the_outcome_then_the_state(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    seed_case(state, accepted_case(), rev)
    code, out, err = run_gate("take", "fl-000001", QID)
    lines = out.strip().splitlines()
    assert lines[0] == f"accepted {QID}"
    assert lines[1].startswith(f"designed (message:{QID}, phone)")


def test_take_fails_rather_than_dropping_a_comment_when_relay_is_down(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    case = next(c for c in message_cases() if c["name"] == "accept-with-reason")
    seed_case(state, case, rev)
    seed_partial(state, case, rev, 1)
    seed(state, serve_down=True)
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 1 and "SERVE_UNAVAILABLE" in err and "comment lost" not in err
    assert written_since(state, len(case["notes"])) == [fill(case["expect"]["written"][0], rev)]
    seed(state, serve_down=False)
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 0
    assert written_since(state, len(case["notes"])) == [fill(t, rev) for t in case["expect"]["written"]]


def test_changes_requested_retry_does_not_need_relay_for_the_reason(repo, fake_bin, state):
    rev = blob_of(repo, "docs/specs/x.md")
    case = next(c for c in message_cases() if c["name"] == "request-changes-with-reason")
    seed_case(state, case, rev)
    seed_partial(state, case, rev, 1)
    seed(state, serve_down=True)
    code, out, err = run_gate("take", "fl-000001", QID)
    assert code == 3 and "consume failed" in err
    assert written_since(state, len(case["notes"])) == [fill(t, rev) for t in case["expect"]["written"]]


@pytest.mark.skipif(os.environ.get("FLOW_GATE_LIVE_RELAY") != "1",
                    reason="set FLOW_GATE_LIVE_RELAY=1 with detached ask/take installed and relay on PATH")
def test_live_ask_answer_take_against_relay_serve(tmp_path, state):
    """A private real relay consumes an answer and flow-gate records its CLI bundle."""
    relay_exe = shutil.which("relay")
    assert relay_exe, "relay not on PATH"
    home = tmp_path / "home"
    home.mkdir()
    state_dir = tmp_path / "relay-state"
    state_dir.mkdir(mode=0o700)
    fake_tasks = tmp_path / "tasks"
    write_exe(fake_tasks, FAKE_TASKS)
    env = {
        "PATH": os.environ["PATH"], "HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        # The installed launcher needs its runtime while HOME stays private.
        "RELAY_INSTALL_ROOT": os.environ.get("RELAY_INSTALL_ROOT", str(Path.home() / ".local/share/relay")),
        "RELAY_STATE_DIR": str(state_dir), "FAKE_STATE": str(state),
        "FLOW_GATE_TASKS": str(fake_tasks), "FLOW_STATE_TASKS": str(fake_tasks),
        "FLOW_GATE_RELAY": relay_exe, "FLOW_GATE_AGENT": "codex:flow-gate-live-test",
    }
    repo = tmp_path / "repo"
    repo.mkdir()

    def run(*args):
        return subprocess.run(args, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                              text=True, capture_output=True, check=True, timeout=10)

    run("git", "init", "-q", "-b", "main")
    assert Path(run("git", "rev-parse", "--show-toplevel").stdout.strip()) == repo.resolve()
    assert Path(run("git", "rev-parse", "--absolute-git-dir").stdout.strip()).is_relative_to(repo.resolve())
    (repo / "docs" / "specs").mkdir(parents=True)
    (repo / "docs" / "specs" / "x.md").write_text("# spec\n")
    (repo / "tasks").mkdir()
    (repo / "tasks" / ".config.toml").write_text('prefix = "fl"\n')
    run("git", "add", "-A")
    run("git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    revision = run("git", "hash-object", "docs/specs/x.md").stdout.strip()

    with (tmp_path / "serve.log").open("w+") as log:
        serve = subprocess.Popen([relay_exe, "serve"], cwd=repo, env=env,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(50):
                if (state_dir / "serve.sock").exists():
                    break
                if serve.poll() is not None:
                    log.seek(0)
                    pytest.fail(f"relay serve exited {serve.returncode} before readiness:\n{log.read()}")
                time.sleep(0.1)
            else:
                log.seek(0)
                pytest.fail(f"relay serve made no socket within 5 s:\n{log.read()}")
            asked = run(sys.executable, str(SCRIPT), "ask", "fl-000001", "designed",
                        "--artifact", "docs/specs/x.md")
            qid = asked.stdout.split()[0]
            assert json.loads(run(relay_exe, "inbox", "show", qid, "--json").stdout)["entry"]["state"] == "pending"
            answered = run(relay_exe, "inbox", "answer", qid, "decision=accept",
                           "reason=text:looks right", "--json")
            assert json.loads(answered.stdout)["entry"]["state"] == "answered"
            taken = run(sys.executable, str(SCRIPT), "take", "fl-000001", qid)
            assert taken.stdout.splitlines()[0] == f"accepted {qid}"
            shown = json.loads(run(relay_exe, "inbox", "show", qid, "--json").stdout)
            assert shown["entry"]["state"] == "consumed"
            texts = [n["text"] for n in read_state(state)["record"]["notes"]]
            assert f"gate: designed docs/specs/x.md — revision: {revision}; message: {qid}; surface: cli; round: spec 1" in texts
            assert "review: spec round 1 — verdict: accept; findings: none; reviewer: human" in texts
            assert f"gate comment (message: {qid}, surface: cli): looks right" in texts
        finally:
            if serve.poll() is None:
                serve.terminate()
            try:
                serve.wait(timeout=10)
            except subprocess.TimeoutExpired:
                serve.kill()
                serve.wait(timeout=5)
