"""Read side of the index: list books, BM25 search over chunks, read whole pages."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from .index import connect, nfc

MAX_RESULTS = 25
MAX_PAGES = 10
_FTS_SYNTAX = re.compile(r'"|\*|\b(AND|OR|NOT|NEAR)\b')


def fts_query(query: str) -> str:
    """Plain words become an OR query that BM25 ranks; FTS5 syntax (quotes, AND/OR/NOT/NEAR, prefix*) passes through."""
    if _FTS_SYNTAX.search(query):
        return query
    return _plain_query(query)


def _plain_query(query: str) -> str:
    return " OR ".join(f'"{term}"' for term in re.findall(r"\w+", query))


def _fold(text: str) -> str:
    return nfc(text).casefold()


def _book_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "book_id": row["id"],
        "title": row["title"],
        "semester": row["semester"],
        "path": row["path"],
        "pages": row["pages"],
        **({"warning": "little or no extractable text (scanned?)"} if row["text_pages"] < row["pages"] * 0.2 else {}),
    }


class Library:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    def _match_books(self, conn: sqlite3.Connection, book: str = "", semester: str = "") -> list[sqlite3.Row]:
        rows = conn.execute("SELECT * FROM books ORDER BY path").fetchall()
        if semester:
            rows = [r for r in rows if _fold(semester) in _fold(r["semester"])]
        if book:
            exact = [r for r in rows if r["id"] == book.strip()]
            if exact:
                return exact
            words = _fold(book).split()
            rows = [r for r in rows if all(w in _fold(r["path"]) for w in words)]
        return rows

    def list_books(self, semester: str = "", search: str = "") -> dict[str, Any]:
        with closing(connect(self.db_path)) as conn:
            rows = self._match_books(conn, search, semester)
        return {"ok": True, "count": len(rows), "books": [_book_dict(r) for r in rows]}

    def search(self, query: str, limit: int = 8, book: str = "", semester: str = "") -> dict[str, Any]:
        limit = max(1, min(int(limit), MAX_RESULTS))
        if not re.search(r"\w", query):
            return {"ok": False, "error": "Empty query."}
        with closing(connect(self.db_path)) as conn:
            book_ids: list[str] = []
            if book or semester:
                book_ids = [r["id"] for r in self._match_books(conn, book, semester)]
                if not book_ids:
                    return {"ok": False, "error": f"No book matches book={book!r} semester={semester!r}; see list_books."}
            sql = """
                SELECT c.book_id, c.page, b.title, b.semester, p.label,
                       bm25(chunks_fts) AS score, highlight(chunks_fts, 0, '**', '**') AS text
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                JOIN books b ON b.id = c.book_id
                LEFT JOIN pages p ON p.book_id = c.book_id AND p.page = c.page
                WHERE chunks_fts MATCH ?
            """
            if book_ids:
                sql += f" AND c.book_id IN ({','.join('?' * len(book_ids))})"
            sql += " ORDER BY score LIMIT ?"
            # Overlapping chunks of one page tend to rank together; fetch extra and keep the best per page.
            fetch = limit * 4
            fts = fts_query(query)
            try:
                rows = conn.execute(sql, (fts, *book_ids, fetch)).fetchall()
            except sqlite3.OperationalError:
                fts = _plain_query(query)
                rows = conn.execute(sql, (fts, *book_ids, fetch)).fetchall()

        hits: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()
        for r in rows:
            if (r["book_id"], r["page"]) in seen:
                continue
            seen.add((r["book_id"], r["page"]))
            hits.append({
                "book_id": r["book_id"],
                "title": r["title"],
                "semester": r["semester"],
                "pdf_page": r["page"],
                **({"printed_page": r["label"]} if r["label"] else {}),
                "score": round(-r["score"], 2),
                "text": r["text"],
            })
            if len(hits) == limit:
                break
        return {"ok": True, "query": fts, "count": len(hits), "hits": hits}

    def read_pages(self, book: str, start_page: int, end_page: int = 0) -> dict[str, Any]:
        start = max(1, int(start_page))
        end = max(start, int(end_page or start))
        end = min(end, start + MAX_PAGES - 1)
        with closing(connect(self.db_path)) as conn:
            matches = self._match_books(conn, book)
            if len(matches) != 1:
                return {
                    "ok": False,
                    "error": "No book matches." if not matches else "Several books match; pass a book_id.",
                    "candidates": [_book_dict(r) for r in matches[:10]],
                }
            b = matches[0]
            rows = conn.execute(
                "SELECT page, label, text FROM pages WHERE book_id = ? AND page BETWEEN ? AND ? ORDER BY page",
                (b["id"], start, end),
            ).fetchall()
        return {
            "ok": True,
            "book_id": b["id"],
            "title": b["title"],
            "total_pages": b["pages"],
            "pages": [
                {"pdf_page": r["page"], **({"printed_page": r["label"]} if r["label"] else {}), "text": r["text"]}
                for r in rows
            ],
            **({"note": f"At most {MAX_PAGES} pages per call."} if int(end_page or start) > end else {}),
        }

    def stats(self) -> dict[str, Any]:
        with closing(connect(self.db_path)) as conn:
            books, pages = conn.execute("SELECT count(*), coalesce(sum(pages), 0) FROM books").fetchone()
            chunks = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        size = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {"books": books, "pages": pages, "chunks": chunks, "db_mb": round(size / 1e6, 1)}
