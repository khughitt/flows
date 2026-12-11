"""Bind the bytes in the chosen project repository and at the chosen revision."""

from hashlib import sha256
from pathlib import Path

import pytest

from flows.review import artifacts
from flows.review.artifacts import (
    BindingError, SecondaryError, bind_live_file, bind_relayed, bind_revision, bind_secondary, refuse_input_in_tree,
)


pytestmark = pytest.mark.usefixtures("binding_environment")
BODY = b"# Review artifact\n"
SHA256 = sha256(BODY).hexdigest()
FLOW_STATE = Path(__file__).resolve().parents[2] / "bin" / "flow-state"


def file_at(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(BODY)
    return path


def identity(ref):
    return ref["repository"], ref["path"], ref["blob"]


def test_shared_records_pin_survives_deleted_file(scratch):
    records = scratch.repository("records")
    scratch.commit(records)
    checkout, task = scratch.project("alpha", records=records)
    scratch.project("beta", records=records)
    assert scratch.tasks(checkout, "where", records)["project"] is None
    spec = file_at(records / "alpha" / "spec.md")
    file_at(records / "beta" / "spec.md")
    revision = scratch.commit(records)
    blob = scratch.git(records, "hash-object", spec)
    expected = ("alpha:records", "alpha/spec.md", blob)
    ref = {"path": "alpha/spec.md", "sha256": SHA256}
    assert identity(bind_revision(task, "spec", ref, checkout)) == expected
    assert identity(bind_live_file(spec, blob)) == expected
    spec.unlink()
    assert identity(bind_revision(task, "spec", {**ref, "commit": revision}, checkout)) == expected

    for invalid in (
        {**ref, "path": "beta/spec.md", "commit": revision},
        {**ref, "path": "alpha/../beta/spec.md", "commit": revision},
        {**ref, "path": "alpha/missing.md", "commit": revision},
        {**ref, "commit": "3" * 40},
        {**ref, "commit": scratch.git(records, "rev-parse", "HEAD^{tree}")},
        {**ref, "sha256": "e" * 64, "commit": revision},
    ):
        with pytest.raises(BindingError):
            bind_revision(task, "spec", invalid, checkout)


def test_an_unanswerable_ignore_check_refuses_rather_than_admits(scratch):
    """A review input inside the checkout is admitted only when Git says it is ignored (flows-912ec0)."""
    checkout, _ = scratch.project("alpha")
    inside = file_at(checkout / "review.json")
    (checkout / ".git" / "index").write_bytes(b"garbage\n")
    with pytest.raises(BindingError, match="check-ignore"):
        refuse_input_in_tree(inside, checkout)


def test_an_in_tree_link_to_an_outside_input_is_refused(scratch):
    """The link itself moves the fingerprint, wherever it points (flows-912ec0 review M1)."""
    checkout, _ = scratch.project("alpha")
    outside = file_at(scratch.root / "outside" / "review.json")
    link = checkout / "review.json"
    link.symlink_to(outside)
    with pytest.raises(BindingError, match="inside the covered tree"):
        refuse_input_in_tree(link, checkout)
    refuse_input_in_tree(outside, checkout)


def test_project_relative_paths_name_the_git_root_base(scratch):
    """A path written from the project directory instead of the repository's Git root (flows-5d005d)."""
    records = scratch.repository("records")
    scratch.commit(records)
    checkout, task = scratch.project("alpha", records=records)
    file_at(records / "alpha" / "docs" / "spec.md")
    revision = scratch.commit(records)
    ref = {"path": "docs/spec.md", "sha256": SHA256}
    base = f"relative path starts at the Git root {records.resolve()}, where this project's files begin with alpha/"
    for attempt in (ref, {**ref, "commit": revision}):
        with pytest.raises(BindingError) as refused:
            bind_revision(task, "spec", attempt, checkout)
        assert base in str(refused.value)
    assert bind_revision(task, "spec", {**ref, "path": "alpha/docs/spec.md", "commit": revision}, checkout)


def test_in_tree_relative_miss_adds_no_git_root_hint(scratch):
    checkout, task = scratch.project("alpha")
    revision = scratch.commit(checkout)
    ref = {"path": "missing.md", "sha256": SHA256, "repo": str(checkout)}
    for attempt in (ref, {**ref, "commit": revision}):
        with pytest.raises(BindingError) as refused:
            bind_revision(task, "spec", attempt, checkout)
        assert "Git root" not in str(refused.value)


def test_code_pin_uses_selected_checkout_and_live_uses_own_repository(scratch):
    records = scratch.repository("records")
    scratch.commit(records)
    checkout, task = scratch.project("alpha", records=records)
    spec = file_at(checkout / "spec.md")
    revision = scratch.commit(checkout)
    blob = scratch.git(checkout, "hash-object", spec)
    ref = {"path": "spec.md", "sha256": SHA256}
    expected = ("alpha:code", "spec.md", blob)
    assert identity(bind_revision(task, "spec", {**ref, "path": str(spec)}, checkout)) == expected
    assert identity(bind_revision(task, "spec", {**ref, "repo": str(checkout)}, checkout)) == expected
    assert identity(bind_live_file(spec, blob)) == expected
    file_at(records / "alpha" / "spec.md")
    assert bind_live_file(records / "alpha" / "spec.md", blob)["repository"] == "alpha:records"
    with pytest.raises(BindingError):
        bind_live_file(spec, "e" * 40)
    spec.unlink()
    pinned = {**ref, "commit": revision}
    assert identity(bind_revision(task, "plan", {**pinned, "repo": str(checkout)}, checkout)) == expected
    with pytest.raises(BindingError, match="alpha:records"):
        bind_revision(task, "plan", pinned, checkout)


def test_in_tree_and_linked_worktree_share_repository_label(scratch):
    checkout, task = scratch.project("alpha")
    spec = file_at(checkout / "spec.md")
    revision = scratch.commit(checkout)
    blob = scratch.git(checkout, "hash-object", spec)
    worktree = scratch.root / "worktree"
    scratch.git(checkout, "worktree", "add", "--detach", worktree, revision)
    ref = {"path": "spec.md", "sha256": SHA256, "repo": str(worktree)}
    expected = ("alpha:records", "spec.md", blob)
    assert identity(bind_revision(task, "spec", ref, worktree)) == expected
    assert identity(bind_revision(task, "spec", {**ref, "commit": revision}, worktree)) == expected
    assert identity(bind_live_file(worktree / "spec.md", blob)) == expected
    assert identity(bind_live_file(spec, blob)) == expected


def test_unregistered_live_file_refused(scratch):
    checkout, task = scratch.project("alpha")
    elsewhere = scratch.repository("unknown")
    spec = file_at(elsewhere / "spec.md")
    with pytest.raises(BindingError, match="registered project"):
        bind_revision(task, "spec", {"path": str(spec), "sha256": SHA256}, checkout)


def test_implementation_uses_flow_state_fingerprint(scratch):
    checkout, task = scratch.project("alpha")
    tree = scratch.run(checkout, FLOW_STATE, "fingerprint").stdout.strip()
    assert bind_revision(task, "impl", {"tree": tree}, checkout) == {"tree": tree}
    file_at(checkout / "new.py")
    with pytest.raises(BindingError, match="fingerprint"):
        bind_revision(task, "impl", {"tree": tree}, checkout)


def test_relayed_binding_rejects_a_different_git_repository_even_if_registry_names_the_project(scratch, monkeypatch):
    registered, task = scratch.project("alpha")
    other = scratch.repository("unrelated")
    commit = scratch.commit(other)
    registered_project = scratch.tasks(registered, "where", registered)["project"]
    # Simulate stale resolution that names the right project for an unrelated checkout.
    monkeypatch.setattr(artifacts, "_project", lambda path, checkout: registered_project)
    with pytest.raises(BindingError, match="registered code repository"):
        bind_relayed(task, commit, other)


def test_secondary_commits_bind_to_each_projects_covered_tree(scratch):
    """A commit in another registered project is fingerprinted there, as a relayed commit is (flows-7d1c06)."""
    records = scratch.repository("records")
    scratch.commit(records)
    checkout, task = scratch.project("alpha", records=records)
    detached, _ = scratch.project("beta", records=records)
    file_at(detached / "consumer.py")
    beta = scratch.commit(detached)
    in_tree, _ = scratch.project("gamma")
    file_at(in_tree / "source.py")
    gamma = scratch.commit(in_tree)
    bound = bind_secondary([{"repository": "gamma:code", "commit": gamma},
                                  {"repository": "beta:code", "commit": beta}], checkout)
    assert bound[0] == {"repository": "beta:code", "commit": beta,
                        "tree": scratch.git(detached, "rev-parse", f"{beta}^{{tree}}")}
    assert (bound[1]["repository"], bound[1]["commit"]) == ("gamma:code", gamma)
    # An in-tree project's task records are outside its covered tree.
    assert "tasks" in scratch.git(in_tree, "ls-tree", "--name-only", gamma).split()
    assert scratch.git(in_tree, "ls-tree", "--name-only", bound[1]["tree"]).split() == ["source.py"]
    tree = scratch.run(checkout, FLOW_STATE, "fingerprint").stdout.strip()
    ref = {"tree": tree, "secondary": [{"repository": "beta:code", "commit": beta}]}
    assert bind_revision(task, "impl", ref, checkout) == {"tree": tree, "secondary": [bound[0]]}


def test_a_secondary_commit_that_cannot_be_bound_is_refused(scratch):
    checkout, task = scratch.project("alpha")
    other, _ = scratch.project("beta")
    commit = scratch.commit(other)
    for entry, message in (
        ({"repository": "nosuch:code", "commit": commit}, "nosuch:code"),
        ({"repository": "beta:code", "commit": "3" * 40}, "beta:code"),
        ({"repository": "beta:code", "commit": scratch.git(other, "rev-parse", "HEAD^{tree}")}, "is not a commit"),
    ):
        with pytest.raises(SecondaryError, match=message):
            bind_secondary([entry], checkout)


def test_a_secondary_project_must_resolve_to_its_own_code_checkout(scratch, monkeypatch):
    """What tasks answers for the prefix is checked, not assumed: a project with no code
    checkout, and a checkout that tasks places in another project."""
    checkout, task = scratch.project("alpha")
    other, _ = scratch.project("beta")
    entry = {"repository": "beta:code", "commit": scratch.commit(other)}
    resolved = artifacts._resolve("beta", checkout)
    monkeypatch.setattr(artifacts, "_resolve", lambda prefix, checkout: {**resolved, "root": None})
    with pytest.raises(SecondaryError, match="project beta has no registered code checkout"):
        bind_secondary([entry], checkout)
    monkeypatch.setattr(artifacts, "_resolve", lambda prefix, checkout: {**resolved, "root": str(checkout)})
    with pytest.raises(SecondaryError, match="is registered to project alpha"):
        bind_secondary([entry], checkout)


def test_relayed_binding_takes_only_a_full_commit_id(scratch):
    """An abbreviation Git would resolve is still not the commit the review named."""
    checkout, task = scratch.project("alpha")
    commit = scratch.commit(checkout)
    assert bind_relayed(task, commit, checkout)["tree"]
    with pytest.raises(BindingError, match="expected a full reviewed commit ID"):
        bind_relayed(task, commit[:12], checkout)


def test_a_linked_projects_secondary_commit_binds_in_its_code_checkout(scratch):
    """tasks resolves a linked project's prefix to its records directory; the code is elsewhere."""
    checkout, task = scratch.project("alpha")
    code = scratch.repository("linked-code")
    file_at(code / "source.py")
    commit = scratch.commit(code)
    records = scratch.repository("linked-records")
    scratch.commit(records)
    scratch.tasks(records, "init", "--prefix", "gamma", "--checkout", str(code))
    records_commit = scratch.commit(records)
    bound, = bind_secondary([{"repository": "gamma:code", "commit": commit}], checkout)
    assert bound["tree"] == scratch.git(code, "rev-parse", f"{commit}^{{tree}}")
    with pytest.raises(SecondaryError, match="gamma:code"):
        bind_secondary([{"repository": "gamma:code", "commit": records_commit}], checkout)


def test_the_repository_the_primary_tree_is_read_from_is_not_a_secondary(scratch):
    """The primary is the checkout the command runs in, whatever the task's prefix."""
    checkout, task = scratch.project("alpha")
    other, _ = scratch.project("beta")
    alpha = {"repository": "alpha:code", "commit": scratch.commit(checkout)}
    beta = {"repository": "beta:code", "commit": scratch.commit(other)}
    worktree = scratch.root / "worktree"
    scratch.git(checkout, "worktree", "add", "--detach", worktree, alpha["commit"])
    own = "the repository the primary tree is read from"
    for primary, refused, accepted in ((checkout, alpha, beta), (worktree, alpha, beta), (other, beta, alpha)):
        with pytest.raises(SecondaryError, match=own):
            bind_secondary([refused], primary)
        assert bind_secondary([accepted], primary)[0]["commit"] == accepted["commit"]
