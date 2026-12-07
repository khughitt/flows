"""Check 4 of a flow directory: the binding rules, the closed set of files, and the inputs digest."""

import hashlib
import os

import pytest

from flow_samples import change
from flows.flow_format import check, directory, skill


def edge(manifest: dict, edge_id: str) -> dict:
    return next(e for e in manifest["edges"] if e["id"] == edge_id)


def test_an_unbound_markdown_file_fails_the_check_and_the_stamp(sample):
    assert skill.stamp_problems(sample) == []
    (sample / "notes.md").write_text("Prose that belongs to no part of the graph.\n")
    found = check.problems(sample)
    assert "notes.md: Markdown file is not bound by the manifest" in found
    stale = skill.stamp_problems(sample)
    assert len(stale) == 1 and stale[0].startswith("SKILL.md stamp inputs sha256:")
    assert stale[0] in found


@pytest.mark.parametrize(
    "rel, expected",
    [
        ("tools/run.sh", "tools/run.sh: not part of the flow; a flow directory holds flow.json, SKILL.md, bound fragments"),
        (".DS_Store", ".DS_Store: not part of the flow; a flow directory holds flow.json, SKILL.md, bound fragments"),
        ("steps/work.json", "steps/work.json: not part of the flow; a flow directory holds flow.json, SKILL.md, bound fragments"),
        ("nodes/extra.md", "nodes/extra.md: Markdown file is not bound by the manifest"),
    ],
)
def test_the_directory_is_closed(sample, rel, expected):
    path = sample / rel
    path.parent.mkdir(exist_ok=True)
    path.write_text("x\n")
    assert expected in check.problems(sample)


def test_a_stray_step_record_is_refused_under_a_profile(discuss):
    (discuss / "steps" / "extra.json").write_text("{}\n")
    assert check.problems(discuss) == [
        "steps/extra.json: not part of the flow; a flow directory holds flow.json, SKILL.md, bound fragments "
        "and one step record per node"
    ]


def test_a_symbolic_link_is_refused(sample):
    os.symlink(sample / "flow.md", sample / "nodes" / "linked.md")
    found = check.problems(sample)
    assert "nodes/linked.md: not a regular file; a flow directory holds regular files only" in found
    assert any(p.startswith("SKILL.md stamp cannot be verified: nodes/linked.md: not a regular file") for p in found)
    with pytest.raises(ValueError, match="no inputs digest"):
        directory.inputs_sha256(sample)


