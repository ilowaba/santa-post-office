"""Storage layer for Santa's Post Office (letters only).

Backends
--------
* **PostgreSQL** — used automatically when ``DATABASE_URL`` starts with
  ``postgres://`` or ``postgresql://`` (for example Render Postgres).
  Letters and Santa's replies then survive restarts, free-tier spin-downs and
  redeploys, and are shared by every device/browser.
* **SQLite** — the local / test fallback at ``Database(path)`` /
  ``DATABASE_PATH`` when ``DATABASE_URL`` is not set.

Tables
------
letters   one row per child's letter to Santa

All timestamps are stored as UTC ISO-8601 strings ("YYYY-MM-DDTHH:MM:SSZ")
so they compare correctly both in SQL and Python on either backend.
"""
from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

try:  # psycopg is only needed when DATABASE_URL points at PostgreSQL.
    import psycopg
    from psycopg.rows import dict_row as _pg_dict_row
except ImportError:  # pragma: no cover - SQLite-only installs keep working
    psycopg = None
    _pg_dict_row = None

DEFAULT_DAY_TIMEZONE = "Asia/Seoul"


def day_timezone():
    """Timezone used for the mailbox's "today" label.

    Defaults to Asia/Seoul (KST); set DAY_RESET_TIMEZONE (e.g.
    "America/New_York" or "UTC") to change it.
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


def kst_day_label(now: datetime) -> str:
    return now.astimezone(day_timezone()).strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# Phone number helpers
# ---------------------------------------------------------------------------

def normalize_phone(raw) -> str:
    """Normalise a user-entered phone number into a digits-only key.

    Accepted formats:
      * Korean mobile numbers: 010-1234-5678, +82 10-1234-5678, 82 10-1234-5678,
        011-123-4567 — all become 821012345678 / 82111234567
      * US / North American: (555) 010-1234, 555-010-1234, 1-555-010-1234
      * Any international number written with a leading ``+`` (8-15 digits)

    The same person always gets the same key regardless of dashes, spaces or
    whether the ``+82`` country code is written, so a mailbox opened from any
    device finds the same letters.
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
        return digits

    # Korean mobile written locally (010-1234-5678)
    if re.fullmatch(r"01[016789]\d{7,8}", digits):
        return "82" + digits[1:]

    # Korean mobile with the 82 country code but no leading "+"
    # (82 10-1234-5678 / 821012345678)
    if re.fullmatch(r"821[016789]\d{7,8}", digits):
        return digits

    # North American (default country code +1)
    if len(digits) == 10:
        return "1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return digits

    raise PhoneValidationError(
        "Please enter a valid phone number (for example, 555-010-1234 or +1 555 010 1234)."
    )


def mask_phone(key: str) -> str:
    """Return a privacy-friendly masked version of a normalised phone key."""
    if len(key) <= 4:
        return "••• " + key
    return "••• ••• " + key[-4:]


# ---------------------------------------------------------------------------
# Database URL helpers
# ---------------------------------------------------------------------------

def is_postgres_url(url) -> bool:
    """True when ``url`` is a PostgreSQL connection URL."""
    if not url:
        return False
    return str(url).strip().lower().startswith(("postgres://", "postgresql://"))


def normalize_database_url(url: str) -> str:
    """Return a libpq-compatible URL: ``postgres://`` → ``postgresql://``.

    Heroku/Render-style ``postgres://`` URLs are not understood by libpq, so
    the scheme is rewritten while leaving everything else untouched.
    """
    url = (url or "").strip()
    if url.lower().startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

CREATE_LETTERS_TABLE = """
CREATE TABLE IF NOT EXISTS {name} (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    child_name    TEXT    NOT NULL,
    age           TEXT,
    phone         TEXT    NOT NULL,
    letter_text   TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'scheduled'
                          CHECK (status IN ('scheduled', 'delivered')),
    scheduled_at  TEXT    NOT NULL,
    delivered_at  TEXT,
    reply_text    TEXT,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL
);
"""

SCHEMA = (
    CREATE_LETTERS_TABLE.format(name="letters")
    + """
CREATE INDEX IF NOT EXISTS idx_letters_phone ON letters(phone);
CREATE INDEX IF NOT EXISTS idx_letters_phone_created ON letters(phone, created_at);
CREATE INDEX IF NOT EXISTS idx_letters_due ON letters(status, scheduled_at);
"""
)

