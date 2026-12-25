"""SQLite storage layer for Santa's Post Office.

Tables
------
letters        one row per letter / phone-call request
call_messages  conversation transcript for real-time Santa phone calls

All timestamps are stored as UTC ISO-8601 strings ("YYYY-MM-DDTHH:MM:SSZ")
so they compare correctly both in SQL and Python.
"""
from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

DEFAULT_DAY_TIMEZONE = "Asia/Seoul"


def day_timezone():
    """Timezone whose midnight resets the daily "1 call per day" limit.

    Defaults to Asia/Seoul (KST) as specified in the original brief; set
    DAY_RESET_TIMEZONE (e.g. "America/New_York" or "UTC") to change it.
    """
    name = (os.environ.get("DAY_RESET_TIMEZONE") or DEFAULT_DAY_TIMEZONE).strip()
    try:
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


DEFAULT_JOURNAL_MODE = "DELETE"
_VALID_JOURNAL_MODES = ("DELETE", "TRUNCATE", "PERSIST", "MEMORY", "WAL", "OFF")


def journal_mode() -> str:
    """SQLite journal mode applied when the database is initialised.

    Defaults to ``DELETE`` so SQLite does not create mmap-backed ``-shm`` /
    ``-wal`` files, which fail with ``disk I/O error`` on container overlay
    filesystems such as Render's. Override with SQLITE_JOURNAL_MODE if needed.
    """
    name = (os.environ.get("SQLITE_JOURNAL_MODE") or DEFAULT_JOURNAL_MODE).strip().upper()
    if name not in _VALID_JOURNAL_MODES:
        return DEFAULT_JOURNAL_MODE
    return name


class DailyCallLimitError(Exception):
    """Raised when a phone number already used its one Santa call for today."""


DAILY_CALL_LIMIT_MESSAGE = (
    "Santa is extra busy getting gifts ready—only 1 phone call per day is available! "
    "Please try again tomorrow, or choose a letter reply instead."
)


class PhoneValidationError(ValueError):
    """Raised when a phone number cannot be normalised."""


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(dt: datetime) -> str:
    """Format an aware datetime as UTC ISO-8601 with a trailing Z."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def from_iso(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def kst_day_bounds_utc(now: datetime) -> tuple[str, str]:
    """Return [start, end) of the current calendar day in the reset timezone, as UTC ISO."""
    local = now.astimezone(day_timezone())
    start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    return to_iso(start_local), to_iso(end_local)


def kst_day_label(now: datetime) -> str:
    return now.astimezone(day_timezone()).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# Phone number helpers
# ---------------------------------------------------------------------------

def normalize_phone(raw) -> tuple[str, str]:
    """Normalise a user-entered phone number.

    Returns ``(key, e164)`` where ``key`` is the digits-only international
    number (used as the database lookup key and for the daily call limit) and
    ``e164`` is ``+<key>`` for Twilio.

    Accepted formats:
      * Korean mobile numbers: 010-1234-5678, +82 10-1234-5678, 011-123-4567
      * US / North American: (555) 010-1234, 555-010-1234, 1-555-010-1234
      * Any international number written with a leading ``+`` (8-15 digits)
    """
    if raw is None:
        raise PhoneValidationError("Please enter a phone number.")
    text = str(raw).strip()
    if not text:
        raise PhoneValidationError("Please enter a phone number.")

    has_plus = text.startswith("+")
    digits = re.sub(r"\D", "", text)

    if has_plus:
        if not (8 <= len(digits) <= 15):
            raise PhoneValidationError("Please enter a valid phone number.")
        if digits.startswith("82") and len(digits) in (12, 13):
            # +82 10-1234-5678 -> key 821012345678 (keep as-is, valid E.164)
            pass
        return digits, "+" + digits

    # Korean mobile written locally (010-1234-5678)
    if re.fullmatch(r"01[016789]\d{7,8}", digits):
        return "82" + digits[1:], "+82" + digits[1:]

    # North American (default country code +1)
    if len(digits) == 10:
        return "1" + digits, "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return digits, "+" + digits

    raise PhoneValidationError(
        "Please enter a valid phone number (for example, 555-010-1234 or +1 555 010 1234)."
    )


def mask_phone(key: str) -> str:
    """Return a privacy-friendly masked version of a normalised phone key."""
    if len(key) <= 4:
        return "••• " + key
    return "••• ••• " + key[-4:]


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS letters (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    child_name    TEXT    NOT NULL,
    age           TEXT,
    phone         TEXT    NOT NULL,
    phone_e164    TEXT    NOT NULL,
    letter_text   TEXT    NOT NULL,
    delivery_type TEXT    NOT NULL CHECK (delivery_type IN ('letter', 'call')),
    status        TEXT    NOT NULL DEFAULT 'scheduled'
                          CHECK (status IN ('scheduled', 'delivered', 'completed')),
    scheduled_at  TEXT    NOT NULL,
    delivered_at  TEXT,
    reply_text    TEXT,
    call_token    TEXT    UNIQUE,
    call_sid      TEXT,
    call_error    TEXT,
    demo          INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_letters_phone ON letters(phone);
CREATE INDEX IF NOT EXISTS idx_letters_phone_created ON letters(phone, created_at);
CREATE INDEX IF NOT EXISTS idx_letters_due ON letters(status, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_letters_token ON letters(call_token);

CREATE TABLE IF NOT EXISTS call_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    letter_id  INTEGER NOT NULL REFERENCES letters(id) ON DELETE CASCADE,
    role       TEXT    NOT NULL CHECK (role IN ('child', 'santa')),
    content    TEXT    NOT NULL,
    created_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_letter ON call_messages(letter_id, id);
"""


