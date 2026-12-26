"""Automated tests for Santa's Post Office (letters only).

Run with:
    python3 -m unittest -v test_app.py
or
    python3 -m unittest discover -v
"""
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
import urllib.error
from datetime import timedelta
from unittest import mock

# Configure the environment BEFORE importing app (the module creates a default
# Flask app at import time). Tests must never start the background scheduler.
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["RATE_LIMIT_ENABLED"] = "0"
os.environ["DATABASE_PATH"] = os.path.join(
    tempfile.mkdtemp(prefix="santa-import-"), "import.db"
)
for _key in ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL", "DATABASE_URL"):
    os.environ.pop(_key, None)

import app as app_module  # noqa: E402
import db as db_module  # noqa: E402
import santa_ai  # noqa: E402
from app import BASE_DIR, create_app, default_database_path, letter_view  # noqa: E402
from db import (  # noqa: E402
    Database,
    PhoneValidationError,
    from_iso,
    is_postgres_url,
    journal_mode,
    mask_phone,
    normalize_database_url,
    normalize_phone,
    to_iso,
    utcnow,
)
from scheduler import deliver_letter, process_due_letters  # noqa: E402

US_PHONE = "555-010-1234"
GOOD_LETTER = (
    "Dear Santa, I have been really good this year. I would love a red bicycle "
    "for Christmas! I helped my mom set the table and I shared my toys with my "
    "little brother. How is Rudolph? Say hello to the elves for me!"
)


def read_asset(*parts: str) -> str:
    with open(os.path.join(BASE_DIR, *parts), encoding="utf-8") as fh:
        return fh.read()


def make_payload(**overrides):
    payload = {
        "child_name": "Emma",
        "age": "7",
        "phone": US_PHONE,
        "letter_text": GOOD_LETTER,
    }
    payload.update(overrides)
    return payload


class StaticAssetsTestCase(unittest.TestCase):
    """The UI is letters-only, 100% English, and free of demo/call remnants."""

    def test_index_page_loads_with_letters_only_two_tab_layout(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(tmpdir.name, "static.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
        })
        res = app.test_client().get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)

        self.assertIn('lang="en"', html)
        self.assertIn("Santa's Post Office", html)
        self.assertIn("Write to Santa", html)
        self.assertIn("Santa's Mailbox", html)
        self.assertIn("✉️", html)
        self.assertIn("📬", html)
        self.assertIn("/static/app.js", html)
        self.assertIn("/static/style.css", html)
        self.assertIn("within the hour", html.lower())
        # Exactly two tabs: write + mailbox.
        self.assertEqual(html.count("data-tab="), 2)
        self.assertEqual(html.count('class="tab-panel'), 2)
        self.assertIn('id="tab-write"', html)
        self.assertIn('id="tab-mailbox"', html)
        # The handwritten letter card and success modal remain.
        self.assertIn('id="letterModal"', html)
        self.assertIn('id="letterPaper"', html)
        self.assertIn('id="successModal"', html)
        self.assertIn('id="letterForm"', html)
        self.assertIn('id="mailboxForm"', html)

    def test_index_page_has_no_demo_or_call_ui(self):
        html = read_asset("templates", "index.html")
        for forbidden in (
            "Demo",
            "demo",
            "Santa's Call",
            "delivery_type",
            "delivery-choice",
            "choice-card",
            "tab-call",
            "callOverlay",
            "callTimer",
            "Live Caption",
            "Tap to speak",
            "End Call",
            "transcriptModal",
            "only 1 phone call per day",
            "in-app voice call",
            "callLimitNotice",
            "callUsedWarning",
            "Free in-app",
        ):
            self.assertNotIn(forbidden, html, forbidden)
        # No "call" wording at all in the page copy.
        self.assertNotIn("call", html.lower())

    def test_app_js_has_no_call_demo_or_tts_code(self):
        js = read_asset("static", "app.js")
        for forbidden in (
            "speechSynthesis",
            "SpeechRecognition",
            "webkitSpeechRecognition",
            "AudioContext",
            "audioEl",
            "audio_base64",
            "/api/call",
            "/api/twilio",
            "deliver-now",
            "delivery_type",
            "demo",
            "Demo",
            "startIncomingCall",
            "callOverlay",
            "callPhone",
            "tts",
            "Twilio",
            "speech",
            "microphone",
        ):
            self.assertNotIn(forbidden, js, forbidden)
        # The core letters-only flow is still present.
        for marker in (
            "/api/letters",
            "/api/mailbox",
            "/api/health",
            "openLetterModal",
            "buildLetterCard",
            "countdown",
            "scheduled_at",
            "reply_text",
        ):
            self.assertIn(marker, js, marker)

    def test_style_css_has_no_call_demo_or_transcript_styles(self):
        css = read_asset("static", "style.css")
        for forbidden in (
            "call-overlay",
            "call-screen",
            "call-tool-btn",
            "demo-toggle",
            "toggle-track",
            "choice-grid",
            "limit-notice",
            "bubble",
            "transcript",
            "voice-bars",
            "live-caption",
            "stage-avatar",
        ):
            self.assertNotIn(forbidden, css, forbidden)
        for marker in (".tab-btn", ".letter-paper", ".postmark", ".wax-seal", ".letter-item"):
            self.assertIn(marker, css, marker)

    def test_removed_modules_and_dependencies_are_gone(self):
        self.assertFalse(os.path.exists(os.path.join(BASE_DIR, "tts.py")))
        self.assertFalse(os.path.exists(os.path.join(BASE_DIR, "voice_call.py")))
        self.assertIsNone(importlib.util.find_spec("tts"))
        self.assertIsNone(importlib.util.find_spec("voice_call"))
        self.assertFalse(hasattr(app_module, "tts"))
        self.assertFalse(hasattr(app_module, "voice_call"))
        # santa_ai is now focused on letters only.
        self.assertFalse(hasattr(santa_ai, "chat_reply"))
        self.assertFalse(hasattr(santa_ai, "call_greeting"))
        self.assertTrue(hasattr(santa_ai, "generate_letter_reply"))
        self.assertTrue(hasattr(santa_ai, "build_letter_reply"))
        requirements = read_asset("requirements.txt")
        self.assertNotIn("edge-tts", requirements.lower())
        self.assertNotIn("twilio", requirements.lower())
        self.assertIn("Flask", requirements)
        self.assertIn("gunicorn", requirements)

    def test_readme_and_env_example_are_letters_only(self):
        readme = read_asset("README.md")
        env_example = read_asset(".env.example")
        self.assertIn("within the hour", readme.lower())
        self.assertIn("Santa's Mailbox", readme)
        for forbidden in ("Twilio", "edge-tts", "Demo / test mode", "DEMO_MODE", "Santa's Call", "ENABLE_TWILIO_PSTN"):
            self.assertNotIn(forbidden, readme, forbidden)
        for forbidden in ("DEMO_MODE", "CALL_DELAY", "TWILIO", "TTS", "EDGE_TTS", "PUBLIC_BASE_URL"):
            self.assertNotIn(forbidden, env_example, forbidden)
        self.assertIn("LETTER_DELAY_MAX_MINUTES", env_example)


class SantaAppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 10,
            "LETTER_DELAY_MAX_MINUTES": 10,
        })
        self.client = self.app.test_client()
        self.db: Database = self.app.extensions["db"]

    def tearDown(self):
        self.tmpdir.cleanup()

    # -- helpers -----------------------------------------------------------

    def post_letter(self, **overrides):
        return self.client.post("/api/letters", json=make_payload(**overrides))

    def make_due(self, letter_id, seconds_ago=5):
        with self.db.writer() as conn:
            conn.execute(
                "UPDATE letters SET scheduled_at = ? WHERE id = ?",
                (to_iso(utcnow() - timedelta(seconds=seconds_ago)), letter_id),
            )

    # -- pages, health & removed endpoints ---------------------------------

    def test_database_init_uses_delete_journal_mode_by_default(self):
        with self.db.reader() as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "delete")
        self.assertFalse(os.path.exists(self.db_path + "-wal"))
        self.assertFalse(os.path.exists(self.db_path + "-shm"))

    def test_health_endpoint(self):
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["app"], "Santa's Post Office")
        self.assertEqual(data["database"], "sqlite")
        self.assertFalse(data["openai_enabled"])
        self.assertEqual(data["max_letter_length"], 1000)
        self.assertEqual(data["min_letter_length"], 5)
        self.assertEqual(data["letter_delay_min_minutes"], 10)
        self.assertEqual(data["letter_delay_max_minutes"], 10)
        self.assertIn("server_time", data)
        for removed in ("demo_enabled", "call_mode", "pstn_enabled", "tts", "twilio_configured", "call_delay_max_minutes"):
            self.assertNotIn(removed, data)

    def test_security_headers(self):
        page = self.client.get("/")
        self.assertEqual(page.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(page.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(page.headers.get("Referrer-Policy"), "same-origin")
        api_res = self.client.get("/api/health")
        self.assertEqual(api_res.headers.get("Cache-Control"), "no-store")

    def test_unknown_api_route_returns_json_404(self):
        res = self.client.get("/api/does-not-exist")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.get_json()["error"], "NOT_FOUND")

    def test_unknown_page_returns_404_with_app_shell(self):
        res = self.client.get("/some/unknown/page")
        self.assertEqual(res.status_code, 404)
        self.assertIn("Santa's Post Office", res.get_data(as_text=True))

    def test_method_not_allowed_returns_json_405(self):
        res = self.client.put("/api/letters", json=make_payload())
        self.assertEqual(res.status_code, 405)
        self.assertEqual(res.get_json()["error"], "METHOD_NOT_ALLOWED")

    def test_removed_call_demo_and_twilio_routes_return_404(self):
        removed = [
            ("post", "/api/call/start", {"letter_id": 1, "phone": US_PHONE}),
            ("post", "/api/call/chat", {"letter_id": 1, "phone": US_PHONE, "message": "hi"}),
            ("post", "/api/call/tts", {"text": "hello"}),
            ("post", "/api/call/end", {"letter_id": 1, "phone": US_PHONE}),
            ("get", "/api/call/history?letter_id=1&phone=555-010-1234", None),
            ("post", "/api/twilio/voice?token=abc", None),
            ("post", "/api/twilio/gather?token=abc", None),
            ("post", "/api/twilio/status?token=abc", None),
            ("post", "/api/letters/1/deliver-now", {"phone": US_PHONE}),
        ]
        for method, path, body in removed:
            with self.subTest(path=path):
                if method == "get":
                    res = self.client.get(path)
                else:
                    res = self.client.post(path, json=body or {})
                self.assertEqual(res.status_code, 404, path)
                if path.startswith("/api/"):
                    self.assertEqual(res.get_json()["error"], "NOT_FOUND")

    # -- validation --------------------------------------------------------

    def test_letter_validation_errors(self):
        expected = [
            make_payload(child_name=""),
            make_payload(child_name="x" * 31),
            make_payload(age="abc"),
            make_payload(age="1234"),
            make_payload(letter_text="hi"),
            make_payload(letter_text="a" * 1001),
            make_payload(phone="12345"),
            make_payload(phone=""),
            make_payload(phone="+12"),
        ]
        for payload in expected:
            with self.subTest(payload={k: (v[:20] if isinstance(v, str) else v) for k, v in payload.items()}):
                res = self.client.post("/api/letters", json=payload)
                self.assertEqual(res.status_code, 400)
                body = res.get_json()
                self.assertFalse(body["ok"])
                self.assertIn(body["error"], ("VALIDATION", "INVALID_PHONE"))
                self.assertTrue(body["message"])
                # Validation messages are English.
                self.assertTrue(all(ord(ch) < 0x2500 for ch in body["message"]))

    def test_invalid_json_body_is_rejected(self):
        res = self.client.post("/api/letters", data="not json at all", content_type="application/json")
        self.assertEqual(res.status_code, 400)

    def test_optional_age_can_be_omitted(self):
        res = self.post_letter(age="")
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.get_json()["letter"]["age"], "")
        self.assertIsNone(self.db.get_letter(res.get_json()["letter"]["id"])["age"])

    def test_phone_normalization(self):
        self.assertEqual(normalize_phone("555-010-1234"), "15550101234")
        self.assertEqual(normalize_phone("(555) 010-1234"), "15550101234")
        self.assertEqual(normalize_phone("1-555-010-1234"), "15550101234")
        self.assertEqual(normalize_phone("010-1234-5678"), "821012345678")
        self.assertEqual(normalize_phone("+82 10-1234-5678"), "821012345678")
        self.assertEqual(normalize_phone("+44 20 7946 0958"), "442079460958")
        for bad in ("", "123", "not-a-phone", "+12"):
            with self.assertRaises(PhoneValidationError):
                normalize_phone(bad)

    def test_mask_phone_hides_every_digit_but_the_last_four(self):
        masked = mask_phone("15550101234")
        self.assertTrue(masked.endswith("1234"))
        self.assertNotIn("15550101234", masked)
        self.assertIn("•", masked)

    # -- letters: scheduling ------------------------------------------------

    def test_submit_letter_is_scheduled_within_one_hour(self):
        res = self.post_letter()
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        letter = data["letter"]
        self.assertTrue(data["ok"])
        self.assertEqual(letter["status"], "scheduled")
        self.assertIsNone(letter["reply_text"])
        self.assertIsNone(letter["delivered_at"])
        self.assertNotIn("delivery_type", letter)
        self.assertNotIn("demo", letter)
        self.assertNotIn("call_ready", letter)
        diff = (from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds()
        self.assertEqual(diff, 600)  # configured 10 minutes
        self.assertLessEqual(diff, 3600)
        self.assertEqual(letter["age"], "7")
        self.assertEqual(letter["letter_text"], GOOD_LETTER)
        self.assertIn("mailbox", data["message"].lower())
        self.assertIn("within the hour", data["message"].lower())
        # Raw phone number is never returned, only a masked version.
        raw = json.dumps(data)
        self.assertNotIn("15550101234", raw)
        self.assertNotIn("5550101234", raw)
        self.assertTrue(letter["phone_masked"].endswith("1234"))
        self.assertIn("•", letter["phone_masked"])

    def test_legacy_demo_and_delivery_type_fields_are_ignored(self):
        # Old clients that still send demo=true / delivery_type=call must not
        # get instant delivery or a call — every letter follows normal delivery.
        res = self.post_letter(demo=True, delivery_type="call")
        self.assertEqual(res.status_code, 201)
        letter = res.get_json()["letter"]
        self.assertEqual(letter["status"], "scheduled")
        self.assertIsNone(letter["reply_text"])
        diff = (from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds()
        self.assertEqual(diff, 600)

    def test_delay_window_is_capped_at_one_hour(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "cap.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 55,
            "LETTER_DELAY_MAX_MINUTES": 120,
        })
        client = app.test_client()
        letter = client.post("/api/letters", json=make_payload()).get_json()["letter"]
        diff = (from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds()
        self.assertGreaterEqual(diff, 55 * 60)
        self.assertLessEqual(diff, 3600)

    def test_delay_window_never_exceeds_cap_even_if_min_is_too_high(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "cap2.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 90,
            "LETTER_DELAY_MAX_MINUTES": 120,
        })
        letter = app.test_client().post("/api/letters", json=make_payload()).get_json()["letter"]
        diff = (from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds()
        self.assertEqual(diff, 3600)

    def test_inverted_delay_window_collapses_to_the_maximum(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "cap3.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 30,
            "LETTER_DELAY_MAX_MINUTES": 10,
        })
        letter = app.test_client().post("/api/letters", json=make_payload()).get_json()["letter"]
        diff = (from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds()
        self.assertEqual(diff, 600)

    def test_random_delay_spans_configured_window(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "random.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 5,
            "LETTER_DELAY_MAX_MINUTES": 55,
        })
        client = app.test_client()
        diffs = []
        for _ in range(6):
            letter = client.post("/api/letters", json=make_payload()).get_json()["letter"]
            diffs.append((from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds())
        for diff in diffs:
            self.assertGreaterEqual(diff, 5 * 60)
            self.assertLessEqual(diff, 55 * 60)
        self.assertGreater(len(set(diffs)), 1)

    # -- mailbox & scheduler ------------------------------------------------

    def test_mailbox_lookup_by_phone(self):
        self.post_letter()
        self.post_letter(letter_text="Dear Santa, I would love a telescope for Christmas!", phone="(555) 010-1234")
        self.post_letter(phone="555-010-7777")
        res = self.client.get("/api/mailbox", query_string={"phone": "555-010-1234"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["letters"]), 2)
        self.assertNotIn("15550101234", json.dumps(data))
        self.assertTrue(data["phone_masked"].endswith("1234"))
        self.assertIn("server_time", data)
        self.assertIn("today_kst", data)
        for removed in ("demo_enabled", "call_used_today", "call_mode", "pstn_enabled", "twilio_configured"):
            self.assertNotIn(removed, data)

        empty = self.client.get("/api/mailbox", query_string={"phone": "555-010-0000"}).get_json()
        self.assertEqual(empty["letters"], [])

        self.assertEqual(self.client.get("/api/mailbox").status_code, 400)
        self.assertEqual(
            self.client.get("/api/mailbox", query_string={"phone": "nope"}).status_code, 400
        )

    def test_mailbox_orders_newest_first(self):
        first = self.post_letter(child_name="First").get_json()["letter"]
        second = self.post_letter(child_name="Second").get_json()["letter"]
        self.assertGreater(second["id"], first["id"])
        letters = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()["letters"]
        self.assertEqual([l["child_name"] for l in letters], ["Second", "First"])

    def test_scheduled_letter_is_delivered_on_read_when_due(self):
        letter = self.post_letter().get_json()["letter"]
        # Still in the future → stays scheduled, no reply exposed.
        data = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        self.assertEqual(data["letters"][0]["status"], "scheduled")
        self.assertIsNone(data["letters"][0]["reply_text"])

        self.make_due(letter["id"])
        data = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        delivered = data["letters"][0]
        self.assertEqual(delivered["status"], "delivered")
        self.assertIsNotNone(delivered["delivered_at"])
        reply = delivered["reply_text"]
        self.assertIn("Emma", reply)
        self.assertIn("bicycle", reply.lower())
        self.assertIn("Rudolph", reply)
        self.assertIn("Santa Claus", reply)
        self.assertIn("P.S.", reply)
        self.assertTrue(reply.startswith(("Dear", "My dear", "Hello", "Dearest")))
        self.assertGreater(len(reply), 300)

    def test_mailbox_on_read_delivers_only_the_requested_phone(self):
        mine = self.post_letter().get_json()["letter"]
        other = self.post_letter(phone="555-010-7777", child_name="Other").get_json()["letter"]
        self.make_due(mine["id"])
        self.make_due(other["id"])

        self.client.get("/api/mailbox", query_string={"phone": US_PHONE})

        self.assertEqual(self.db.get_letter(mine["id"])["status"], "delivered")
        self.assertEqual(self.db.get_letter(other["id"])["status"], "scheduled")

    def test_process_due_letters_is_idempotent(self):
        letter = self.post_letter().get_json()["letter"]
        self.make_due(letter["id"])
        first = process_due_letters(self.db)
        self.assertEqual(len(first), 1)
        reply = first[0]["reply_text"]
        second = process_due_letters(self.db)
        self.assertEqual(second, [])
        self.assertEqual(self.db.get_letter(letter["id"])["reply_text"], reply)

    def test_process_due_letters_leaves_future_letters_scheduled(self):
        future = self.post_letter().get_json()["letter"]
        due = self.post_letter(child_name="Due").get_json()["letter"]
        self.make_due(due["id"])
        delivered = process_due_letters(self.db)
        self.assertEqual([l["id"] for l in delivered], [due["id"]])
        self.assertEqual(self.db.get_letter(future["id"])["status"], "scheduled")

    def test_deliver_letter_handles_none_and_already_delivered(self):
        self.assertIsNone(deliver_letter(self.db, None))
        letter = self.post_letter().get_json()["letter"]
        first = deliver_letter(self.db, letter)
        self.assertEqual(first["status"], "delivered")
        again = deliver_letter(self.db, first)
        self.assertEqual(again["reply_text"], first["reply_text"])

    def test_letter_view_only_exposes_reply_once_delivered(self):
        letter = self.post_letter().get_json()["letter"]
        row = self.db.get_letter(letter["id"])
        self.assertIsNone(letter_view(row)["reply_text"])
        row["reply_text"] = "Secret reply"
        row["status"] = "delivered"
        self.assertEqual(letter_view(row)["reply_text"], "Secret reply")
        self.assertNotIn(row["phone"], json.dumps(letter_view(row)))

    def test_rate_limits(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "ratelimit.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": True,
            "RATE_LIMIT_LETTERS_PER_HOUR": 2,
            "RATE_LIMIT_LOOKUPS_PER_MINUTE": 2,
        })
        client = app.test_client()
        self.assertEqual(client.post("/api/letters", json=make_payload()).status_code, 201)
        self.assertEqual(client.post("/api/letters", json=make_payload()).status_code, 201)
        third = client.post("/api/letters", json=make_payload())
        self.assertEqual(third.status_code, 429)
        self.assertEqual(third.get_json()["error"], "RATE_LIMITED")

        self.assertEqual(client.get("/api/mailbox", query_string={"phone": US_PHONE}).status_code, 200)
        self.assertEqual(client.get("/api/mailbox", query_string={"phone": US_PHONE}).status_code, 200)
        limited = client.get("/api/mailbox", query_string={"phone": US_PHONE})
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.get_json()["error"], "RATE_LIMITED")


