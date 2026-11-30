"""Check that the pinned tasks executable supplies the atomic attach contract."""

from pathlib import Path


def test_atomic_attach_contract(scratch):
    records = scratch.repository("records")
    scratch.commit(records)
    checkout, task = scratch.project("fixture", records=records)
    marker = checkout / "round-spec-1.json"
    report = checkout / "review-spec-1.md"
    marker.write_bytes(b'{"schema":1}\n')
    report.write_bytes(b"# Review\n")
    first, second = "first caller note", "second caller note"

    scratch.tasks(checkout, "attach", task, marker, report, "--note", first, "--note", second, "--stamp")
    saved = scratch.tasks(checkout, "show", task)
    assert {Path(item["path"]).name: Path(item["path"]).read_bytes() for item in saved["files"]} == {
        marker.name: marker.read_bytes(),
        report.name: report.read_bytes(),
    }
    notes = saved["task"]["notes"][-4:]
    assert [note["text"] for note in notes] == [
        "attached: round-spec-1.json (13 bytes)",
        "attached: review-spec-1.md (9 bytes)",
        first,
        second,
    ]
    assert all("harness_session" not in note for note in notes[:2])
    assert [note["harness_session"] for note in notes[-2:]] == ["codex:review-fixture"] * 2

    new = checkout / "review-spec-2.md"
    new.write_bytes(b"# Second review\n")
    new_marker = checkout / "round-spec-2.json"
    new_marker.write_bytes(marker.read_bytes())
    original_head = scratch.git(records, "rev-parse", "HEAD")
    original_files = {item["path"]: Path(item["path"]).read_bytes() for item in saved["files"]}
    for paths, last_note in [([new, new_marker], " "), ([new, report], second)]:
        refused = scratch.run(
            checkout, scratch.executable, "attach", task, *paths, "--note", first,
            "--note", last_note, "--stamp", check=False,
        )
        assert refused.returncode != 0
        assert scratch.git(records, "rev-parse", "HEAD") == original_head
        after = scratch.tasks(checkout, "show", task)
        assert after["task"]["notes"] == saved["task"]["notes"]
        assert {item["path"]: Path(item["path"]).read_bytes() for item in after["files"]} == original_files
        attached_dir = Path(next(iter(original_files))).parent
        assert not (attached_dir / new.name).exists()
        assert not (attached_dir / new_marker.name).exists()
