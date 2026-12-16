"""Test the same WSGI entry point used by the CLI and deployment."""

import io
import json
import shutil
import socket
import sqlite3
import struct
import subprocess
import sysconfig
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from yoomly import Yoomly
from yoomly.hosted import DailyCounts, RateLimit
from yoomly.serve import API, Application


def call(
    app,
    value=None,
    *,
    method="POST",
    path=API,
    ip="127.0.0.1",
    mime="application/json",
    **fields,
):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    env = {
        "REQUEST_METHOD": method,
        "CONTENT_TYPE": mime,
        "CONTENT_LENGTH": str(len(raw)),
        "wsgi.input": io.BytesIO(raw),
        "PATH_INFO": path,
        "REMOTE_ADDR": ip,
        **fields,
    }
    response = []
    data = b"".join(
        app(
            env,
            lambda status, headers: response.extend(
                [int(status.split()[0]), dict(headers)]
            ),
        )
    )
    code, headers = response
    if data and headers["Content-Type"].startswith("application/json"):
        data = json.loads(data)
    return code, headers, data


@pytest.fixture(scope="module")
def local():
    with Yoomly() as engine:
        yield Application(engine)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "counts.sqlite3"


@pytest.fixture
def hosted(local, db):
    with closing(DailyCounts(db)) as counts:
        app = Application(local._engine, counts)
        app.limiter = RateLimit(lambda: 0)
        yield app


def records(path):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(
            "SELECT date, query, count FROM counts ORDER BY date,query"
        ).fetchall()


@pytest.mark.parametrize("limit", [1, 9, 50])
def test_api_parity(local, limit):
    for query, leader in [
        ("mar7aba", "مرحبا"),
        ("keef", "كيف"),
        ("7alak", "حالك"),
        ("biddi", "بدي"),
        ("ms2ool", "مسؤول"),
        ("nroo7", "نروح"),
        ("walkitab", "والكتاب"),
        ("inshallah", "إن شاء الله"),
        ("baddi", "بدي"),
        ("bitroo7", "بتروح"),
        ("3oloom", "علوم"),
        ("maktaba", "مكتبة"),
        ("kitab", "كتاب"),
        ("alkitab", "الكتاب"),
    ]:
        for text in [query, query.upper(), query.title()]:
            code, headers, body = call(local, {"query": text, "limit": limit})
            expected = local._engine.suggest(text, limit=limit)
            assert code == 200
            assert body == {
                "query": text,
                "visible_count": expected.visible_count,
                "candidates": [
                    {"word": c.word, "score": c.score, "source": c.source}
                    for c in expected.candidates
                ],
            }
            assert body["candidates"][0]["word"] == leader
            assert headers["Access-Control-Allow-Origin"] == "*"
            assert "Access-Control-Allow-Credentials" not in headers
    assert len(call(local, {"query": "keef"})[2]["candidates"]) == 9


@pytest.mark.parametrize(
    "value", ["", "   ", "two words", "a-b", "a" * 22, "eid2020", "\U0001f319"]
)
def test_misses(local, value):
    code, _, body = call(local, {"query": value})
    assert code == 200
    assert body == {"query": value, "visible_count": 0, "candidates": []}


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"{",
        b"\xff",
        b'{"query": "x","query":"z"}',
        b'{"query": "\\ud800"}',
        b'{"query":"hi","limit":NaN}',
        b'{"query":"hi","limit":9,"limit":8}',
        {},
        [],
        None,
        {"query": False},
        {"query": None},
        {"query": 123},
        {"query": "a", "score_delta": 0},
        *[{"query": "a", "limit": n} for n in (0, -1, 51, 1.0, "1", True, None, {})],
    ],
)
def test_bad_request(local, bad):
    code, headers, _ = call(local, bad)
    assert code == 400 and headers["Access-Control-Allow-Origin"] == "*"


