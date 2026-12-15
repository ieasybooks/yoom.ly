"""Versioned normalization shared by runtime and research data pipelines."""

from __future__ import annotations

import re

NORMALIZATION_VERSION = 1
_UNSUPPORTED_LATIN = re.compile(r"[^a-z0-9']")


def normalize_latin_query(value: str) -> str:
    """Return the canonical lookup key for a Latin/Arabizi query.

    Product-level validation, such as rejecting whitespace-separated input or
    enforcing a maximum length, remains the caller's responsibility.  Keeping
    that policy separate lets dataset builders detect normalization collisions
    with exactly the same key transformation used by the engine.
    """

    if not isinstance(value, str):
        raise TypeError("query must be a string")
    return _UNSUPPORTED_LATIN.sub("", value.lower())


__all__ = ["NORMALIZATION_VERSION", "normalize_latin_query"]
