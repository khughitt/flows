"""Materialize pinned Git bytes and verify the covered part of a phase copy."""

import hashlib
import os
from pathlib import Path
import shutil
import stat

__all__ = ["IntegrityError", "discard", "materialize", "verify_copy"]


class IntegrityError(ValueError):
    """A check did not leave its covered inputs intact."""


def discard(root: Path) -> None:
    """Delete a private copy, repairing only directory permissions if needed."""
    try:
        shutil.rmtree(root)
    except PermissionError:
        # A check may leave an ordinary read-only cache. Repair parents
        # before scanning descendants. Files and symlink targets keep their modes.
        pending = [root]
        while pending:
            path = pending.pop()
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                if mode & stat.S_IRWXU != stat.S_IRWXU:
                    path.chmod(mode | stat.S_IRWXU, follow_symlinks=False)
                pending.extend(path.iterdir())
        shutil.rmtree(root)


def materialize(repo, target, tree, git, entries):
    """Recurse through the tree and locally available checked-out submodule pins."""
    target.mkdir()
    for rel, mode, oid in entries(repo, tree):
        parts = rel.split("/")
        if any(p in ("", ".", "..") or p.casefold() == ".git" for p in parts):
            raise ValueError(f"unsupported path in covered tree: {rel!r}")
        parent = target
        for part in parts[:-1]:
            parent /= part
            parent.mkdir(exist_ok=True)
            if not stat.S_ISDIR(parent.lstat().st_mode):
                raise ValueError(f"tree entry traverses a non-directory: {rel!r}")
        path = parent / parts[-1]
        if mode == "160000":
            sub = repo / rel
            if sub.resolve() != sub or not (sub / ".git").exists():
                raise ValueError(f"probe requires a local submodule at {rel} pinned to {oid}")
            if git(sub, "rev-parse", "HEAD").strip().decode() != oid:
                raise ValueError(f"probe cannot verify submodule {rel} at {oid}")
            child_tree = git(sub, "rev-parse", f"{oid}^{{tree}}").decode().strip()
            materialize(sub, path, child_tree, git, entries)
        elif mode == "120000":
            path.symlink_to(os.fsdecode(git(repo, "cat-file", "blob", oid)))
        elif mode in {"100644", "100755"}:
            with path.open("xb") as dest:
                dest.write(git(repo, "cat-file", "blob", oid))
            path.chmod(int(mode[-3:], 8))
        else:
            raise ValueError(f"unsupported Git mode {mode} for {rel!r}")


def _signature(path: Path, mode: int):
    if stat.S_ISLNK(mode):
        return os.readlink(path)
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").digest()


def verify_copy(template: Path, copy: Path) -> None:
    """Compare only covered paths, checking directories before descending."""
    if not stat.S_ISDIR(copy.lstat().st_mode):
        raise IntegrityError(f"covered directory was replaced: {copy.name}")
    for original in template.iterdir():
        supplied = copy / original.name
        mode = original.lstat().st_mode
        try:
            supplied_mode = supplied.lstat().st_mode
        except FileNotFoundError:
            raise IntegrityError(f"covered path was removed: {supplied}") from None
        if stat.S_ISDIR(mode) and stat.S_ISDIR(supplied_mode):
            verify_copy(original, supplied)
        elif mode != supplied_mode or _signature(original, mode) != _signature(supplied, supplied_mode):
            raise IntegrityError(f"covered path changed: {supplied}")
