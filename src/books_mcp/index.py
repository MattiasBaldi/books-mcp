"""Build and update the SQLite full-text index of the books folder.

One row per book, one row per page (for read_pages) and overlapping chunks of each page in an
FTS5 table (for BM25 search). Books are keyed by a prefix of their sha256, so byte-identical
copies under different names are indexed once.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pymupdf

EXTENSIONS = {".pdf", ".epub"}
CHUNK_CHARS = 1500
OVERLAP_CHARS = 200
MIN_CHUNK_CHARS = 40
TEXT_FLAGS = pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_DEHYPHENATE

# MuPDF prints recoverable PDF errors (broken xrefs etc.) to stdout; they are noise here.
pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    semester TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    pages INTEGER NOT NULL,
    text_pages INTEGER NOT NULL,
    indexed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    book_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    label TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (book_id, page)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    book_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunks_book ON chunks(book_id);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


def nfc(text: str) -> str:
    """macOS and Linux may spell 'ø' or 'ö' differently in file names; compare them in NFC."""
    return unicodedata.normalize("NFC", text)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _clean(text: str) -> str:
    lines = (" ".join(line.replace("\x00", " ").split()) for line in text.splitlines())
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def chunk_page(text: str) -> list[str]:
    if len(text) <= CHUNK_CHARS:
        return [text] if len(text) >= MIN_CHUNK_CHARS else []
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + CHUNK_CHARS)
        if end < len(text):
            cut = max(text.rfind("\n\n", start, end), text.rfind(". ", start, end), text.rfind("\n", start, end))
            if cut > start + CHUNK_CHARS // 2:
                end = cut + 1
        piece = text[start:end].strip()
        if len(piece) >= MIN_CHUNK_CHARS:
            chunks.append(piece)
        if end >= len(text):
            break
        start = end - OVERLAP_CHARS
    return chunks


def _scan(books_dir: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for path in sorted(books_dir.rglob("*")):
        rel = path.relative_to(books_dir)
        if path.suffix.lower() in EXTENSIONS and path.is_file() and not any(p.startswith(".") for p in rel.parts):
            found[nfc(rel.as_posix())] = path
    return found


def _delete_book(conn: sqlite3.Connection, book_id: str) -> None:
    conn.execute("DELETE FROM chunks WHERE book_id = ?", (book_id,))
    conn.execute("DELETE FROM pages WHERE book_id = ?", (book_id,))
    conn.execute("DELETE FROM books WHERE id = ?", (book_id,))


def _page_label(page: pymupdf.Page) -> str:
    try:
        return page.get_label() or ""
    except Exception:
        return ""


def _index_book(conn: sqlite3.Connection, book_id: str, rel: str, path: Path) -> tuple[int, int]:
    st = path.stat()
    parts = rel.split("/")
    semester = parts[0] if len(parts) > 1 else ""
    text_pages = 0
    with pymupdf.open(path) as doc:
        page_count = doc.page_count
        conn.execute(
            "INSERT INTO books VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
            (book_id, rel, nfc(path.stem), semester, st.st_size, st.st_mtime, page_count, time.time()),
        )
        for number, page in enumerate(doc, start=1):
            text = _clean(page.get_text("text", flags=TEXT_FLAGS))
            if not text:
                continue
            text_pages += 1
            conn.execute("INSERT INTO pages VALUES (?, ?, ?, ?)", (book_id, number, _page_label(page), text))
            conn.executemany(
                "INSERT INTO chunks(book_id, page, text) VALUES (?, ?, ?)",
                [(book_id, number, chunk) for chunk in chunk_page(text)],
            )
    conn.execute("UPDATE books SET text_pages = ? WHERE id = ?", (text_pages, book_id))
    pymupdf.TOOLS.store_shrink(100)  # keep MuPDF's cache from growing across books on a small server
    return page_count, text_pages


def update_index(db_path: Path, books_dir: Path, log: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """Index new and changed books, drop deleted ones. Unchanged files (same size and mtime) are skipped."""
    if not books_dir.is_dir():
        raise FileNotFoundError(f"Books folder not found: {books_dir}")
    started = time.time()
    conn = connect(db_path)
    try:
        found = _scan(books_dir)
        known = {row["path"]: row for row in conn.execute("SELECT id, path, size, mtime FROM books")}
        removed = sorted(set(known) - set(found))
        for rel in removed:
            _delete_book(conn, known[rel]["id"])
        conn.commit()

        indexed: list[str] = []
        duplicates: list[dict[str, str]] = []
        no_text: list[str] = []
        errors: list[dict[str, str]] = []
        unchanged = 0
        for rel, path in found.items():
            st = path.stat()
            row = known.get(rel)
            if row and row["size"] == st.st_size and abs(row["mtime"] - st.st_mtime) < 1:
                unchanged += 1
                continue
            try:
                book_id = _sha256(path)[:12]
                other = conn.execute("SELECT path FROM books WHERE id = ?", (book_id,)).fetchone()
                if other and other["path"] != rel:
                    # Keep the shorter name of identical copies ("X.pdf" over "X - Kopi.pdf").
                    if len(rel) >= len(other["path"]):
                        duplicates.append({"path": rel, "same_as": other["path"]})
                        continue
                    duplicates.append({"path": other["path"], "same_as": rel})
                    _delete_book(conn, book_id)
                    known.pop(other["path"], None)
                    if other["path"] in indexed:
                        indexed.remove(other["path"])
                if row:
                    _delete_book(conn, row["id"])
                log(f"indexing {rel}")
                pages, text_pages = _index_book(conn, book_id, rel, path)
                conn.commit()
                indexed.append(rel)
                if text_pages < pages * 0.2:
                    no_text.append(rel)
            except Exception as exc:
                conn.rollback()
                errors.append({"path": rel, "error": f"{type(exc).__name__}: {exc}"})
                log(f"failed {rel}: {exc}")

        if indexed or removed:
            conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES ('optimize')")
            conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return {
            "ok": not errors,
            "indexed": indexed,
            "unchanged": unchanged,
            "removed": removed,
            "duplicates": duplicates,
            "little_or_no_text": no_text,
            "errors": errors,
            "seconds": round(time.time() - started, 1),
        }
    finally:
        conn.close()
