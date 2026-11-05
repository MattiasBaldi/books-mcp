from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    books_dir: Path
    db_path: Path


def load_settings(books_dir: str | None = None, db_path: str | None = None) -> Settings:
    return Settings(
        books_dir=Path(books_dir or os.environ.get("BOOKS_DIR", "data/books")).expanduser(),
        db_path=Path(db_path or os.environ.get("BOOKS_DB", "data/index/books.db")).expanduser(),
    )
