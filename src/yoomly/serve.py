"""The local editor and the hosted HTTP suggestion endpoint."""

import json
import logging
from contextlib import ExitStack
from functools import lru_cache
from http import HTTPStatus
from pathlib import Path
from threading import Lock

from . import Yoomly
from .hosted import DailyCounts, RateLimit

API = "/v1/suggest"
STATIC = Path(__file__).with_name("static")
MAX_BODY = 1024 * 1024
CORS = [
    ("Access-Control-Allow-Origin", "*"),
    ("Access-Control-Expose-Headers", "Retry-After"),
    ("Cache-Control", "no-store"),
]
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; font-src 'self'; img-src 'self'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
)


def _json(body):
    return json.dumps(
        body, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def _respond(start, code, data, content_type, headers=(), *, head=False):
    response_headers = [
        ("Content-Type", content_type),
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
        *headers,
    ]
    if code != 204:
        response_headers.append(("Content-Length", str(len(data))))
    start(f"{code} {HTTPStatus(code).phrase}", response_headers)
    return [] if head or code == 204 else [data]


def _invalid_constant(_value):
    raise ValueError("Invalid JSON number")


class _Object(dict):
    """Keep duplicates distinguishable, especially for ambiguous query fields."""

    def __init__(self, pairs):
        super().__init__()
        self.duplicates = set()
        for key, value in pairs:
            if key in self:
                self.duplicates.add(key)
            self[key] = value


def _parse(environ):
    size = int(environ.get("CONTENT_LENGTH") or 0)
    if size <= 0 or size > MAX_BODY:
        raise ValueError("Invalid body size")
    data = environ["wsgi.input"].read(size).decode("utf-8")
    request = json.loads(
        data, object_pairs_hook=_Object, parse_constant=_invalid_constant
    )
    if not isinstance(request, _Object) or "query" in request.duplicates:
        raise ValueError("Expected one query")
    query = request.get("query")
    if not isinstance(query, str):
        raise ValueError("Expected a string query")
    query.encode("utf-8")  # Reject unpaired JSON surrogates before SQLite binding.
    return request


class Application:
    """One engine and one cache per service process."""

    def __init__(self, engine: Yoomly, counts: DailyCounts | None = None):
        self.counts = counts
        self.limiter = RateLimit() if counts is not None else None
        self._engine_lock = Lock()
        self._engine = engine
        self._cached = lru_cache(maxsize=1024)(self._suggest)
        self._assets = {
            ("/" if path.name == "index.html" else "/static/" + path.name): (
                path.read_bytes(),
                CONTENT_TYPES[path.suffix],
            )
            for path in STATIC.iterdir()
            if path.is_file() and path.suffix in CONTENT_TYPES
        }

    def _suggest(self, query, limit):
        result = self._engine.suggest(query, limit=limit)
        return _json(
            {
                "query": query,
                "visible_count": result.visible_count,
                "candidates": [
                    {"word": c.word, "score": c.score, "source": c.source}
                    for c in result.candidates
                ],
            }
        )

    def _api(self, environ, start):
        method = environ["REQUEST_METHOD"]

        def reply(code, data, extra=()):
            return _respond(
                start,
                code,
                data,
                "application/json; charset=utf-8",
                [*CORS, *extra],
                head=method == "HEAD",
            )

        if method == "OPTIONS":
            return reply(
                204,
                b"",
                [
                    ("Access-Control-Allow-Methods", "POST"),
                    ("Access-Control-Allow-Headers", "Content-Type"),
                    ("Access-Control-Max-Age", "600"),
                ],
            )
        if method != "POST":
            return reply(
                405, _json({"error": "Use POST"}), [("Allow", "POST, OPTIONS")]
            )

        try:
            request = _parse(environ)
        except (ValueError, RecursionError):
            return reply(
                400, _json({"error": "Expected a JSON object with a string query"})
            )

        query = request["query"]
        if self.counts is not None:
            self.counts.record(query)

        limit = request.get("limit", 9)
        if (
            environ.get("CONTENT_TYPE", "").partition(";")[0].strip().lower()
            != "application/json"
            or request.duplicates
            or request.keys() - {"query", "limit"}
            or type(limit) is not int
            or not 1 <= limit <= 50
        ):
            return reply(
                400,
                _json(
                    {
                        "error": "Expected application/json, query and optional integer limit from 1 to 50"
                    }
                ),
            )

        if self.limiter is not None:
            try:
                allowed = self.limiter.allow(environ["REMOTE_ADDR"])
            except ValueError:
                return reply(400, _json({"error": "Invalid client address"}))
            if not allowed:
                return reply(
                    429, _json({"error": "Try again later"}), [("Retry-After", "1")]
                )
        try:
            # Lock before the cache check so concurrent identical queries share one lookup.
            with self._engine_lock:
                data = self._cached(query, limit)
        except Exception:
            logging.getLogger(__name__).error("Suggestion lookup failed")
            return reply(503, _json({"error": "Suggestions unavailable"}))
        return reply(200, data)

    def __call__(self, environ, start_response):
        path = environ["PATH_INFO"]
        if path == API:
            return self._api(environ, start_response)
        head = environ["REQUEST_METHOD"] == "HEAD"
        if path == "/health":
            data, content_type = b'{"ok":true}', "application/json"
        elif path in self._assets:
            data, content_type = self._assets[path]
        else:
            return _respond(start_response, 404, b"Not found", "text/plain", head=head)
        if not head and environ["REQUEST_METHOD"] != "GET":
            return _respond(
                start_response, 405, b"Use GET", "text/plain", [("Allow", "GET, HEAD")]
            )
        return _respond(
            start_response,
            200,
            data,
            content_type,
            [
                ("Content-Security-Policy", CSP),
                ("Cache-Control", "no-cache"),
            ],
            head=head,
        )


def serve(host, port, hosted_db=None, trusted_proxy=None):
    from waitress import serve as run

    options = {}
    if trusted_proxy:
        from .hosted import canonical_ip

        options = {
            "trusted_proxy": canonical_ip(trusted_proxy),
            "trusted_proxy_count": 1,
            "trusted_proxy_headers": {"x-forwarded-for"},
        }
    with ExitStack() as stack:
        counts = DailyCounts(hosted_db) if hosted_db is not None else None
        if counts is not None:
            stack.callback(counts.close)
        engine = stack.enter_context(Yoomly())
        app = Application(engine, counts)
        # Waitress rejects bodies at or above this value.
        run(app, host=host, port=port, max_request_body_size=MAX_BODY + 1, **options)
