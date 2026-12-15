"""Writing examples and invariants, separate from the frozen ranker probes."""

import pytest

from yoomly import Suggestion
from yoomly.engine import Engine
from yoomly.exact_memory_config import default_exact_memory_config_path
from yoomly.spelling import SPELLING_POLICY, apply_spelling_preferences


@pytest.mark.parametrize(
    ("token", "preferred"),
    [
        ("mar7aba", "مرحبا"),
        ("keef", "كيف"),
        ("7alak", "حالك"),
        ("biddi", "بدي"),
        ("ms2ool", "مسؤول"),
        ("nroo7", "نروح"),
        ("walkitab", "والكتاب"),
        ("inshallah", "إن شاء الله"),
    ],
)
def test_reviewed_product_examples(default_engine, token, preferred):
    assert default_engine.spelling_policy == SPELLING_POLICY
    result = default_engine.suggest(token, score_delta=None)
    assert result.candidates[0].word == preferred
    assert (
        default_engine.suggest(token.upper(), limit=1).visible == result.candidates[:1]
    )
    assert default_engine.suggest(token, limit=0).candidates == ()


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("nrou7", "نروح"),
        ("ma7mood", "محمود"),
        ("3oloom", "علوم"),
        ("wrood", "ورود"),
        ("l7oom", "لحوم"),
        ("ksoor", "كسور"),
        ("tmoot", "تموت"),
        ("tshoof", "تشوف"),
        ("maw3ood", "موعود"),
        ("khorouj", "خروج"),
        ("welkitab", "والكتاب"),
        ("walketaab", "والكتاب"),
        ("kitab", "كتاب"),
        ("lilkitab", "للكتاب"),
        ("walkatib", "والكاتب"),
        ("inshaAllah", "إن شاء الله"),
        ("insha2allah", "إن شاء الله"),
        ("insha'allah", "إن شاء الله"),
        ("insha’allah", "إن شاء الله"),
        ("inchallah", "إن شاء الله"),
        ("insha2alla", "إن شاء الله"),
        ("enshalla", "إن شاء الله"),
    ],
)
def test_spelling_families(default_engine, token, expected):
    assert default_engine.suggest(token).visible[0].word == expected


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("baddi", "بدي"),
        ("btroo7", "بتروح"),
        ("btRou7", "بتروح"),
        ("bitroo7", "بتروح"),
        ("bitrou7", "بتروح"),
        ("bteroo7", "بتروح"),
        ("bterou7", "بتروح"),
        ("betroo7", "بتروح"),
        ("betrou7", "بتروح"),
        ("btiroo7", "بتروح"),
        ("btirou7", "بتروح"),
        ("biteroo7", "بتروح"),
        ("bitiroo7", "بتروح"),
    ],
)
def test_supported_prefix_readings(default_engine, token, expected):
    assert default_engine.suggest(token, limit=1).visible[0].word == expected
    assert (
        default_engine.suggest(token.upper(), include_generated=False).visible[0].word
        == expected
    )


def test_prefix_preference_abstains_on_other_articles_and_verbs(default_engine):
    with Engine(use_spelling_preferences=False) as original:
        for token in (
            "batti",
            "baddam",
            "baddeen",
            "ballah",
            "balli",
            "baddi,",
            "btfool",
            "btfoul",
            "btnooy",
            "btlooy",
            "btrooq",
            "bitrou9",
            "b6roo7",
            "bitro7",
            "bikoum",
            "btokhrouj",
            "bitroo7!",
        ):
            assert default_engine.suggest(token) == original.suggest(token), token
        # A confirmed spelling outside the top three must stay in place.
        before = original.suggest("bitirou7")
        assert before.candidates[3].word == "بتروح"
        assert default_engine.suggest("bitirou7") == before


def test_prefix_readings_use_only_the_generic_ranker_for_confirmation(
    default_engine, monkeypatch
):
    calls = []
    original = default_engine._rank_candidates

    def capture(query, include_generated=True):
        calls.append((query, include_generated))
        return original(query, include_generated)

    monkeypatch.setattr(default_engine, "_rank_candidates", capture)
    for token in ("baddi", "bitroo7", "baddam"):
        default_engine.suggest(token)
    assert calls == [
        ("baddi", True),
        ("badi", False),
        ("bitroo7", True),
        ("troo7", False),
        ("biroo7", False),
        ("baddam", True),
    ]