CREATE_LETTERS_TABLE_POSTGRES = """
CREATE TABLE IF NOT EXISTS letters (
    id            SERIAL PRIMARY KEY,
    child_name    TEXT    NOT NULL,
    age           TEXT,
    phone         TEXT    NOT NULL,
    letter_text   TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'scheduled'
                          CHECK (status IN ('scheduled', 'delivered')),
    scheduled_at  TEXT    NOT NULL,
    delivered_at  TEXT,
    reply_text    TEXT,
    created_at    TEXT    NOT NULL,
    updated_at    TEXT    NOT NULL
);
"""

POSTGRES_SCHEMA = (
    CREATE_LETTERS_TABLE_POSTGRES
    + """
CREATE INDEX IF NOT EXISTS idx_letters_phone ON letters(phone);
CREATE INDEX IF NOT EXISTS idx_letters_phone_created ON letters(phone, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_letters_due ON letters(status, scheduled_at);
"""
)

# SQLSTATEs raised when two connections run "CREATE ... IF NOT EXISTS" at the
# same instant (duplicate_table / unique_violation on the catalog).
_PG_CONCURRENT_DDL_SQLSTATES = {"42P07", "23505"}


def _split_sql(script: str) -> list[str]:
    return [statement.strip() for statement in script.split(";") if statement.strip()]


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
    """Thin storage facade over PostgreSQL (psycopg 3) or SQLite.

    Backend selection: a PostgreSQL ``url`` (explicit, or the ``DATABASE_URL``
    environment variable) wins whenever it starts with ``postgres://`` or
    ``postgresql://``; otherwise SQLite is used at ``path`` (or
    ``DATABASE_PATH``).
    """

    def __init__(self, path: str | None = None, url: str | None = None):
        if url is None:
            url = os.environ.get("DATABASE_URL", "")
        url = (url or "").strip()

        if is_postgres_url(url):
            if psycopg is None:
                raise RuntimeError(
                    "DATABASE_URL points at PostgreSQL but psycopg is not installed. "
                    "Run: pip install 'psycopg[binary]>=3.2,<4'"
                )
            self.backend = "postgresql"
            self.url = normalize_database_url(url)
            self.path = None
            self._ph = "%s"
        else:
            self.backend = "sqlite"
            self.url = None
            self.path = path or (os.environ.get("DATABASE_PATH") or "").strip() or "santa.db"
            self._ph = "?"

    @property
    def is_postgres(self) -> bool:
        return self.backend == "postgresql"

    def connect(self):
        if self.is_postgres:
            return psycopg.connect(self.url, row_factory=_pg_dict_row, connect_timeout=10)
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
            if self.is_postgres:
                # psycopg begins on enter, commits on success, rolls back on error.
                with conn.transaction():
                    yield conn
            else:
                with _write_tx(conn):
                    yield conn
        finally:
            conn.close()

    def init(self) -> None:
        if self.is_postgres:
            self._init_postgres()
        else:
            self._init_sqlite()

    def _init_sqlite(self) -> None:
        conn = self.connect()
        try:
            try:
                conn.execute(f"PRAGMA journal_mode = {journal_mode()}")
            except sqlite3.DatabaseError:
                pass
            self._migrate_legacy_schema(conn)
            conn.executescript(SCHEMA)
        finally:
            conn.close()

    def _init_postgres(self) -> None:
        conn = self.connect()
        try:
            for statement in _split_sql(POSTGRES_SCHEMA):
                try:
                    with conn.transaction():
                        conn.execute(statement)
                except Exception as exc:
                    if getattr(exc, "sqlstate", None) in _PG_CONCURRENT_DDL_SQLSTATES:
                        continue
                    raise
        finally:
            conn.close()

    @staticmethod
    def _migrate_legacy_schema(conn: sqlite3.Connection) -> None:
        """Rebuild a pre-letters-only SQLite database (with delivery_type/demo/call
        columns and call tables) into the simplified letters-only schema.

        Existing letter rows are kept; old phone-call request rows and the
        call transcript table are dropped because the call feature is gone.
        """
        cols = {row[1] for row in conn.execute("PRAGMA table_info(letters)").fetchall()}
        if not cols or "delivery_type" not in cols:
            return
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DROP TABLE IF EXISTS letters_letters_only")
            conn.execute(CREATE_LETTERS_TABLE.format(name="letters_letters_only"))
            conn.execute(
                "INSERT INTO letters_letters_only "
                "(id, child_name, age, phone, letter_text, status, scheduled_at, "
                " delivered_at, reply_text, created_at, updated_at) "
                "SELECT id, child_name, age, phone, letter_text, status, scheduled_at, "
                "       delivered_at, reply_text, created_at, updated_at "
                "FROM letters "
                "WHERE delivery_type = 'letter' AND status IN ('scheduled', 'delivered')"
            )
            conn.execute("DROP TABLE letters")
            conn.execute("ALTER TABLE letters_letters_only RENAME TO letters")
            conn.execute("DROP TABLE IF EXISTS call_messages")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")

    # -- letters ----------------------------------------------------------

    @staticmethod
    def _row_to_dict(row) -> dict | None:
        if row is None:
            return None
        return dict(row)

    def get_letter(self, letter_id: int) -> dict | None:
        with self.reader() as conn:
            row = conn.execute(
                f"SELECT * FROM letters WHERE id = {self._ph}", (letter_id,)
            ).fetchone()
        return self._row_to_dict(row)

    def list_letters_by_phone(self, phone: str, limit: int = 50) -> list[dict]:
        with self.reader() as conn:
            rows = conn.execute(
                f"SELECT * FROM letters WHERE phone = {self._ph} "
                f"ORDER BY created_at DESC, id DESC LIMIT {self._ph}",
                (phone, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_letter(
        self,
        *,
        child_name: str,
        age: str | None,
        phone: str,
        letter_text: str,
        delay_seconds: int,
        now: datetime | None = None,
    ) -> dict:
        """Insert a new letter scheduled to arrive after ``delay_seconds``."""
        now = now or utcnow()
        created_at = to_iso(now)
        scheduled_at = to_iso(now + timedelta(seconds=max(0, int(delay_seconds))))

        columns = (
            "INSERT INTO letters (child_name, age, phone, letter_text, status, "
            "scheduled_at, created_at, updated_at) "
        )
        params = (child_name, age, phone, letter_text, scheduled_at, created_at, created_at)
        if self.is_postgres:
            sql = columns + "VALUES (%s, %s, %s, %s, 'scheduled', %s, %s, %s) RETURNING id"
        else:
            sql = columns + "VALUES (?, ?, ?, ?, 'scheduled', ?, ?, ?)"

        with self.writer() as conn:
            cur = conn.execute(sql, params)
            if self.is_postgres:
                row = cur.fetchone()
                letter_id = row["id"] if isinstance(row, dict) else row[0]
            else:
                letter_id = cur.lastrowid
        return self.get_letter(letter_id)

    def due_letters(self, now_iso: str, phone: str | None = None) -> list[dict]:
        sql = (
            "SELECT * FROM letters WHERE status = 'scheduled' "
            f"AND scheduled_at <= {self._ph}"
        )
        params: list = [now_iso]
        if phone:
            sql += f" AND phone = {self._ph}"
            params.append(phone)
        sql += " ORDER BY scheduled_at ASC, id ASC"
        with self.reader() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def claim_letter_delivery(self, letter_id: int, reply_text: str, now: datetime | None = None) -> bool:
        """Atomically move a scheduled letter to delivered. Returns True if this call did it."""
        now = now or utcnow()
        iso = to_iso(now)
        ph = self._ph
        sql = (
            "UPDATE letters SET status = 'delivered', reply_text = {p}, "
            "delivered_at = {p}, updated_at = {p} "
            "WHERE id = {p} AND status = 'scheduled'"
        ).format(p=ph)
        with self.writer() as conn:
            cur = conn.execute(sql, (reply_text, iso, iso, letter_id))
            return cur.rowcount == 1


if __name__ == "__main__":  # tiny manual check: python db.py <db-path-or-postgres-url>
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "santa.db"
    if is_postgres_url(target):
        d = Database(url=target)
        d.init()
        print("Initialised PostgreSQL database (letters table ready)")
    else:
        d = Database(target)
        d.init()
        print(f"Initialised SQLite database at {target}")