def test_request_bound_before_counts_and_cache(hosted, db):
    # Count bytes in the whole UTF-8 request, independently of token normalization.
    raw = b'{"query":"' + b"a" * 4084 + b'"}'
    assert len(raw) == 4096
    for large in [raw + b" ", raw.replace(b"a", "ع".encode()), b"x" * 1048576]:
        code, headers, _ = call(hosted, large)
        assert code == 413 and headers["Access-Control-Allow-Origin"] == "*"
    assert records(db) == []
    assert hosted._cached.cache_info().currsize == 0
    code, _, body = call(hosted, raw)
    assert code == 200 and body["candidates"] == [] and body["visible_count"] == 0
    assert body["query"] == "a" * 4084
    assert len(records(db)) == 1


def test_routes(local):
    assert call(local, {"query": "keef"}, mime="text/plain")[0] == 400
    assert call(local, method="GET", path="/api")[0] == 404
    assert call(local, method="GET")[0] == 405
    assert call(local, method="POST", path="/")[0] == 405
    assert call(local, method="GET", path="/health")[2] == {"ok": True}
    assert call(local, method="HEAD", path="/")[2] == b""
    assert call(local, method="GET", path="/counts")[0] == 404
    code, headers, body = call(local, method="GET", path="/")
    assert code == 200 and b'id="editor"' in body
    assert "font-src 'self'" in headers["Content-Security-Policy"]
    for path in ("/static/editor.js", "/static/editor.css"):
        assert call(local, method="GET", path=path)[0] == 200


def test_link_preview_and_app_assets(local):
    def get(path, mime):
        code, headers, data = call(local, method="GET", path=path)
        assert code == 200 and headers["Content-Type"].split(";")[0] == mime
        assert call(local, method="HEAD", path=path) == (200, headers, b"")
        return data

    def png(path, width, height):
        data = get(path, "image/png")
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        assert struct.unpack(">II", data[16:24]) == (width, height)

    html = get("/", "text/html").decode()
    assert 'property="og:url" content="https://yoom.ly/"' in html
    assert 'property="og:image" content="https://yoom.ly/static/og.png"' in html
    assert 'name="twitter:card" content="summary_large_image"' in html
    assert 'name="twitter:image" content="https://yoom.ly/static/og.png"' in html
    assert 'rel="manifest" href="/manifest.webmanifest"' in html
    assert 'href="/static/apple-touch-icon.png"' in html
    png("/static/og.png", 1200, 630)
    png("/static/apple-touch-icon.png", 180, 180)
    manifest = json.loads(get("/manifest.webmanifest", "application/manifest+json"))
    assert manifest["scope"] == manifest["start_url"] == manifest["id"] == "/"
    assert manifest["display"] == "standalone"
    assert manifest["lang"] == "ar" and manifest["dir"] == "rtl"
    assert {(i["sizes"], i["purpose"]) for i in manifest["icons"]} >= {
        ("192x192", "any"),
        ("512x512", "any"),
        ("512x512", "maskable"),
    }
    for icon in manifest["icons"]:
        assert icon["type"] == "image/png"
        png(icon["src"], *map(int, icon["sizes"].split("x")))


def test_offline_cache_follows_editor_files(local, tmp_path, monkeypatch):
    from yoomly import serve

    csp = call(local, method="GET", path="/")[1]["Content-Security-Policy"]
    assert "worker-src 'self'" in csp and "manifest-src 'self'" in csp
    assert call(local, method="GET", path="/health")[1]["Cache-Control"] == "no-store"
    code, headers, worker = call(local, method="GET", path="/sw.js")
    assert code == 200 and headers["Content-Type"].startswith("text/javascript")
    assert headers["Cache-Control"] == "no-cache"
    config = json.loads(
        worker.splitlines()[0].removeprefix(b"const shell = ").removesuffix(b";")
    )
    urls = set(config["urls"])
    assert {
        "/",
        "/manifest.webmanifest",
        "/static/editor.js",
        "/static/editor.css",
    } <= urls
    assert urls.isdisjoint({"/sw.js", "/static/og.png", "/health", API})
    assert all(call(local, method="GET", path=path)[0] == 200 for path in urls)

    shutil.copytree(serve.STATIC, tmp_path / "assets")
    monkeypatch.setattr(serve, "STATIC", tmp_path / "assets")
    assert serve._load_assets()["/sw.js"][0] == worker
    (serve.STATIC / "editor.css").write_text("/* changed */")
    assert serve._load_assets()["/sw.js"][0] != worker


