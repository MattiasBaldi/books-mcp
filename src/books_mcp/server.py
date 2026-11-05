from __future__ import annotations

import os
import threading
import time
from typing import Any

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from .config import load_settings
from .index import update_index
from .library import Library

settings = load_settings()
library = Library(settings.db_path)

mcp = MCPServer(
    "Books",
    instructions=(
        "Full-text search over the user's ITU textbooks (PDF/EPUB, grouped by semester). Search is keyword "
        "based (BM25 with English stemming), not semantic, so you supply the understanding: search with the "
        "technical terms the book itself would use, mostly in English even when the user writes Danish, and "
        "try several phrasings or synonyms when hits are weak. Plain words are OR-ed and ranked; FTS5 syntax "
        'also works ("exact phrase", term*, a AND b, NEAR(a b, 10)). Narrow with book= or semester= once you '
        "know where to look (list_books shows titles and ids). Hits are page-sized excerpts with matches in "
        "**bold**; call read_pages around a good hit before answering from it. Cite title and page, preferring "
        "printed_page when present (pdf_page is the page in the file)."
    ),
)

_reindex_lock = threading.Lock()
_reindex_state: dict[str, Any] = {"running": False, "last_result": None}


def _run(fn) -> dict[str, Any]:
    try:
        return fn()
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


@mcp.tool()
def search_books(query: str, book: str = "", semester: str = "", limit: int = 8) -> dict[str, Any]:
    """Keyword search over all book pages. book: book_id or words from the title/path; semester: e.g. '3'."""
    return _run(lambda: library.search(query, limit=limit, book=book, semester=semester))


@mcp.tool()
def read_pages(book: str, start_page: int, end_page: int = 0) -> dict[str, Any]:
    """Full text of pdf pages start_page..end_page (max 10) from one book (book_id or unique title words)."""
    return _run(lambda: library.read_pages(book, start_page, end_page))


@mcp.tool()
def list_books(semester: str = "", search: str = "") -> dict[str, Any]:
    """List indexed books with book_id, semester and page count, optionally filtered."""
    return _run(lambda: library.list_books(semester=semester, search=search))


@mcp.tool()
def index_status() -> dict[str, Any]:
    """Index size, and whether a reindex is running plus the result of the last one."""
    return _run(lambda: {"ok": True, **library.stats(), **_reindex_state})


def _reindex_worker() -> None:
    try:
        result = update_index(settings.db_path, settings.books_dir)
    except Exception as exc:
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    _reindex_state.update(running=False, last_result={**result, "finished_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    _reindex_lock.release()


@mcp.tool()
def reindex() -> dict[str, Any]:
    """Index new or changed books on the server and drop deleted ones. Runs in the background; poll index_status."""
    if not _reindex_lock.acquire(blocking=False):
        return {"ok": True, "started": False, "message": "A reindex is already running."}
    _reindex_state["running"] = True
    threading.Thread(target=_reindex_worker, daemon=True).start()
    return {"ok": True, "started": True}


def run_stdio() -> None:
    mcp.run()


def run_http() -> None:
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8766"))
    allowed_hosts = [
        value.strip()
        for value in os.environ.get("MCP_ALLOWED_HOSTS", "127.0.0.1:*,localhost:*").split(",")
        if value.strip()
    ]
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=allowed_hosts,
        allowed_origins=[],
    )
    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        streamable_http_path="/mcp",
        json_response=True,
        transport_security=security,
    )
