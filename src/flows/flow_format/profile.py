"""A profile: what one shipped flow family adds to the core format, and never takes away."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["Profile"]


@dataclass(frozen=True)
class Profile:
    """Fields and rules added to the core.

    `additions` maps a core definition name (`flow`, `node`, `edge`, `record-<kind>`) to
    the `properties` and `required` names merged into it. `rules` returns the problems its
    added rules find in a manifest that already passes the core. `exit_note` returns the
    words that qualify one exit in the rendered map (a field that decides which exit
    applies, who judges it or what it leaves), or None. A profile with alternative gates
    supplies their lines under the main exit with `exit_details`.
    """

    name: str
    additions: dict[str, dict]
    step_records: bool
    rules: Callable[[dict], list[str]]
    exit_note: Callable[[dict], str | None]
    exit_details: Callable[[dict], list[str]] | None = None
