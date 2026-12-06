"""The profiles flows ships, by the name a manifest's `profile` gives."""

from __future__ import annotations

from collections.abc import Callable

from ..profile import Profile
from . import discussion, task

__all__ = ["LOADERS", "discussion", "named", "task"]

LOADERS: dict[str, Callable[[], Profile]] = {"discussion": discussion.load, "task": task.load}


def named(name: str) -> Profile:
    """The named profile, loaded now. Raises ValueError for a name flows does not ship and
    for a profile whose own data cannot be read."""
    if name not in LOADERS:
        raise ValueError(f"profile {name!r} is not one flows ships ({', '.join(sorted(LOADERS))})")
    try:
        return LOADERS[name]()
    except (OSError, ValueError, KeyError) as e:
        raise ValueError(f"profile {name}: {e}") from None
