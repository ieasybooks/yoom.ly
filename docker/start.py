"""Start only behind Kamal Proxy with a separately mounted count database."""

from pathlib import Path

from yoomly.serve import serve

if not any(
    line.split()[4] == "/data"
    for line in Path("/proc/self/mountinfo").read_text().splitlines()
):
    raise SystemExit("Mount the persistent count directory at /data")

serve("0.0.0.0", 8000, Path("/data/counts.sqlite3"), proxy_hostname="kamal-proxy")