@contextmanager
def _write_tx(conn: sqlite3.Connection):
    """Run a write transaction with a write lock taken up front."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


class Database:
    def __init__(self, path: str):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 15000")
        return conn

    @contextmanager
    def reader(self):
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def writer(self):
        conn = self.connect()
        try:
            with _write_tx(conn):
                yield conn
        finally:
            conn.close()

    def init(self) -> None:
        conn = self.connect()
        try:
            try:
                conn.execute(f"PRAGMA journal_mode = {journal_mode()}")
            except sqlite3.DatabaseError:
                pass
            conn.executescript(SCHEMA)
        finally:
            conn.close()

    # -- letters ----------------------------------------------------------

    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        return dict(row)

    def get_letter(self, letter_id: int) -> dict | None:
        with self.reader() as conn:
            row = conn.execute("SELECT * FROM letters WHERE id = ?", (letter_id,)).fetchone()
        return self._row_to_dict(row)

    def get_letter_by_token(self, token: str) -> dict | None:
        if not token:
            return None
        with self.reader() as conn:
            row = conn.execute("SELECT * FROM letters WHERE call_token = ?", (token,)).fetchone()
        return self._row_to_dict(row)

    def list_letters_by_phone(self, phone: str, limit: int = 50) -> list[dict]:
        with self.reader() as conn:
            rows = conn.execute(
                "SELECT * FROM letters WHERE phone = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                (phone, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def count_calls_today(self, phone: str, now: datetime) -> int:
        """Count today's real (non-demo) Santa calls for this phone number.

        Demo-mode calls are unlimited and never consume the real daily call.
        """
        start, end = kst_day_bounds_utc(now)
        with self.reader() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM letters "
                "WHERE phone = ? AND delivery_type = 'call' AND demo = 0 "
                "AND created_at >= ? AND created_at < ?",
                (phone, start, end),
            ).fetchone()
        return int(row["n"])

    def has_call_today(self, phone: str, now: datetime) -> bool:
        """True if this phone number already used its real Santa call today."""
        return self.count_calls_today(phone, now) > 0

    def create_letter(
        self,
        *,
        child_name: str,
        age: str | None,
        phone: str,
        phone_e164: str,
        letter_text: str,
        delivery_type: str,
        delay_seconds: int,
        demo: bool,
        call_token: str | None,
        now: datetime | None = None,
    ) -> dict:
        """Insert a new letter. Enforces the daily call limit atomically."""
        now = now or utcnow()
        created_at = to_iso(now)
        scheduled_at = to_iso(now + timedelta(seconds=max(0, int(delay_seconds))))

        with self.writer() as conn:
            # Demo-mode calls are unlimited: they neither block each other nor
            # consume the real one-call-per-day allowance.
            if delivery_type == "call" and not demo:
                start, end = kst_day_bounds_utc(now)
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM letters WHERE phone = ? AND delivery_type = 'call' "
                    "AND demo = 0 AND created_at >= ? AND created_at < ?",
                    (phone, start, end),
                ).fetchone()
                if int(row["n"]) > 0:
                    raise DailyCallLimitError(DAILY_CALL_LIMIT_MESSAGE)
            cur = conn.execute(
                "INSERT INTO letters (child_name, age, phone, phone_e164, letter_text, delivery_type, "
                "status, scheduled_at, call_token, demo, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'scheduled', ?, ?, ?, ?, ?)",
                (
                    child_name,
                    age,
                    phone,
                    phone_e164,
                    letter_text,
                    delivery_type,
                    scheduled_at,
                    call_token,
                    1 if demo else 0,
                    created_at,
                    created_at,
                ),
            )
            letter_id = cur.lastrowid
        return self.get_letter(letter_id)

    def due_letters(self, now_iso: str, phone: str | None = None) -> list[dict]:
        sql = "SELECT * FROM letters WHERE status = 'scheduled' AND scheduled_at <= ?"
        params: list = [now_iso]
        if phone:
            sql += " AND phone = ?"
            params.append(phone)
        sql += " ORDER BY scheduled_at ASC, id ASC"
        with self.reader() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def claim_letter_delivery(self, letter_id: int, reply_text: str, now: datetime | None = None) -> bool:
        """Atomically move a scheduled letter to delivered. Returns True if this call did it."""
        now = now or utcnow()
        iso = to_iso(now)
        with self.writer() as conn:
            cur = conn.execute(
                "UPDATE letters SET status = 'delivered', reply_text = ?, delivered_at = ?, updated_at = ? "
                "WHERE id = ? AND status = 'scheduled'",
                (reply_text, iso, iso, letter_id),
            )
            return cur.rowcount == 1

    def claim_call_delivery(self, letter_id: int, now: datetime | None = None) -> bool:
        """Atomically move a scheduled call request to delivered (ringing/ready)."""
        now = now or utcnow()
        iso = to_iso(now)
        with self.writer() as conn:
            cur = conn.execute(
                "UPDATE letters SET status = 'delivered', delivered_at = ?, updated_at = ? "
                "WHERE id = ? AND status = 'scheduled'",
                (iso, iso, letter_id),
            )
            return cur.rowcount == 1

    def record_call_placed(self, letter_id: int, call_sid: str | None, error: str | None) -> None:
        iso = to_iso(utcnow())
        with self.writer() as conn:
            conn.execute(
                "UPDATE letters SET call_sid = COALESCE(?, call_sid), call_error = ?, updated_at = ? "
                "WHERE id = ?",
                (call_sid, error, iso, letter_id),
            )

    def set_call_error(self, letter_id: int, error: str | None) -> None:
        iso = to_iso(utcnow())
        with self.writer() as conn:
            conn.execute(
                "UPDATE letters SET call_error = ?, updated_at = ? WHERE id = ?",
                (error, iso, letter_id),
            )

    def mark_completed(self, letter_id: int) -> bool:
        iso = to_iso(utcnow())
        with self.writer() as conn:
            cur = conn.execute(
                "UPDATE letters SET status = 'completed', updated_at = ? "
                "WHERE id = ? AND status IN ('delivered', 'completed')",
                (iso, letter_id),
            )
            return cur.rowcount >= 1

    # -- call messages ----------------------------------------------------

    def add_message(self, letter_id: int, role: str, content: str) -> dict:
        iso = to_iso(utcnow())
        with self.writer() as conn:
            cur = conn.execute(
                "INSERT INTO call_messages (letter_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (letter_id, role, content, iso),
            )
            msg_id = cur.lastrowid
        with self.reader() as conn:
            row = conn.execute("SELECT * FROM call_messages WHERE id = ?", (msg_id,)).fetchone()
        return dict(row)

    def get_messages(self, letter_id: int) -> list[dict]:
        with self.reader() as conn:
            rows = conn.execute(
                "SELECT * FROM call_messages WHERE letter_id = ? ORDER BY id ASC", (letter_id,)
            ).fetchall()
        return [dict(r) for r in rows]

    def count_santa_turns(self, letter_id: int) -> int:
        with self.reader() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM call_messages WHERE letter_id = ? AND role = 'santa'",
                (letter_id,),
            ).fetchone()
        return int(row["n"])


if __name__ == "__main__":  # tiny manual check: python db.py <db-path>
    import sys

    db_path = sys.argv[1] if len(sys.argv) > 1 else "santa.db"
    d = Database(db_path)
    d.init()
    print(f"Initialised database at {db_path}")
