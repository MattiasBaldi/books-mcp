from __future__ import annotations

import argparse
import json
import os
import sys

from .config import load_settings
from .index import update_index
from .library import Library


def _print(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="books-mcp", description="Full-text search over a folder of textbooks.")
    parser.add_argument("--books", help="books folder (env BOOKS_DIR)")
    parser.add_argument("--db", help="index database (env BOOKS_DB)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("index", help="index new/changed books, drop deleted ones")

    search = sub.add_parser("search", help="search from the command line")
    search.add_argument("query")
    search.add_argument("--book", default="")
    search.add_argument("--semester", default="")
    search.add_argument("--limit", type=int, default=5)

    read = sub.add_parser("read", help="print pages of a book")
    read.add_argument("book")
    read.add_argument("start_page", type=int)
    read.add_argument("end_page", type=int, nargs="?", default=0)

    sub.add_parser("books", help="list indexed books")

    serve = sub.add_parser("serve", help="run the MCP server")
    serve.add_argument("--transport", choices=("stdio", "http"), default="stdio")

    args = parser.parse_args(argv)
    settings = load_settings(args.books, args.db)
    library = Library(settings.db_path)

    if args.command == "index":
        result = update_index(settings.db_path, settings.books_dir, log=lambda msg: print(msg, file=sys.stderr, flush=True))
        _print({**result, **library.stats()})
        sys.exit(0 if result["ok"] else 1)
    if args.command == "search":
        _print(library.search(args.query, limit=args.limit, book=args.book, semester=args.semester))
    elif args.command == "read":
        _print(library.read_pages(args.book, args.start_page, args.end_page))
    elif args.command == "books":
        _print(library.list_books())
    elif args.command == "serve":
        # The server module reads its settings from the environment when imported.
        os.environ["BOOKS_DIR"] = str(settings.books_dir)
        os.environ["BOOKS_DB"] = str(settings.db_path)
        from . import server

        server.run_http() if args.transport == "http" else server.run_stdio()


if __name__ == "__main__":
    main()
