from pathlib import Path

import pymupdf

from books_mcp.index import CHUNK_CHARS, chunk_page, update_index
from books_mcp.library import Library, fts_query


def _pdf(path: Path, pages: list[str]) -> None:
    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((72, 72), text)
    doc.save(path)


def test_chunk_page_splits_long_text_with_overlap():
    text = "Sentence number one. " * 200
    chunks = chunk_page(text)
    assert len(chunks) > 1
    assert all(len(c) <= CHUNK_CHARS for c in chunks)
    assert chunk_page("tiny") == []


def test_fts_query_or_joins_plain_words_and_keeps_syntax():
    assert fts_query("strong induction") == '"strong" OR "induction"'
    assert fts_query('"two-phase commit"') == '"two-phase commit"'


def test_index_search_read_and_dedupe(tmp_path: Path):
    books = tmp_path / "books" / "1. semester"
    books.mkdir(parents=True)
    _pdf(books / "Algorithms.pdf", ["Intro page about nothing in particular here.", "Dijkstra shortest path uses a priority queue."])
    (books / "Algorithms - Kopi.pdf").write_bytes((books / "Algorithms.pdf").read_bytes())
    db = tmp_path / "books.db"

    result = update_index(db, tmp_path / "books")
    assert result["ok"] and len(result["indexed"]) == 1 and len(result["duplicates"]) == 1

    lib = Library(db)
    hits = lib.search("dijkstra", semester="1")["hits"]
    assert hits[0]["pdf_page"] == 2 and "**Dijkstra**" in hits[0]["text"]
    assert lib.read_pages("algorithms", 2)["pages"][0]["text"].startswith("Dijkstra")

    (books / "Algorithms.pdf").unlink()
    (books / "Algorithms - Kopi.pdf").unlink()
    assert update_index(db, tmp_path / "books")["removed"] == ["1. semester/Algorithms.pdf"]
    assert lib.list_books()["count"] == 0
