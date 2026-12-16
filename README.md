# يُملي · Yoom.ly

Write Arabic with Latin letters and numbers. Yoom.ly suggests Arabic spellings for one word at a time. The Python library and command line work offline from the first call.

| Everyday Arabic | First choice | Formal Arabic | First choice |
| --- | --- | --- | --- |
| `keef` | كيف | `ms2ool` | مسؤول |
| `7alak` | حالك | `maktaba` | مكتبة |
| `biddi` | بدي | `3oloom` | علوم |
| `nroo7` | نروح | `walkitab` | والكتاب |

## Python

Install with `pip install yoomly`. To use the current checkout, run `python -m pip install .` with Python 3.10 or newer. The dictionary, model and rules ship in the package.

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

## Live editor

Open [Yoom.ly](https://yoom.ly/) in a browser. To install the app, choose **Install app** in a supported browser’s menu. On iPhone or iPad, open Safari and choose **Share → Add to Home Screen**.

After the first online visit, the editor and API reference can reopen offline. You can write and copy text while disconnected. New suggestions need the server. The service worker caches only the interface files. It does not save drafts, queries or suggestions. Copy your work before closing the editor.

For offline suggestions, run `yoomly serve` and open [127.0.0.1:8000](http://127.0.0.1:8000). The local server includes the fonts and the same model as the Python package. It works offline, keeps suggestions in memory and writes no query counts. To use a different address or port, pass `--host` or `--port`.

Type `mar7aba keef 7alak ` to get «مرحبا كيف حالك ». Press Space to accept a suggestion and continue typing, or Enter to accept it without a space. Use the arrows, click or tap to choose another spelling. Esc keeps the original word. Switch conversion off to write in English. The editor converts one word at a time and leaves pasted paragraphs alone.

The interface opens in Arabic and follows the device’s appearance. You can switch to English or select a light or dark theme. These preferences stay in your browser. Help links to a [public suggestion form](https://github.com/ieasybooks/yoom.ly/issues/new?template=suggestion.yml) that requires a GitHub account. Enter your own example without personal information.

## API

Open the [API reference](https://yoom.ly/#api) or visit [your local editor](http://127.0.0.1:8000/#api) for Arabic and English documentation and a copyable request that uses your server’s address.

Send one UTF-8 JSON object per request. Run this example against the local editor. The hosted endpoint is `https://yoom.ly/v1/suggest`.

```sh
curl http://127.0.0.1:8000/v1/suggest \
  -H 'Content-Type: application/json' \
  -d '{"query":"keef","limit":1}'
```

```json
{
  "query": "keef",
  "visible_count": 1,
  "candidates": [
    {"word": "كيف", "score": -0.36541762360339614, "source": "retrieved"}
  ]
}
```

`POST /v1/suggest` takes a required string `query` and an optional integer `limit` from 1 to 50 (default 9). The response echoes the submitted string. Show the first `visible_count` candidates and keep the remaining ranked choices for **Show more**. This uses the same five-point rule and relative scores as Python.

| HTTP status | What it means |
| --- | --- |
| 200 | Success. A miss, including a multiword string, returns an empty `candidates` array and `visible_count` of zero. |
| 400 | Invalid JSON, encoding, content type, field, query type or limit. Duplicate fields are invalid. |
| 405 | Use POST for suggestions. The server accepts OPTIONS for CORS preflight. |
| 413 | The complete JSON body exceeds 4 KiB (4,096 bytes). Very large bodies can be rejected by the HTTP server before CORS headers are added. |
| 429 | Hosted rate limit reached. Wait the number of seconds in `Retry-After`. |
| 503 | Suggestions are temporarily unavailable. |

Browser clients from any origin may send JSON without credentials. No API key is required. Hosted clients sharing an IP address share an allowance of 10 requests per second. A bucket saves up to three credits and refills one every 100 ms. Cache hits consume credits. Preflight requests are free.

The editor retries a rate-limited finished word once after the indicated delay if it remains unchanged and eligible. If a preview receives 429 just before Space, the editor waits only for the remaining delay. Editing the word cancels the retry. After an outage, timeout or failed retry, the word stays as typed. New words can still convert.

### Hosted query counts

**The hosted service keeps exact queries indefinitely.** It stores each distinct string with its UTC date and daily count on the server for research. This includes unfinished prefixes, misses, third-party calls, cache hits, retries, rate-limited requests and rejected requests with a usable query string. Oversized bodies are rejected before parsing. Text may contain personal information. Use the offline library or local editor for private writing.

The records contain no IP addresses, user identifiers, individual timestamps or request order. They do not show which suggestion someone chose. The application omits queries and addresses from its logs. A hosting proxy may keep separate access logs, including IP addresses. There is no endpoint for reading the counts.

For self-hosting, start one server process. To enable throttling and counting, pass `--hosted-db` with a database path in an existing writable directory on persistent storage. Yoomly creates the SQLite file on first use and reopens it on later starts. For example, `yoomly serve --hosted-db ./counts.sqlite3` stores counts in the current directory. A missing parent directory or a failed startup write prevents the server from starting.

Behind a reverse proxy, pass `--trusted-proxy` with the direct proxy’s IP only if it sets the rightmost `X-Forwarded-For` address from the actual client. Otherwise the service uses the connecting address. The process caches up to 1,024 responses by query and limit.

Keep the database directory, including SQLite’s write-ahead log, across upgrades and rollbacks. Distinct queries can grow the database without bound. A failed write logs a generic error and may lose that count while suggestions continue. The hosted service has no off-server backup. Losing the disk can erase the records.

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

After installing the browser dependencies above, run `python scripts/render_artwork.py` to regenerate the social card and app icons from the bundled fonts and mark.

See the [model card](MODEL_CARD.md) for how suggestions work and how to verify them. Patch versions preserve the documented Python and CLI contracts. Breaking changes in the 0.x series are documented in minor releases.

The [maintainer guide](https://github.com/ieasybooks/yoom.ly/blob/main/RELEASING.md) covers publishing a Python release and deploying or rolling back the hosted editor and API.

Yoom.ly’s own code is [Apache-2.0](LICENSE). See the [inherited MIT license](LICENSE-MIT), [font and icon licenses](LICENSE-FONTS) and [third-party notices](NOTICE) for attribution and resource terms.
