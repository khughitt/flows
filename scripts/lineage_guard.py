#!/usr/bin/env python3
"""Pre-push guard: refuse a push whose commits reach any root but the public one.

flows was published from a fresh root; the history before it stays private (the
maintainer keeps it as the `private-main` branch and the `legacy` remote). Pushing or
merging a branch from that history would publish all of it, so every pushed commit must
descend from the public root alone.

    lineage_guard.py <public-root-oid>   < git pre-push lines

Reads git's pre-push lines (`<local ref> <local oid> <remote ref> <remote oid>`);
deletions push nothing. Exit 0: every pushed commit descends from the public root
only. Exit 1: refused, naming each offending ref and its other roots. Exit 2: usage,
a malformed line, an object git cannot read, or a ref that reaches no commit.
Replace refs and grafts are ignored, since a push sends the original objects.
"""
import os
import re
import subprocess
import sys

OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
MOVE_HINT = "git rebase --onto main $(git merge-base <branch> private-main) <branch>"


def roots(local_ref, oid):
    """The root commits a push of `oid` would send. Replace refs and the legacy
    info/grafts file are ignored: a push sends the original objects, so a graft must
    not hide a root."""
    result = subprocess.run(["git", "--no-replace-objects", "rev-list", "--max-parents=0", oid],
                            capture_output=True, text=True, env={**os.environ, "GIT_GRAFT_FILE": os.devnull})
    if result.returncode != 0:
        sys.stderr.write(f"lineage guard: cannot list the roots of {oid}: {result.stderr.strip()}\n")
        sys.exit(2)
    found = set(result.stdout.split())
    if not found:
        sys.stderr.write(f"lineage guard: {local_ref} names {oid}, which reaches no commit; "
                         "push a commit or a tag of one.\n")
        sys.exit(2)
    return found


def main(public_root, lines):
    refused = []
    for line in lines:
        fields = line.split()
        if len(fields) != 4 or not OID.fullmatch(fields[1]):
            sys.stderr.write(f"lineage guard: malformed pre-push line: {line!r}\n")
            return 2
        local_ref, oid = fields[0], fields[1]
        if set(oid) == {"0"}:
            continue
        foreign = sorted(roots(local_ref, oid) - {public_root})
        if foreign:
            refused.append((local_ref, foreign))
    for local_ref, foreign in refused:
        sys.stderr.write(f"lineage guard: {local_ref} reaches root(s) {', '.join(foreign)}, not the public "
                         f"root {public_root}; pushing it would publish that history.\n")
    if refused:
        sys.stderr.write(f"lineage guard: move the branch onto the public lineage, never by merging: {MOVE_HINT}\n")
        return 1
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or not OID.fullmatch(sys.argv[1]):
        sys.stderr.write("usage: lineage_guard.py <public-root-oid>\n")
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.stdin.read().splitlines()))
