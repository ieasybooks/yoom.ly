"""Offline Arabic suggestions and live typing."""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from . import Yoomly


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="yoomly", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("transliterate", "Print the best Arabic spelling"),
        ("suggest", "Print ranked spellings, one per line"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("token", help="One Arabizi word, for example keef")

    web = commands.add_parser("serve", help="Start the editor and suggestion API")
    web.add_argument(
        "--host", default="127.0.0.1", help="Bind address (default 127.0.0.1)"
    )
    web.add_argument("--port", type=int, default=8000)
    web.add_argument(
        "--hosted-db",
        type=Path,
        help="Enable hosted rate limiting and count queries in an existing SQLite file",
    )
    web.add_argument(
        "--trusted-proxy", help="Direct proxy IP trusted for the last forwarded address"
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            from .serve import serve

            if not 1 <= args.port <= 65535:
                parser.error("port must be between 1 and 65535")
            serve(args.host, args.port, args.hosted_db, args.trusted_proxy)
            return 0
        with Yoomly() as engine:
            if args.command == "transliterate":
                best = engine.transliterate(args.token)
                words = (best,) if best is not None else ()
            else:
                words = engine.suggest(args.token).words
            if not words:
                return 1
            sys.stdout.buffer.write(("\n".join(words) + "\n").encode("utf-8"))
            return 0
    except Exception as exc:
        # Exit 1 is reserved for a successful lookup with no result.
        parser.error(str(exc) or type(exc).__name__)
