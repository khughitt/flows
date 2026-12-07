"""Step records in a flow directory: digests, the per-node check and the refresh that updates revisions."""

import copy
import hashlib
import json
import os
import shutil

import pytest

from conftest import init_flow_repo, run_git
from flow_samples import DISCUSS, ROOT, change, read_manifest
from flows.flow_format import check, directory, step_records


def record(flow_dir, node_id: str) -> dict:
    return json.loads((flow_dir / "steps" / f"{node_id}.json").read_text())


def write_record(flow_dir, node_id: str, doc: dict) -> None:
    (flow_dir / "steps" / f"{node_id}.json").write_text(json.dumps(doc, indent=2) + "\n")


def snapshot(flow_dir) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted((flow_dir / "steps").glob("*.json"))}


def test_digests_cover_the_fragment_and_the_node_with_its_outgoing_edges(discuss):
    manifest = read_manifest(discuss)
    focus = next(n for n in manifest["nodes"] if n["id"] == "focus")
    assert step_records.prose_sha256(discuss, focus) == hashlib.sha256((discuss / "nodes" / "focus.md").read_bytes()).hexdigest()
    payload = {"node": focus, "edges": [e for e in manifest["edges"] if e["from"] == "focus"]}
    assert len(payload["edges"]) == 6
    by_hand = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    assert step_records.contract_sha256(manifest, "focus") == by_hand
    active = record(discuss, "focus")["revisions"][-1]
    assert (active["prose_sha256"], active["contract_sha256"]) == (step_records.prose_sha256(discuss, focus), by_hand)


def test_refresh_is_a_no_op_on_a_clean_flow(discuss_repo):
    before = snapshot(discuss_repo)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == []
    assert snapshot(discuss_repo) == before


def test_a_prose_change_appends_one_revision_with_the_inputs_digest(discuss_repo):
    before = snapshot(discuss_repo)
    history = record(discuss_repo, "agent")["revisions"]
    fragment = discuss_repo / "nodes" / "agent.md"
    fragment.write_text(fragment.read_text() + "\nOne more sentence.\n")
    assert any(p.startswith("step agent sidecar active prose_sha256") for p in check.problems(discuss_repo))

    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    after = record(discuss_repo, "agent")["revisions"]
    assert after[:-1] == history  # recorded history is not rewritten
    assert after[-1] == {
        "prose_sha256": hashlib.sha256(fragment.read_bytes()).hexdigest(),
        "contract_sha256": history[-1]["contract_sha256"],
        "inputs_sha256": directory.inputs_sha256(discuss_repo),
        "prose_locator": {"kind": "git", "owner": "flows", "path": "discuss/nodes/agent.md", "revision": None,
                          "reference": "node agent fragment"},
        "contract_locator": {"kind": "git", "owner": "flows", "path": "discuss/flow.json", "revision": None,
                             "reference": "nodes[id=agent] and outgoing edges"},
    }
    assert after[-1]["inputs_sha256"] != history[-1]["inputs_sha256"]
    assert {name: data for name, data in snapshot(discuss_repo).items() if name != "agent.json"} == {
        name: data for name, data in before.items() if name != "agent.json"}
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == []
    check.write_skill(discuss_repo)
    assert check.problems(discuss_repo) == []


