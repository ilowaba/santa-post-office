"""Santa's Post Office — Flask application.

Children write a letter to Santa, and a handwritten reply arrives in
"Santa's Mailbox" within an hour (delivered by the built-in scheduler /
on-read processing).

Run locally:   python app.py
Production:    gunicorn --workers 1 --threads 8 --bind 0.0.0.0:$PORT app:app
"""
from __future__ import annotations

import logging
import os
import random
import re
import threading
import time
from collections import defaultdict, deque

from flask import Flask, current_app, jsonify, render_template, request, Response

import santa_ai
from db import (
    Database,
    PhoneValidationError,
    kst_day_label,
    mask_phone,
    normalize_phone,
    to_iso,
    utcnow,
)
from scheduler import deliver_letter, process_due_letters, start_background_scheduler

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger("santa_app")


# ---------------------------------------------------------------------------
# Tiny .env loader (no external dependency)
# ---------------------------------------------------------------------------

def load_env_file(path: str) -> None:
    """Load KEY=VALUE lines from a .env file without overriding real env vars."""
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        log.warning("Could not read .env file at %s", path)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def default_database_path() -> str:
    """Where the SQLite database file lives by default.

    An explicit DATABASE_PATH always wins. On Render (RENDER env var set) the
    app directory sits on a container overlay filesystem, so default to the
    writable /tmp instead.
    """
    explicit = (os.environ.get("DATABASE_PATH") or "").strip()
    if explicit:
        return explicit
    if _env_bool("RENDER", False):
        return "/tmp/santa.db"
    return os.path.join(BASE_DIR, "santa.db")


def build_default_config() -> dict:
    return {
        "DATABASE_URL": (os.environ.get("DATABASE_URL") or "").strip(),
        "DATABASE_PATH": default_database_path(),
        "LETTER_DELAY_MIN_MINUTES": _env_float("LETTER_DELAY_MIN_MINUTES", 5),
        "LETTER_DELAY_MAX_MINUTES": _env_float("LETTER_DELAY_MAX_MINUTES", 55),
        "MAX_DELAY_MINUTES": 60,  # hard cap: every reply arrives within 1 hour
        "DISABLE_SCHEDULER": _env_bool("DISABLE_SCHEDULER", False),
        "SCHEDULER_INTERVAL": _env_float("SCHEDULER_INTERVAL", 15),
        "RATE_LIMIT_ENABLED": _env_bool("RATE_LIMIT_ENABLED", True),
        "RATE_LIMIT_LETTERS_PER_HOUR": int(_env_float("RATE_LIMIT_LETTERS_PER_HOUR", 30)),
        "RATE_LIMIT_LOOKUPS_PER_MINUTE": int(_env_float("RATE_LIMIT_LOOKUPS_PER_MINUTE", 120)),
        "MAX_CHILD_NAME": 30,
        "MAX_AGE_LENGTH": 3,
        "MIN_LETTER_LENGTH": 5,
        "MAX_LETTER_LENGTH": 1000,
    }


# ---------------------------------------------------------------------------
# Simple in-memory sliding-window rate limiter
# ---------------------------------------------------------------------------

class SlidingWindowLimiter:
    def __init__(self, max_requests: int, window_seconds: int):
        self.max_requests = int(max_requests)
        self.window_seconds = int(window_seconds)
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.max_requests <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            bucket = self._hits[key]
            cutoff = now - self.window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            # Opportunistic cleanup so the dict does not grow forever.
            if len(self._hits) > 5000:
                for k in [k for k, v in self._hits.items() if not v]:
                    self._hits.pop(k, None)
            return True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_db() -> Database:
    return current_app.extensions["db"]


def client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or "unknown"


def rate_limited(limit_kind: str) -> bool:
    """Return True when the request should be rejected with HTTP 429."""
    if not current_app.config.get("RATE_LIMIT_ENABLED"):
        return False
    limiter: SlidingWindowLimiter = current_app.extensions["limiters"][limit_kind]
    return not limiter.allow(f"{limit_kind}:{client_ip()}")


def json_body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {}
    return data


def error_response(status: int, code: str, message: str):
    return jsonify({"ok": False, "error": code, "message": message}), status


def pick_delay_seconds() -> int:
    """Random delivery delay inside the configured window, never over 1 hour."""
    cfg = current_app.config
    cap = cfg["MAX_DELAY_MINUTES"]
    high = min(max(0.0, float(cfg["LETTER_DELAY_MAX_MINUTES"])), cap)
    low = min(max(0.0, float(cfg["LETTER_DELAY_MIN_MINUTES"])), high)
    minutes = random.uniform(low, high) if high > low else low
    return int(round(minutes * 60))


def letter_view(letter: dict) -> dict:
    """Public JSON view of a letter row (never exposes the raw phone number)."""
    status = letter["status"]
    return {
        "id": letter["id"],
        "child_name": letter["child_name"],
        "age": letter.get("age") or "",
        "phone_masked": mask_phone(letter["phone"]),
        "status": status,
        "created_at": letter["created_at"],
        "scheduled_at": letter["scheduled_at"],
        "delivered_at": letter["delivered_at"],
        "letter_text": letter["letter_text"],
        "reply_text": letter["reply_text"] if status == "delivered" else None,
    }


def _parse_phone_or_error(raw):
    try:
        return normalize_phone(raw), None
    except PhoneValidationError as exc:
        return None, error_response(400, "INVALID_PHONE", str(exc))


# ---------------------------------------------------------------------------
# App factory & routes
# ---------------------------------------------------------------------------

