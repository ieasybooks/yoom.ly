# يُملي · Yoom.ly

Write Arabic with Latin letters and numbers. Yoom.ly suggests Arabic spellings for one word at a time. The Python library and command line work offline from the first call.

| Everyday Arabic | First choice | Formal Arabic | First choice |
| --- | --- | --- | --- |
| `keef` | كيف | `ms2ool` | مسؤول |
| `7alak` | حالك | `maktaba` | مكتبة |
| `biddi` | بدي | `3oloom` | علوم |
| `nroo7` | نروح | `walkitab` | والكتاب |

## Python

Install with `pip install yoomly` after the first PyPI release. To use the current checkout, run `python -m pip install .` with Python 3.10 or newer. The dictionary, model and rules ship in the package.

```python
from yoomly import Yoomly

with Yoomly() as engine:
    print(engine.transliterate("keef"))  # كيف
    print(engine.transliterate("inshallah"))  # إن شاء الله
    choices = engine.suggest("keef")
    print(choices.words)
    for choice in choices.visible:
        print(choice.word, choice.score, choice.source)
```

Reuse the instance across calls. If you create it with `engine = Yoomly()`, call `engine.close()` when done.

- `transliterate(token)` returns the first suggestion or `None`. One token may produce an Arabic phrase.
- `suggest(token, limit=9)` returns a result with ordered tuples of `words` and `candidates`. The limit accepts nonnegative integers. Zero gives an empty result.
- `visible` includes the leading candidates within five score points of the first, including the boundary. `hidden` holds the rest. Each candidate’s source is `retrieved`, `generated` or `numeric`. Scores compare spellings of the same input.
- Blank, multiword and hyphenated strings and inputs over 21 characters after normalization are misses. The caller chooses the fallback. Pass a string to either method.

## Terminal

```sh
yoomly transliterate keef
yoomly suggest keef
```

Each command accepts one argument. The first prints the best spelling. The second prints up to nine ranked choices, one per line. Output is UTF-8. A match exits with 0. A miss prints nothing and exits with 1. Errors use standard error and exit with 2 or higher.

## Development

```sh
python -m pip install -e '.[dev,browser]'
ruff check .
ruff format --check .
python -m pytest
node --test tests/editor_logic.test.cjs
python -m playwright install chromium firefox webkit
python scripts/check_editor.py
```

See the [model card](MODEL_CARD.md) for how suggestions work and how to verify them. Patch versions preserve the documented Python and CLI contracts. Breaking changes in the 0.x series are documented in minor releases.

Yoom.ly’s own code is [Apache-2.0](LICENSE). See the [inherited MIT license](LICENSE-MIT) and [third-party notices](NOTICE) for attribution and resource terms.