def test_a_linked_directory_is_refused(sample, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    os.symlink(tmp_path / "elsewhere", sample / "more")
    assert "more: not a regular file; a flow directory holds regular files only" in check.problems(sample)


def test_a_linked_directory_with_non_utf8_name_is_reported_not_a_traceback(sample):
    os.symlink(b"nodes", os.path.join(os.fsencode(sample), b"link\xff"))
    found = check.problems(sample)
    assert r"link\xff: file name is not UTF-8" in found
    assert all(p.encode("utf-8") for p in found)


def test_the_flow_is_named_for_its_directory(sample):
    renamed = sample.rename(sample.with_name("other"))
    assert "flow 'sample' is not the directory's name 'other'" in check.problems(renamed)


def test_a_missing_fragment_is_named(sample):
    (sample / "nodes" / "work.md").unlink()
    found = check.problems(sample)
    assert "node work: fragment nodes/work.md does not exist" in found
    # The skill cannot be rendered, so only the stamp speaks for check 5.
    assert [p for p in found if p.startswith("SKILL.md")] == [p for p in found if p.startswith("SKILL.md stamp inputs")]


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda m: m["nodes"][3].update({"prose": "nodes/work.md"}),
         "fragment nodes/work.md is bound by node work and node done; the flow and each node bind a file of their own"),
        (lambda m: m["nodes"][0].update({"prose": "flow.md"}),
         "fragment flow.md is bound by the flow and node start; the flow and each node bind a file of their own"),
        (lambda m: edge(m, "approve").update({"prose": "nodes/done.md"}),
         "fragment nodes/done.md is bound by node done and edge approve; the flow and each node bind a file of their own"),
        (lambda m: edge(m, "approve").update({"prose": "edges/stop.md"}),
         "fragment edges/stop.md is shared by edge give-up-work, edge approve, edge give-up-review, which do not share a target"),
        (lambda m: m["nodes"][0].update({"prose": "SKILL.md"}), "node start: fragment SKILL.md is the rendered skill"),
        (lambda m: m["nodes"][0].update({"prose": "steps/start.md"}),
         "node start: fragment steps/start.md is under steps/, which holds step records only"),
    ],
)
def test_binding_problems_are_named(sample, mutate, expected):
    change(sample, mutate)
    assert expected in check.problems(sample)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("# Top\n", ["f.md: line 1: level 1 heading; a fragment starts at level 3"]),
        ("Text.\n\n## Second\n", ["f.md: line 3: level 2 heading; a fragment starts at level 3"]),
        ("### Third\n\n#### Fourth\n\n#hashtag and #2\n", []),
        ("```text\n# not a heading\n## nor this\n```\n", []),
        ("~~~\n# fenced\n```\n# still fenced\n~~~\n## out\n", ["f.md: line 6: level 2 heading; a fragment starts at level 3"]),
        ("Title\n=====\n", ["f.md: line 2: level 1 heading (underlined); a fragment starts at level 3, and a rule needs a blank line before it"]),
        ("Title\n---\n", ["f.md: line 2: level 2 heading (underlined); a fragment starts at level 3, and a rule needs a blank line before it"]),
        ("Text.\n\n---\n\nMore.\n", []),
        ("| a | b |\n| --- | --- |\n", []),
        ("### Third\n---\n", []),
        # A heading inside a block quote or a list item is still a heading.
        ("> # Quoted\n", ["f.md: line 1: level 1 heading; a fragment starts at level 3"]),
        ("># Quoted no space\n", ["f.md: line 1: level 1 heading; a fragment starts at level 3"]),
        ("- ## In a list\n", ["f.md: line 1: level 2 heading; a fragment starts at level 3"]),
        ("- item\n\n    # Deep level 1\n", ["f.md: line 3: level 1 heading; a fragment starts at level 3"]),
        ("10. item\n\n    # Deep\n", ["f.md: line 3: level 1 heading; a fragment starts at level 3"]),
        ("- item\n\n      # Indented code inside list\n", []),
        ("1. > # Nested\n", ["f.md: line 1: level 1 heading; a fragment starts at level 3"]),
        ("> Title\n> ===\n", ["f.md: line 2: level 1 heading (underlined); a fragment starts at level 3, and a rule needs a blank line before it"]),
        ("> ### Quoted third\n\n- a list item\n- another, with #2\n\n* * *\n", []),
        # What a fragment opens it closes, or everything rendered after it is swallowed.
        ("Text.\n\n```\nunclosed\n", ["f.md: line 3: code fence is never closed"]),
        ("~~~~\n```\n~~~\n", ["f.md: line 1: code fence is never closed"]),
        ("<!-- note\n# hidden\n", ["f.md: line 1: HTML comment is never closed"]),
        ("<!-- note\n# hidden\n-->\n", []),
        ("<!-- note\n```\n-->\n# real heading\n", ["f.md: line 4: level 1 heading; a fragment starts at level 3"]),
        ("Write `<!--` to open a comment.\n\n<!-- one --> and <!-- two -->\n", []),
        ("Write `` <!-- `` to open a comment.\n", []),
        ("Mention <!-- in prose without closing it.\n", []),
        ("```\n<!--\n```\n", []),
        # M12 regressions: mid-paragraph/escaped/indented openers and container-fence interactions.
        ("Name the task. <!-- note\n\n# Smuggled level 1\n\n--> done\n", ["f.md: line 3: level 1 heading; a fragment starts at level 3"]),
        ("Text <!-- note\n# Smuggled\n--> more\n", ["f.md: line 2: level 1 heading; a fragment starts at level 3"]),
        ("    <!-- note\n# Smuggled\n-->\n", ["f.md: line 2: level 1 heading; a fragment starts at level 3"]),
        ("\\<!--\n# Smuggled\n-->\n", ["f.md: line 2: level 1 heading; a fragment starts at level 3"]),
        ("[x](http://a/<!--)\n# Smuggled\n", ["f.md: line 2: level 1 heading; a fragment starts at level 3"]),
        (
            "Name the task.\n\n> ```\n> example\n\n# Smuggled level 1\n\n```\n",
            [
                "f.md: line 6: level 1 heading; a fragment starts at level 3",
                "f.md: line 8: code fence is never closed",
            ],
        ),
        (
            "Name the task.\n\n```\n> ```\n```\n\n# Smuggled level 1\n\n```\n",
            [
                "f.md: line 7: level 1 heading; a fragment starts at level 3",
                "f.md: line 9: code fence is never closed",
            ],
        ),
        ("Example:\n\n```markdown\n> ```\n> # Title in the example\n> ```\n```\n", []),
    ],
)
def test_fragment_headings_start_at_level_three(text, expected):
    assert directory.heading_problems("f.md", text) == expected


def test_a_fragment_heading_fails_the_check(sample):
    (sample / "nodes" / "work.md").write_text("## Mine\n")
    assert "nodes/work.md: line 1: level 2 heading; a fragment starts at level 3" in check.problems(sample)


def test_a_fragment_that_is_not_text_is_named(sample):
    (sample / "nodes" / "work.md").write_bytes(b"\xff\xfe\x00")
    found = check.problems(sample)
    assert any(p.startswith("nodes/work.md: 'utf-8' codec can't decode") for p in found)


def test_inputs_digest_is_the_sorted_path_and_hash_lines(sample, discuss):
    def by_hand(flow_dir, rels):
        lines = "".join(f"{rel}\t{hashlib.sha256((flow_dir / rel).read_bytes()).hexdigest()}\n" for rel in sorted(rels))
        return hashlib.sha256(lines.encode()).hexdigest()

    rels = ["flow.json", "flow.md", "edges/stop.md", "edges/submit.md"] + [
        f"nodes/{n}.md" for n in ("start", "work", "review", "done", "stopped")]
    assert directory.inputs_sha256(sample) == by_hand(sample, rels)
    # SKILL.md and the step records are written about the inputs and are not among them.
    names = ("request", "focus", "agent", "participant", "synthesis", "refused", "stopped")
    assert directory.inputs_sha256(discuss) == by_hand(discuss, ["flow.json", "flow.md"] + [f"nodes/{n}.md" for n in names])
    before = directory.inputs_sha256(discuss)
    (discuss / "SKILL.md").write_text("edited\n")
    (discuss / "steps" / "focus.json").write_text("{}\n")
    assert directory.inputs_sha256(discuss) == before


def test_any_added_removed_or_changed_file_changes_the_inputs_digest(sample):
    seen = {directory.inputs_sha256(sample)}
    (sample / "flow.md").write_text("These rules hold in every node, and one more.\n")  # flow.md alone
    seen.add(directory.inputs_sha256(sample))
    (sample / "stray.txt").write_text("unbound\n")
    seen.add(directory.inputs_sha256(sample))
    (sample / "edges" / "submit.md").unlink()
    seen.add(directory.inputs_sha256(sample))
    assert len(seen) == 4
