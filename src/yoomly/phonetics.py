"""Shared permissive Latin-to-Arabic alignment grammar.

``RULES`` describes the Latin units and Arabic substrings accepted by the
audited full dynamic-programming aligner.  Runtime and analysis code import
this module so the grammar has one canonical definition.
"""

from functools import lru_cache

# latin unit -> possible arabic renderings ("" = silent, e.g. short vowel)
RULES = {
    # multi-char units first (DP tries all, order irrelevant)
    "kh": ["خ"],
    "gh": ["غ"],
    "sh": ["ش", "سه"],
    "ch": ["ش", "تش", "خ", "تچ"],
    "th": ["ث", "ذ", "ظ", "ته", "طه", "ت"],
    "dh": ["ذ", "ظ", "ض", "ده"],
    "zh": ["ژ", "ز"],
    "ph": ["ف"],
    "wh": ["و"],
    "aa": ["ا", "آ", "عا", "اع", "ع", "أ", "ى", "اء", "آء"],
    "ee": ["ي", "يي", "عي"],
    "oo": ["و", "وو"],
    "ou": ["و", "وو", "أو", "او", "وع"],
    "ai": ["اي", "أي", "ائ", "عائ", "ي", "إي", "عي"],
    "ay": ["اي", "أي", "ائ", "ي", "عي"],
    "ei": ["ي", "اي", "إي", "ئ"],
    "ey": ["ي", "اي", "إي"],
    "aw": ["او", "أو", "و", "عو"],
    "ao": ["او", "عو", "و"],
    "ae": ["ائ", "اي", "أ", "اع"],
    "ia": ["يا", "ية", "ئ", "يء", "ي"],
    "io": ["يو"],
    "iy": ["ي"],
    "uw": ["و"],
    "ea": ["يا", "ية", "ي", "ا"],
    "oa": ["وا", "وى"],
    "ua": ["وا", "ؤ", "وء"],
    "ya": ["يا", "ية", "ى", "ي"],
    "yo": ["يو"],
    "yu": ["يو"],
    "ye": ["ي", "يي"],
    "wa": ["وا", "وة", "وى", "و"],
    "we": ["وي", "و"],
    "wi": ["وي"],
    "wo": ["وو", "و"],
    "al": ["ال", "أل", "عل", "ال"],
    "x": ["كس", "إكس"],
    "ts": ["تس", "ص"],
    "j": ["ج", "چ", "ي"],
    # tanween: Yamli reads -an/-un/-in/-oun/-een as nunation diacritics
    "an": ["اً", "ً", "آن", "ان"],
    "un": ["ٌ", "ون"],
    "in": ["ٍ", "ين"],
    "on": ["ٌ", "ون"],
    "en": ["ٍ", "ين", "ن"],
    # apostrophe = hamza (any seat), silent, or bare-consonant-context ع
    # (batch-5 evidence: m'khra -> معخرا, t'lmk -> تعلمك)
    "'": ["ء", "أ", "إ", "ئ", "ؤ", "آ", "ع", ""],
    "3'": ["غ"],
    "7'": ["خ"],
    "9'": ["ض"],
    "6'": ["ظ"],
    # single chars
    "a": ["ا", "أ", "إ", "آ", "ة", "ى", "ع", "عا", "ه", "َ", ""],
    "e": ["ي", "ا", "إ", "ة", "ى", "ع", "ه", ""],
    "i": ["ي", "إ", "ى", "ئ", "ائ", "ع", "ة", "ا", "اي", ""],
    "o": ["و", "ا", "أ", "ؤ", "ع", ""],
    "u": ["و", "ا", "أ", "ؤ", "ع", "يو", ""],
    "b": ["ب"],
    "p": ["ب", "پ"],
    "t": ["ت", "ط", "ة"],
    "d": ["د", "ض"],
    "r": ["ر"],
    "z": ["ز", "ظ", "ذ"],
    "s": ["س", "ص", "ث", "ز"],
    "f": ["ف"],
    "v": ["ف", "ڤ"],
    "q": ["ق", "ك"],
    "k": ["ك", "ق"],
    "g": ["غ", "ج", "ق", "ك", "ج"],
    "l": ["ل"],
    "m": ["م"],
    "n": ["ن", "ً"],
    "h": ["ه", "ح", "ة"],
    "w": ["و", "ؤ"],
    "y": ["ي", "ى", "ئ"],
    "c": ["ك", "س"],
    "2": ["ء", "أ", "إ", "ئ", "ؤ", "آ", "ق", "ا"],
    "3": ["ع", "غ"],
    "5": ["خ"],
    "6": ["ط"],
    "7": ["ح", "ه"],
    "8": ["ق", "غ"],
    "9": ["ق", "ص"],
    "0": ["٠"],
    "1": ["١"],
    "4": ["٤"],
}

# digit strings -> arabic-indic digits
for _d, _a in zip("0123456789", "٠١٢٣٤٥٦٧٨٩"):
    RULES.setdefault(_d, [])
    if _a not in RULES[_d]:
        RULES[_d].append(_a)

RULES["c"] = ["ك", "س", "ق"]

# doubled latin consonant = shadda = single arabic letter
for _c in "bcdfghjklmnpqrstvwyz23567892":
    if _c in RULES:
        RULES.setdefault(_c + _c, [])
        RULES[_c + _c].extend(RULES[_c])

# assimilated definite article in compounds: abderrahim -> عبد+الرحيم
# (vowel + doubled sun letter -> ال + letter)
_SUN = {"t": "تط", "d": "دض", "r": "ر", "z": "زظ", "s": "سص", "n": "ن", "l": "ل"}
for _v in "aeiu":
    for _lat, _ars in _SUN.items():
        unit = _v + _lat + _lat
        RULES.setdefault(unit, [])
        for _ar in _ars:
            RULES[unit].append("ال" + _ar)

MAX_L = max(len(k) for k in RULES)


def full_align(latin: str, arabic: str) -> bool:
    """Return whether the full Latin and Arabic strings align under ``RULES``."""
    n, m = len(latin), len(arabic)

    @lru_cache(maxsize=None)
    def reach(i: int, j: int) -> bool:
        if i == n:
            return j == m
        for length in range(min(MAX_L, n - i), 0, -1):
            unit = latin[i : i + length]
            outs = RULES.get(unit)
            if not outs:
                continue
            for out in outs:
                if arabic.startswith(out, j) and reach(i + length, j + len(out)):
                    return True
        return False

    ok = reach(0, 0)
    reach.cache_clear()
    return ok


__all__ = ["MAX_L", "RULES", "full_align"]