def test_a_verb_requires_both_readings_and_an_eligible_alternative():
    first = Suggestion("بطرح", 2.0, "retrieved")
    verb = Suggestion("بتروح", 1.0, "retrieved")
    rows = [first, verb]
    required = {("troo7", "تروح"), ("biroo7", "بروح")}
    for allowed in (set(), {("troo7", "تروح")}, {("biroo7", "بروح")}, required):
        result = apply_spelling_preferences(
            "bitroo7",
            rows,
            memory_applied=False,
            confirm_generic=lambda q, w: (q, w) in allowed,
        )
        assert result[0].word == (verb.word if allowed == required else first.word)

    def unexpected_lookup(*_args):
        pytest.fail("an ineligible reading triggered an extra lookup")

    for active, candidate in (
        (True, verb),
        (False, Suggestion(verb.word, 1.0, "generated")),
        (False, Suggestion(verb.word, -10.0, "retrieved")),
    ):
        choices = [first, candidate]
        assert (
            apply_spelling_preferences(
                "bitroo7",
                choices,
                memory_applied=active,
                confirm_generic=unexpected_lookup,
            )
            is choices
        )


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("tourk", "ترك"),
        ("fourn", "فرن"),
        ("koutoub", "كتب"),
        ("mou5ak", "مخك"),
        ("kousksou", "كسكس"),
        ("koull", "كل"),
        ("kooll", "كل"),
        ("toork", "ترك"),
        ("toorki", "تركي"),
        ("toorky", "تركي"),
        ("moolk", "ملك"),
        ("2oom", "أم"),
        ("2oum", "أم"),
        ("foum", "فم"),
        ("wfoum", "وفم"),
        ("wafoum", "وفم"),
        ("lfoum", "لفم"),
        ("bfoum", "بفم"),
        ("alfoom", "الفم"),
        ("elfoom", "الفم"),
        ("el5ood", "الخد"),
        ("wal5ood", "والخد"),
        ("lil5ood", "للخد"),
        ("bikoum", "بكم"),
        ("bikoom", "بكم"),
        ("bhoum", "بهم"),
        ("whoum", "وهم"),
        ("fhoum", "فهم"),
        ("bkoum", "بكم"),
        ("fkoum", "فكم"),
        ("lkoul", "لكل"),
        ("bkoul", "بكل"),
        ("fkoul", "فكل"),
        ("ktoob", "كتب"),
    ],
)
def test_short_u_and_gemination_do_not_force_a_waw(default_engine, token, expected):
    assert default_engine.suggest(token).visible[0].word == expected


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("yakhrouj", "يخرج"),
        ("ya5rouj", "يخرج"),
        ("ykhrouj", "يخرج"),
        ("yakhrooj", "يخرج"),
        ("takhrouj", "تخرج"),
        ("ta5rouj", "تخرج"),
        ("tkhrouj", "تخرج"),
        ("tokhrouj", "تخرج"),
        ("tash3our", "تشعر"),
        ("tach3our", "تشعر"),
        ("ta7rouk", "تحرك"),
        ("ta7rook", "تحرك"),
    ],
)
def test_possible_imperfect_verbs_keep_their_short_vowel(
    default_engine, token, expected
):
    assert default_engine.suggest(token).visible[0].word == expected


@pytest.mark.parametrize(("token", "expected"), [("ni3am", "نعم"), ("3ibar", "عبر")])
def test_bare_plurals_do_not_gain_an_alif(default_engine, token, expected):
    assert default_engine.suggest(token).visible[0].word == expected


def test_only_missing_alif_requires_a_confirming_lookup(default_engine, monkeypatch):
    calls = []
    original = default_engine._rank_candidates

    def capture(query, include_generated=True):
        calls.append((query, include_generated))
        return original(query, include_generated)

    monkeypatch.setattr(default_engine, "_rank_candidates", capture)
    for token in ("nroo7", "walkitab", "inshallah", "lilkitab"):
        default_engine.suggest(token)
    assert calls == [
        ("nroo7", True),
        ("walkitab", True),
        ("inshallah", True),
        ("lilkitab", True),
        ("alkitab", False),
    ]


