"""SQLite 연결 관리.

쓰기 연결은 시드 생성에만 쓰고, 조회는 모두 읽기 전용 연결(mode=ro)로 합니다.
MCP 도구가 실수로든 의도로든 데이터를 바꿀 수 없게 하기 위해서입니다.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "data" / "rental.db"
SCHEMA = Path(__file__).resolve().parent / "schema.sql"


def db_path() -> Path:
    return Path(os.environ.get("RENTAL_DB", DEFAULT_DB))


def connect_rw(path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def connect_ro(path: Path | None = None) -> sqlite3.Connection:
    p = Path(path or db_path())
    if not p.exists():
        raise FileNotFoundError(f"DB가 없습니다: {p}  먼저 `python -m rentalops.seed`를 실행하세요.")
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
