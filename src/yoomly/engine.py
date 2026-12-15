"""Two-stage reverse-index transliteration engine.

Stage 1 — recall: both sides are collapsed into a coarse consonant-class
key (emphatics merged, matres/hamza/ع/vowels dropped) and the query key
is hash-looked-up in the lexicon index. Ambiguous Latin units (th, dh,
g, c, 9) and Arabic branch points (ة, final ه/ح, assimilated article-ل)
produce small variant sets.

Stage 2 — precision: every bucket word is verified with the shared strict
DP grammar before it may be suggested.

Generic ranking combines phonetic/context features with lexicon evidence in a
compact pairwise MLP, blended with the probe-vetted linear scorer.  By default,
a separately hash-bound exact-query overlay then mixes evaluated historical
evidence for known normalized inputs. The default product also applies
writing preferences before the result limit. ``use_exact_memory=False``
exposes the generic ranker for research and controlled comparisons.

OOV fallback: beam generation over the bundled core rules, with hamza-seat
contexts from the same versioned runtime-model bundle.
"""

import re
from pathlib import Path

from .bundle import ModelBundle, ModelBundleError
from .exact_memory_config import (
    DEFAULT_EXACT_MEMORY_TRANSFER_REPORT_ARTIFACT_SHA256,
    load_default_exact_memory,
    load_exact_memory_config,
)
from .exact_memory_policy import GenericCandidateScore, rank_with_exact_memory
from .generation import (
    OOVGenerator,
    apply_generation_overrides,
    compile_rule_tables,
    fine_context_class,
    merge_fallback_candidates,
)
from .keyspace import (
    ar_keys,
    lat_keys,
)
from .lexicon_store import LexiconEntry, MemoryLexiconStore, SQLiteLexiconStore
from .normalization import normalize_latin_query
from .ranking import (
    DEFAULT_W,
    alignment_evidence,
    alignment_fit,
    candidate_features,
    final_elision_feature,
    linear_score,
    load_mlp,
    prefix_stem_feature,
    query_alignment_evidence,
    query_fit,
    rerank,
)
from .spelling import SPELLING_POLICY, apply_spelling_preferences
from .suggestions import (
    DEFAULT_SCORE_DELTA,
    DEFAULT_SUGGESTION_LIMIT,
    Suggestion,
    SuggestionResult,
    validate_limit,
    validate_score_delta,
)

MAX_QUERY_LENGTH = 21  # Mirrors the upstream single-token cap.

# affix layer: Yamli is a lexicon+affix engine (audit §2) — decompose the
# query into known Latin prefix/suffix renderings around a lexicon stem,
# compose the Arabic, and let the strict aligner verify the whole string.
PREFIXES = [
    ("wal", "وال"),
    ("bal", "بال"),
    ("bel", "بال"),
    ("fal", "فال"),
    ("fel", "فال"),
    ("kal", "كال"),
    ("lel", "لل"),
    ("lil", "لل"),
    ("ll", "لل"),
    ("al", "ال"),
    ("wa", "و"),
    ("fa", "ف"),
    ("w", "و"),
    ("b", "ب"),
    ("f", "ف"),
    ("k", "ك"),
    ("l", "ل"),
]
SUFFIXES = [
    ("hom", "هم"),
    ("hum", "هم"),
    ("kom", "كم"),
    ("kum", "كم"),
    ("een", "ين"),
    ("oun", "ون"),
    ("ha", "ها"),
    ("na", "نا"),
    ("hm", "هم"),
    ("km", "كم"),
    ("hn", "هن"),
    ("kn", "كن"),
    ("at", "ات"),
    ("in", "ين"),
    ("on", "ون"),
    ("yn", "ين"),
    ("wn", "ون"),
    ("ak", "ك"),
    ("ek", "ك"),
    ("ik", "ك"),
    ("h", "ه"),
    ("k", "ك"),
    ("i", "ي"),
    ("y", "ي"),
]


