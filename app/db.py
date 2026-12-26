"""SQLite storage: customers (the CRM), messages, webhook de-duplication, posts."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers(
  id INTEGER PRIMARY KEY, channel TEXT NOT NULL, user_id TEXT NOT NULL,
  name TEXT DEFAULT '', phone TEXT DEFAULT '', budget_egp INTEGER DEFAULT 0,
  interest TEXT DEFAULT '', timeline TEXT DEFAULT '', score INTEGER DEFAULT 0,
  stage TEXT DEFAULT 'new', bot_paused INTEGER DEFAULT 0, needs_human INTEGER DEFAULT 0,
  updated_at TEXT, UNIQUE(channel, user_id));
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, direction TEXT NOT NULL,
  text TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS seen(message_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS published(post_id TEXT, platform TEXT, at TEXT,
  PRIMARY KEY(post_id, platform));
CREATE TABLE IF NOT EXISTS errors(
  id INTEGER PRIMARY KEY, channel TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL);
"""
STAGES = ["new", "qualified", "contacted", "viewing", "negotiation", "won", "lost"]


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect():
    con = sqlite3.connect(config.get("DB_PATH", str(config.ROOT / "bot.db")), timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.executescript(SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def first_time(message_id: str) -> bool:
    """Meta can deliver the same webhook more than once."""
    with connect() as c:
        return c.execute("INSERT OR IGNORE INTO seen VALUES (?)", (message_id,)).rowcount == 1


def customer(channel: str, user_id: str) -> dict:
    with connect() as c:
        c.execute("INSERT OR IGNORE INTO customers(channel,user_id,updated_at) VALUES (?,?,?)",
                  (channel, user_id, now()))
        return dict(c.execute("SELECT * FROM customers WHERE channel=? AND user_id=?",
                              (channel, user_id)).fetchone())


def get_customer(cid: int) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT * FROM customers WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None


def update(cid: int, **fields) -> None:
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)  # keys are set by our code, never by users
    with connect() as c:
        c.execute(f"UPDATE customers SET {cols} WHERE id=?", (*fields.values(), cid))


def add_message(cid: int, direction: str, text: str) -> None:
    with connect() as c:
        c.execute("INSERT INTO messages(customer_id,direction,text,created_at) VALUES (?,?,?,?)",
                  (cid, direction, text, now()))
        c.execute("UPDATE customers SET updated_at=? WHERE id=?", (now(), cid))


def history(cid: int, limit: int = 20) -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM messages WHERE customer_id=? ORDER BY id DESC LIMIT ?",
                         (cid, limit)).fetchall()
    return [dict(r) for r in reversed(rows)]


def customers() -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM customers ORDER BY needs_human DESC, score DESC, updated_at DESC")]


def record_error(channel: str, message: str) -> None:
    with connect() as c:
        c.execute("INSERT INTO errors(channel,message,created_at) VALUES (?,?,?)", (channel, message, now()))


def last_error(channel: str) -> dict | None:
    with connect() as c:
        row = c.execute("SELECT message, created_at FROM errors WHERE channel=? ORDER BY id DESC LIMIT 1",
                        (channel,)).fetchone()
        return dict(row) if row else None


def last_message(channel: str) -> dict | None:
    with connect() as c:
        row = c.execute(
            "SELECT m.text, m.created_at FROM messages m JOIN customers c ON c.id = m.customer_id "
            "WHERE c.channel=? AND m.direction='in' ORDER BY m.id DESC LIMIT 1", (channel,)).fetchone()
        return dict(row) if row else None


def whatsapp_sent_this_month() -> int:
    with connect() as c:
        return c.execute(
            "SELECT COUNT(*) FROM messages m JOIN customers c ON c.id=m.customer_id "
            "WHERE c.channel='whatsapp' AND m.direction='out' AND m.created_at >= ?",
            (now()[:7] + "-01",)).fetchone()[0]
