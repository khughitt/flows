"""Project an isolated Git index onto the paths covered by a flow fingerprint."""

from pathlib import Path
import subprocess

__all__ = ["exclusions", "git", "write_index_tree"]


def exclusions(kind: str | None) -> tuple[str, ...]:
    if kind in (None, "in-tree"):
        return ("tasks", "docs/specs", "docs/plans")
    if kind in ("detached", "linked"):
        return ()
    raise ValueError(f"kind is {kind!r}, not in-tree, detached or linked")


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, text=True,
                          capture_output=True, env=env).stdout.strip()


def write_index_tree(repo: Path, paths: tuple[str, ...], env: dict[str, str]) -> str:
    if paths:
        git(repo, "rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "--", *paths, env=env)
    return git(repo, "write-tree", env=env)
