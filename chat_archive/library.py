from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

from .importer import Chat, ImportResult, Message


SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    date TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chats_by_date ON chats(date DESC, id);
CREATE INDEX IF NOT EXISTS chats_by_source ON chats(source, date DESC, id);
CREATE TABLE IF NOT EXISTS messages (
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    id TEXT NOT NULL,
    position INTEGER NOT NULL,
    role TEXT NOT NULL,
    body TEXT NOT NULL,
    date TEXT NOT NULL,
    parent TEXT NOT NULL,
    alternate INTEGER NOT NULL,
    files TEXT NOT NULL,
    search TEXT NOT NULL,
    PRIMARY KEY (chat_id, id)
);
CREATE INDEX IF NOT EXISTS messages_by_position ON messages(chat_id, position);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
PAGE_SIZE = 40
DATABASE_FILENAME = "archive.sqlite3"


class Library:
    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = folder / DATABASE_FILENAME
        descriptor = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(descriptor)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def messages(db, chat_id: str) -> list[Message]:
        rows = db.execute("SELECT * FROM messages WHERE chat_id=? ORDER BY position", (chat_id,))
        return [Message(row["id"], row["role"], row["body"], row["date"], row["parent"],
                        bool(row["alternate"]), tuple(json.loads(row["files"]))) for row in rows]

    def import_result(self, parsed: ImportResult) -> dict:
        counts = dict(added=0, updated=0, unchanged=0, skipped=parsed.skipped, files=parsed.files,
                      warnings=parsed.warnings)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for chat in parsed.chats:
                row = db.execute("SELECT * FROM chats WHERE id=?", (chat.id,)).fetchone()
                old = self.messages(db, chat.id) if row else []
                title, date, messages = merge_chat(row, old, chat)
                if row and (row["title"], row["date"], old) == (title, date, messages):
                    counts["unchanged"] += 1
                    continue
                db.execute("""INSERT INTO chats(id, source, title, date) VALUES(?,?,?,?)
                              ON CONFLICT(id) DO UPDATE SET title=excluded.title, date=excluded.date""",
                           (chat.id, chat.source, title, date))
                db.execute("DELETE FROM messages WHERE chat_id=?", (chat.id,))
                db.executemany(
                    "INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ((chat.id, msg.id, index, msg.role, msg.text, msg.date, msg.parent, msg.alternate,
                      json.dumps(msg.files, ensure_ascii=False), "\n".join((msg.text, *msg.files)).casefold())
                     for index, msg in enumerate(messages)),
                )
                counts["updated" if row else "added"] += 1
        return counts

    def listing(self, query: str, source: str, offset: int) -> dict:
        with self.connect() as db:
            db.execute("BEGIN")
            totals = {row["source"]: row["n"] for row in
                      db.execute("SELECT source, count(*) AS n FROM chats GROUP BY source")}
            where = []
            params = []
            if source != "all":
                where.append("c.source=?")
                params.append(source)
            if query:
                where.append("""(instr(fold(c.title), ?) > 0 OR EXISTS (
                  SELECT 1 FROM messages AS m WHERE m.chat_id=c.id AND instr(m.search, ?) > 0
                ))""")
                params.extend([query.casefold()] * 2)
                db.create_function("fold", 1, str.casefold, deterministic=True)
            clause = " WHERE " + " AND ".join(where) if where else ""
            total = db.execute(f"SELECT count(*) FROM chats c{clause}", params).fetchone()[0]
            rows = db.execute(
                f"""SELECT c.*,
                      (SELECT count(*) FROM messages WHERE chat_id=c.id) AS message_count,
                      (SELECT substr(body,1,180) FROM messages WHERE chat_id=c.id
                         AND body != '' ORDER BY
                         CASE WHEN instr(search, ?) > 0 THEN 0 ELSE 1 END, position LIMIT 1) AS preview
                    FROM chats c{clause} ORDER BY date DESC, id LIMIT ? OFFSET ?""",
                [query.casefold(), *params, PAGE_SIZE, offset],
            )
            return dict(items=[dict(row) for row in rows], total=total, totals=totals,
                        next=offset + PAGE_SIZE if offset + PAGE_SIZE < total else None)

    def chat(self, chat_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone()
            if row is None:
                return None
            return dict(row) | {"messages": [asdict(msg) for msg in self.messages(db, chat_id)]}

    def memory(self) -> str:
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key='memory'").fetchone()
            return row[0] if row else ""

    def save_memory(self, value: str) -> None:
        with self.connect() as db:
            db.execute("""INSERT INTO settings VALUES('memory', ?)
                          ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (value,))

    def user_messages(self, source: str):
        with self.connect() as db:
            for row in db.execute(
                """SELECT c.id, c.source, c.title, c.date AS chat_date, m.date, m.body
                   FROM chats c JOIN messages m ON m.chat_id=c.id
                   WHERE m.role='user' AND m.alternate=0 AND (?='all' OR c.source=?)
                   ORDER BY c.date DESC, c.id, m.position DESC""",
                (source, source),
            ):
                yield row

    def archive(self, source: str):
        with self.connect() as db:
            db.execute("BEGIN")
            for row in db.execute(
                "SELECT * FROM chats WHERE (?='all' OR source=?) ORDER BY date DESC, id", (source, source)
            ):
                yield Chat(row["id"], row["source"], row["title"], row["date"], self.messages(db, row["id"]))


def merge_chat(row, old: list[Message], chat: Chat) -> tuple[str, str, list[Message]]:
    if row is None:
        return chat.title, chat.date, list({msg.id: msg for msg in chat.messages}.values())
    newer = chat.date >= row["date"]
    title = chat.title if newer else row["title"]
    preferred, fallback = (chat.messages, old) if newer else (old, chat.messages)
    combined = {msg.id: msg for msg in preferred}
    for msg in fallback:
        if msg.id not in combined:
            is_branch = msg.alternate or chat.source in ("chatgpt", "deepseek", "grok")
            combined[msg.id] = replace(msg, alternate=is_branch)
    messages = list(combined.values())
    if chat.source == "gemini":
        messages.sort(key=lambda msg: (msg.date, msg.id.rsplit("-", 1)[0], msg.role != "user"))
        messages = [replace(msg, parent=messages[index - 1].id if index else "")
                    for index, msg in enumerate(messages)]
        if messages:
            first = next((msg.text.strip() for msg in messages if msg.role == "user" and msg.text.strip()), "")
            title = first.splitlines()[0][:240] if first else title
    return title, max(chat.date, row["date"]), messages
