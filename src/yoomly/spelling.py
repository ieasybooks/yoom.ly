"""Writing preferences applied to product suggestions before truncation.

The generic ranker, generator, and historical query store have separate
contracts. This layer can prefer a retrieved spelling supported by the input,
or expand a recognized expression into a single selectable Arabic phrase.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Container, Iterator, Sequence
from dataclasses import replace

from .keyspace import full_align
from .normalization import normalize_latin_query
from .suggestions import DEFAULT_SCORE_DELTA, Suggestion

SPELLING_POLICY = "arabizi-writing-v2"

# Whole Latin tokens only. Require the compact form to be the winning
# reading so a partial token or a different expression cannot expand.
_APOSTROPHES = str.maketrans("’‘ʼ", "'''")
_IN_SHAA_ALLAH = re.compile(r"[ie]n(?:sh|ch)a(?:['2]?a)?llah?")
_LONG_U = re.compile(r"(?<=[^aeiou])(?:oo|ou)([^aeiou])$")
_DEFINITE_ARTICLE = re.compile(r"^(?:[وبفك]?ال|لل)")
_POSSIBLE_IMPERFECT = re.compile(r"[أانيت][^اويى]{3}")
_MEDIAL_A = re.compile(r"(?<=[^aeiou])[ie]([^aeiou])aa?(?=[^aeiou])")
_DOUBLED_AFTER_BA = re.compile(r"ba([^aeiou])\1[iy]")
_B_PRESENT = re.compile(r"(b[ie]?)(t[ie]?)([^aeiou](?:oo|ou)[^aeiou])")


def _allows_waw(leader: str, alternative: str, prefixed_words: Container[str]) -> bool:
    # Articles can occur in the lexicon itself (الفم). Count a single
    # proclitic if retrieval composed either side (وفم or بكوم). An initial
    # و alone is insufficient evidence, since it can be a root letter in ورد.
    article = _DEFINITE_ARTICLE.match(leader)
    if article:
        return len(leader) - article.end() >= 3
    if leader in prefixed_words or alternative in prefixed_words:
        leader = leader[1:]
    # A person prefix plus three consonants can encode a short vowel
    # (yakhrouj → يخرج). Stay with the original reading in that case.
    return len(leader) >= 3 and not _POSSIBLE_IMPERFECT.fullmatch(leader)


def _vowel_matches(
    query: str,
    leader: str,
    choices: Container[str],
    prefixed_words: Container[str],
) -> Iterator[str]:
    # A single oo/ou just before the last consonant can disappear as two
    # short vowels. Abstain on short forms (foum), clusters (tourk, kooll)
    # and repeated ambiguous vowels (koutoub).
    vowel = _LONG_U.search(query)
    if (
        vowel
        and len(leader) >= 3
        and query.count("oo") + query.count("ou") == 1
        and leader[-2] not in "اويى"
        and leader[-1] not in "اويى"
    ):
        word = leader[:-1] + "و" + leader[-1]
        if (
            word in choices
            and _allows_waw(leader, word, prefixed_words)
            and full_align(query[: vowel.start()], leader[:-1])
            and full_align(vowel[1], leader[-1])
        ):
            yield word

    # In i-C-a (or e-C-aa), the alif belongs after the consonant C.
    # Distinguish e.g. kitab from katib without changing any consonant.
    for vowels in _MEDIAL_A.finditer(query):
        for i in range(1, len(leader) - 1):
            left = leader[:i]
            stem = leader[i:]
            if stem.startswith("ا"):
                stem = stem[1:]
            elif left + "ا" + stem not in choices:
                # A bare consonant skeleton (كتب) is ambiguous. Require
                # evidence for both alif positions (كاتب and كتاب).
                continue
            middle, right = stem[0], stem[1:]
            word = left + middle + "ا" + right
            if (
                right
                and word in choices
                and full_align(vowels[1], middle)
                and full_align(query[: vowels.start()], left)
                and full_align(query[vowels.end() :], right)
            ):
                yield word


def _prefix_match(
    query: str,
    leader: str,
    alternatives: Container[str],
    confirm: Callable[[str, str], bool],
) -> str | None:
    """Resolve a possible b-prefix only with an independent generic reading."""
    # Doubling a sun letter can represent gemination or an assimilated
    # article. In ba-C-C-i, require the single-C reading to support removing
    # the article. For instance, badi supports بدي but bati does not support بتي.
    if len(leader) == 5 and leader.startswith("بال") and leader.endswith("ي"):
        double = _DOUBLED_AFTER_BA.fullmatch(query)
        word = "ب" + leader[3:]
        if (
            double
            and word in alternatives
            and leader[3] in "تثدذرزسشصضطظلن"
            and full_align(double[1], leader[3])
            and confirm(query[:2] + query[3:], word)
        ):
            return word

    # A present-tense b- can hide both an explicit t and a long vowel.
    # Removing either prefix must leave the same stem in first place,
    # as in bitroo7 with troo7 → تروح and biroo7 → بروح.
    if len(leader) == 4 and leader.startswith("بط"):
        verb = _B_PRESENT.fullmatch(query)
        word = "بت" + leader[2] + "و" + leader[3]
        if not verb or word not in alternatives:
            return None
        b, t, stem = verb.groups()
        if (
            full_align(stem[0], leader[2])
            and full_align(stem[-1], leader[3])
            and confirm(t + stem, word[1:])
            and confirm(b + stem, "ب" + word[2:])
        ):
            return word
    return None


def apply_spelling_preferences(
    token: str,
    candidates: Sequence[Suggestion],
    *,
    memory_applied: bool,
    prefixed_words: Container[str] = (),
    confirm_definite: Callable[[str, str], bool] | None = None,
    confirm_generic: Callable[[str, str], bool] | None = None,
) -> Sequence[Suggestion]:
    """Give a preferred spelling first place without perturbing the other scores.

    Only a unique retrieved alternative in the default visible top three qualifies.
    An authoritative historical hit takes precedence over vowel inference.
    A reviewed phrase expansion can coexist with a historical compact form.
    """
    if not candidates or candidates[0].source != "retrieved":
        return candidates

    # The browser already folds curly apostrophes. Do the same for direct
    # callers without changing the shared training and memory lookup keys.
    query = token.strip().lower().translate(_APOSTROPHES)
    if query != normalize_latin_query(query):
        return candidates
    first = candidates[0]
    if first.word == "انشالله" and _IN_SHAA_ALLAH.fullmatch(query):
        phrase = "إن شاء الله"
        existing = next((item for item in candidates if item.word == phrase), None)
        winner = existing or Suggestion(phrase, first.score, "retrieved")
    elif not memory_applied:
        alternatives = {
            item.word: item
            for item in candidates[1:3]
            if item.source == "retrieved"
            and first.score - item.score <= DEFAULT_SCORE_DELTA
        }
        matches = set(_vowel_matches(query, first.word, alternatives, prefixed_words))
        if confirm_generic is not None and query.startswith("b"):
            prefix = _prefix_match(query, first.word, alternatives, confirm_generic)
            if prefix:
                matches.add(prefix)
        if len(matches) != 1:
            return candidates
        winner = alternatives[matches.pop()]
        # Both long-vowel spellings can coexist with a short-vowel plural
        # such as نِعَم. Inserting a missing alif needs independent support.
        if winner.word.count("ا") > first.word.count("ا"):
            if confirm_definite is None or not confirm_definite(query, winner.word):
                return candidates
    else:
        return candidates

    # Use the leader's score as a tie, with the preferred spelling first.
    # No model probability is implied. Keep the former leader available.
    return [
        replace(winner, score=first.score),
        *(item for item in candidates if item.word != winner.word),
    ]
