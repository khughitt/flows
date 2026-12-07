"""The flow directory check: the five core checks, a profile's added rules, and the write of the skill."""

from __future__ import annotations

from pathlib import Path

from . import directory, manifest as manifest_module, profiles, skill, step_records
from .profile import Profile

__all__ = ["FlowProblems", "load", "problems", "refresh_steps", "write_skill"]


class FlowProblems(ValueError):
    """A flow directory fails its check; `found` holds one problem per item."""

    def __init__(self, found: list[str]):
        super().__init__("; ".join(found))
        self.found = found


def _manifest(flow_dir: Path) -> tuple[dict | None, Profile | None, list[str]]:
    """The manifest and its profile, with what checks 1 to 3 and the profile's rules find."""
    try:
        manifest = manifest_module.read(flow_dir)
    except manifest_module.ManifestError as e:
        return None, None, [str(e)]
    profile = None
    if isinstance(manifest.get("profile"), str):
        try:
            profile = profiles.named(manifest["profile"])
        except ValueError as e:
            return manifest, None, [str(e)]
    found = manifest_module.schema_problems(manifest, profile)
    if not found:
        found = manifest_module.structure_problems(manifest) + manifest_module.record_problems(manifest, profile)
        if profile is not None and not found:
            found += profile.rules(manifest)
    return manifest, profile, found


def _before_skill(flow_dir: Path) -> tuple[dict | None, Profile | None, list[str], bool]:
    """Checks 1 to 4 with the profile's rules, and whether the skill can be rendered at all."""
    manifest, profile, found = _manifest(flow_dir)
    if found:
        return manifest, profile, found, False
    found = directory.problems(flow_dir, manifest, profile)
    if profile is not None and profile.step_records:
        found += step_records.problems(flow_dir, manifest)
    return manifest, profile, found, True


def problems(flow_dir: Path) -> list[str]:
    """Everything `flow-graph check --flow` reports, in check order; empty when the flow passes."""
    manifest, profile, found, renderable = _before_skill(flow_dir)
    if renderable:
        try:
            found += skill.freshness_problems(flow_dir, manifest, profile)
        except directory.FragmentError:
            pass  # check 4 already names the fragment that cannot be read
    return found


def load(flow_dir: Path) -> tuple[dict, Profile | None]:
    """The manifest and profile of a flow that passes checks 1 to 3; raises FlowProblems."""
    manifest, profile, found = _manifest(flow_dir)
    if found:
        raise FlowProblems(found)
    return manifest, profile


def write_skill(flow_dir: Path) -> int:
    """Render and write SKILL.md, returning its size. Raises FlowProblems when the flow fails
    checks 1 to 4 and skill.OverBudget when the entry file would exceed its budget; either
    way nothing is written."""
    manifest, profile, found, _ = _before_skill(flow_dir)
    if found:
        raise FlowProblems(found)
    return skill.write(flow_dir, manifest, profile)


def refresh_steps(flow_dir: Path, locator_base: Path) -> list[str]:
    """Update revisions on the step records of a profile that keeps them; returns the node ids."""
    manifest, profile = load(flow_dir)
    if profile is None or not profile.step_records:
        raise FlowProblems([f"flow {manifest['flow']} keeps no step records: no profile requires them"])
    found = directory.problems(flow_dir, manifest, profile) + step_records.shape_problems(flow_dir, manifest)
    if found:
        raise FlowProblems(found)
    return step_records.refresh(flow_dir, manifest, locator_base)
