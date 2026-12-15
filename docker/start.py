"""Prepare the Kamal bind mount before starting the unprivileged service."""

import os
from pathlib import Path

DATA = Path("/data")
SERVICE_ID = 10001


def main():
    if not any(
        line.split()[4] == str(DATA)
        for line in Path("/proc/self/mountinfo").read_text().splitlines()
    ):
        raise SystemExit("Mount the persistent count directory at /data")

    # Docker creates a missing bind directory as root. Only prepare an empty
    # mount. Never change ownership or permissions on an existing database.
    empty = not any(DATA.iterdir())
    if os.geteuid() == 0:
        if empty:
            DATA.chmod(0o700)
            os.chown(DATA, SERVICE_ID, SERVICE_ID)
        os.setgroups([])
        os.setgid(SERVICE_ID)
        os.setuid(SERVICE_ID)

    database = DATA / "counts.sqlite3"
    if not empty and not database.is_file():
        raise SystemExit("Missing counts.sqlite3 in a nonempty data directory")

    from yoomly.serve import serve

    serve("0.0.0.0", 8000, database, proxy_hostname="kamal-proxy")


if __name__ == "__main__":
    main()