def test_refresh_replaces_uncommitted_uncited_revision_on_second_edit(discuss_repo):
    head_revs = record(discuss_repo, "agent")["revisions"]
    fragment = discuss_repo / "nodes" / "agent.md"
    original = fragment.read_text()

    fragment.write_text(original + "\nFirst draft.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    first = record(discuss_repo, "agent")["revisions"]
    assert len(first) == len(head_revs) + 1

    fragment.write_text(original + "\nSecond draft.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    second = record(discuss_repo, "agent")["revisions"]
    assert second[:-1] == head_revs
    assert len(second) == len(head_revs) + 1
    assert second[-1]["prose_sha256"] == hashlib.sha256(fragment.read_bytes()).hexdigest()
    assert second[-1]["prose_sha256"] != first[-1]["prose_sha256"]
    assert second[-1]["inputs_sha256"] == directory.inputs_sha256(discuss_repo)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == []
    check.write_skill(discuss_repo)
    assert check.problems(discuss_repo) == []


def test_refresh_pops_uncommitted_revision_when_edit_reverts_to_head(discuss_repo):
    head_revs = record(discuss_repo, "agent")["revisions"]
    fragment = discuss_repo / "nodes" / "agent.md"
    original = fragment.read_text()

    fragment.write_text(original + "\nTemporary edit.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    assert len(record(discuss_repo, "agent")["revisions"]) == len(head_revs) + 1

    fragment.write_text(original)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    assert record(discuss_repo, "agent")["revisions"] == head_revs
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == []
    assert check.problems(discuss_repo) == []


def test_refresh_never_replaces_revision_committed_at_head(discuss_repo, tmp_path):
    head_revs = record(discuss_repo, "agent")["revisions"]
    fragment = discuss_repo / "nodes" / "agent.md"
    original = fragment.read_text()

    fragment.write_text(original + "\nCommitted edit.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    check.write_skill(discuss_repo)
    run_git(discuss_repo.parent, "add", "discuss", ceiling=tmp_path)
    run_git(discuss_repo.parent, "commit", "-q", "-m", "commit first edit", ceiling=tmp_path)
    committed_revs = record(discuss_repo, "agent")["revisions"]
    assert len(committed_revs) == len(head_revs) + 1

    fragment.write_text(original + "\nPost-commit edit.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    after = record(discuss_repo, "agent")["revisions"]
    assert after[:-1] == committed_revs
    assert len(after) == len(committed_revs) + 1


def test_refresh_preserves_head_revision_counts_on_revert_and_reedit(discuss_repo, tmp_path):
    """An uncommitted revision whose digests match an older HEAD revision can still be replaced
    when HEAD's copy remains earlier in the list, while a duplicate actually committed at HEAD is kept."""
    fragment = discuss_repo / "nodes" / "agent.md"
    t0 = fragment.read_text()
    t1 = t0 + "\nEdit one.\n"
    t2 = t0 + "\nEdit two.\n"

    # Commit a second revision so HEAD holds [..., R_t0, R_t1].
    fragment.write_text(t1)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    check.write_skill(discuss_repo)
    run_git(discuss_repo.parent, "add", "discuss", ceiling=tmp_path)
    run_git(discuss_repo.parent, "commit", "-q", "-m", "t1", ceiling=tmp_path)
    head_revs = record(discuss_repo, "agent")["revisions"]

    # Revert to t0 (matching R_t0 already in HEAD) and refresh -> appends uncommitted R_t0_copy.
    fragment.write_text(t0)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    assert len(record(discuss_repo, "agent")["revisions"]) == len(head_revs) + 1

    # Edit to t2 and refresh -> R_t0_copy is uncommitted (R_t0 is still in revisions[:-1]), so it is replaced.
    fragment.write_text(t2)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    after = record(discuss_repo, "agent")["revisions"]
    assert after[:-1] == head_revs
    assert len(after) == len(head_revs) + 1

    # Now commit [..., R_t0, R_t1, R_t0_copy2] and verify HEAD's second R_t0 is never replaced.
    fragment.write_text(t0)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    check.write_skill(discuss_repo)
    run_git(discuss_repo.parent, "add", "discuss", ceiling=tmp_path)
    run_git(discuss_repo.parent, "commit", "-q", "-m", "revert to t0", ceiling=tmp_path)
    committed_dup = record(discuss_repo, "agent")["revisions"]
    fragment.write_text(t2)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    after_dup = record(discuss_repo, "agent")["revisions"]
    assert after_dup[:-1] == committed_dup
    assert len(after_dup) == len(committed_dup) + 1


def _cite_event_subject(doc: dict, rev: dict) -> None:
    doc["events"][0]["subject"]["prose_sha256"] = rev["prose_sha256"]
    doc["events"][0]["subject"]["contract_sha256"] = rev["contract_sha256"]


def _cite_event_adoption_target(doc: dict, rev: dict) -> None:
    doc["events"][0]["claim"]["adoption"]["target"] = {
        "binding": "revision",
        "id": doc["id"],
        "prose_sha256": rev["prose_sha256"],
        "contract_sha256": None,
    }


def _cite_incident_subject(doc: dict, rev: dict) -> None:
    doc["incidents"].append({
        "id": "inc:uncommitted-test",
        "subject": {
            "binding": "revision",
            "id": doc["id"],
            "prose_sha256": rev["prose_sha256"],
            "contract_sha256": rev["contract_sha256"],
        },
        "status": "recorded",
        "rationale": "observed on the uncommitted draft",
        "evidence": [doc["sources"][0]["id"]],
    })


def _cite_assessment_subject(doc: dict, rev: dict) -> None:
    doc["assessments"][0]["subject"]["prose_sha256"] = rev["prose_sha256"]


def _cite_approval_target(doc: dict, rev: dict) -> None:
    approval = copy.deepcopy(doc["assessments"][0])
    approval.update({
        "id": "asmt:approval-uncommitted",
        "kind": "approval",
        "result": {
            "verdict": "accepted",
            "authority": "user",
            "target": {
                "binding": "revision",
                "id": doc["id"],
                "prose_sha256": rev["prose_sha256"],
                "contract_sha256": rev["contract_sha256"],
            },
        },
    })
    doc["assessments"].append(approval)


def _cite_retro_assessment_stamp(doc: dict, rev: dict) -> None:
    doc["assessments"][0]["subject"]["run_revision"] = {
        "kind": "stamp",
        "inputs_sha256": rev["inputs_sha256"],
        "body_sha256": "0" * 64,
    }


def _cite_retro_incident_stamp(doc: dict, rev: dict) -> None:
    doc["incidents"].append({
        "id": "inc:retro-stamp",
        "subject": {
            "binding": "revision",
            "id": doc["id"],
            "prose_sha256": None,
            "contract_sha256": None,
            "run_revision": {
                "kind": "stamp",
                "inputs_sha256": rev["inputs_sha256"],
                "body_sha256": "1" * 64,
            },
        },
        "status": "recorded",
        "rationale": "retro incident bound to the uncommitted stamp",
        "evidence": [doc["sources"][0]["id"]],
    })


@pytest.mark.parametrize(
    "cite",
    [
        _cite_event_subject,
        _cite_event_adoption_target,
        _cite_incident_subject,
        _cite_assessment_subject,
        _cite_approval_target,
        _cite_retro_assessment_stamp,
        _cite_retro_incident_stamp,
    ],
)
def test_refresh_never_replaces_a_cited_uncommitted_revision(discuss_repo, cite):
    fragment = discuss_repo / "nodes" / "agent.md"
    original = fragment.read_text()

    fragment.write_text(original + "\nFirst edit.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    doc = record(discuss_repo, "agent")
    first_revs = copy.deepcopy(doc["revisions"])
    cite(doc, first_revs[-1])
    write_record(discuss_repo, "agent", doc)

    fragment.write_text(original + "\nSecond edit.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    after = record(discuss_repo, "agent")["revisions"]
    assert after[:-1] == first_revs
    assert len(after) == len(first_revs) + 1
    check.write_skill(discuss_repo)
    assert check.problems(discuss_repo) == []


def test_earlier_contract_citation_does_not_block_replacing_uncommitted_prose_revision(discuss_repo, tmp_path):
    """An event citing contract_sha256 alone is already satisfied by HEAD's revision, so
    iterating on prose still replaces the uncommitted intermediate revision."""
    doc = record(discuss_repo, "agent")
    doc["events"][0]["subject"]["contract_sha256"] = doc["revisions"][-1]["contract_sha256"]
    write_record(discuss_repo, "agent", doc)
    run_git(discuss_repo.parent, "add", "discuss", ceiling=tmp_path)
    run_git(discuss_repo.parent, "commit", "-q", "-m", "bind event to contract", ceiling=tmp_path)
    head_revs = record(discuss_repo, "agent")["revisions"]

    fragment = discuss_repo / "nodes" / "agent.md"
    original = fragment.read_text()
    fragment.write_text(original + "\nDraft 1.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    fragment.write_text(original + "\nDraft 2.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    after = record(discuss_repo, "agent")["revisions"]
    assert after[:-1] == head_revs
    assert len(after) == len(head_revs) + 1


def test_refresh_fails_outside_a_git_work_tree_and_writes_nothing(discuss, discuss_repo, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))
    clean_before = snapshot(discuss)
    with pytest.raises(ValueError, match="git work tree"):
        check.refresh_steps(discuss, discuss.parent)
    assert snapshot(discuss) == clean_before

    # Even with an edit and poisoned GIT_DIR / GIT_WORK_TREE pointing to another repo, refuse and write nothing.
    fragment = discuss / "nodes" / "agent.md"
    fragment.write_text(fragment.read_text() + "\nEdited outside git.\n")
    monkeypatch.setenv("GIT_DIR", str(discuss_repo.parent / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(discuss_repo.parent))
    with pytest.raises(ValueError, match="git work tree"):
        check.refresh_steps(discuss, discuss.parent)
    assert snapshot(discuss) == clean_before


def test_refresh_handles_unborn_head_and_new_untracked_flow(tmp_path):
    # Unborn HEAD (git init, no commits yet).
    unborn_repo = init_flow_repo(tmp_path / "unborn", tmp_path)
    flow_unborn = shutil.copytree(DISCUSS, unborn_repo / "discuss")
    initial_len = len(record(flow_unborn, "agent")["revisions"])
    fragment = flow_unborn / "nodes" / "agent.md"
    original = fragment.read_text()
    fragment.write_text(original + "\nDraft 1.\n")
    assert check.refresh_steps(flow_unborn, unborn_repo) == ["agent"]
    assert len(record(flow_unborn, "agent")["revisions"]) == initial_len
    fragment.write_text(original + "\nDraft 2.\n")
    assert check.refresh_steps(flow_unborn, unborn_repo) == ["agent"]
    assert len(record(flow_unborn, "agent")["revisions"]) == initial_len

    # Committed repo, but flow directory is new (absent from HEAD).
    committed_repo = init_flow_repo(tmp_path / "committed", tmp_path)
    (committed_repo / "README.md").write_text("hello\n")
    run_git(committed_repo, "add", "README.md", ceiling=tmp_path)
    run_git(committed_repo, "commit", "-q", "-m", "init", ceiling=tmp_path)
    flow_new = shutil.copytree(DISCUSS, committed_repo / "discuss")
    frag2 = flow_new / "nodes" / "agent.md"
    frag2.write_text(frag2.read_text() + "\nNew flow draft.\n")
    assert check.refresh_steps(flow_new, committed_repo) == ["agent"]
    assert len(record(flow_new, "agent")["revisions"]) == initial_len


def test_refresh_fails_atomically_when_head_record_is_corrupt(discuss_repo, tmp_path):
    # Commit a corrupt step record for focus at HEAD, then restore a valid one in the working tree.
    valid_focus = (discuss_repo / "steps" / "focus.json").read_bytes()
    (discuss_repo / "steps" / "focus.json").write_text("{not valid json")
    run_git(discuss_repo.parent, "add", "discuss/steps/focus.json", ceiling=tmp_path)
    run_git(discuss_repo.parent, "commit", "-q", "-m", "corrupt head focus", ceiling=tmp_path)
    (discuss_repo / "steps" / "focus.json").write_bytes(valid_focus)

    for node_id in ("agent", "focus"):
        frag = discuss_repo / "nodes" / f"{node_id}.md"
        frag.write_text(frag.read_text() + "\nChanged.\n")
    before = snapshot(discuss_repo)
    with pytest.raises(ValueError, match="HEAD:discuss/steps/focus.json"):
        check.refresh_steps(discuss_repo, discuss_repo.parent)
    assert snapshot(discuss_repo) == before


def test_refresh_refuses_non_regular_step_record_at_head(discuss_repo, tmp_path):
    valid_focus = (discuss_repo / "steps" / "focus.json").read_bytes()
    (discuss_repo / "steps" / "focus.json").unlink()
    (discuss_repo / "steps" / "focus.json").symlink_to("agent.json")
    run_git(discuss_repo.parent, "add", "discuss/steps/focus.json", ceiling=tmp_path)
    run_git(discuss_repo.parent, "commit", "-q", "-m", "symlink focus at head", ceiling=tmp_path)
    (discuss_repo / "steps" / "focus.json").unlink()
    (discuss_repo / "steps" / "focus.json").write_bytes(valid_focus)

    frag = discuss_repo / "nodes" / "focus.md"
    frag.write_text(frag.read_text() + "\nChanged.\n")
    before = snapshot(discuss_repo)
    with pytest.raises(ValueError, match="expected regular file"):
        check.refresh_steps(discuss_repo, discuss_repo.parent)
    assert snapshot(discuss_repo) == before


def test_refresh_refuses_dangling_branch_head_instead_of_treating_as_unborn(discuss_repo):
    ref_path = discuss_repo.parent / ".git" / "refs" / "heads" / "main"
    ref_path.write_text("1" * 40 + "\n")
    frag = discuss_repo / "nodes" / "agent.md"
    frag.write_text(frag.read_text() + "\nChanged under dangling HEAD.\n")
    before = snapshot(discuss_repo)
    with pytest.raises(ValueError, match="could not resolve HEAD"):
        check.refresh_steps(discuss_repo, discuss_repo.parent)
    assert snapshot(discuss_repo) == before


def test_refresh_works_through_a_symlinked_flow_path(discuss_repo, tmp_path):
    link = tmp_path / "link-discuss"
    link.symlink_to(discuss_repo)
    head_revs = record(discuss_repo, "agent")["revisions"]
    fragment = link / "nodes" / "agent.md"
    original = fragment.read_text()
    fragment.write_text(original + "\nDraft 1.\n")
    assert check.refresh_steps(link, discuss_repo.parent) == ["agent"]
    fragment.write_text(original + "\nDraft 2.\n")
    assert check.refresh_steps(link, discuss_repo.parent) == ["agent"]
    assert len(record(discuss_repo, "agent")["revisions"]) == len(head_revs) + 1


def test_an_outgoing_edge_change_appends_a_contract_revision_on_its_source_only(discuss_repo):
    def reword(m):
        next(e for e in m["edges"] if e["id"] == "agent-stopped-write")["artifact"] = "a failed write, and closing message"
    change(discuss_repo, reword)
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == ["agent"]
    old, new = record(discuss_repo, "agent")["revisions"][-2:]
    assert new["prose_sha256"] == old["prose_sha256"] and new["contract_sha256"] != old["contract_sha256"]


def test_an_edit_to_flow_md_alone_changes_the_inputs_digest_and_no_revision(discuss_repo):
    before, inputs = snapshot(discuss_repo), directory.inputs_sha256(discuss_repo)
    (discuss_repo / "flow.md").write_text((discuss_repo / "flow.md").read_text() + "\nAnd one rule more.\n")
    assert directory.inputs_sha256(discuss_repo) != inputs
    assert check.refresh_steps(discuss_repo, discuss_repo.parent) == []
    assert snapshot(discuss_repo) == before
    # The node's revision still names the inputs it was written with, not the directory's.
    assert record(discuss_repo, "focus")["revisions"][-1]["inputs_sha256"] == inputs


def test_locator_paths_are_relative_to_the_given_base(discuss_repo):
    committed = record(ROOT / "flow" / "discuss", "focus")["revisions"][-1]
    assert committed["prose_locator"]["path"] == "flow/discuss/nodes/focus.md"
    assert committed["contract_locator"]["path"] == "flow/discuss/flow.json"
    (discuss_repo / "nodes" / "focus.md").write_text("Agree one focus.\n")
    assert check.refresh_steps(discuss_repo, discuss_repo.parent.parent) == ["focus"]
    written = record(discuss_repo, "focus")["revisions"][-1]
    assert written["prose_locator"]["path"] == f"{discuss_repo.parent.name}/discuss/nodes/focus.md"
    assert written["contract_locator"]["path"] == f"{discuss_repo.parent.name}/discuss/flow.json"


def test_a_missing_fragment_is_named_by_the_binding_rules_and_its_step_record_is_not_read(discuss):
    (discuss / "nodes" / "focus.md").unlink()
    found = check.problems(discuss)
    assert "node focus: fragment nodes/focus.md does not exist" in found
    assert not [p for p in found if "sidecar" in p or "steps/" in p]


def test_refresh_names_a_malformed_record_and_writes_nothing(discuss_repo):
    for node_id in ("agent", "focus"):
        fragment = discuss_repo / "nodes" / f"{node_id}.md"
        fragment.write_text(fragment.read_text() + "\nOne more sentence.\n")
    for broken, problem in (("[]", "steps/focus.json: "), ('{"revisions": []}', "steps/focus.json: "), ("{not json", "steps/focus.json: ")):
        (discuss_repo / "steps" / "focus.json").write_text(broken)
        before = snapshot(discuss_repo)
        try:
            check.refresh_steps(discuss_repo, discuss_repo.parent)
        except check.FlowProblems as refused:
            assert len(refused.found) == 1 and refused.found[0].startswith(problem)
        else:
            raise AssertionError("refresh wrote despite a malformed record")
        assert snapshot(discuss_repo) == before  # agent comes first in nodes and was not rewritten


def test_a_missing_step_record_and_a_shared_atom_are_named(discuss_repo):
    (discuss_repo / "steps" / "refused.json").unlink()
    assert "node refused: missing step record steps/refused.json" in check.problems(discuss_repo)
    try:
        check.refresh_steps(discuss_repo, discuss_repo.parent)
    except check.FlowProblems as refused:
        assert refused.found == ["node refused: missing step record steps/refused.json"]
    else:
        raise AssertionError("refresh wrote despite a missing record")

    def share(m):
        m["nodes"][1]["atom_id"] = m["nodes"][0]["atom_id"]
    change(discuss_repo, share)
    assert f"duplicate atom_id {read_manifest(discuss_repo)['nodes'][0]['atom_id']} on node focus" in check.problems(discuss_repo)


def test_a_record_for_another_node_or_an_unparseable_one_is_named(discuss):
    doc = record(discuss, "agent")
    (discuss / "steps" / "focus.json").write_text(json.dumps(doc))
    found = check.problems(discuss)
    assert any(p.startswith("step focus sidecar id 'atom:41ce") for p in found)
    assert "step focus sidecar step_id 'agent' != 'focus'" in found
    (discuss / "steps" / "focus.json").write_text("{")
    assert any(p.startswith("steps/focus.json: Expecting property name") for p in check.problems(discuss))


def test_a_flow_without_a_profile_keeps_no_step_records(sample):
    try:
        check.refresh_steps(sample, sample.parent)
    except check.FlowProblems as refused:
        assert refused.found == ["flow sample keeps no step records: no profile requires them"]
    else:
        raise AssertionError("refresh accepted a flow without step records")