class DatabaseConfigTests(unittest.TestCase):
    """Defaults that keep SQLite healthy on Render's container filesystem."""

    def _env_without(self, *keys, **extra):
        env = {k: v for k, v in os.environ.items() if k not in keys}
        env.update(extra)
        return env

    def test_journal_mode_defaults_to_delete(self):
        with mock.patch.dict(os.environ, self._env_without("SQLITE_JOURNAL_MODE"), clear=True):
            self.assertEqual(journal_mode(), "DELETE")

    def test_journal_mode_can_be_overridden(self):
        with mock.patch.dict(os.environ, self._env_without("SQLITE_JOURNAL_MODE", SQLITE_JOURNAL_MODE="truncate"), clear=True):
            self.assertEqual(journal_mode(), "TRUNCATE")
        with mock.patch.dict(os.environ, self._env_without("SQLITE_JOURNAL_MODE", SQLITE_JOURNAL_MODE="not-a-mode"), clear=True):
            self.assertEqual(journal_mode(), "DELETE")

    def test_render_defaults_database_path_to_tmp(self):
        with mock.patch.dict(os.environ, self._env_without("DATABASE_PATH", RENDER="true"), clear=True):
            self.assertEqual(default_database_path(), "/tmp/santa.db")

    def test_render_respects_explicit_database_path(self):
        with mock.patch.dict(
            os.environ,
            self._env_without("DATABASE_PATH", RENDER="true", DATABASE_PATH="/var/data/santa.db"),
            clear=True,
        ):
            self.assertEqual(default_database_path(), "/var/data/santa.db")

    def test_local_default_database_path_is_project_dir(self):
        with mock.patch.dict(os.environ, self._env_without("DATABASE_PATH", "RENDER"), clear=True):
            self.assertEqual(default_database_path(), os.path.join(BASE_DIR, "santa.db"))

    def test_init_switches_existing_wal_database_to_delete(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "legacy.db")
            conn = sqlite3.connect(path)
            conn.execute("PRAGMA journal_mode = WAL")
            conn.close()
            with mock.patch.dict(os.environ, self._env_without("SQLITE_JOURNAL_MODE"), clear=True):
                db = Database(path)
                db.init()
            with db.reader() as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode.lower(), "delete")