def test_burst_and_refill_and_expiry():
    now = 0
    limit = RateLimit(lambda: now)
    for addr in ["::1", "0:0:0:0:0:0:0:1", "::1"]:
        assert limit.allow(addr)
    assert not limit.allow("::1")
    assert limit.allow("192.0.2.1")
    now = 99_999_999
    assert not limit.allow("::1")
    now += 1
    assert limit.allow("::1")
    assert not limit.allow("::1")
    now += 1_000_000_000
    assert [limit.allow("::1") for _ in range(4)] == [True, True, True, False]
    assert len(limit._clients) == 1


def test_hosted_counts_before_cache_and_throttle(hosted, db):
    code, headers, data = call(hosted, method="OPTIONS")
    assert (
        code == 204
        and data == b""
        and headers["Access-Control-Allow-Methods"] == "POST"
    )
    assert headers["Access-Control-Allow-Headers"] == "Content-Type"
    assert records(db) == []
    for _ in range(3):
        assert call(hosted, {"query": "keef"})[0] == 200
    code, headers, _ = call(hosted, {"query": "keef"}, ip="::ffff:127.0.0.1")
    assert code == 429 and headers["Retry-After"] == "1"
    assert headers["Access-Control-Allow-Origin"] == "*"
    assert "Retry-After" in headers["Access-Control-Expose-Headers"]
    assert call(hosted, {"query": "keef", "limit": 1}, ip="192.0.2.1")[0] == 200
    assert call(hosted, {"query": "KEEF"}, ip="192.0.2.1")[0] == 200
    assert call(hosted, {"query": "two words"}, ip="192.0.2.1")[0] == 200
    assert call(hosted, {"query": "keef", "limit": 0})[0] == 400
    assert call(hosted, {"query": 3})[0] == 400
    assert [(q, c) for _, q, c in records(db)] == [
        ("KEEF", 1),
        ("keef", 6),
        ("two words", 1),
    ]
    info = hosted._cached.cache_info()
    assert (info.maxsize, info.hits, info.misses) == (1024, 2, 4)


def test_proxy_forwards_only_last_address_from_trusted_hop(hosted):
    app = Application(hosted._engine, hosted.counts, trusted_proxy="192.0.2.5")
    app.limiter = RateLimit(lambda: 0)

    def lookup(peer, client):
        return call(app, {"query": "keef"}, ip=peer, HTTP_X_FORWARDED_FOR=client)[0]

    for i in range(3):
        assert lookup("192.0.2.5", f"192.0.2.{i}, 192.0.2.44") == 200
    assert lookup("192.0.2.5", "192.0.2.44") == 429
    assert lookup("192.0.2.5", "192.0.2.45") == 200
    assert lookup("192.0.2.44", "192.0.2.45") == 429
    assert lookup("192.0.2.5", "::ffff:192.0.2.44") == 429
    assert lookup("192.0.2.5", "192.0.2.44:54321") == 429
    assert lookup("192.0.2.5", "not-an-address") == 400
    assert lookup("192.0.2.5", "2001:db8::2") == 200
    assert lookup("192.0.2.5", "[2001:db8::2]:443") == 200
    assert lookup("192.0.2.5", "[2001:0db8::2]") == 200
    assert lookup("192.0.2.5", "2001:db8::2") == 429


def test_no_proxy_ignores_forwarded_addresses(hosted):
    for i in range(4):
        code, _, _ = call(
            hosted, {"query": "keef"}, HTTP_X_FORWARDED_FOR=f"192.0.2.{i}"
        )
        assert code == (200 if i < 3 else 429)


def test_recreated_proxy_must_match_service_discovery(hosted, monkeypatch):
    proxy = "192.0.2.1"
    monkeypatch.setattr("yoomly.serve.socket.gethostbyname", lambda name: proxy)
    app = Application(hosted._engine, hosted.counts, proxy_hostname="kamal-proxy")
    app.limiter = RateLimit(lambda: 0)

    def lookup(peer, client):
        return call(app, {"query": "keef"}, ip=peer, HTTP_X_FORWARDED_FOR=client)[0]

    for _ in range(3):
        assert lookup(proxy, "192.0.2.99") == 200
    proxy = "192.0.2.2"
    assert lookup("192.0.2.1", "192.0.2.99") == 200
    assert lookup(proxy, "192.0.2.99") == 429
    assert lookup(proxy, "192.0.2.98") == 200

    def unavailable(name):
        raise socket.gaierror

    monkeypatch.setattr("yoomly.serve.socket.gethostbyname", unavailable)
    assert lookup(proxy, "192.0.2.98") == 503


