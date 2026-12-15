"""Command line interface for single-token lookups."""

import argparse
import sys
from collections.abc import Sequence
from sqlite3 import Error as DatabaseError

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

    args = parser.parse_args(argv)
    try:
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
    except (OSError, DatabaseError, RuntimeError, ValueError, ImportError) as exc:
        parser.error(str(exc))