def test_can_replay_original_ranking_without_changing_any_resources(default_engine):
    with Engine(use_spelling_preferences=False) as original:
        assert original.spelling_policy is None
        assert (
            original.exact_memory_profile_id == default_engine.exact_memory_profile_id
        )
        for token, original_top in (
            ("nroo7", "نرح"),
            ("baddi", "بالدي"),
            ("bitroo7", "بطرح"),
            ("walkitab", "والكاتب"),
            ("inshallah", "انشالله"),
        ):
            before = original.suggest(token, limit=100, score_delta=None).candidates
            assert before[0].word == original_top
            after = default_engine.suggest(token, limit=100, score_delta=0)
            preferred = after.visible[0]
            assert preferred.source == "retrieved"
            assert after.visible[1] == before[0]
            assert preferred.score == before[0].score
            assert after.candidates[1:] == tuple(
                s for s in before if s.word != preferred.word
            )
            assert sum(s.word == preferred.word for s in after.candidates) == 1
        for token in (
            "walkatib",
            "n2ool",
            "inshall",
            "inshallaha",
            "in-shallah",
            "in sha allah",
            "insh.allah",
            "77",
            "krystyanogrado",
        ):
            assert default_engine.suggest(token) == original.suggest(token)


def test_generic_and_custom_memory_modes_keep_their_original_rankings(sqlite_engine):
    assert sqlite_engine.spelling_policy is None
    assert sqlite_engine.suggest("walkitab").visible[0].word == "والكاتب"
    config = default_exact_memory_config_path(sqlite_engine.bundle)
    with Engine(exact_memory_config=config) as external:
        assert external.spelling_policy is None
        assert external.suggest("inshallah").visible[0].word == "انشالله"


def test_vowel_evidence_requires_a_unique_retrieved_alternative():
    first = Suggestion("كتب", 2.0, "retrieved")
    with_waw = Suggestion("كتوب", 1.0, "retrieved")
    other_waw = Suggestion("كوتب", 0.0, "retrieved")
    second = Suggestion("كتابة", 1.5, "retrieved")
    third = Suggestion("كتبا", 1.3, "retrieved")
    for query, rows in (
        ("ktoob", [first, Suggestion("كتوب", 1.0, "generated")]),
        ("ktoob", [first, other_waw]),
        ("ktoob", [first, second, third, with_waw]),
        ("kootb", [first, other_waw]),
        ("kootoob", [first, with_waw, other_waw]),
        ("ktoob", [first]),
        ("ktob", [first, with_waw]),
        ("ktoob", [first, Suggestion("كتوب", -10.0, "retrieved")]),
    ):
        assert apply_spelling_preferences(query, rows, memory_applied=False) is rows
    rows = [first, with_waw]
    assert apply_spelling_preferences("ktoob", rows, memory_applied=True) is rows
    assert (
        apply_spelling_preferences("ktoob", rows, memory_applied=False)[0].word
        == "كتوب"
    )
    for composed in (first.word, with_waw.word):
        assert (
            apply_spelling_preferences(
                "ktoob",
                rows,
                memory_applied=False,
                prefixed_words={composed},
            )
            is rows
        )


def test_phrase_requires_a_confirmed_compact_reading_and_stays_unique():
    compact = Suggestion("انشالله", 2.0, "retrieved")
    phrase = Suggestion("إن شاء الله", 1.0, "retrieved")
    result = apply_spelling_preferences(
        "inshallah", [compact, phrase], memory_applied=True
    )
    assert [s.word for s in result] == [phrase.word, compact.word]
    other = [Suggestion("انشل", 3.0, "retrieved"), compact]
    assert apply_spelling_preferences("inshallah", other, memory_applied=False) is other


def test_spelling_mode_is_explicit_and_validated():
    with pytest.raises(TypeError, match="use_spelling_preferences"):
        Engine(use_spelling_preferences="false")
    with Engine(use_exact_memory=False, use_spelling_preferences=True) as engine:
        assert engine.suggest("walkitab").visible[0].word == "والكتاب"
        assert engine.exact_memory_enabled is False