def test_first_start_creates_private_database_and_reuses_it(db):
    assert not db.exists()
    with closing(DailyCounts(db, today=lambda: "2026-11-30")) as counts:
        assert db.stat().st_mode & 0o077 == 0
        assert records(db) == []
        counts.record("keef")
    with closing(DailyCounts(db, today=lambda: "2026-11-30")) as counts:
        counts.record("keef")
    assert records(db) == [("2026-11-30", "keef", 2)]


def test_concurrent_counts_on_cutover_and_restart(db):
    day = "2026-11-30"

    def open_db():
        return DailyCounts(db, today=lambda: day)

    with closing(open_db()) as old, closing(open_db()) as new:
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: (old if i % 2 else new).record("biddi"), range(64)))
        day = "2026-12-01"
        old.record("biddi")
    with closing(open_db()) as restarted:
        restarted.record("biddi")
        for token in ("A", "a", "أ", "أ", "x\x00y", "x\x00z", ""):
            restarted.record(token)
    rows = records(db)
    assert len(rows) == 9
    assert rows[0] == ("2026-11-30", "biddi", 64)
    assert (day, "biddi", 2) in rows
    with closing(sqlite3.connect(db)) as conn:
        assert [r[1] for r in conn.execute("PRAGMA table_info(counts)")] == [
            "date",
            "query",
            "count",
        ]
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("SELECT rowid FROM counts")


def test_startup_requires_a_real_write_on_existing_storage(db, monkeypatch):
    with closing(DailyCounts(db, today=lambda: "2026-11-30")) as counts:
        counts.record("")
    expected = [("2026-11-30", "", 1)]
    assert records(db) == expected

    # Reproduce SQLite's read-only fallback even when tests run as root.
    connect = sqlite3.connect
    with monkeypatch.context() as patch:
        patch.setattr(
            sqlite3,
            "connect",
            lambda path, **kwargs: connect(
                path.replace("mode=rw", "mode=ro"), **kwargs
            ),
        )
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            with closing(DailyCounts(db)):
                pass

    with closing(DailyCounts(db)):
        assert records(db) == expected
    assert records(db) == expected


def test_missing_storage_directory_is_not_created(tmp_path):
    directory = tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        DailyCounts(directory / "counts.sqlite3")
    assert not directory.exists()


def test_count_failure(hosted, caplog):
    hosted.counts.close()
    assert call(hosted, {"query": "private-example"})[0] == 200
    assert "write failed" in caplog.text
    assert "private-example" not in caplog.text and "127.0.0.1" not in caplog.text


def test_blocked_writer_keeps_serving_and_recovers(hosted, db, caplog):
    with closing(sqlite3.connect(db)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert call(hosted, {"query": "keef"})[0] == 200
        assert "write failed" in caplog.text and "keef" not in caplog.text
        other.rollback()
    assert call(hosted, {"query": "keef"})[0] == 200
    assert [row[1:] for row in records(db)] == [("keef", 1)]


def test_shared_computation_and_errors_are_not_cached(local, caplog):
    engine = Mock()
    engine.suggest.side_effect = RuntimeError("private")
    app = Application(engine)
    assert call(app, {"query": "private"})[0] == 503
    assert "private" not in caplog.text
    engine.suggest.side_effect = local._engine.suggest
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: call(app, {"query": "private"}), range(8)))
    assert all(code == 200 for code, _, _ in answers)
    assert engine.suggest.call_count == 2


def test_cli_rejects_bad_port_or_missing_volume(tmp_path):
    cli = Path(sysconfig.get_path("scripts")) / "yoomly"
    missing = tmp_path / "missing" / "counts.sqlite3"
    for option in (["--port", "80000"], ["--hosted-db", str(missing)]):
        result = subprocess.run(
            [cli, "serve", *option], capture_output=True, timeout=10
        )
        assert result.returncode == 2 and not result.stdout
