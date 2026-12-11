"""Bind a revision to exact Git bytes and the project repository that owns them."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from flows import covered_tree, flow_state

__all__ = ["BindingError", "SecondaryError", "StaleTree", "bind_live_file", "bind_relayed", "bind_revision",
           "bind_secondary", "blob_at", "refuse_input_in_tree"]


class BindingError(ValueError):
    """The requested artifact cannot be verified at the given revision."""


class StaleTree(BindingError):
    """The current covered tree differs from the reviewed tree."""


class SecondaryError(BindingError):
    """A secondary repository's commit cannot be bound to a covered tree."""


def _run(cwd, *args, data=None):
    try:
        result = subprocess.run(args, cwd=cwd, input=data, capture_output=True, text=False)
    except OSError as error:
        raise BindingError(f"{args[0]} in {cwd}: {error}") from error
    if result.returncode:
        detail = (result.stderr or result.stdout).decode(errors="replace").strip()
        raise BindingError(f"{' '.join(map(str, args))} in {cwd}: {detail}")
    return result.stdout


def _tasks(checkout, *args):
    executable = os.environ.get("FLOW_GATE_TASKS", "tasks")
    try:
        return json.loads(_run(checkout, executable, *args, "--json"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise BindingError(f"tasks {args[0]} returned invalid JSON") from error


def _project(path, checkout):
    project = _tasks(checkout, "where", str(path))["project"]
    if not project or not project["registered"]:
        raise BindingError(f"{path} is outside a registered project")
    return project


def _resolve(prefix, checkout):
    result, = _tasks(checkout, "resolve", prefix)["results"]
    if result["status"] != "resolved":
        raise BindingError(f"cannot resolve project {prefix}")
    return result


def _records(task_id, checkout):
    result = _resolve(task_id.rsplit("-", 1)[0], checkout)
    if not result.get("records"):
        raise BindingError(f"cannot resolve the records directory for {task_id}")
    return Path(result["records"])


def _git_text(directory, *args):
    return os.fsdecode(_run(directory, "git", *args).rstrip(b"\n"))


def _git_root(directory):
    return Path(_git_text(directory, "rev-parse", "--show-toplevel")).resolve()


def _git_common_dir(directory):
    return Path(
        _git_text(directory, "rev-parse", "--path-format=absolute", "--git-common-dir")
    ).resolve()


def _repository(root, project):
    label = "records" if _git_common_dir(root) == _git_common_dir(project["records"]) else "code"
    return f"{project['prefix']}:{label}"


def _blob(root, data):
    return _run(root, "git", "hash-object", "--stdin", data=data).decode("ascii").strip()


def _live_file(path, checkout):
    try:
        path = path.resolve(strict=True)
    except (OSError, ValueError) as error:
        raise BindingError(f"cannot read artifact {path}: {error}") from error
    project = _project(path, checkout)
    root = _git_root(path.parent)
    try:
        if not path.is_file():
            raise BindingError(f"artifact {path} must be a regular file")
        data = path.read_bytes()
    except OSError as error:
        raise BindingError(f"cannot read artifact {path}: {error}") from error
    return {"repository": _repository(root, project),
            "path": path.relative_to(root).as_posix(), "blob": _blob(root, data)}, data


def bind_live_file(path: Path, expected_blob: str) -> dict:
    """Bind the file used by a typed gate, using that file's own repository."""
    bound, _ = _live_file(path, path.parent)
    if bound["blob"] != expected_blob:
        raise BindingError(f"{path} does not match the gate's Git blob {expected_blob}")
    return bound


def _canonical(path):
    """An absolute path through today's directory aliases (a symlinked home, worktree storage),
    with its deepest existing directory resolved and the rest kept as written: a pinned file
    may be gone, and a symlink now at its name must not redirect the historical read."""
    path = Path(os.path.abspath(path))
    parent, rest = path.parent, [path.name]
    while not parent.exists():
        rest.append(parent.name)
        parent = parent.parent
    return parent.resolve().joinpath(*reversed(rest))


def _root_base(path, directory, root):
    """How a relative `path` is read when the project directory is below the Git root (a
    detached project in a shared records repository): empty when no hint applies."""
    directory = directory.resolve()
    if path.is_absolute() or directory == root or not directory.is_relative_to(root):
        return ""
    return (f"; a relative path starts at the Git root {root}, "
            f"where this project's files begin with {directory.relative_to(root).as_posix()}/")


def _historical_file(directory, path, commit, checkout):
    project = _project(directory, checkout)
    root = _git_root(directory)
    repository = _repository(root, project)
    normalized = _canonical(path) if path.is_absolute() else Path(os.path.abspath(root / path))
    if not normalized.is_relative_to(directory.resolve()):
        raise BindingError(f"{path} is outside {repository} project directory {directory}"
                           f"{_root_base(path, directory, root)}")
    relative = normalized.relative_to(root).as_posix()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise BindingError(f"{repository} at {root}: expected a full commit ID for {relative}")
    try:
        if _git_text(root, "cat-file", "-t", commit) != "commit":
            raise BindingError(f"{commit} is not a commit")
        data = _run(root, "git", "cat-file", "blob", f"{commit}:{relative}")
    except BindingError as error:
        raise BindingError(f"{repository} at {root}, {commit}:{relative}: {error}") from error
    return {"repository": repository, "path": relative, "blob": _blob(root, data)}, data


def _local_objects_environment():
    """Git reads the named checkout's own metadata and local objects, even when invoked from a
    hook: no inherited repository, replacement object or transport."""
    env = dict(os.environ)
    for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE"):
        env.pop(name, None)
    # Older Git ignores the lazy-fetch hint. An empty allowlist still denies every transport.
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    return env


def _commit_tree(root, project, commit, env):
    """The covered tree of a local commit in `project`'s repository at `root`."""
    if covered_tree.git(root, "cat-file", "-t", commit, env=env) != "commit":
        raise BindingError(f"{commit} is not a commit")
    with tempfile.TemporaryDirectory() as directory:
        env = {**env, "GIT_INDEX_FILE": str(Path(directory) / "index")}
        covered_tree.git(root, "read-tree", commit, env=env)
        return covered_tree.write_index_tree(root, covered_tree.exclusions(project["kind"]), env)


def bind_relayed(task_id: str, commit: str, checkout: Path) -> dict:
    """Bind an evidenced commit to the covered tree in the task's own code repository."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise BindingError("expected a full reviewed commit ID")
    env = _local_objects_environment()
    try:
        root = Path(covered_tree.git(checkout, "rev-parse", "--show-toplevel", env=env))
        project = _project(root, checkout)
        if project["prefix"] != task_id.rsplit("-", 1)[0]:
            raise BindingError(f"{root} is not in the project for {task_id}")
        common_dir = ("rev-parse", "--path-format=absolute", "--git-common-dir")
        actual = Path(covered_tree.git(root, *common_dir, env=env)).resolve()
        expected = Path(covered_tree.git(Path(project["checkout"]), *common_dir, env=env)).resolve()
        if actual != expected:
            raise BindingError(f"{root} is not a checkout of the registered code repository for {task_id}")
        return {"tree": _commit_tree(root, project, commit, env)}
    except subprocess.CalledProcessError as error:
        raise BindingError(f"cannot fingerprint reviewed commit {commit} in {checkout}: {error.stderr.strip()}") from error
    except (OSError, KeyError, TypeError) as error:
        raise BindingError(f"cannot fingerprint reviewed commit {commit} in {checkout}: {error}") from error


def _bind_secondary_entry(entry, checkout, env):
    repository, commit = entry["repository"], entry["commit"]
    prefix = repository.partition(":")[0]
    root = _resolve(prefix, checkout).get("root")
    if not root:
        raise BindingError(f"project {prefix} has no registered code checkout")
    # A linked project's root is its records directory; tasks names the code checkout apart.
    project = _project(Path(root), checkout)
    if project["prefix"] != prefix:
        raise BindingError(f"{root} is registered to project {project['prefix']}")
    code = Path(project["checkout"])
    if _git_common_dir(code) == _git_common_dir(checkout):
        raise BindingError("that is the repository the primary tree is read from")
    return {"repository": repository, "commit": commit, "tree": _commit_tree(code, project, commit, env)}


def bind_secondary(entries: list[dict], checkout: Path) -> list[dict]:
    """Bind each secondary entry (`<prefix>:code` and a full commit) to the covered tree of that
    commit in the project's registered code checkout, from its local objects; in repository order.
    `checkout` is where the primary tree is read, and its own repository is refused."""
    env = _local_objects_environment()
    bound = []
    for entry in sorted(entries, key=lambda entry: entry["repository"]):
        where = f"secondary {entry['repository']} at {entry['commit']}"
        try:
            bound.append(_bind_secondary_entry(entry, checkout, env))
        except subprocess.CalledProcessError as error:
            raise SecondaryError(f"{where}: {error.stderr.strip()}") from error
        except (BindingError, OSError, KeyError, TypeError, ValueError) as error:
            raise SecondaryError(f"{where}: {error}") from error
    return bound


def refuse_input_in_tree(file: Path, checkout: Path) -> None:
    """A review or decisions document that names a covered tree lives outside it: outside the
    checkout's repository or on a path Git ignores, since saving it there moves the fingerprint."""
    root = _git_root(checkout)
    entry = Path(os.path.abspath(file))
    # The directory entry (a symlink included) and the file it names: either one in the tree moves it.
    for path in dict.fromkeys((entry.parent.resolve() / entry.name, file.resolve())):
        if not path.is_relative_to(root):
            continue
        ignored = subprocess.run(["git", "check-ignore", "-q", "--", str(path)], cwd=root, capture_output=True)
        if ignored.returncode == 1:
            raise BindingError(f"{file} is inside the covered tree; write it outside the repository or on an ignored path")
        if ignored.returncode:
            raise BindingError(f"git check-ignore {path} in {root}: {ignored.stderr.decode(errors='replace').strip()}")


def bind_revision(task_id: str, kind: str, ref: dict, checkout: Path) -> dict:
    """Resolve a validated review reference, without changing the submitted ref."""
    if kind == "impl":
        try:
            tree = flow_state.fingerprint(checkout)
        except flow_state.FlowStateError as error:
            raise BindingError(str(error)) from error
        if tree != ref["tree"]:
            raise StaleTree(f"current flow-state fingerprint {tree} differs from reviewed tree {ref['tree']}")
        if "secondary" not in ref:
            return {"tree": tree}
        return {"tree": tree, "secondary": bind_secondary(ref["secondary"], checkout)}
    if kind not in ("spec", "plan"):
        raise BindingError(f"invalid artifact kind {kind!r}")

    path = Path(ref["path"])
    selection = ref.get("repo", "records")
    if "commit" in ref or not path.is_absolute():
        directory = _records(task_id, checkout) if selection == "records" else checkout / selection
    if "commit" in ref:
        bound, data = _historical_file(directory, path, ref["commit"], checkout)
        bound["commit"] = ref["commit"]
    else:
        if not path.is_absolute():
            root = _git_root(directory)
            if not (root / path).exists() and (hint := _root_base(path, directory, root)):
                raise BindingError(f"cannot read artifact {path}: no such file at {root / path}{hint}")
            path = root / path
        bound, data = _live_file(path, checkout)
    digest = sha256(data).hexdigest()
    if digest != ref["sha256"]:
        raise BindingError(f"{bound['repository']} {bound['path']} has SHA-256 {digest}, expected {ref['sha256']}")
    return {**bound, "sha256": digest}


def blob_at(repository: str, commit: str, path: str, checkout: Path) -> str:
    """The Git blob of a repository-relative `path` at `commit`, in the repository a bound
    revision names (`<prefix>:records` or `<prefix>:code`, resolved through tasks)."""
    prefix, _, kind = repository.partition(":")
    project = _resolve(prefix, checkout)
    directory = project.get("records") if kind == "records" else project.get("root")
    if not directory:
        raise BindingError(f"cannot resolve {repository}")
    root = _git_root(Path(directory))
    try:
        if _git_text(root, "cat-file", "-t", f"{commit}^{{commit}}") != "commit":
            raise BindingError(f"{commit} is not a commit")
        if _git_text(root, "cat-file", "-t", f"{commit}:{path}") != "blob":
            raise BindingError(f"{commit}:{path} is not a file")
        return _git_text(root, "rev-parse", "--verify", f"{commit}:{path}")
    except BindingError as error:
        raise BindingError(f"{repository} at {root}, {commit}:{path}: {error}") from error