def create_app(config: dict | None = None) -> Flask:
    load_env_file(os.path.join(BASE_DIR, ".env"))

    flask_app = Flask(__name__)
    flask_app.config.update(build_default_config())
    if config:
        flask_app.config.update(config)
    flask_app.json.ensure_ascii = False

    db = Database(flask_app.config["DATABASE_PATH"], url=flask_app.config.get("DATABASE_URL"))
    db.init()
    flask_app.extensions["db"] = db
    flask_app.extensions["limiters"] = {
        "letters": SlidingWindowLimiter(flask_app.config["RATE_LIMIT_LETTERS_PER_HOUR"], 3600),
        "lookup": SlidingWindowLimiter(flask_app.config["RATE_LIMIT_LOOKUPS_PER_MINUTE"], 60),
    }

    register_routes(flask_app)

    if not flask_app.config.get("TESTING") and not flask_app.config.get("DISABLE_SCHEDULER"):
        start_background_scheduler(flask_app)

    return flask_app


def register_routes(flask_app: Flask) -> None:

    @flask_app.after_request
    def add_security_headers(response: Response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @flask_app.get("/")
    def index():
        return render_template("index.html")

    # -- health -----------------------------------------------------------

    @flask_app.get("/api/health")
    def health():
        cfg = current_app.config
        return jsonify({
            "ok": True,
            "app": "Santa's Post Office",
            "database": get_db().backend,
            "openai_enabled": santa_ai.openai_enabled(),
            "max_letter_length": cfg["MAX_LETTER_LENGTH"],
            "min_letter_length": cfg["MIN_LETTER_LENGTH"],
            "letter_delay_min_minutes": cfg["LETTER_DELAY_MIN_MINUTES"],
            "letter_delay_max_minutes": cfg["LETTER_DELAY_MAX_MINUTES"],
            "server_time": to_iso(utcnow()),
        })

    # -- letters ----------------------------------------------------------

    @flask_app.post("/api/letters")
    def create_letter_route():
        if rate_limited("letters"):
            return error_response(
                429, "RATE_LIMITED",
                "Too many letters are arriving at once! Please take a short break and try again in a moment.",
            )

        cfg = current_app.config
        data = json_body()

        child_name = str(data.get("child_name") or "").strip()
        if not child_name:
            return error_response(400, "VALIDATION", "Please enter the child's name.")
        if len(child_name) > cfg["MAX_CHILD_NAME"]:
            return error_response(
                400, "VALIDATION", f"Please keep the name to {cfg['MAX_CHILD_NAME']} characters or fewer."
            )

        age = str(data.get("age") or "").strip()
        if age:
            if not re.fullmatch(r"\d{1,3}", age):
                return error_response(400, "VALIDATION", "Age should be a number (for example, 7).")
            if len(age) > cfg["MAX_AGE_LENGTH"]:
                return error_response(400, "VALIDATION", "Please enter a valid age.")

        letter_text = str(data.get("letter_text") or "").strip()
        if len(letter_text) < cfg["MIN_LETTER_LENGTH"]:
            return error_response(400, "VALIDATION", "Please write a short letter to Santa first!")
        if len(letter_text) > cfg["MAX_LETTER_LENGTH"]:
            return error_response(
                400, "VALIDATION",
                f"Letters can be up to {cfg['MAX_LETTER_LENGTH']} characters long. Please shorten the letter a little.",
            )

        phone, phone_error = _parse_phone_or_error(data.get("phone"))
        if phone_error:
            return phone_error

        letter = get_db().create_letter(
            child_name=child_name,
            age=age or None,
            phone=phone,
            letter_text=letter_text,
            delay_seconds=pick_delay_seconds(),
        )

        return jsonify({
            "ok": True,
            "letter": letter_view(letter),
            "message": "Your letter is on its way to the North Pole! Santa's handwritten reply will appear in your mailbox within the hour.",
        }), 201

    @flask_app.get("/api/mailbox")
    def mailbox():
        if rate_limited("lookup"):
            return error_response(
                429, "RATE_LIMITED",
                "Too many mailbox lookups right now. Please wait a moment and try again.",
            )
        phone, phone_error = _parse_phone_or_error(request.args.get("phone", ""))
        if phone_error:
            return phone_error
        db = get_db()
        now = utcnow()
        # On-read delivery makes the mailbox correct even without a scheduler.
        process_due_letters(db, now=now, phone=phone)
        letters = db.list_letters_by_phone(phone)
        return jsonify({
            "ok": True,
            "phone_masked": mask_phone(phone),
            "letters": [letter_view(l) for l in letters],
            "server_time": to_iso(now),
            "today_kst": kst_day_label(now),
        })

    # -- JSON error handlers ---------------------------------------------

    @flask_app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return error_response(404, "NOT_FOUND", "The requested resource was not found.")
        return render_template("index.html"), 404

    @flask_app.errorhandler(405)
    def method_not_allowed(_error):
        if request.path.startswith("/api/"):
            return error_response(405, "METHOD_NOT_ALLOWED", "That request method is not allowed.")
        return "Method not allowed", 405

    @flask_app.errorhandler(413)
    def too_large(_error):
        return error_response(413, "TOO_LARGE", "That request is too large.")

    @flask_app.errorhandler(500)
    def server_error(_error):
        if request.path.startswith("/api/"):
            return error_response(500, "SERVER_ERROR", "Something went wrong at the North Pole. Please try again.")
        return "Something went wrong", 500


# ---------------------------------------------------------------------------
# WSGI entry point
# ---------------------------------------------------------------------------

app = create_app()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    port = int(os.environ.get("PORT", "5000"))
    debug = _env_bool("FLASK_DEBUG", False)
    app.run(host="0.0.0.0", port=port, debug=debug, use_reloader=False)
