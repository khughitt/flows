"""A flow directory's files: what binds each prose fragment, the closed set, and the inputs digest."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .manifest import MANIFEST
from .profile import Profile

__all__ = [
    "SKILL", "STEPS", "FragmentError", "bindings", "entries", "heading_problems", "inputs_sha256",
    "problems", "read_fragment", "shared_edge_fragments",
]

SKILL = "SKILL.md"
STEPS = "steps"

_FENCE_RE = re.compile(r"^ {0,3}(```+|~~~+)")
_ATX_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]|$)")
_SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_THEMATIC_RE = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_QUOTE_RE = re.compile(r"^ {0,3}>")
_LIST_RE = re.compile(r"^( {0,3})([-+*]|\d{1,9}[.)])(?:([ \t]+)|$)")
_HTML_COMMENT_OPEN_RE = re.compile(r"^ {0,3}<!--")


class FragmentError(ValueError):
    """A bound fragment cannot be read as UTF-8 text."""


def _safe_rel(path: Path, flow_dir: Path) -> tuple[str, bool]:
    rel = path.relative_to(flow_dir).as_posix()
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        return os.fsencode(rel).decode("utf-8", "backslashreplace"), False
    return rel, True


def entries(flow_dir: Path) -> list[tuple[str, str]]:
    """Every entry under the directory that is not a plain directory, as (posix path, kind).

    Kind is `file`, `symlink` (a link to anything, directories included), `other`, or
    `badname` for a path that is not UTF-8, which is given with its bytes escaped.
    """
    out: list[tuple[str, str]] = []
    for base, dirs, names in os.walk(flow_dir):
        here = Path(base)
        for name in dirs:
            path = here / name
            if path.is_symlink():
                rel, ok = _safe_rel(path, flow_dir)
                out.append((rel, "symlink" if ok else "badname"))
        for name in names:
            path = here / name
            rel, ok = _safe_rel(path, flow_dir)
            if not ok:
                out.append((rel, "badname"))
                continue
            kind = "symlink" if path.is_symlink() else "file" if path.is_file() else "other"
            out.append((rel, kind))
    return sorted(out)


def _under_steps(rel: str) -> bool:
    return rel == STEPS or rel.startswith(STEPS + "/")


def inputs_sha256(flow_dir: Path) -> str:
    """The digest of what the skill is rendered from: every file but SKILL.md and steps/.

    The digested text is one line `<path>\\t<sha256 of the file>\\n` per file, sorted by
    path. A directory holding anything but regular files has no inputs digest.
    """
    lines = []
    for rel, kind in entries(flow_dir):
        if kind == "badname":
            raise ValueError(f"{rel}: file name is not UTF-8, so the directory has no inputs digest")
        if kind != "file":
            raise ValueError(f"{rel}: not a regular file, so the directory has no inputs digest")
        if rel == SKILL or _under_steps(rel):
            continue
        lines.append(f"{rel}\t{hashlib.sha256((flow_dir / rel).read_bytes()).hexdigest()}\n")
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def bindings(manifest: dict) -> dict[str, list[tuple[str, dict]]]:
    """Fragment path -> the (kind, object) pairs that bind it; kind is flow, node or edge."""
    out: dict[str, list[tuple[str, dict]]] = {}
    out.setdefault(manifest["prose"], []).append(("flow", manifest))
    for node in manifest["nodes"]:
        out.setdefault(node["prose"], []).append(("node", node))
    for edge in manifest["edges"]:
        if "prose" in edge:
            out.setdefault(edge["prose"], []).append(("edge", edge))
    return out


def shared_edge_fragments(manifest: dict) -> dict[str, list[dict]]:
    """Fragments bound by more than one edge -> those edges, in manifest order."""
    return {
        rel: [obj for _, obj in binders]
        for rel, binders in bindings(manifest).items()
        if len(binders) > 1 and all(kind == "edge" for kind, _ in binders)
    }


def _label(kind: str, obj: dict) -> str:
    return "the flow" if kind == "flow" else f"{kind} {obj['id']}"


def read_fragment(flow_dir: Path, rel: str) -> str:
    try:
        return (flow_dir / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise FragmentError(f"{rel}: {e}") from None


def _consume_indent(line: str, needed: int, col: int) -> tuple[str, int] | None:
    i = 0
    consumed = 0
    while i < len(line) and consumed < needed:
        ch = line[i]
        if ch == " ":
            consumed += 1
            col += 1
            i += 1
        elif ch == "\t":
            step = 4 - (col % 4)
            if consumed + step > needed:
                leftover = (consumed + step) - needed
                return (" " * leftover) + line[i + 1 :], col + (needed - consumed)
            consumed += step
            col += step
            i += 1
        else:
            return None
    if consumed < needed:
        return None
    return line[i:], col


def _match_quote(line: str, col: int) -> tuple[str, int] | None:
    m = _QUOTE_RE.match(line)
    if not m:
        return None
    rest = line[m.end() :]
    col += m.end()
    if rest.startswith(" "):
        return rest[1:], col + 1
    if rest.startswith("\t"):
        step = 4 - (col % 4)
        return (" " * (step - 1)) + rest[1:], col + 1
    return rest, col


def _match_list(line: str, col: int) -> tuple[str, int, int] | None:
    m = _LIST_RE.match(line)
    if not m:
        return None
    pre = len(m.group(1))
    marker = len(m.group(2))
    ws = m.group(3) or ""
    marker_end = col + pre + marker
    after = 0
    c = marker_end
    for ch in ws:
        step = (4 - (c % 4)) if ch == "\t" else 1
        after += step
        c += step
    remainder = line[m.end() :]
    if not remainder.strip() or after >= 5:
        indent = pre + marker + 1
        rest = (" " * max(after - 1, 0)) + remainder
        return rest, marker_end + 1, indent
    return remainder, c, pre + marker + after


def heading_problems(rel: str, text: str) -> list[str]:
    """What a fragment may not hold: a heading above level 3 (the renderer owns levels 1
    and 2), and a code fence or block HTML comment it never closes, which would swallow
    everything rendered after it. A heading inside a block quote or a list item counts;
    one inside a code fence or a block HTML comment (`<!--` at line start) does not."""
    out: list[str] = []
    containers: list[tuple[str, int]] = []  # ("quote", 0) or ("list", content_indent)
    fence: tuple[str, int, int, int] | None = None  # char, length, open line, container depth
    comment: tuple[int, int] | None = None  # open line, container depth
    previous: tuple[str, int] | None = None  # paragraph text, container depth
    for lineno, raw in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), start=1):
        line, col = raw, 0
        limit = fence[3] if fence is not None else comment[1] if comment is not None else len(containers)
        matched = 0
        for kind, indent in containers[:limit]:
            if kind == "quote":
                q = _match_quote(line, col)
                if q is None:
                    break
                line, col = q
            elif not line.strip():
                line = ""
            else:
                ind = _consume_indent(line, indent, col)
                if ind is None:
                    break
                line, col = ind
            matched += 1
        if matched < len(containers):
            containers = containers[:matched]
            previous = None
        if fence is not None and len(containers) < fence[3]:
            fence = None
        if comment is not None and len(containers) < comment[1]:
            comment = None

        if fence is not None:
            m_fence = _FENCE_RE.match(line)
            if m_fence:
                token = m_fence.group(1)
                if token[0] == fence[0] and len(token) >= fence[1] and line.strip() == token:
                    fence = None
            previous = None
            continue

        if comment is not None:
            if "-->" in line:
                comment = None
            previous = None
            continue

        opened_container = False
        while True:
            q = _match_quote(line, col)
            if q is not None:
                line, col = q
                containers.append(("quote", 0))
                opened_container = True
                continue
            can_setext = (
                not opened_container
                and previous is not None
                and previous[1] == len(containers)
                and _SETEXT_RE.match(line) is not None
            )
            if can_setext or _THEMATIC_RE.match(line):
                break
            lst = _match_list(line, col)
            if lst is not None:
                line, col, indent = lst
                containers.append(("list", indent))
                opened_container = True
                continue
            break
        if opened_container:
            previous = None

        if not line.strip():
            previous = None
            continue

        m_fence = _FENCE_RE.match(line)
        if m_fence:
            token = m_fence.group(1)
            if not (token[0] == "`" and "`" in line[m_fence.end() :]):
                fence = (token[0], len(token), lineno, len(containers))
                previous = None
                continue

        if _HTML_COMMENT_OPEN_RE.match(line):
            if "-->" not in line:
                comment = (lineno, len(containers))
            previous = None
            continue

        m_atx = _ATX_RE.match(line)
        if m_atx:
            if len(m_atx.group(1)) < 3:
                out.append(f"{rel}: line {lineno}: level {len(m_atx.group(1))} heading; a fragment starts at level 3")
            previous = None
            continue

        if previous is not None and previous[1] == len(containers) and _SETEXT_RE.match(line):
            level = 1 if line.strip().startswith("=") else 2
            out.append(
                f"{rel}: line {lineno}: level {level} heading (underlined); a fragment starts at level 3, "
                "and a rule needs a blank line before it"
            )
            previous = None
            continue

        if _THEMATIC_RE.match(line):
            previous = None
            continue

        if previous is None and _consume_indent(line, 4, col) is not None:
            continue

        previous = (line, len(containers))
    if fence is not None:
        out.append(f"{rel}: line {fence[2]}: code fence is never closed")
    if comment is not None:
        out.append(f"{rel}: line {comment[0]}: HTML comment is never closed")
    return out


def problems(flow_dir: Path, manifest: dict, profile: Profile | None) -> list[str]:
    """Check 4: the binding rules hold and the directory holds nothing else."""
    out: list[str] = []
    name = flow_dir.resolve().name
    if manifest["flow"] != name:
        out.append(f"flow {manifest['flow']!r} is not the directory's name {name!r}")

    present = dict(entries(flow_dir))
    bound = bindings(manifest)
    for rel, binders in bound.items():
        labels = [_label(kind, obj) for kind, obj in binders]
        if rel == SKILL or _under_steps(rel):
            what = "the rendered skill" if rel == SKILL else "under steps/, which holds step records only"
            out.append(f"{labels[0]}: fragment {rel} is {what}")
            continue
        if len(binders) > 1:
            if any(kind != "edge" for kind, _ in binders):
                out.append(
                    f"fragment {rel} is bound by {' and '.join(labels)}; the flow and each node bind a file of their own"
                )
            elif len({obj["to"] for _, obj in binders}) > 1:
                out.append(f"fragment {rel} is shared by {', '.join(labels)}, which do not share a target")
        if present.get(rel) != "file":
            if rel not in present:
                out.append(f"{labels[0]}: fragment {rel} does not exist")
            continue
        try:
            out.extend(heading_problems(rel, read_fragment(flow_dir, rel)))
        except FragmentError as e:
            out.append(str(e))

    step_records = {f"{STEPS}/{node['id']}.json" for node in manifest["nodes"]} if profile and profile.step_records else set()
    holds = "flow.json, SKILL.md, bound fragments" + (" and one step record per node" if step_records else "")
    for rel, kind in present.items():
        if kind == "badname":
            out.append(f"{rel}: file name is not UTF-8")
        elif kind != "file":
            out.append(f"{rel}: not a regular file; a flow directory holds regular files only")
        elif rel in (MANIFEST, SKILL) or rel in bound or rel in step_records:
            continue
        elif rel.endswith(".md"):
            out.append(f"{rel}: Markdown file is not bound by the manifest")
        else:
            out.append(f"{rel}: not part of the flow; a flow directory holds {holds}")
    return out
