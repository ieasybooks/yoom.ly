"""Runtime alignment grammar and coarse retrieval-key construction.

The pipeline's :mod:`yoomly.phonetics` module remains the shared base
grammar. This module adds the serving-only alignment extensions and the
lossy Latin/Arabic key space used by both lexicon backends.
"""

import re
from functools import lru_cache

from .normalization import normalize_latin_query
from .phonetics import MAX_L, RULES

# Engine-side grammar superset. Retrieval verifies candidates with these
# additional units after the coarse reverse-index lookup.
ENGINE_RULES = {unit: list(outputs) for unit, outputs in RULES.items()}
ENGINE_RULES["ck"] = ["ك", "كك"]
ENGINE_RULES["kh"] = ENGINE_RULES["kh"] + ["كه"]

# Assimilated article over digraph sun letters: ashsheikh -> الشيخ. The base
# grammar's sun-letter rule covers single Latin letters only.
for _vowel in "aeiou":
    for _digraph, _arabic in (("sh", "ش"), ("th", "ث"), ("dh", "ذ")):
        ENGINE_RULES[_vowel + _digraph + _digraph] = ["ال" + _arabic]
ENGINE_MAX_L = max(MAX_L, max(len(unit) for unit in ENGINE_RULES))


def full_align(latin: str, arabic: str) -> bool:
    """Return whether the runtime grammar fully aligns a Latin/Arabic pair."""

    n, m = len(latin), len(arabic)

    @lru_cache(maxsize=None)
    def reach(i: int, j: int) -> bool:
        if i == n:
            return j == m
        for length in range(min(ENGINE_MAX_L, n - i), 0, -1):
            outputs = ENGINE_RULES.get(latin[i : i + length])
            if not outputs:
                continue
            for output in outputs:
                if arabic.startswith(output, j) and reach(
                    i + length,
                    j + len(output),
                ):
                    return True
        return False

    aligned = reach(0, 0)
    reach.cache_clear()
    return aligned


HARAKAT = re.compile(r"[ً-ْٰ]")
DOUBLES = re.compile(r"(.)\1+")

AR_MAP = {
    "ب": "b",
    "پ": "b",
    "ت": "T",
    "ط": "T",
    "ث": "S",
    "س": "S",
    "ص": "S",
    "ج": "G",
    "چ": "G",
    "غ": "G",
    "ح": "H",
    "ه": "H",
    "خ": "X",
    "د": "D",
    "ض": "D",
    "ذ": "Z",
    "ز": "Z",
    "ظ": "Z",
    "ژ": "Z",
    "ر": "r",
    "ش": "C",
    "ف": "f",
    "ڤ": "f",
    "ق": "K",
    "ك": "K",
    "گ": "K",
    "ل": "l",
    "م": "m",
    "ن": "n",
}
AR_DROP = set("اأإآءئؤىويعة")
SUN = set("تثدذرزسشصضطظلن")

LAT_UNITS = [
    ("3'", ("",)),
    ("7'", ("X",)),
    ("9'", ("D",)),
    ("6'", ("Z",)),
    ("kh", ("X", "KH")),
    ("gh", ("G",)),
    ("sh", ("C",)),
    ("ch", ("C",)),
    ("ph", ("f",)),
    ("zh", ("Z",)),
    ("th", ("S", "TH")),
    ("dh", ("Z", "DH")),
    ("x", ("KS",)),
    ("b", ("b",)),
    ("p", ("b",)),
    ("t", ("T",)),
    ("d", ("D",)),
    ("r", ("r",)),
    ("z", ("Z",)),
    ("s", ("S",)),
    ("f", ("f",)),
    ("v", ("f",)),
    ("q", ("K",)),
    ("k", ("K",)),
    ("g", ("G", "K")),
    ("j", ("G",)),
    ("c", ("K", "S")),
    ("l", ("l",)),
    ("m", ("m",)),
    ("n", ("n",)),
    ("h", ("H",)),
    ("5", ("X",)),
    ("6", ("T",)),
    ("7", ("H",)),
    ("8", ("K",)),
    ("9", ("S", "K")),
    ("a", ("",)),
    ("e", ("",)),
    ("i", ("",)),
    ("o", ("",)),
    ("u", ("",)),
    ("w", ("",)),
    ("y", ("",)),
    ("'", ("",)),
    ("2", ("",)),
    ("3", ("",)),
]
LAT_LOOKUP = {unit: outputs for unit, outputs in LAT_UNITS}


def _collapse(key: str) -> str:
    return DOUBLES.sub(r"\1", key)


def latin_context_class(character: str) -> str:
    """Return the vowel-class label used by context-conditioned rule tables."""

    if character in "^$":
        return character
    if character == "a":
        return "a"
    if character in "ei":
        return "i"
    if character in "ou":
        return "u"
    return "C"


def ar_keys(word: str, cap: int = 16) -> set[str]:
    """Return coarse retrieval keys for an Arabic word."""

    normalized = HARAKAT.sub("", word)
    variants = [""]
    last = len(normalized) - 1
    for index, character in enumerate(normalized):
        if character == "ة":
            outputs = ("", "T")
        elif character in "هح" and index == last:
            outputs = (AR_MAP[character], "")
        elif character in AR_MAP:
            outputs = (AR_MAP[character],)
        elif character in AR_DROP:
            continue
        else:
            return set()
        variants = [variant + output for variant in variants for output in outputs][
            :cap
        ]
    keys = {_collapse(variant) for variant in variants}

    # Drop the silent ل of an assimilated article before a sun letter anywhere
    # in the word, including عبدالرحيم-style compounds.
    article = normalized.find("ال")
    while article != -1:
        if article + 2 < len(normalized) and normalized[article + 2] in SUN:
            keys |= ar_keys(
                normalized[: article + 1] + normalized[article + 2 :],
                cap,
            )
            break
        article = normalized.find("ال", article + 1)
    return keys


def lat_keys(query: str, cap: int = 16) -> set[str]:
    """Return coarse retrieval keys for a normalized Latin query."""

    query = normalize_latin_query(query)
    variants = [""]
    index = 0
    while index < len(query):
        unit = None
        for length in (2, 1):
            candidate = query[index : index + length]
            if candidate in LAT_LOOKUP:
                unit, outputs = candidate, LAT_LOOKUP[candidate]
                break
        if unit is None:
            return set()
        if unit == "h" and index == len(query) - 1:
            outputs = ("H", "")
        elif (
            unit == "n"
            and index == len(query) - 1
            and index
            and query[index - 1] in "aeiou"
        ):
            # Word-final vowel+n may be tanween, silent on bare forms.
            outputs = ("n", "")
        variants = [variant + output for variant in variants for output in outputs][
            :cap
        ]
        index += len(unit)
    return {_collapse(variant) for variant in variants}


__all__ = [
    "ENGINE_MAX_L",
    "ENGINE_RULES",
    "ar_keys",
    "full_align",
    "lat_keys",
    "latin_context_class",
]
