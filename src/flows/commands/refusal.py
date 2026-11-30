"""The two ways a review command stops short: a refused write and a usage error."""

__all__ = ["Refusal", "Usage"]


class Refusal(Exception):
    """Exit 1: nothing was written, or the evidence cannot be read."""


class Usage(Exception):
    """Exit 2: the command line is wrong."""