class Engine:
    def __init__(
        self,
        bundle: str | Path | ModelBundle | None = None,
        *,
        lexicon_backend: str = "sqlite",
        lexicon_db: str | Path | None = None,
        use_mlp: bool = True,
        allow_stale_bundle: bool = False,
        verify_hashes: bool = False,
        use_exact_memory: bool = True,
        exact_memory_config: str | Path | None = None,
        use_spelling_preferences: bool | None = None,
    ):
        if not isinstance(use_exact_memory, bool):
            raise TypeError("use_exact_memory must be a boolean")
        if use_spelling_preferences is None:
            # Preserve both generic research runs and explicit memory replays.
            use_spelling_preferences = use_exact_memory and exact_memory_config is None
        if not isinstance(use_spelling_preferences, bool):
            raise TypeError("use_spelling_preferences must be a boolean or None")
        self.spelling_policy = SPELLING_POLICY if use_spelling_preferences else None
        if lexicon_backend not in {"sqlite", "memory"}:
            raise ModelBundleError(f"unsupported lexicon backend: {lexicon_backend!r}")
        if lexicon_backend == "memory" and lexicon_db is not None:
            raise ModelBundleError(
                "lexicon_db cannot be combined with the memory lexicon backend"
            )
        if exact_memory_config is not None and not use_exact_memory:
            raise ModelBundleError(
                "exact_memory_config cannot be combined with use_exact_memory=False"
            )
        if use_exact_memory and not use_mlp:
            raise ModelBundleError(
                "exact memory requires the production MLP ranker; "
                "set use_exact_memory=False for the generic linear engine"
            )
        if use_exact_memory and allow_stale_bundle:
            raise ModelBundleError(
                "exact memory cannot be combined with a stale model bundle; "
                "set use_exact_memory=False while rebuilding"
            )
        require_bundled_sqlite = lexicon_backend == "sqlite" and lexicon_db is None
        verify_runtime_hashes = verify_hashes or use_exact_memory

        if isinstance(bundle, ModelBundle):
            self.bundle = bundle
            self.bundle.validate(
                require_mlp=use_mlp,
                require_sqlite=require_bundled_sqlite,
                allow_stale=allow_stale_bundle,
                verify_hashes=verify_runtime_hashes,
            )
        else:
            self.bundle = ModelBundle.load(
                bundle,
                require_mlp=use_mlp,
                require_sqlite=require_bundled_sqlite,
                allow_stale=allow_stale_bundle,
                verify_hashes=verify_runtime_hashes,
            )

        self.W = dict(DEFAULT_W)
        self.W.update(self.bundle.read_json("rank_weights"))

        # The MLP can be disabled explicitly while collecting features or
        # training a replacement. Serving uses the bundle's MLP by default.
        self.mlp = None
        if use_mlp:
            self.mlp, self._np = load_mlp(self.bundle)

        core_rules = self.bundle.read_json("rules_core")["rules"]
        self.edge_lp, self.edge_lp_ctx, self.gen_rules = self._tables(core_rules)
        name_rules = self.bundle.read_json("rules_name")["rules"]
        self.edge_lp_n, self.edge_lp_ctx_n, self.gen_rules_name = self._tables(
            name_rules
        )
        for tab in (self.gen_rules, self.gen_rules_name):
            apply_generation_overrides(tab)
        self.seats = self.bundle.read_json("seat_rules")
        generator = OOVGenerator(
            self.gen_rules,
            self.edge_lp_ctx,
            self.gen_rules_name,
            self.edge_lp_ctx_n,
            self.seats,
        )
        self.max_unit = generator.max_unit

        # Open the persistent resource last so failures while parsing the
        # remaining model files cannot leak a SQLite connection.
        if lexicon_backend == "memory":
            with self.bundle.open_text("lexicon") as lexicon:
                self.lexicon = MemoryLexiconStore(lexicon, ar_keys)
            # Keep these aliases for callers that inspected the original,
            # undocumented in-memory structures directly.
            self.words = self.lexicon.words
            self.index = self.lexicon.index
        else:
            expected_source_sha256 = (
                self.bundle.resource_sha256("lexicon")
                if allow_stale_bundle
                else self.bundle.expected_sha256("lexicon")
            )
            self.lexicon = SQLiteLexiconStore(
                lexicon_db or self.bundle.path("lexicon_sqlite"),
                expected_source_sha256=expected_source_sha256,
            )

        # Exact-query evidence is a separately versioned runtime overlay.
        # Loading it last lets us close the already-open lexicon if any config,
        # hash, or database validation fails. The package-owned evaluated
        # profile is the product default; research callers opt out explicitly.
        self._exact_memory = None
        self._exact_memory_source = "disabled"
        if use_exact_memory:
            try:
                self._exact_memory = (
                    load_exact_memory_config(
                        exact_memory_config,
                        bundle=self.bundle,
                    )
                    if exact_memory_config is not None
                    else load_default_exact_memory(self.bundle)
                )
                self._exact_memory_source = (
                    "external_config" if exact_memory_config is not None else "bundled"
                )
            except BaseException:
                self.lexicon.close()
                raise

    @property
    def exact_memory_enabled(self) -> bool:
        """Whether this engine uses an exact-query memory profile."""

        return self._exact_memory is not None

    @property
    def exact_memory_profile_id(self) -> str | None:
        """Return the validated profile identity used by this process."""

        if self._exact_memory is None:
            return None
        return self._exact_memory.artifact_sha256

    @property
    def exact_memory_source(self) -> str:
        """Return ``bundled``, ``external_config``, or ``disabled``."""

        return self._exact_memory_source

    @property
    def exact_memory_evidence_id(self) -> str | None:
        """Return the transfer evidence tied to the bundled default profile."""

        if self._exact_memory_source != "bundled":
            return None
        return DEFAULT_EXACT_MEMORY_TRANSFER_REPORT_ARTIFACT_SHA256

    @property
    def exact_memory_query_count(self) -> int:
        """Return the number of normalized keys in the active profile."""

        if self._exact_memory is None:
            return 0
        return self._exact_memory.store.query_count

    @staticmethod
    def _tables(rj):
        """(edge_lp, edge_lp_ctx, gen_rules) from a rules artifact.

        edge_lp_ctx holds context-conditioned probabilities (prev|next vowel
        classes, ≥5 observations) — what makes damma-context prefer ؤ over ئ."""
        return compile_rule_tables(rj)

    def suggest(
        self,
        token: str,
        *,
        limit: int = DEFAULT_SUGGESTION_LIMIT,
        score_delta: float | None = DEFAULT_SCORE_DELTA,
        include_generated: bool = True,
    ) -> SuggestionResult:
        """Return ranked candidates and the prefix inside ``score_delta``.

        ``limit`` caps the complete result, while ``visible`` exposes the
        score-window prefix a UI would show initially. Hidden candidates stay
        available for a “more” action. Scores and ``score_delta`` are relative
        ranking values, not probabilities.
        """

        if not isinstance(token, str):
            raise TypeError("token must be a string")
        limit = validate_limit(limit)
        score_delta = validate_score_delta(score_delta)
        if not isinstance(include_generated, bool):
            raise TypeError("include_generated must be a boolean")

        if re.search(r"[\s\-]", token.strip()):
            return SuggestionResult.from_candidates((), score_delta)
        qn = normalize_latin_query(token)
        if not qn or len(qn) > MAX_QUERY_LENGTH:
            return SuggestionResult.from_candidates((), score_delta)
        if qn.isdigit():
            candidates = ()
            if limit:
                candidates = (
                    Suggestion(
                        qn.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")),
                        1.0,
                        "numeric",
                    ),
                )
            return SuggestionResult.from_candidates(candidates, score_delta)

        lex, gen = self._rank_candidates(qn, include_generated)
        candidates = [
            Suggestion(word, float(score), "retrieved")
            for word, score, _features in lex
        ]
        tail = min((candidate.score for candidate in candidates), default=1.0) - 2.0
        candidates.extend(
            Suggestion(word, tail - 0.01 * index, "generated")
            for index, (word, _generation_score) in enumerate(gen)
        )
        memory_applied = False
        if self._exact_memory is not None:
            hit = self._exact_memory.store.lookup_normalized(qn)
            memory_ranking = rank_with_exact_memory(
                tuple(
                    GenericCandidateScore(candidate.word, candidate.score)
                    for candidate in candidates
                ),
                hit,
                self._exact_memory.policy,
            )
            # The disabled, miss, conflict, and tier-2 paths must preserve the
            # original values exactly—without even a softmax round trip.
            memory_applied = memory_ranking.applied
            if memory_applied:
                source_by_word = {
                    candidate.word: candidate.source for candidate in candidates
                }
                candidates = [
                    Suggestion(
                        candidate.word,
                        candidate.score,
                        source_by_word.get(candidate.word, "retrieved"),
                    )
                    for candidate in memory_ranking.candidates
                ]
        if self.spelling_policy is not None:
            ranked = apply_spelling_preferences(
                token,
                candidates,
                memory_applied=memory_applied,
                prefixed_words={word for word, _, feats in lex[:3] if feats.get("pre")},
                confirm_definite=self._confirms_definite_spelling,
                confirm_generic=self._confirms_generic_spelling,
            )
        else:
            ranked = candidates
        return SuggestionResult.from_candidates(ranked[:limit], score_delta)

    def _confirms_definite_spelling(self, query: str, word: str) -> bool:
        """Check the generic ranker's reading with a plain definite article."""
        for latin, arabic in PREFIXES:
            if not (arabic.endswith("ال") or arabic == "لل"):
                continue
            if query.startswith(latin) and word.startswith(arabic):
                query, word = query[len(latin) :], word[len(arabic) :]
                break
        return self._confirms_generic_spelling("al" + query, "ال" + word)

    def _confirms_generic_spelling(self, query: str, word: str) -> bool:
        if len(query) > MAX_QUERY_LENGTH:
            return False
        # No recursion through suggest, generator, or historical memory.
        rows, _ = self._rank_candidates(query, include_generated=False)
        return bool(rows) and rows[0][0] == word

    def _rank_candidates(self, qn: str, include_generated: bool = True):
        """Returns (lex_rows, gen_rows): lex_rows = [(word, score, feats)]
        score-sorted; gen_rows = [(word, gen_logp)] for generated forms not
        already in lex_rows, always ranked below the lexicon hits."""
        hits = {}
        self._lookup(qn, hits)
        if len(qn) >= 4:
            self._affixed(qn, hits)
        lex = sorted(
            ((w, sc, f) for w, (sc, f) in hits.items()),
            key=lambda h: (-h[1], h[0]),
        )
        if self.mlp and lex:
            lex = rerank(lex, self.mlp, self._np)
        gen = []
        if include_generated:
            # always offer generated forms below the lexicon hits: weak lexicon
            # matches must not block the correct OOV rendering (names, partials)
            gen = merge_fallback_candidates(
                qn,
                self.generate,
                self.gen_rules_name,
                exclude=hits,
            )
        return lex, gen

    def _fit(self, lat: str, ar: str, edge: dict, ctx: dict):
        """Max alignment log-prob per Latin char under the given rule
        tables; None if the pair does not align at all."""
        return alignment_fit(lat, ar, edge, ctx)

    def _fit_evidence(self, lat: str, ar: str, edge: dict, ctx: dict):
        """Return fit and omission evidence from one alignment traversal."""
        return alignment_evidence(lat, ar, edge, ctx)

    def _fit_q(self, qn: str, w: str, edge: dict, ctx: dict):
        return query_fit(qn, w, edge, ctx, alignment=self._fit)

    def _fit_q_evidence(self, qn: str, w: str, edge: dict, ctx: dict):
        return query_alignment_evidence(
            qn,
            w,
            edge,
            ctx,
            alignment=self._fit_evidence,
        )

    def _pstem(self, qn: str, w: str, whole_fit: float) -> float:
        """Measure how much a matching affix boundary improves stem fit."""
        return prefix_stem_feature(
            qn,
            w,
            whole_fit,
            PREFIXES,
            self.edge_lp,
            self.edge_lp_ctx,
            alignment=self._fit,
        )

    def _score(self, f: dict) -> float:
        return linear_score(f, self.W)

    def _felide(self, qn: str, w: str) -> float:
        """1.0 if the candidate ALSO aligns with the query minus its typed
        final vowel — i.e. it does not need that vowel (منهم for `mnhma`).
        Faithful candidates (منهما) require it and score 0.0. The weight is
        learned; measured base rates: final vowels silent 15-65% by vowel."""
        return final_elision_feature(
            qn,
            w,
            self.edge_lp,
            self.edge_lp_ctx,
            alignment=self._fit,
        )

    def _add(
        self,
        hits: dict,
        w: str,
        e: LexiconEntry,
        qn: str,
        fit: float,
        nfit: float,
        pre=0.0,
        suf=0.0,
        omit=0.0,
        pstem=0.0,
    ):
        feat = candidate_features(
            e,
            qn,
            w,
            fit,
            nfit,
            self._felide(qn, w),
            pre,
            suf,
            omit,
            pstem,
        )
        sc = self._score(feat)
        if w not in hits or hits[w][0] < sc:
            hits[w] = (sc, feat)

    def _fits(self, qn: str, w: str):
        evidence = self._fit_q_evidence(qn, w, self.edge_lp, self.edge_lp_ctx)
        if evidence is None:
            return None, None, None, None
        nfit = self._fit_q(qn, w, self.edge_lp_n, self.edge_lp_ctx_n)
        return (
            evidence.fit,
            nfit if nfit is not None else -3.0,
            evidence.omitted_fraction,
            self._pstem(qn, w, evidence.fit),
        )

    def _lookup(self, qn: str, hits: dict):
        seen = set()
        for key in lat_keys(qn):
            for wid, e in self.lexicon.lookup(key):
                if wid in seen:
                    continue
                seen.add(wid)
                w = e["w"]
                if len(w) > 2 * len(qn) + 3:
                    continue
                fit, nfit, omit, pstem = self._fits(qn, w)
                if fit is not None:
                    self._add(
                        hits,
                        w,
                        e,
                        qn,
                        fit,
                        nfit,
                        omit=omit,
                        pstem=pstem,
                    )

    def _affixed(self, qn: str, hits: dict):
        combos = []
        for plat, par in PREFIXES:
            if qn.startswith(plat) and len(qn) - len(plat) >= 2:
                combos.append((plat, par, "", ""))
                for slat, sar in SUFFIXES:
                    if qn.endswith(slat) and len(qn) - len(plat) - len(slat) >= 2:
                        combos.append((plat, par, slat, sar))
        for slat, sar in SUFFIXES:
            if qn.endswith(slat) and len(qn) - len(slat) >= 2:
                combos.append(("", "", slat, sar))
        for plat, par, slat, sar in combos:
            stem_lat = qn[len(plat) : len(qn) - len(slat)] if slat else qn[len(plat) :]
            seen = set()
            for key in lat_keys(stem_lat):
                for wid, e in self.lexicon.lookup(key, limit=250):
                    if wid in seen:
                        continue
                    seen.add(wid)
                    stem = e["w"]
                    if len(stem) > 2 * len(stem_lat) + 3:
                        continue
                    if (
                        self._fit_q(stem_lat, stem, self.edge_lp, self.edge_lp_ctx)
                        is None
                    ):
                        continue
                    host = stem
                    if sar and stem.endswith("ة"):
                        host = stem[:-1] + ("" if sar == "ات" else "ت")
                    wa = par + host + sar
                    fit, nfit, omit, pstem = self._fits(qn, wa)
                    if fit is not None:
                        self._add(
                            hits,
                            wa,
                            e,
                            qn,
                            fit,
                            nfit,
                            pre=float(bool(plat)),
                            suf=float(bool(slat)),
                            omit=omit,
                            pstem=pstem,
                        )

    # ---- OOV fallback: context-aware beam generation ----------------------

    @staticmethod
    def _fine(ch: str) -> str:
        return fine_context_class(ch)

    def _seat_dist(self, unit, prev, nxt):
        table = self.seats["carrier_tables"].get(unit, {})
        cell = table.get(f"{prev}|{nxt}")
        return cell["dist"] if cell else None

    def generate(self, qn: str, beam: int = 24, topn: int = 5, table=None):
        generator = OOVGenerator(
            self.gen_rules,
            self.edge_lp_ctx,
            self.gen_rules_name,
            self.edge_lp_ctx_n,
            self.seats,
            max_unit=self.max_unit,
        )
        return generator.generate(
            qn,
            beam=beam,
            topn=topn,
            table=table,
            fine_context=self._fine,
            seat_distribution=self._seat_dist,
        )

    def close(self) -> None:
        """Release the exact-memory store, when active, and lexicon backend."""

        try:
            if self._exact_memory is not None:
                self._exact_memory.close()
        finally:
            self.lexicon.close()

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        self.close()