class LegacyDatabaseMigrationTests(unittest.TestCase):
    """An old letters+calls database is rebuilt into the letters-only schema."""

    OLD_SCHEMA = """
    CREATE TABLE letters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        child_name TEXT NOT NULL,
        age TEXT,
        phone TEXT NOT NULL,
        phone_e164 TEXT NOT NULL,
        letter_text TEXT NOT NULL,
        delivery_type TEXT NOT NULL CHECK (delivery_type IN ('letter', 'call')),
        status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN ('scheduled', 'delivered', 'completed')),
        scheduled_at TEXT NOT NULL,
        delivered_at TEXT,
        reply_text TEXT,
        call_token TEXT UNIQUE,
        call_sid TEXT,
        call_error TEXT,
        demo INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE call_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        letter_id INTEGER NOT NULL REFERENCES letters(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('child', 'santa')),
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """

    def test_legacy_database_is_rebuilt_letters_only(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "legacy.db")
            conn = sqlite3.connect(path)
            conn.executescript(self.OLD_SCHEMA)
            now = to_iso(utcnow())
            conn.execute(
                "INSERT INTO letters (child_name, age, phone, phone_e164, letter_text, delivery_type, status, "
                "scheduled_at, delivered_at, reply_text, created_at, updated_at) "
                "VALUES ('Emma', '7', '15550101234', '+15550101234', 'Dear Santa, a bicycle please!', 'letter', "
                "'scheduled', ?, NULL, NULL, ?, ?)",
                (now, now, now),
            )
            conn.execute(
                "INSERT INTO letters (child_name, age, phone, phone_e164, letter_text, delivery_type, status, "
                "scheduled_at, delivered_at, reply_text, created_at, updated_at) "
                "VALUES ('Liam', '5', '15550101234', '+15550101234', 'I want a teddy bear.', 'letter', "
                "'delivered', ?, ?, 'Dear Liam, ...', ?, ?)",
                (now, now, now, now),
            )
            conn.execute(
                "INSERT INTO letters (child_name, phone, phone_e164, letter_text, delivery_type, status, "
                "scheduled_at, call_token, created_at, updated_at) "
                "VALUES ('Call Kid', '15550101234', '+15550101234', 'Call me!', 'call', 'delivered', ?, 'tok', ?, ?)",
                (now, now, now),
            )
            conn.execute(
                "INSERT INTO call_messages (letter_id, role, content, created_at) VALUES (3, 'santa', 'Hi', ?)",
                (now,),
            )
            conn.commit()
            conn.close()

            db = Database(path)
            db.init()

            with db.reader() as conn:
                cols = [r[1] for r in conn.execute("PRAGMA table_info(letters)").fetchall()]
                rows = conn.execute("SELECT child_name, status, reply_text FROM letters ORDER BY id").fetchall()
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertEqual(
                set(cols),
                {"id", "child_name", "age", "phone", "letter_text", "status", "scheduled_at",
                 "delivered_at", "reply_text", "created_at", "updated_at"},
            )
            self.assertEqual([r["child_name"] for r in rows], ["Emma", "Liam"])
            self.assertEqual(rows[1]["reply_text"], "Dear Liam, ...")
            self.assertNotIn("call_messages", tables)

            # The rebuilt table accepts the new letters-only insert.
            created = db.create_letter(
                child_name="Ava", age=None, phone="15550101234",
                letter_text="Dear Santa, a telescope please!", delay_seconds=60,
            )
            self.assertEqual(created["status"], "scheduled")
            due = db.due_letters("9999-12-31T23:59:59Z")
            self.assertEqual(len(due), 2)  # legacy scheduled letter + the new one
            self.assertIn(created["id"], [l["id"] for l in due])


