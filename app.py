"""Santa's Post Office — Flask application.

Children write a letter to Santa. They choose:
  * a handwritten reply letter that arrives in "Santa's Mailbox" within an
    hour (delivered by the built-in scheduler / on-read processing), or
  * a free in-app voice call from Santa (within an hour, one call per phone
    number per day; unlimited in demo mode), with a real-time conversation
    right inside the app. Twilio PSTN phone calls are an opt-in extra that
    only activates with ENABLE_TWILIO_PSTN=true plus Twilio credentials.

Run locally:   python app.py
Production:    gunicorn --workers 1 --threads 8 --bind 0.0.0.0:$PORT app:app
"""
from __future__ import annotations

import logging
import os
import random
import re
import secrets
import threading
import time
from collections import defaultdict, deque

from flask import Flask, current_app, jsonify, render_template, request, Response

import santa_ai
import tts
import voice_call
from db import (
    DAILY_CALL_LIMIT_MESSAGE,
    DailyCallLimitError,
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
        "DATABASE_PATH": default_database_path(),
        "DEMO_ENABLED": _env_bool("DEMO_MODE", True),
        "LETTER_DELAY_MIN_MINUTES": _env_float("LETTER_DELAY_MIN_MINUTES", 5),
        "LETTER_DELAY_MAX_MINUTES": _env_float("LETTER_DELAY_MAX_MINUTES", 55),
        "CALL_DELAY_MIN_MINUTES": _env_float("CALL_DELAY_MIN_MINUTES", 1),
        "CALL_DELAY_MAX_MINUTES": _env_float("CALL_DELAY_MAX_MINUTES", 15),
        "MAX_DELAY_MINUTES": 60,  # hard cap: everything arrives within 1 hour
        "DISABLE_SCHEDULER": _env_bool("DISABLE_SCHEDULER", False),
        "SCHEDULER_INTERVAL": _env_float("SCHEDULER_INTERVAL", 15),
        "RATE_LIMIT_ENABLED": _env_bool("RATE_LIMIT_ENABLED", True),
        "RATE_LIMIT_LETTERS_PER_HOUR": int(_env_float("RATE_LIMIT_LETTERS_PER_HOUR", 30)),
        "RATE_LIMIT_LOOKUPS_PER_MINUTE": int(_env_float("RATE_LIMIT_LOOKUPS_PER_MINUTE", 120)),
        "RATE_LIMIT_CHAT_PER_MINUTE": int(_env_float("RATE_LIMIT_CHAT_PER_MINUTE", 180)),
        "RATE_LIMIT_TTS_PER_MINUTE": int(_env_float("RATE_LIMIT_TTS_PER_MINUTE", 90)),
        "MAX_CHILD_NAME": 30,
        "MAX_AGE_LENGTH": 3,
        "MIN_LETTER_LENGTH": 5,
        "MAX_LETTER_LENGTH": 1000,
        "MAX_CHAT_MESSAGE": 500,
        "MAX_TTS_TEXT": tts.MAX_TEXT_CHARS,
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


def pick_delay_seconds(delivery_type: str, demo: bool) -> int:
    if demo:
        return 0
    cfg = current_app.config
    if delivery_type == "letter":
        low, high = cfg["LETTER_DELAY_MIN_MINUTES"], cfg["LETTER_DELAY_MAX_MINUTES"]
    else:
        low, high = cfg["CALL_DELAY_MIN_MINUTES"], cfg["CALL_DELAY_MAX_MINUTES"]
    cap = cfg["MAX_DELAY_MINUTES"]
    high = min(max(0.0, float(high)), cap)
    low = min(max(0.0, float(low)), high)
    minutes = random.uniform(low, high) if high > low else low
    return int(round(minutes * 60))


def _friendly_call_error(raw: str | None) -> str | None:
    if not raw:
        return None
    return (
        "We couldn't place the phone call to your number this time. "
        "No worries—you can still answer Santa's call right here in the app!"
    )


def _santa_voice_payload(text: str | None) -> dict | None:
    """Synthesize Santa's spoken line. Never raises: None → browser voice fallback."""
    if not text:
        return None
    try:
        return tts.synthesize_payload(text)
    except Exception as exc:  # noqa: BLE001 - TTS must never break a call
        log.warning("Santa voice synthesis failed: %s", exc)
        return None


def _call_mode_fields() -> dict:
    """Feature flags describing how Santa's calls are delivered."""
    pstn = voice_call.pstn_enabled()
    return {
        "call_mode": "phone" if pstn else "in_app",
        "pstn_enabled": pstn,
        "in_app_call_free": True,
        "twilio_configured": voice_call.twilio_configured(),
    }


def letter_view(letter: dict) -> dict:
    """Public JSON view of a letter row (never exposes the raw phone number)."""
    status = letter["status"]
    is_letter = letter["delivery_type"] == "letter"
    return {
        "id": letter["id"],
        "child_name": letter["child_name"],
        "age": letter.get("age") or "",
        "phone_masked": mask_phone(letter["phone"]),
        "delivery_type": letter["delivery_type"],
        "status": status,
        "created_at": letter["created_at"],
        "scheduled_at": letter["scheduled_at"],
        "delivered_at": letter["delivered_at"],
        "letter_text": letter["letter_text"],
        "reply_text": letter["reply_text"] if (is_letter and status in ("delivered", "completed")) else None,
        "demo": bool(letter["demo"]),
        "call_ready": (not is_letter) and status == "delivered",
        "call_placed": (not is_letter) and bool(letter.get("call_sid")),
        "call_completed": (not is_letter) and status == "completed",
        "call_error": _friendly_call_error(letter.get("call_error")) if not is_letter else None,
    }


def message_view(message: dict) -> dict:
    return {
        "id": message["id"],
        "role": message["role"],
        "content": message["content"],
        "created_at": message["created_at"],
    }


def _find_owned_letter(letter_id, phone: str) -> dict | None:
    """Fetch a letter only if it belongs to the normalised phone number."""
    try:
        letter_id = int(letter_id)
    except (TypeError, ValueError):
        return None
    letter = get_db().get_letter(letter_id)
    if not letter or letter["phone"] != phone:
        return None
    return letter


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

    db = Database(flask_app.config["DATABASE_PATH"])
    db.init()
    flask_app.extensions["db"] = db
    flask_app.extensions["limiters"] = {
        "letters": SlidingWindowLimiter(flask_app.config["RATE_LIMIT_LETTERS_PER_HOUR"], 3600),
        "lookup": SlidingWindowLimiter(flask_app.config["RATE_LIMIT_LOOKUPS_PER_MINUTE"], 60),
        "chat": SlidingWindowLimiter(flask_app.config["RATE_LIMIT_CHAT_PER_MINUTE"], 60),
        "tts": SlidingWindowLimiter(flask_app.config["RATE_LIMIT_TTS_PER_MINUTE"], 60),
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
            "demo_enabled": bool(cfg["DEMO_ENABLED"]),
            "openai_enabled": santa_ai.openai_enabled(),
            "tts": tts.status_info(),
            **_call_mode_fields(),
            "max_letter_length": cfg["MAX_LETTER_LENGTH"],
            "min_letter_length": cfg["MIN_LETTER_LENGTH"],
            "max_chat_message": cfg["MAX_CHAT_MESSAGE"],
            "letter_delay_min_minutes": cfg["LETTER_DELAY_MIN_MINUTES"],
            "letter_delay_max_minutes": cfg["LETTER_DELAY_MAX_MINUTES"],
            "call_delay_min_minutes": cfg["CALL_DELAY_MIN_MINUTES"],
            "call_delay_max_minutes": cfg["CALL_DELAY_MAX_MINUTES"],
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

        delivery_type = str(data.get("delivery_type") or "").strip().lower()
        if delivery_type not in ("letter", "call"):
            return error_response(
                400, "VALIDATION",
                "Please choose either a handwritten letter reply or a phone call from Santa.",
            )

        normalized, phone_error = _parse_phone_or_error(data.get("phone"))
        if phone_error:
            return phone_error
        phone, phone_e164 = normalized

        requested_demo = data.get("demo") is True or str(data.get("demo")).strip().lower() in ("1", "true", "yes", "on")
        demo = bool(requested_demo and cfg["DEMO_ENABLED"])

        delay_seconds = pick_delay_seconds(delivery_type, demo)
        call_token = secrets.token_urlsafe(24) if delivery_type == "call" else None

        # Demo-mode calls are unlimited; the daily limit applies to real calls only.
        # Database.create_letter re-checks atomically inside its write transaction.
        if delivery_type == "call" and not demo and get_db().has_call_today(phone, utcnow()):
            return error_response(429, "DAILY_CALL_LIMIT", DAILY_CALL_LIMIT_MESSAGE)

        try:
            letter = get_db().create_letter(
                child_name=child_name,
                age=age or None,
                phone=phone,
                phone_e164=phone_e164,
                letter_text=letter_text,
                delivery_type=delivery_type,
                delay_seconds=delay_seconds,
                demo=demo,
                call_token=call_token,
            )
        except DailyCallLimitError as exc:
            return error_response(429, "DAILY_CALL_LIMIT", str(exc))

        if demo:
            letter = deliver_letter(get_db(), letter)

        if delivery_type == "letter":
            if demo:
                message = "Your letter flew to the North Pole—and Santa's reply is already waiting in your mailbox!"
            else:
                message = "Your letter is on its way to the North Pole! Santa's handwritten reply will appear in your mailbox within the hour."
        else:
            if demo:
                message = "Your call request is ready! Answer Santa's call now—it's free, right here in the app."
            elif voice_call.pstn_enabled():
                message = "Your call request reached the North Pole! Santa will call your phone within the hour."
            else:
                message = "Your call request reached the North Pole! Santa will call you right here in the app within the hour—free!"

        return jsonify({
            "ok": True,
            "letter": letter_view(letter),
            "demo_applied": demo,
            "message": message,
        }), 201

    @flask_app.get("/api/mailbox")
    def mailbox():
        if rate_limited("lookup"):
            return error_response(
                429, "RATE_LIMITED",
                "Too many mailbox lookups right now. Please wait a moment and try again.",
            )
        normalized, phone_error = _parse_phone_or_error(request.args.get("phone", ""))
        if phone_error:
            return phone_error
        phone, _ = normalized
        db = get_db()
        now = utcnow()
        # On-read delivery makes the mailbox correct even without a scheduler.
        process_due_letters(db, now=now, phone=phone)
        letters = db.list_letters_by_phone(phone)
        calls_today = db.count_calls_today(phone, now)
        return jsonify({
            "ok": True,
            "phone_masked": mask_phone(phone),
            "letters": [letter_view(l) for l in letters],
            "call_used_today": calls_today > 0,
            "demo_enabled": bool(current_app.config["DEMO_ENABLED"]),
            **_call_mode_fields(),
            "server_time": to_iso(now),
            "today_kst": kst_day_label(now),
        })

    @flask_app.post("/api/letters/<int:letter_id>/deliver-now")
    def deliver_now(letter_id: int):
        if not current_app.config["DEMO_ENABLED"]:
            return error_response(
                403, "DEMO_DISABLED",
                "Demo mode is turned off right now, so letters arrive at their scheduled time.",
            )
        normalized, phone_error = _parse_phone_or_error(json_body().get("phone"))
        if phone_error:
            return phone_error
        phone, _ = normalized
        letter = _find_owned_letter(letter_id, phone)
        if not letter:
            return error_response(404, "NOT_FOUND", "We couldn't find that letter for this phone number.")

        if letter["status"] == "scheduled":
            letter = deliver_letter(get_db(), letter)

        if letter["delivery_type"] == "letter":
            message = "Santa's handwritten reply is here!"
        elif letter["status"] == "delivered":
            message = "Santa's call is ready! Answer it from the Santa's Call tab—it's free, right here in the app."
        else:
            message = "This call has already been completed."

        return jsonify({"ok": True, "letter": letter_view(letter), "message": message})

    # -- phone call conversation (web simulator) --------------------------

    @flask_app.post("/api/call/start")
    def call_start():
        data = json_body()
        normalized, phone_error = _parse_phone_or_error(data.get("phone"))
        if phone_error:
            return phone_error
        phone, _ = normalized
        letter = _find_owned_letter(data.get("letter_id"), phone)
        if not letter:
            return error_response(404, "NOT_FOUND", "We couldn't find that call for this phone number.")
        if letter["delivery_type"] != "call":
            return error_response(400, "NOT_A_CALL", "This letter doesn't have a phone call scheduled.")
        if letter["status"] == "scheduled":
            return error_response(
                409, "CALL_NOT_READY",
                "Santa's call hasn't started yet! It will ring within the hour—watch the countdown.",
            )
        if letter["status"] == "completed":
            return error_response(
                409, "CALL_FINISHED",
                "This call has already ended. Write a new letter to talk to Santa again!",
            )

        db = get_db()
        messages = db.get_messages(letter["id"])
        new_greeting = False
        if not messages:
            greeting = santa_ai.call_greeting(letter)
            db.add_message(letter["id"], "santa", greeting)
            messages = db.get_messages(letter["id"])
            new_greeting = True

        last_santa = next((m for m in reversed(messages) if m["role"] == "santa"), None)
        greeting_audio = (
            _santa_voice_payload(last_santa["content"]) if (new_greeting and last_santa) else None
        )

        return jsonify({
            "ok": True,
            "letter": letter_view(letter),
            "messages": [message_view(m) for m in messages],
            "new_greeting": new_greeting,
            "greeting_audio": greeting_audio,
        })

    @flask_app.post("/api/call/chat")
    def call_chat():
        if rate_limited("chat"):
            return error_response(
                429, "RATE_LIMITED",
                "Whoa, that's a lot of chatting! Please pause for a moment and try again.",
            )
        cfg = current_app.config
        data = json_body()
        normalized, phone_error = _parse_phone_or_error(data.get("phone"))
        if phone_error:
            return phone_error
        phone, _ = normalized

        message = str(data.get("message") or "").strip()
        if not message:
            return error_response(400, "VALIDATION", "Please say something to Santa first.")
        if len(message) > cfg["MAX_CHAT_MESSAGE"]:
            return error_response(
                400, "VALIDATION",
                f"Please keep each message to {cfg['MAX_CHAT_MESSAGE']} characters or fewer.",
            )

        letter = _find_owned_letter(data.get("letter_id"), phone)
        if not letter:
            return error_response(404, "NOT_FOUND", "We couldn't find that call for this phone number.")
        if letter["delivery_type"] != "call":
            return error_response(400, "NOT_A_CALL", "This letter doesn't have a phone call scheduled.")
        if letter["status"] == "scheduled":
            return error_response(409, "CALL_NOT_READY", "Santa's call hasn't started yet!")
        if letter["status"] == "completed":
            return error_response(409, "CALL_FINISHED", "This call has already ended.")

        db = get_db()
        history = db.get_messages(letter["id"])
        db.add_message(letter["id"], "child", message)
        result = santa_ai.chat_reply(letter, history, message)
        reply = result["reply"]
        end_call = bool(result["end_call"])
        db.add_message(letter["id"], "santa", reply)
        if end_call:
            db.mark_completed(letter["id"])

        updated = db.get_letter(letter["id"])
        return jsonify({
            "ok": True,
            "reply": reply,
            "end_call": end_call,
            "source": result.get("source", "fallback"),
            "audio": _santa_voice_payload(reply),
            "status": updated["status"],
            "letter": letter_view(updated),
        })

    @flask_app.post("/api/call/tts")
    def call_tts():
        """Synthesize a line in Santa's warm grandpa voice (base64 MP3)."""
        if rate_limited("tts"):
            return error_response(
                429, "RATE_LIMITED",
                "Santa's voice needs a little rest. Please try again in a moment.",
            )
        cfg = current_app.config
        data = json_body()
        text = str(data.get("text") or "").strip()
        if not text:
            return error_response(400, "VALIDATION", "Please say something for Santa to read first.")
        if len(text) > cfg["MAX_TTS_TEXT"]:
            return error_response(
                400, "VALIDATION",
                f"Santa's voice line can be up to {cfg['MAX_TTS_TEXT']} characters long.",
            )
        payload = _santa_voice_payload(text)
        if not payload:
            return jsonify({
                "ok": True,
                "available": False,
                "provider": "none",
                "audio_base64": None,
                "message": "Santa's neural voice is unavailable right now; the browser voice will be used.",
            })
        return jsonify({"ok": True, "available": True, **payload})

    @flask_app.post("/api/call/end")
    def call_end():
        data = json_body()
        normalized, phone_error = _parse_phone_or_error(data.get("phone"))
        if phone_error:
            return phone_error
        phone, _ = normalized
        letter = _find_owned_letter(data.get("letter_id"), phone)
        if not letter:
            return error_response(404, "NOT_FOUND", "We couldn't find that call for this phone number.")
        if letter["delivery_type"] != "call":
            return error_response(400, "NOT_A_CALL", "This letter doesn't have a phone call scheduled.")

        db = get_db()
        if letter["status"] == "delivered":
            db.mark_completed(letter["id"])
        updated = db.get_letter(letter["id"])
        return jsonify({
            "ok": True,
            "letter": letter_view(updated),
            "messages": [message_view(m) for m in db.get_messages(letter["id"])],
            "message": "Call ended. Merry Christmas!",
        })

    @flask_app.get("/api/call/history")
    def call_history():
        normalized, phone_error = _parse_phone_or_error(request.args.get("phone", ""))
        if phone_error:
            return phone_error
        phone, _ = normalized
        letter = _find_owned_letter(request.args.get("letter_id"), phone)
        if not letter:
            return error_response(404, "NOT_FOUND", "We couldn't find that call for this phone number.")
        if letter["delivery_type"] != "call":
            return error_response(400, "NOT_A_CALL", "This letter doesn't have a phone call scheduled.")
        return jsonify({
            "ok": True,
            "letter": letter_view(letter),
            "messages": [message_view(m) for m in get_db().get_messages(letter["id"])],
        })

    # -- Twilio Voice webhooks -------------------------------------------

    def _twilio_letter(token: str) -> dict | None:
        letter = get_db().get_letter_by_token(token)
        if not letter or letter["delivery_type"] != "call":
            return None
        return letter

    def _check_twilio_signature(token: str, attempt: int | None = None) -> bool:
        if not voice_call.signature_validation_enabled():
            return True
        signature = request.headers.get("X-Twilio-Signature", "")
        if attempt is None:
            url = voice_call.voice_url(token)
        else:
            url = voice_call.gather_url(token, attempt)
        params = request.form.to_dict(flat=True)
        return voice_call.validate_signature(url, params, signature)

    def twiml(body: str, status: int = 200) -> Response:
        return Response(body, status=status, mimetype="text/xml")

    @flask_app.route("/api/twilio/voice", methods=["GET", "POST"])
    def twilio_voice():
        token = request.args.get("token", "")
        letter = _twilio_letter(token)
        if not letter:
            return twiml(voice_call.twiml_error(
                "Sorry, this call link has expired. Please write a new letter to Santa at the North Pole Post Office."
            ))
        if not _check_twilio_signature(token):
            return twiml(voice_call.twiml_error("Sorry, this call could not be verified."), status=403)
        if letter["status"] == "completed":
            return twiml(voice_call.twiml_error(
                "Ho ho ho! This call has already ended. Merry Christmas!"
            ))

        db = get_db()
        if letter["status"] == "scheduled":
            # Twilio reached us before the scheduler flipped the status: claim it
            # without placing a second outbound call.
            db.claim_call_delivery(letter["id"])

        messages = db.get_messages(letter["id"])
        if not messages:
            greeting = santa_ai.call_greeting(letter)
            db.add_message(letter["id"], "santa", greeting)
        else:
            last_santa = next((m for m in reversed(messages) if m["role"] == "santa"), None)
            greeting = last_santa["content"] if last_santa else santa_ai.call_greeting(letter)

        return twiml(voice_call.twiml_greeting(greeting, token, attempt=1))

    @flask_app.route("/api/twilio/gather", methods=["GET", "POST"])
    def twilio_gather():
        token = request.args.get("token", "")
        try:
            attempt = max(1, int(request.args.get("attempt", "1")))
        except ValueError:
            attempt = 1

        letter = _twilio_letter(token)
        if not letter:
            return twiml(voice_call.twiml_error(
                "Sorry, this call link has expired. Please write a new letter to Santa."
            ))
        if not _check_twilio_signature(token, attempt=attempt):
            return twiml(voice_call.twiml_error("Sorry, this call could not be verified."), status=403)
        if letter["status"] == "completed":
            return twiml(voice_call.twiml_error("Ho ho ho! This call has already ended. Merry Christmas!"))

        speech = (request.form.get("SpeechResult") or "").strip()
        name = letter["child_name"]
        if not speech:
            return twiml(voice_call.twiml_silence_retry(name, token, attempt))

        db = get_db()
        history = db.get_messages(letter["id"])
        db.add_message(letter["id"], "child", speech)
        result = santa_ai.chat_reply(letter, history, speech)
        reply = result["reply"]
        end_call = bool(result["end_call"])
        db.add_message(letter["id"], "santa", reply)
        if end_call:
            db.mark_completed(letter["id"])

        return twiml(voice_call.twiml_reply(reply, token, attempt + 1, end_call))

    @flask_app.route("/api/twilio/status", methods=["GET", "POST"])
    def twilio_status():
        token = request.args.get("token", "")
        letter = _twilio_letter(token)
        if not letter:
            return ("", 204)
        call_status = (request.form.get("CallStatus") or request.args.get("CallStatus") or "").strip().lower()
        db = get_db()
        if call_status == "completed":
            db.mark_completed(letter["id"])
        elif call_status in ("failed", "busy", "no-answer", "canceled"):
            db.set_call_error(letter["id"], f"Twilio call status: {call_status}")
            log.info("Twilio status for letter #%s: %s", letter["id"], call_status)
        return ("", 204)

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
