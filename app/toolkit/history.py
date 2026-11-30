"""History of every file the toolkit has made, stored in a small SQLite database.
('site' holds the website for downloads, or the tool name for everything else.)"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass

from .paths import data_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    title TEXT,
    url TEXT,
    fmt TEXT,
    quality TEXT,
    trim_start REAL,
    trim_end REAL,
    normalized INTEGER,
    path TEXT,
    size INTEGER,
    duration REAL,
    site TEXT
);
"""


@dataclass
class HistoryRow:
    id: int
    ts: float
    title: str
    url: str
    fmt: str
    quality: str
    trim_start: float | None
    trim_end: float | None
    normalized: bool
    path: str
    size: int
    duration: float | None
    site: str


class History:
    def __init__(self) -> None:
        self.db = sqlite3.connect(str(data_dir() / "history.db"), check_same_thread=False)
        self.db.execute(_SCHEMA)
        self.db.commit()

    def add(self, **kw) -> int:
        kw.setdefault("ts", time.time())
        cols = ",".join(kw)
        q = ",".join("?" for _ in kw)
        cur = self.db.execute(f"INSERT INTO history ({cols}) VALUES ({q})", list(kw.values()))
        self.db.commit()
        return cur.lastrowid

    def rows(self, search: str = "") -> list[HistoryRow]:
        sql = ("SELECT id,ts,title,url,fmt,quality,trim_start,trim_end,normalized,path,size,"
               "duration,site FROM history")
        args: list = []
        if search:
            sql += " WHERE title LIKE ? OR url LIKE ? OR site LIKE ? OR path LIKE ?"
            like = f"%{search}%"
            args = [like] * 4
        sql += " ORDER BY ts DESC LIMIT 2000"
        return [HistoryRow(*r[:8], bool(r[8]), *r[9:]) for r in self.db.execute(sql, args)]

    def update_path(self, old: str, new: str, title: str | None = None) -> None:
        if title is None:
            self.db.execute("UPDATE history SET path=? WHERE path=?", (new, old))
        else:
            self.db.execute("UPDATE history SET path=?, title=? WHERE path=?", (new, title, old))
        self.db.commit()

    def recent(self, n: int = 6) -> list[HistoryRow]:
        return self.rows()[:n]

    def delete_paths(self, paths: list[str]) -> None:
        self.db.executemany("DELETE FROM history WHERE path=?", [(p,) for p in paths])
        self.db.commit()

    def delete(self, ids: list[int]) -> None:
        self.db.executemany("DELETE FROM history WHERE id=?", [(i,) for i in ids])
        self.db.commit()

    def clear(self) -> None:
        self.db.execute("DELETE FROM history")
        self.db.commit()