class SantaAiFallbackTests(unittest.TestCase):
    """Unit tests for the built-in (no API key) English Santa letter persona."""

    def test_analyze_letter_extracts_topics(self):
        text = (
            "Hi Santa! I am 8 years old. When I grow up I want to be a firefighter. "
            "I was naughty once and got in trouble, but I helped my mom and I shared my toys. "
            "My teacher said I am good at school. Are you real? How is Rudolph? "
            "I would like a telescope for Christmas. My puppy is cute."
        )
        info = santa_ai.analyze_letter(text)
        self.assertIn("telescope", [g.lower() for g in info["gifts"]])
        self.assertEqual(info["dream"].lower(), "firefighter")
        self.assertTrue(info["good_deeds"])
        self.assertTrue(info["regret"])
        self.assertTrue(info["school"])
        self.assertIn("mom", info["family"])
        self.assertIn("puppy", info["family"])
        self.assertIn("real", info["questions"])
        self.assertIn("rudolph", info["questions"])
        self.assertEqual(info["age_in_text"], "8")
        self.assertTrue(info["snippet"])

    def test_build_letter_reply_personalizes_each_letter(self):
        reply = santa_ai.build_letter_reply(
            "Liam",
            "6",
            "Dear Santa, I want to be a firefighter when I grow up. I have been good and "
            "helped my mom. How is Rudolph? I would like a telescope for Christmas.",
            seed=7,
        )
        lower = reply.lower()
        self.assertIn("Liam", reply)
        self.assertIn("firefighter", lower)
        self.assertIn("mom", lower)
        self.assertIn("rudolph", lower)
        self.assertIn("telescope", lower)
        self.assertIn("santa claus", lower)
        self.assertIn("p.s.", lower)
        self.assertGreater(len(reply), 400)

        another = santa_ai.build_letter_reply("Zoe", None, "hi santa", seed=3)
        self.assertIn("Zoe", another)
        self.assertIn("Santa Claus", another)
        self.assertGreater(len(another), 250)
        self.assertNotIn("{", another)
        self.assertNotIn("None", another)

    def test_openai_unreachable_falls_back_to_builtin_santa(self):
        letter = {
            "id": 42,
            "child_name": "Ava",
            "age": "5",
            "letter_text": "I would like a teddy bear for Christmas!",
        }
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-invalid", "OPENAI_BASE_URL": "http://127.0.0.1:9/v1"}):
            with mock.patch("santa_ai.urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
                reply = santa_ai.generate_letter_reply(letter)
        self.assertIn("Ava", reply)
        self.assertIn("teddy bear", reply.lower())
        self.assertIn("Santa Claus", reply)

    def test_letter_prompt_describes_kind_70s_american_grandpa_persona(self):
        prompt = santa_ai._letter_system_prompt()
        self.assertIn(santa_ai.SANTA_PERSONA, prompt)
        self.assertIn("70-year-old American grandfather", prompt)
        self.assertIn("English only", prompt)
        self.assertIn("plain text", prompt)
        self.assertIn("P.S.", prompt)
        self.assertIn("With love,\nSanta Claus 🎅\nNorth Pole Post Office", prompt)
        # Letters only: no phone-call instructions or promises.
        lower = prompt.lower()
        self.assertNotIn("phone", lower)
        self.assertNotIn("call", lower)
        self.assertNotIn("voice", lower)

    def test_santa_persona_has_growing_up_warmth_and_no_call_promises(self):
        for text in (santa_ai.SANTA_PERSONA, santa_ai.SANTA_GROWING_UP_GUIDANCE):
            self.assertIn("trusted North Pole helpers", text)
            self.assertIn("turns eleven", text)
            self.assertIn("always answer their letters", text)
            self.assertNotIn("call", text.lower())

    def test_analyze_letter_detects_growing_up_and_mom_dad_helper_talk(self):
        for text in (
            "Dear Santa, I am turning 11 next year. Will you still visit me?",
            "I miss your visits so much.",
            "My mom and dad are your helpers now.",
            "My parents told me you won't come anymore when I'm eleven.",
            "I am too old for Santa now.",
        ):
            self.assertTrue(santa_ai.analyze_letter(text)["growing_up"], text)
        for text in (
            "Dear Santa, I want to be a firefighter when I grow up. I would like a telescope.",
            "I helped my mom set the table.",
            "When I grow up, I want to be an astronaut.",
            "My brother is 11 years old and likes trains.",
            "I have 11 candy canes.",
        ):
            self.assertFalse(santa_ai.analyze_letter(text)["growing_up"], text)
        self.assertFalse(santa_ai.analyze_letter(GOOD_LETTER)["growing_up"])

    def test_growing_up_letter_shares_the_mom_and_dad_helper_secret(self):
        letter_text = (
            "Dear Santa, I am turning 11 next year. Mom and Dad said you won't visit anymore, "
            "but I miss your visits so much. I have been good and helped my mom. "
            "I would like a telescope for Christmas."
        )
        reply = santa_ai.build_letter_reply("Jun", "10", letter_text, seed=7)
        lower = reply.lower()
        self.assertIn("mom and dad", lower)
        self.assertIn("trusted north pole helpers", lower)
        self.assertIn("always answer", lower)
        self.assertIn("heart", lower)
        self.assertIn("never", lower)
        self.assertIn("telescope", lower)
        self.assertIn("10 years old", lower)
        self.assertNotIn("call you", lower)
        self.assertNotIn("phone", lower)

    def test_regular_letter_does_not_mention_the_growing_up_secret(self):
        reply = santa_ai.build_letter_reply("Emma", "7", GOOD_LETTER, seed=11)
        lower = reply.lower()
        self.assertIn("bicycle", lower)
        self.assertIn("rudolph", lower)
        self.assertNotIn("north pole helpers", lower)
        self.assertNotIn("turns eleven", lower)
        self.assertNotIn("call you", lower)

    def test_missing_santa_letter_is_comforting(self):
        reply = santa_ai.build_letter_reply(
            "Mia", "9", "Dear Santa, I miss you so much. I will always write to you.", seed=5
        )
        lower = reply.lower()
        self.assertIn("mia", lower)
        self.assertIn("miss", lower)
        self.assertIn("write back", lower)
        self.assertNotIn("call you", lower)

    def test_reply_never_contains_placeholders(self):
        for seed in range(8):
            reply = santa_ai.build_letter_reply("Noah", "8", GOOD_LETTER, seed=seed)
            self.assertNotIn("{name}", reply)
            self.assertNotIn("{snippet}", reply)
            self.assertNotIn("{gift_text}", reply)
            self.assertNotIn("None", reply)


# ---------------------------------------------------------------------------
# Phone formats & PostgreSQL support
# ---------------------------------------------------------------------------

class KoreanPhoneFormatTests(unittest.TestCase):
    """The same Korean mobile number written in any common format is one key."""

    VARIANTS = (
        "010-3746-9738",
        "01037469738",
        "010 3746 9738",
        "+82 10-3746-9738",
        "+82 10 3746 9738",
        "+821037469738",
        "82 10-3746-9738",
        "821037469738",
    )

    def test_korean_mobile_formats_normalise_to_the_same_key(self):
        self.assertEqual({normalize_phone(v) for v in self.VARIANTS}, {"821037469738"})
        self.assertEqual(mask_phone("821037469738"), "••• ••• 9738")

    def test_mailbox_lookup_works_from_every_korean_format(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app = create_app({
                "TESTING": True,
                "DATABASE_URL": "",
                "DATABASE_PATH": os.path.join(tmpdir, "test.db"),
                "DISABLE_SCHEDULER": True,
                "RATE_LIMIT_ENABLED": False,
                "LETTER_DELAY_MIN_MINUTES": 10,
                "LETTER_DELAY_MAX_MINUTES": 10,
            })
            client = app.test_client()
            res = client.post("/api/letters", json=make_payload(phone="010-3746-9738"))
            self.assertEqual(res.status_code, 201)
            letter_id = res.get_json()["letter"]["id"]

            for variant in self.VARIANTS:
                res = client.get("/api/mailbox", query_string={"phone": variant})
                self.assertEqual(res.status_code, 200, variant)
                data = res.get_json()
                self.assertEqual([l["id"] for l in data["letters"]], [letter_id], variant)
                self.assertEqual(data["phone_masked"], "••• ••• 9738", variant)


class DatabaseUrlSelectionTests(unittest.TestCase):
    """DATABASE_URL selects PostgreSQL; everything else stays on SQLite."""

    def test_is_postgres_url(self):
        for url in ("postgres://u:p@h/db", "postgresql://u:p@h/db", "  POSTGRESQL://u:p@h/db "):
            self.assertTrue(is_postgres_url(url), url)
        for url in ("", None, "   ", "santa.db", "/tmp/santa.db", "http://example.com", "mysql://u:p@h/db"):
            self.assertFalse(is_postgres_url(url), url)

    def test_normalize_database_url_rewrites_the_postgres_scheme_only(self):
        self.assertEqual(
            normalize_database_url("postgres://u:p@host:5432/db"),
            "postgresql://u:p@host:5432/db",
        )
        self.assertEqual(
            normalize_database_url("  postgresql://u:p@host/db?sslmode=require "),
            "postgresql://u:p@host/db?sslmode=require",
        )
        self.assertEqual(normalize_database_url("santa.db"), "santa.db")

    def test_database_reads_database_url_from_the_environment(self):
        fake = _FakePgServer()
        with mock.patch.object(db_module, "psycopg", fake.as_module()), \
                mock.patch.dict(os.environ, {"DATABASE_URL": "postgres://u:p@host:5432/santa"}, clear=False):
            db = Database("/tmp/ignored.db")
        self.assertEqual(db.backend, "postgresql")
        self.assertTrue(db.is_postgres)
        self.assertIsNone(db.path)
        self.assertEqual(db.url, "postgresql://u:p@host:5432/santa")

    def test_explicit_empty_database_url_keeps_sqlite(self):
        fake = _FakePgServer()
        with tempfile.TemporaryDirectory() as tmpdir, \
                mock.patch.object(db_module, "psycopg", fake.as_module()), \
                mock.patch.dict(os.environ, {"DATABASE_URL": "postgres://u:p@host/db"}, clear=False):
            path = os.path.join(tmpdir, "local.db")
            db = Database(path, url="")
            db.init()
        self.assertEqual(db.backend, "sqlite")
        self.assertEqual(db.path, path)
        self.assertEqual(fake.connect_calls, [])

    def test_blank_database_url_falls_back_to_sqlite(self):
        with mock.patch.dict(os.environ, {"DATABASE_URL": "   "}, clear=False):
            db = Database("/tmp/example.db")
        self.assertEqual(db.backend, "sqlite")
        self.assertEqual(db.path, "/tmp/example.db")

    def test_missing_psycopg_gives_a_clear_error(self):
        with mock.patch.object(db_module, "psycopg", None):
            with self.assertRaises(RuntimeError) as ctx:
                Database(url="postgresql://u:p@host/db")
        self.assertIn("psycopg", str(ctx.exception))

    def test_requirements_include_psycopg_binary(self):
        requirements = read_asset("requirements.txt")
        self.assertIn("psycopg[binary]", requirements)
        self.assertIn("Flask", requirements)
        self.assertIn("gunicorn", requirements)


class _FakePgCursor:
    def __init__(self, rows=None, rowcount=-1):
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakePgTransaction:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.server.events.append("BEGIN")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        self.conn.server.events.append("ROLLBACK" if exc_type else "COMMIT")
        return False


class _FakePgConnection:
    """In-memory stand-in for a psycopg3 connection bound to a _FakePgServer."""

    def __init__(self, server):
        self.server = server
        self.closed = False

    def transaction(self):
        return _FakePgTransaction(self)

    def close(self):
        self.closed = True

    def execute(self, sql, params=None):
        text = " ".join(sql.split())
        if "?" in text:
            raise AssertionError(f"SQLite placeholder used on PostgreSQL: {text}")
        self.server.sql.append((text, params))
        upper = text.upper()

        if upper.startswith(("CREATE TABLE", "CREATE INDEX")):
            self.server.ddl.append(text)
            return _FakePgCursor()

        if upper.startswith("INSERT INTO LETTERS"):
            params = tuple(params or ())
            row = {
                "id": self.server.next_id,
                "child_name": params[0],
                "age": params[1],
                "phone": params[2],
                "letter_text": params[3],
                "status": "scheduled",
                "scheduled_at": params[4],
                "delivered_at": None,
                "reply_text": None,
                "created_at": params[5],
                "updated_at": params[6],
            }
            self.server.next_id += 1
            self.server.rows.append(row)
            if "RETURNING ID" in upper:
                return _FakePgCursor([{"id": row["id"]}])
            return _FakePgCursor(rowcount=1)

        if upper.startswith("SELECT * FROM LETTERS WHERE ID ="):
            letter_id = int(params[0])
            return _FakePgCursor([dict(r) for r in self.server.rows if r["id"] == letter_id])

        if upper.startswith("SELECT * FROM LETTERS WHERE PHONE ="):
            phone, limit = params[0], int(params[1])
            rows = [dict(r) for r in self.server.rows if r["phone"] == phone]
            rows.sort(key=lambda r: (r["created_at"], r["id"]), reverse=True)
            return _FakePgCursor(rows[:limit])

        if upper.startswith("SELECT * FROM LETTERS WHERE STATUS = 'SCHEDULED'"):
            now_iso = params[0]
            phone = params[1] if len(params) > 1 else None
            rows = [
                dict(r) for r in self.server.rows
                if r["status"] == "scheduled"
                and r["scheduled_at"] <= now_iso
                and (phone is None or r["phone"] == phone)
            ]
            rows.sort(key=lambda r: (r["scheduled_at"], r["id"]))
            return _FakePgCursor(rows)

        if upper.startswith("UPDATE LETTERS SET STATUS = 'DELIVERED'"):
            reply_text, delivered_at, updated_at, letter_id = params
            count = 0
            for row in self.server.rows:
                if row["id"] == int(letter_id) and row["status"] == "scheduled":
                    row.update(
                        status="delivered",
                        reply_text=reply_text,
                        delivered_at=delivered_at,
                        updated_at=updated_at,
                    )
                    count += 1
            return _FakePgCursor(rowcount=count)

        raise AssertionError(f"Unhandled fake PostgreSQL statement: {text}")


class _FakePgServer:
    """Shared state behind a minimal fake psycopg3 module."""

    def __init__(self):
        self.rows = []
        self.next_id = 1
        self.ddl = []
        self.sql = []
        self.events = []
        self.connect_calls = []

    def connect(self, conninfo, **kwargs):
        self.connect_calls.append((conninfo, kwargs))
        return _FakePgConnection(self)

    def as_module(self):
        server = self

        class _FakePsycopg:
            @staticmethod
            def connect(conninfo, **kwargs):
                return server.connect(conninfo, **kwargs)

        return _FakePsycopg


class FakePostgresDatabaseTests(unittest.TestCase):
    """The PostgreSQL branch emits PostgreSQL DDL/SQL with %s placeholders."""

    def setUp(self):
        self.server = _FakePgServer()
        patcher = mock.patch.object(db_module, "psycopg", self.server.as_module())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = Database("ignored.db", url="postgres://user:pass@db.example.com:5432/santa")

    def test_init_creates_postgres_table_and_indexes(self):
        self.db.init()
        ddl = " ".join(self.server.ddl)
        self.assertIn("CREATE TABLE IF NOT EXISTS letters", ddl)
        self.assertIn("id SERIAL PRIMARY KEY", ddl)
        self.assertIn("CREATE INDEX IF NOT EXISTS idx_letters_phone", ddl)
        self.assertIn("idx_letters_phone_created", ddl)
        self.assertIn("idx_letters_due", ddl)
        self.assertNotIn("AUTOINCREMENT", ddl)
        self.assertNotIn("PRAGMA", ddl)
        conninfo, kwargs = self.server.connect_calls[0]
        self.assertEqual(conninfo, "postgresql://user:pass@db.example.com:5432/santa")
        self.assertEqual(kwargs.get("connect_timeout"), 10)
        self.assertIn("row_factory", kwargs)
        self.assertIn("COMMIT", self.server.events)

    def test_create_letter_uses_percent_placeholders_and_returning_id(self):
        self.db.init()
        letter = self.db.create_letter(
            child_name="Emma",
            age="7",
            phone="821037469738",
            letter_text="Dear Santa, a telescope please!",
            delay_seconds=600,
            now=from_iso("2026-12-26T00:00:00Z"),
        )
        self.assertEqual(letter["id"], 1)
        self.assertEqual(letter["status"], "scheduled")
        self.assertEqual(letter["scheduled_at"], "2026-12-26T00:10:00Z")
        insert_sql = [s for s, _ in self.server.sql if s.upper().startswith("INSERT")][0]
        self.assertIn("RETURNING id", insert_sql)
        self.assertEqual(insert_sql.count("%s"), 7)
        self.assertNotIn("?", insert_sql)
        self.assertIn("BEGIN", self.server.events)
        self.assertIn("COMMIT", self.server.events)

    def test_due_letters_claim_and_phone_listing_work_on_postgres(self):
        self.db.init()
        now = from_iso("2026-12-26T00:00:00Z")
        first = self.db.create_letter(
            child_name="Emma", age="7", phone="821037469738",
            letter_text="Dear Santa, a telescope please!", delay_seconds=600, now=now,
        )
        second = self.db.create_letter(
            child_name="Liam", age=None, phone="15550101234",
            letter_text="Teddy bear please, Santa!", delay_seconds=600, now=now,
        )
        self.assertEqual(self.db.due_letters(to_iso(now + timedelta(minutes=5))), [])
        due = self.db.due_letters(to_iso(now + timedelta(minutes=10)))
        self.assertEqual([l["id"] for l in due], [first["id"], second["id"]])
        due_korean = self.db.due_letters(to_iso(now + timedelta(minutes=10)), phone="821037469738")
        self.assertEqual([l["id"] for l in due_korean], [first["id"]])

        self.assertTrue(self.db.claim_letter_delivery(first["id"], "Dear Emma...", now=now + timedelta(minutes=10)))
        self.assertFalse(self.db.claim_letter_delivery(first["id"], "again", now=now + timedelta(minutes=11)))
        stored = self.db.get_letter(first["id"])
        self.assertEqual(stored["status"], "delivered")
        self.assertEqual(stored["reply_text"], "Dear Emma...")
        self.assertEqual(stored["delivered_at"], "2026-12-26T00:10:00Z")
        self.assertEqual([l["id"] for l in self.db.list_letters_by_phone("821037469738")], [first["id"]])
        self.assertEqual([l["id"] for l in self.db.due_letters(to_iso(now + timedelta(minutes=10)))], [second["id"]])


class FakePostgresAppFlowTests(unittest.TestCase):
    """The Flask app works end to end when DATABASE_URL points at PostgreSQL."""

    def setUp(self):
        self.server = _FakePgServer()
        patcher = mock.patch.object(db_module, "psycopg", self.server.as_module())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = create_app({
            "TESTING": True,
            "DATABASE_URL": "postgres://user:pass@db.example.com/santa",
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 10,
            "LETTER_DELAY_MAX_MINUTES": 10,
        })
        self.client = self.app.test_client()

    def test_health_reports_postgresql_backend(self):
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["database"], "postgresql")
        self.assertEqual(self.server.connect_calls[0][0], "postgresql://user:pass@db.example.com/santa")

    def test_letter_is_found_and_delivered_from_any_device_or_phone_format(self):
        res = self.client.post("/api/letters", json=make_payload(phone="010-3746-9738"))
        self.assertEqual(res.status_code, 201)
        letter_id = res.get_json()["letter"]["id"]

        for variant in ("01037469738", "+82 10-3746-9738", "+82 10 3746 9738", "82 10-3746-9738"):
            res = self.client.get("/api/mailbox", query_string={"phone": variant})
            self.assertEqual(res.status_code, 200, variant)
            data = res.get_json()
            self.assertEqual([l["id"] for l in data["letters"]], [letter_id], variant)
            self.assertEqual(data["phone_masked"], "••• ••• 9738", variant)
            self.assertEqual(data["letters"][0]["status"], "scheduled", variant)

        other = self.client.get("/api/mailbox", query_string={"phone": "010-0000-0000"})
        self.assertEqual(other.get_json()["letters"], [])

        # Once the delivery time arrives, the next mailbox read delivers the reply.
        self.server.rows[0]["scheduled_at"] = to_iso(utcnow() - timedelta(seconds=5))
        res = self.client.get("/api/mailbox", query_string={"phone": "821037469738"})
        data = res.get_json()
        self.assertEqual(data["letters"][0]["status"], "delivered")
        reply = data["letters"][0]["reply_text"]
        self.assertTrue(reply)
        self.assertIn("Emma", reply)


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"), "set TEST_DATABASE_URL to run real PostgreSQL tests")
class PostgresIntegrationTests(unittest.TestCase):
    """Opt-in end-to-end checks against a real PostgreSQL server."""

    def setUp(self):
        self.url = os.environ["TEST_DATABASE_URL"]
        self.db = Database(url=self.url)
        self.db.init()
        with self.db.writer() as conn:
            conn.execute("DELETE FROM letters")

    def test_letter_lifecycle_on_real_postgres(self):
        self.assertEqual(self.db.backend, "postgresql")
        now = utcnow()
        letter = self.db.create_letter(
            child_name="Emma", age="7", phone="821037469738",
            letter_text="Dear Santa, a telescope please!", delay_seconds=60, now=now,
        )
        self.assertIsInstance(letter["id"], int)
        self.assertEqual(letter["status"], "scheduled")
        self.assertEqual([l["id"] for l in self.db.list_letters_by_phone("821037469738")], [letter["id"]])
        self.assertEqual(
            [l["id"] for l in self.db.due_letters(to_iso(now + timedelta(seconds=60)))],
            [letter["id"]],
        )
        self.assertTrue(
            self.db.claim_letter_delivery(letter["id"], "Dear Emma...", now=now + timedelta(seconds=61))
        )
        self.assertFalse(self.db.claim_letter_delivery(letter["id"], "again"))
        stored = self.db.get_letter(letter["id"])
        self.assertEqual(stored["status"], "delivered")
        self.assertEqual(stored["reply_text"], "Dear Emma...")

        app = create_app({
            "TESTING": True,
            "DATABASE_URL": self.url,
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
        })
        client = app.test_client()
        res = client.get("/api/mailbox", query_string={"phone": "010-3746-9738"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual([l["id"] for l in res.get_json()["letters"]], [letter["id"]])
        self.assertEqual(res.get_json()["letters"][0]["status"], "delivered")


if __name__ == "__main__":
    unittest.main(verbosity=2)
