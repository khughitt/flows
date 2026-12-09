"""Resolve a check and construct its private launch environment."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess

from flows.probe.execution import encode_literal_arg, mapping_digest, registry_bytes

__all__ = ["prepare_launch", "project_registration"]


def project_registration(project: dict | None, root: Path, git) -> dict | None:
    if not project or not project["registered"]:
        return None
    prefix = project["prefix"]
    if project["kind"] == "in-tree":
        # tasks where can report the local worktree's records when it holds
        # the config. Resolve the corresponding path in the main checkout.
        first = git(root, "worktree", "list", "--porcelain", "-z").split(b"\0", 1)[0]
        main = Path(os.fsdecode(first.removeprefix(b"worktree "))).resolve()
        config_root = Path(project["root"]).resolve()
        if config_root.is_relative_to(root):
            config_root = main / config_root.relative_to(root)
        records = None
    elif project["kind"] == "linked":
        config_root = Path(project["records"]).resolve()
        records = None
    else:
        config_root = Path(project["checkout"]).resolve()
        records = str(Path(project["records"]).resolve())
    encoded = registry_bytes(prefix, str(config_root), records)
    return {"prefix": prefix, "root": str(config_root), "records": records,
            "registry_sha256": hashlib.sha256(encoded).hexdigest()}


def _checkout_path(path: Path, root: Path) -> Path | None:
    path = Path(os.path.abspath(path))
    if path.is_relative_to(root):
        return path.relative_to(root)
    # An ancestor can spell the checkout through a symlink. Find that
    # boundary without following the invocation's final component.
    for ancestor in path.parents:
        if ancestor.resolve() == root:
            return path.relative_to(ancestor)
    through_parent = path.parent.resolve() / path.name
    return through_parent.relative_to(root) if through_parent.is_relative_to(root) else None


def _ignored(root: Path, rel: Path) -> bool:
    if rel == Path("."):
        return False
    # Git rejects a pathspec through a directory symlink. Recognize the
    # ignored directory at the boundary before asking about its descendants.
    for item in (*reversed(rel.parents[:-1]), rel):
        probe = subprocess.run(
            ["git", "--no-replace-objects", "--no-lazy-fetch",
             "check-ignore", "-q", "--", f"./{item}"],
            cwd=root, capture_output=True,
        )
        if probe.returncode == 0:
            return True
        if probe.returncode != 1:
            raise ValueError(f"git check-ignore {item}: {os.fsdecode(probe.stderr).strip()}")
        if (root / item).is_symlink():
            return False
    return False


def _resolve(argv: list[str], env: dict, root: Path, cwd: Path, copy: Path,
             template: Path, excluded: tuple[str, ...]) -> str:
    program = Path(argv[0])
    if program.is_absolute():
        invoked = argv[0]
        if (rel := _checkout_path(program, root)) is not None:
            if os.path.lexists(template / rel):
                invoked = str(copy / rel)
            elif any(rel.is_relative_to(path) for path in excluded) or not (
                program.is_file() and _ignored(root, rel)
            ):
                raise ValueError(f"absolute program is missing or excluded from the covered checkout: {program}")
    elif "/" in argv[0]:
        invoked = os.path.abspath(cwd / program)
        if not Path(invoked).is_relative_to(copy):
            raise ValueError(f"relative program leaves the copy: {argv[0]}")
    else:
        invoked = shutil.which(argv[0], path=env["PATH"])
        if invoked is None:
            raise ValueError(f"program {argv[0]!r} is not executable on the effective PATH")
    if not Path(invoked).is_file() or not os.access(invoked, os.X_OK):
        raise ValueError(f"cannot execute {invoked}; for an ignored environment pass its absolute "
                         "host executable or launch the worktree recipe")
    return invoked


def prepare_launch(
    command: list[str], root: Path, phase: Path, cwd_label: str, template: Path,
    excluded: tuple[str, ...], registration: dict | None, uv_cache_dir: str | Path | None,
) -> tuple[list[str], dict, dict]:
    """Return argv and environment for exec plus their normalized receipt observation."""
    copy = phase / "tree"
    cwd = copy / cwd_label
    if not cwd.is_dir() or not cwd.resolve().is_relative_to(copy):
        raise ValueError(f"requested cwd {cwd_label!r} is absent from or leaves the covered copy")
    home, tmp, bytecode = (phase / name for name in ("home", "tmp", "pycache"))
    path = os.environ.get("PATH", "").split(os.pathsep)
    if not all(Path(entry).is_absolute() for entry in path):
        raise ValueError("probe PATH must contain only nonempty absolute directories")
    effective = []
    for entry in path:
        rel = _checkout_path(Path(entry), root)
        if rel is None:
            effective.append(entry)
        elif os.path.lexists(template / rel) or not _ignored(root, rel):
            effective.append(str(copy / rel))
    if not effective:
        raise ValueError("probe PATH has no entries after removing ignored checkout directories")
    imports = [str(copy)]
    if (template / "src").is_dir() and not (template / "src").is_symlink():
        imports.append(str(copy / "src"))
    env = {
        "PATH": os.pathsep.join(effective), "HOME": str(home), "TMPDIR": str(tmp), "TZ": "UTC",
        "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": str(bytecode),
        "PYTHONPATH": os.pathsep.join(imports), "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
    }
    registry = home / ".config" / "tasks" / "projects.toml"
    if registration:
        registry.parent.mkdir(parents=True)
        registry.write_bytes(registry_bytes(registration["prefix"], registration["root"], registration["records"]))
    if uv_cache_dir is not None:
        cache = Path(uv_cache_dir)
        if not cache.is_absolute() or not cache.is_dir():
            raise ValueError(f"--uv-cache-dir must name an absolute existing directory: {uv_cache_dir}")
        env.update(UV_CACHE_DIR=str(uv_cache_dir), UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never")
    argv = list(command)
    for i, value in enumerate(argv[1:], 1):
        if Path(value).is_absolute() and (rel := _checkout_path(Path(value), root)) is not None:
            argv[i] = str(copy / rel)

    def normalize(value: str) -> str:
        if value == str(copy):
            return "$COPY"
        if value.startswith(f"{copy}/"):
            return "$COPY" + value[len(str(copy)):]
        return value

    encoded = dict(env, HOME="$HOME", TMPDIR="$TMP", PYTHONPYCACHEPREFIX="$BYTECODE")
    for name in ("PATH", "PYTHONPATH"):
        encoded[name] = os.pathsep.join(map(normalize, env[name].split(os.pathsep)))
    try:
        argv[0] = _resolve(argv, env, root, cwd, copy, template, excluded)
        real = Path(argv[0]).resolve(strict=True)
        with real.open("rb") as executable:
            sha256 = hashlib.file_digest(executable, "sha256").hexdigest()
        invocation = normalize(argv[0])
        resolution = {"invocation": invocation, "target": normalize(str(real)), "sha256": sha256,
                      "origin": "copy" if invocation.startswith("$COPY/") else "external"}
    except (OSError, ValueError) as exc:
        resolution = {"error": str(exc).replace(str(copy) + "/", "$COPY/")}
    observed_argv = [normalize(arg) if normalize(arg) != arg else encode_literal_arg(arg) for arg in argv]
    observation = {"cwd": normalize(str(cwd)), "argv": observed_argv,
                   "env": encoded, "env_sha256": mapping_digest(encoded), "resolution": resolution}
    return argv, env, observation
