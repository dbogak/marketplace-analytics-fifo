"""Подключение к SQLite и инициализация схемы."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = Path(__file__).with_name("schema.sql")
DEFAULT_DB = ROOT / "data" / "expim.db"


def db_path() -> Path:
    return Path(os.environ.get("EXPIM_DB", DEFAULT_DB))


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    # check_same_thread=False: FastAPI открывает соединение в зависимости и выполняет эндпоинт
    # в другом потоке пула; соединение у каждого запроса своё, поэтому это безопасно.
    conn = sqlite3.connect(path or db_path(), isolation_level=None, check_same_thread=False)  # транзакции управляем сами
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))


@contextmanager
def transaction(conn: sqlite3.Connection):
    """Всё или ничего: если пересчёт FIFO упал, данные не меняются."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def rub(kop: int | None) -> float:
    return round((kop or 0) / 100, 2)


def kop(rubles: float | int | str) -> int:
    return int(round(float(rubles) * 100))
