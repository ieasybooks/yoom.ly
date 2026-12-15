"""Run in a disposable app container. Only the rehearsal database is queried."""

import json
import socket
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from importlib.metadata import version

expected_version, expected_count, action = sys.argv[1:]
assert version("yoomly") == expected_version
proxy = "kamal-proxy"


def request(path, data=None, host=proxy):
    conn = HTTPConnection(host, 80 if host == proxy else 8000, timeout=5)
    try:
        conn.request(
            "POST" if data else "GET",
            path,
            body=data,
            headers={
                "Host": "yoomly.test",
                "Content-Type": "application/json",
                "X-Forwarded-For": "192.0.2.8",
            },
        )
        res = conn.getresponse()
        return res.status, res.headers, res.read()
    finally:
        conn.close()


def suggest(host):
    status, headers, body = request("/v1/suggest", b'{"query":"keef"}', host)
    if status == 200:
        assert json.loads(body)["candidates"][0]["word"] == "كيف"
    else:
        assert status == 429 and headers["Retry-After"] == "1"
    return status


def verify(total):
    with sqlite3.connect("file:/data/counts.sqlite3?mode=ro", uri=True) as db:
        rows = db.execute(
            "SELECT query, sum(count) FROM counts GROUP BY query"
        ).fetchall()
    assert rows == ([("keef", total)] if total else []), rows
    print(f"Verified {total} synthetic queries")


assert b'id="editor"' in request("/")[2]
assert request("/static/naskh.woff2")[0] == 200
assert request("/v1/suggest", b"x" * 4097)[0] == 413
assert request("/v1/suggest", b"x" * 16385)[0] == 413
total = int(expected_count)
verify(total)
if action == "exercise":
    # A direct request from this container's network address and a proxied
    # one should use the same bucket. Neither may trust a client-supplied IP.
    own = socket.gethostbyname(socket.gethostname())
    assert suggest(proxy) == 200
    time.sleep(0.35)
    assert [suggest(host) for host in (proxy, own, proxy, own)] == [200, 200, 200, 429]
    assert suggest("127.0.0.1") == 200
    verify(total + 6)
elif action == "overlap":
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(suggest, [proxy, "yoomly-writer"] * 4))
    verify(total + 8)
