# Yoom.ly runtime model

The packaged runtime comes from AliOsm/yoom.ly at commit `259eb135cd0aca6f364b0a5a4fcd64c2429a8537`. The model version is `phase-b-mlp-sqlite-2026-08-31`. The migration preserves the model bytes.

## From input to candidates

1. Normalize a single Latin token. Use a coarse consonant index to find Arabic spellings, then check alignments including prefixes and suffixes. The dictionary contains 457,509 entries. SQLite indexes the included JSONL dictionary.
2. Blend a linear score with a 16-feature pairwise neural ranker. Rule-based generation can supply additional spellings. Numbers convert directly to Arabic digits.
3. For exact normalized queries, `exact-memory-v1` uses historical suggestions with the `temporal-v1` policy. The read-only store contains 114,027 inputs and 1,004,358 ordered candidates. Evidence weights are 0.90, 0.75 and 0 for tiers 0, 1 and 2. Missing or conflicting entries leave generic scores intact.
4. Apply `arabizi-writing-v2` before limiting results. It handles selected vowel, prefix and phrase spellings.

## Intended use and limits

Use this model for live Arabizi typing. A word’s meaning can depend on dialect and context. Yoom.ly scores each word independently. For example, `bitroo7` gives بتروح, while `btro7` and `bitroo7i` still give بطرح. Users should be able to select another spelling or keep the original.

The generic ranker achieved top-1 and top-3 agreement of 56.02% and 81.28% on the original 5,000-item test split. Those figures predate exact memory and spelling preferences. Historical comparisons measured agreement with reference outputs. They cannot establish human preference or coverage of unfamiliar words or dialects.

## Origin and verification

The original training split and supplementary frequency data produced the model at `4052def985b137c5e673ebf1441f1f8a1fa65d20`. The lexicon incorporates external frequencies and historical Yamli results. The exact-query database also incorporates historical Yamli suggestions. Redistribution terms for these inputs remain unconfirmed. See [NOTICE](NOTICE).

The package validates the resource manifest, its binding to the model and the database checksums at startup. Tests pin the ten resource digests independently. The regression fixture comes exclusively from the shipped runtime. Sort the normalized keys of the SQLite `queries` table by SHA-256 of their UTF-8 bytes and take the first 1,024. Each line stores a query, its visible count and ordered triples of word, score and source from the reference engine at limit 50. The tests also check the shorter prefixes at limits 1 and 9. Review changes against the original implementation before updating this fixture. These comparisons measure reproducibility. Separate launch examples give everyday and formal Arabic equal weight.

The paired reference run uses exact floating-point comparisons. Python 3.10
with NumPy 1.26 and Python 3.14 with NumPy 2.5.5 differed by at most
3.56 × 10⁻¹⁵ across 21,948 scores. Portable CI allows an absolute error
of 10⁻¹³ only for scores and always requires exact order, source and
visibility. Set `YOOMLY_EXACT_SCORES=1` on the reference runtime to disable
this allowance.

A second fixture covers partial words the editor sends during typing.
Take all nonempty proper prefixes of the stored keys, remove keys already
in the database, sort the unique remainder by the same SHA-256 rule and
keep the first 256. Their scores and ranks come from the same reference
engine, with no exact-query hits.
