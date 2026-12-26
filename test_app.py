"""Automated tests for Santa's Post Office.

Run with:
    python3 -m unittest -v test_app.py
or
    python3 -m unittest discover -v
"""
import json
import os
import tempfile
import unittest
import urllib.error
import base64
import asyncio
import time
from datetime import timedelta
from unittest import mock

# Configure the environment BEFORE importing app (the module creates a default
# Flask app at import time). Tests must never start the background scheduler.
os.environ["DISABLE_SCHEDULER"] = "1"
os.environ["RATE_LIMIT_ENABLED"] = "0"
os.environ["SANTA_TESTING"] = "1"
os.environ["DATABASE_PATH"] = os.path.join(
    tempfile.mkdtemp(prefix="santa-import-"), "import.db"
)
for _key in (
    "OPENAI_API_KEY",
    "TWILIO_ACCOUNT_SID",
    "TWILIO_AUTH_TOKEN",
    "TWILIO_PHONE_NUMBER",
    "PUBLIC_BASE_URL",
    "RENDER_EXTERNAL_URL",
    "TWILIO_VOICE_WEBHOOK_URL",
):
    os.environ.pop(_key, None)

import santa_ai  # noqa: E402
import tts  # noqa: E402
import voice_call  # noqa: E402
from app import create_app, default_database_path, letter_view  # noqa: E402
from db import (  # noqa: E402
    Database,
    PhoneValidationError,
    from_iso,
    journal_mode,
    normalize_phone,
    to_iso,
    utcnow,
)
from scheduler import process_due_letters  # noqa: E402

US_PHONE = "555-010-1234"
GOOD_LETTER = (
    "Dear Santa, I have been really good this year. I would love a red bicycle "
    "for Christmas! I helped my mom set the table and I shared my toys with my "
    "little brother. How is Rudolph? Say hello to the elves for me!"
)


def make_payload(**overrides):
    payload = {
        "child_name": "Emma",
        "age": "7",
        "phone": US_PHONE,
        "letter_text": GOOD_LETTER,
        "delivery_type": "letter",
        "demo": False,
    }
    payload.update(overrides)
    return payload


class SantaAppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "DISABLE_SCHEDULER": True,
            "DEMO_ENABLED": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 10,
            "LETTER_DELAY_MAX_MINUTES": 10,
            "CALL_DELAY_MIN_MINUTES": 10,
            "CALL_DELAY_MAX_MINUTES": 10,
        })
        self.client = self.app.test_client()
        self.db: Database = self.app.extensions["db"]
        # Unit tests must never hit the real TTS network service.
        tts.clear_cache()
        self._tts_patch = mock.patch("app.tts.synthesize", return_value=None)
        self.mock_tts = self._tts_patch.start()
        self.addCleanup(self._tts_patch.stop)

    def tearDown(self):
        self.tmpdir.cleanup()

    # -- helpers -----------------------------------------------------------

    def post_letter(self, **overrides):
        return self.client.post("/api/letters", json=make_payload(**overrides))

    def create_demo_call(self, **overrides):
        res = self.post_letter(delivery_type="call", demo=True, **overrides)
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        return res.get_json()["letter"]

    def make_due(self, letter_id, seconds_ago=5):
        with self.db.writer() as conn:
            conn.execute(
                "UPDATE letters SET scheduled_at = ? WHERE id = ?",
                (to_iso(utcnow() - timedelta(seconds=seconds_ago)), letter_id),
            )

    # -- pages & health ----------------------------------------------------

    def test_index_page_loads(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Santa's Post Office", html)
        self.assertIn("Santa's Mailbox", html)
        self.assertIn("Santa's Call", html)
        self.assertIn("Write a Letter", html)
        self.assertIn("only 1 phone call per day", html)
        self.assertIn("Demo / test mode", html)
        self.assertIn("/static/app.js", html)
        self.assertIn("/static/style.css", html)
        self.assertIn("lang=\"en\"", html)
        # In-app free voice call UI markers (phone-style call screens).
        for marker in (
            "North Pole · Free Voice Call",
            "Answer",
            "Decline",
            "Live Captions",
            "Live Caption",
            "Tap to speak",
            "Mute",
            "Speaker",
            "End Call",
            "id=\"callTimer\"",
        ):
            self.assertIn(marker, html, marker)
        # The daily-limit notice wraps its copy in ONE flex child so mobile
        # browsers do not break the sentence into narrow side-by-side columns.
        self.assertIn('<span class="limit-notice-text">', html)
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "app.js"), encoding="utf-8") as fh:
            js = fh.read()
        for marker in (
            "Santa is speaking",
            "Listening to you",
            "SpeechRecognition",
            "webkitSpeechRecognition",
            "AudioContext",
            "resume()",
            "speechSynthesis",
            "Live Caption",
            # Server Neural TTS playback (human-sounding grandpa voice)
            "greeting_audio",
            "audio_base64",
            "base64ToBlobUrl",
            "primeSantaAudio",
            "SILENT_WAV",
            # Deeper, slower last-resort browser voice for a 70s grandpa
            "utterance.pitch = 0.52",
            "utterance.rate = 0.84",
        ):
            self.assertIn(marker, js, marker)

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
        self.assertTrue(data["demo_enabled"])
        self.assertFalse(data["openai_enabled"])
        self.assertFalse(data["twilio_configured"])
        self.assertFalse(data["pstn_enabled"])
        self.assertEqual(data["call_mode"], "in_app")
        self.assertTrue(data["in_app_call_free"])
        self.assertEqual(data["max_letter_length"], 1000)

    def test_unknown_api_route_returns_json_404(self):
        res = self.client.get("/api/does-not-exist")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.get_json()["error"], "NOT_FOUND")

    # -- validation --------------------------------------------------------

    def test_letter_validation_errors(self):
        expected = [
            make_payload(child_name=""),
            make_payload(child_name="x" * 31),
            make_payload(age="abc"),
            make_payload(letter_text="hi"),
            make_payload(letter_text="a" * 1001),
            make_payload(delivery_type="sms"),
            make_payload(phone="12345"),
            make_payload(phone=""),
        ]
        for payload in expected:
            with self.subTest(payload={k: (v[:20] if isinstance(v, str) else v) for k, v in payload.items()}):
                res = self.client.post("/api/letters", json=payload)
                self.assertEqual(res.status_code, 400)
                body = res.get_json()
                self.assertFalse(body["ok"])
                self.assertIn(body["error"], ("VALIDATION", "INVALID_PHONE"))
                self.assertTrue(body["message"])

    def test_invalid_json_body_is_rejected(self):
        res = self.client.post("/api/letters", data="not json at all", content_type="application/json")
        self.assertEqual(res.status_code, 400)

    def test_phone_normalization(self):
        self.assertEqual(normalize_phone("555-010-1234"), ("15550101234", "+15550101234"))
        self.assertEqual(normalize_phone("(555) 010-1234"), ("15550101234", "+15550101234"))
        self.assertEqual(normalize_phone("1-555-010-1234"), ("15550101234", "+15550101234"))
        self.assertEqual(normalize_phone("010-1234-5678"), ("821012345678", "+821012345678"))
        self.assertEqual(normalize_phone("+82 10-1234-5678"), ("821012345678", "+821012345678"))
        self.assertEqual(normalize_phone("+44 20 7946 0958"), ("442079460958", "+442079460958"))
        for bad in ("", "123", "not-a-phone", "+12"):
            with self.assertRaises(PhoneValidationError):
                normalize_phone(bad)

    # -- letters: scheduling & demo -----------------------------------------

    def test_submit_letter_is_scheduled_within_one_hour(self):
        res = self.post_letter()
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        letter = data["letter"]
        self.assertTrue(data["ok"])
        self.assertFalse(data["demo_applied"])
        self.assertEqual(letter["status"], "scheduled")
        self.assertEqual(letter["delivery_type"], "letter")
        self.assertIsNone(letter["reply_text"])
        self.assertIsNone(letter["delivered_at"])
        self.assertFalse(letter["demo"])
        diff = (from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds()
        self.assertEqual(diff, 600)  # configured 10 minutes
        self.assertLessEqual(diff, 3600)
        self.assertEqual(letter["age"], "7")
        self.assertEqual(letter["letter_text"], GOOD_LETTER)
        # Raw phone number is never returned, only a masked version.
        raw = json.dumps(data)
        self.assertNotIn("15550101234", raw)
        self.assertNotIn("5550101234", raw)
        self.assertTrue(letter["phone_masked"].endswith("1234"))
        self.assertIn("•", letter["phone_masked"])

    def test_default_delay_stays_within_one_hour_even_if_configured_higher(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "cap.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "LETTER_DELAY_MIN_MINUTES": 55,
            "LETTER_DELAY_MAX_MINUTES": 120,
            "CALL_DELAY_MIN_MINUTES": 1,
            "CALL_DELAY_MAX_MINUTES": 90,
        })
        client = app.test_client()
        letter = client.post("/api/letters", json=make_payload()).get_json()["letter"]
        diff = (from_iso(letter["scheduled_at"]) - from_iso(letter["created_at"])).total_seconds()
        self.assertGreaterEqual(diff, 55 * 60)
        self.assertLessEqual(diff, 3600)

        call = client.post(
            "/api/letters", json=make_payload(phone="555-010-7777", delivery_type="call")
        ).get_json()["letter"]
        call_diff = (from_iso(call["scheduled_at"]) - from_iso(call["created_at"])).total_seconds()
        self.assertGreaterEqual(call_diff, 60)
        self.assertLessEqual(call_diff, 3600)

    def test_demo_letter_is_delivered_immediately_with_handwritten_reply(self):
        res = self.post_letter(demo=True)
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        letter = data["letter"]
        self.assertTrue(data["demo_applied"])
        self.assertEqual(letter["status"], "delivered")
        self.assertTrue(letter["demo"])
        self.assertEqual(letter["scheduled_at"], letter["created_at"])
        self.assertIsNotNone(letter["delivered_at"])
        reply = letter["reply_text"]
        self.assertIsInstance(reply, str)
        self.assertGreater(len(reply), 300)
        self.assertIn("Emma", reply)
        self.assertIn("bicycle", reply.lower())
        self.assertIn("rudolph", reply.lower())
        self.assertIn("Santa Claus", reply)
        self.assertIn("P.S.", reply)
        self.assertTrue(reply.startswith(("Dear", "My dear", "Hello", "Dearest")))

    def test_deliver_now_endpoint_is_verified_and_idempotent(self):
        created = self.post_letter().get_json()["letter"]
        letter_id = created["id"]

        # Wrong phone number cannot fetch or deliver the letter.
        res = self.client.post(f"/api/letters/{letter_id}/deliver-now", json={"phone": "555-010-9999"})
        self.assertEqual(res.status_code, 404)

        res = self.client.post(f"/api/letters/{letter_id}/deliver-now", json={"phone": US_PHONE})
        self.assertEqual(res.status_code, 200)
        delivered = res.get_json()["letter"]
        self.assertEqual(delivered["status"], "delivered")
        first_reply = delivered["reply_text"]
        self.assertIsNotNone(first_reply)

        # Calling again is harmless and does not regenerate the reply.
        res2 = self.client.post(f"/api/letters/{letter_id}/deliver-now", json={"phone": "(555) 010-1234"})
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.get_json()["letter"]["reply_text"], first_reply)

        res3 = self.client.post("/api/letters/99999/deliver-now", json={"phone": US_PHONE})
        self.assertEqual(res3.status_code, 404)

        res4 = self.client.post(f"/api/letters/{letter_id}/deliver-now", json={"phone": "bad"})
        self.assertEqual(res4.status_code, 400)

    def test_demo_disabled_blocks_instant_delivery(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "nodemo.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": False,
            "DEMO_ENABLED": False,
        })
        client = app.test_client()
        self.assertFalse(client.get("/api/health").get_json()["demo_enabled"])
        res = client.post("/api/letters", json=make_payload(demo=True))
        self.assertEqual(res.status_code, 201)
        data = res.get_json()
        self.assertFalse(data["demo_applied"])
        self.assertEqual(data["letter"]["status"], "scheduled")

        res = client.post(
            f"/api/letters/{data['letter']['id']}/deliver-now", json={"phone": US_PHONE}
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.get_json()["error"], "DEMO_DISABLED")

    # -- mailbox & scheduler ------------------------------------------------

    def test_mailbox_lookup_by_phone(self):
        self.post_letter()
        self.post_letter(delivery_type="call")
        res = self.client.get("/api/mailbox", query_string={"phone": "(555) 010-1234"})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["letters"]), 2)
        self.assertTrue(data["call_used_today"])
        self.assertTrue(data["demo_enabled"])
        self.assertNotIn("15550101234", json.dumps(data))
        self.assertTrue(data["phone_masked"].endswith("1234"))
        types = sorted(l["delivery_type"] for l in data["letters"])
        self.assertEqual(types, ["call", "letter"])

        empty = self.client.get("/api/mailbox", query_string={"phone": "555-010-0000"}).get_json()
        self.assertEqual(empty["letters"], [])
        self.assertFalse(empty["call_used_today"])

        self.assertEqual(self.client.get("/api/mailbox").status_code, 400)
        self.assertEqual(
            self.client.get("/api/mailbox", query_string={"phone": "nope"}).status_code, 400
        )

    def test_scheduled_letter_is_delivered_on_read_when_due(self):
        letter = self.post_letter().get_json()["letter"]
        # Still in the future → stays scheduled.
        data = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        self.assertEqual(data["letters"][0]["status"], "scheduled")
        self.assertIsNone(data["letters"][0]["reply_text"])

        self.make_due(letter["id"])
        data = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        delivered = data["letters"][0]
        self.assertEqual(delivered["status"], "delivered")
        self.assertIsNotNone(delivered["delivered_at"])
        self.assertIn("Emma", delivered["reply_text"])
        self.assertIn("bicycle", delivered["reply_text"].lower())

    def test_process_due_letters_is_idempotent(self):
        letter = self.post_letter().get_json()["letter"]
        self.make_due(letter["id"])
        first = process_due_letters(self.db)
        self.assertEqual(len(first), 1)
        reply = first[0]["reply_text"]
        second = process_due_letters(self.db)
        self.assertEqual(second, [])
        self.assertEqual(self.db.get_letter(letter["id"])["reply_text"], reply)

    def test_due_call_without_twilio_becomes_ready_in_browser(self):
        call_letter = self.post_letter(delivery_type="call").get_json()["letter"]
        self.assertEqual(call_letter["status"], "scheduled")
        self.make_due(call_letter["id"])
        delivered = process_due_letters(self.db)
        self.assertEqual(len(delivered), 1)
        updated = letter_view(delivered[0])
        self.assertEqual(updated["status"], "delivered")
        self.assertTrue(updated["call_ready"])
        self.assertIsNone(updated["reply_text"])
        self.assertIsNone(updated["call_error"])
        self.assertIsNotNone(updated["delivered_at"])

    # -- daily call limit ---------------------------------------------------

    def test_submitting_call_and_daily_limit_429(self):
        first = self.post_letter(delivery_type="call")
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.get_json()["letter"]["status"], "scheduled")

        # Same number written differently → still blocked with a friendly message.
        second = self.post_letter(phone="(555) 010-1234", child_name="Emma Again", delivery_type="call")
        self.assertEqual(second.status_code, 429)
        body = second.get_json()
        self.assertEqual(body["error"], "DAILY_CALL_LIMIT")
        self.assertIn("only 1 phone call per day", body["message"])
        self.assertIn("extra busy", body["message"])

        # A different phone number is fine.
        other = self.post_letter(phone="555-010-9999", child_name="Leo", delivery_type="call")
        self.assertEqual(other.status_code, 201)

        # A letter reply is always allowed, even after the call was used.
        letter_res = self.post_letter(child_name="Emma Third", delivery_type="letter")
        self.assertEqual(letter_res.status_code, 201)

        mailbox = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        self.assertTrue(mailbox["call_used_today"])
        self.assertEqual(len(mailbox["letters"]), 2)

    def test_demo_calls_are_unlimited_and_do_not_consume_daily_limit(self):
        # Demo / test mode: many calls on the same day for the same number succeed.
        for i in range(3):
            res = self.post_letter(delivery_type="call", demo=True, child_name=f"Demo {i}")
            self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
            self.assertTrue(res.get_json()["demo_applied"])
        mailbox = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        self.assertEqual(len(mailbox["letters"]), 3)
        self.assertFalse(mailbox["call_used_today"])

        # Demo calls do not consume the real daily call: the first real call succeeds...
        real = self.post_letter(delivery_type="call")
        self.assertEqual(real.status_code, 201)
        mailbox = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        self.assertTrue(mailbox["call_used_today"])

        # ...demo calls stay unlimited even after the real call was used...
        res = self.post_letter(delivery_type="call", demo=True, child_name="Demo after real")
        self.assertEqual(res.status_code, 201)

        # ...and a second real (non-demo) call on the same day is still limited.
        second_real = self.post_letter(delivery_type="call", child_name="Real again")
        self.assertEqual(second_real.status_code, 429)
        body = second_real.get_json()
        self.assertEqual(body["error"], "DAILY_CALL_LIMIT")
        self.assertIn("only 1 phone call per day", body["message"])

    def test_daily_call_limit_resets_after_the_day_changes(self):
        first = self.post_letter(delivery_type="call").get_json()["letter"]
        with self.db.writer() as conn:
            conn.execute(
                "UPDATE letters SET created_at = ? WHERE id = ?",
                (to_iso(utcnow() - timedelta(days=2)), first["id"]),
            )
        again = self.post_letter(delivery_type="call")
        self.assertEqual(again.status_code, 201)

    # -- calls & real-time chat ---------------------------------------------

    def test_demo_call_and_realtime_conversation_flow(self):
        call_letter = self.create_demo_call()
        self.assertEqual(call_letter["status"], "delivered")
        self.assertTrue(call_letter["call_ready"])
        self.assertIsNone(call_letter["reply_text"])
        letter_id = call_letter["id"]

        # Start the call → Santa greets the child using details from the letter.
        start = self.client.post("/api/call/start", json={"letter_id": letter_id, "phone": US_PHONE})
        self.assertEqual(start.status_code, 200)
        start_data = start.get_json()
        self.assertTrue(start_data["new_greeting"])
        self.assertEqual(len(start_data["messages"]), 1)
        greeting = start_data["messages"][0]["content"]
        self.assertEqual(start_data["messages"][0]["role"], "santa")
        self.assertIn("Emma", greeting)
        self.assertIn("bicycle", greeting.lower())

        # Starting again does not duplicate the greeting.
        start2 = self.client.post("/api/call/start", json={"letter_id": letter_id, "phone": US_PHONE})
        self.assertEqual(start2.status_code, 200)
        self.assertFalse(start2.get_json()["new_greeting"])
        self.assertEqual(len(start2.get_json()["messages"]), 1)

        # Ask about Rudolph → Santa answers in character.
        chat1 = self.client.post(
            "/api/call/chat",
            json={"letter_id": letter_id, "phone": US_PHONE, "message": "How is Rudolph?"},
        )
        self.assertEqual(chat1.status_code, 200)
        chat1_data = chat1.get_json()
        self.assertFalse(chat1_data["end_call"])
        self.assertIn("rudolph", chat1_data["reply"].lower())
        self.assertEqual(chat1_data["status"], "delivered")

        # Ask about the present → Santa remembers the bicycle from the letter.
        chat2 = self.client.post(
            "/api/call/chat",
            json={"letter_id": letter_id, "phone": US_PHONE, "message": "What present will you bring me?"},
        ).get_json()
        self.assertIn("bicycle", chat2["reply"].lower())
        self.assertFalse(chat2["end_call"])

        # Say goodbye → Santa says farewell and the call completes.
        chat3 = self.client.post(
            "/api/call/chat",
            json={"letter_id": letter_id, "phone": US_PHONE, "message": "Goodbye Santa!"},
        )
        self.assertEqual(chat3.status_code, 200)
        chat3_data = chat3.get_json()
        self.assertTrue(chat3_data["end_call"])
        self.assertEqual(chat3_data["status"], "completed")
        self.assertIn("christmas", chat3_data["reply"].lower())

        # No chatting after the call is over.
        after = self.client.post(
            "/api/call/chat",
            json={"letter_id": letter_id, "phone": US_PHONE, "message": "Hello?"},
        )
        self.assertEqual(after.status_code, 409)
        self.assertEqual(after.get_json()["error"], "CALL_FINISHED")

        start_done = self.client.post("/api/call/start", json={"letter_id": letter_id, "phone": US_PHONE})
        self.assertEqual(start_done.status_code, 409)

        # Transcript is stored: greeting + 3 child/santa pairs.
        history = self.client.get(
            "/api/call/history", query_string={"letter_id": letter_id, "phone": US_PHONE}
        )
        self.assertEqual(history.status_code, 200)
        messages = history.get_json()["messages"]
        self.assertEqual(len(messages), 7)
        self.assertEqual([m["role"] for m in messages],
                         ["santa", "child", "santa", "child", "santa", "child", "santa"])

        mailbox = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        self.assertEqual(mailbox["letters"][0]["status"], "completed")
        self.assertTrue(mailbox["letters"][0]["call_completed"])
        # A demo-mode call does not consume the real 1-call-per-day allowance.
        self.assertFalse(mailbox["call_used_today"])

    def test_call_and_chat_guards(self):
        # A scheduled call cannot be started or chatted with yet.
        scheduled = self.post_letter(delivery_type="call").get_json()["letter"]
        res = self.client.post("/api/call/start", json={"letter_id": scheduled["id"], "phone": US_PHONE})
        self.assertEqual(res.status_code, 409)
        self.assertEqual(res.get_json()["error"], "CALL_NOT_READY")
        res = self.client.post(
            "/api/call/chat",
            json={"letter_id": scheduled["id"], "phone": US_PHONE, "message": "Hi Santa"},
        )
        self.assertEqual(res.status_code, 409)

        # A letter-type reply cannot be called.
        letter_res = self.post_letter(phone="555-010-2222", demo=True).get_json()["letter"]
        res = self.client.post("/api/call/start", json={"letter_id": letter_res["id"], "phone": "555-010-2222"})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.get_json()["error"], "NOT_A_CALL")
        res = self.client.get(
            "/api/call/history", query_string={"letter_id": letter_res["id"], "phone": "555-010-2222"}
        )
        self.assertEqual(res.status_code, 400)

        # Ready call: wrong phone, empty message, and over-long message.
        call_letter = self.create_demo_call(phone="555-010-3333", child_name="Noah")
        res = self.client.post("/api/call/start", json={"letter_id": call_letter["id"], "phone": US_PHONE})
        self.assertEqual(res.status_code, 404)
        res = self.client.post(
            "/api/call/chat",
            json={"letter_id": call_letter["id"], "phone": "555-010-3333", "message": "   "},
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.post(
            "/api/call/chat",
            json={"letter_id": call_letter["id"], "phone": "555-010-3333", "message": "x" * 501},
        )
        self.assertEqual(res.status_code, 400)
        res = self.client.post(
            "/api/call/chat",
            json={"letter_id": call_letter["id"], "phone": "555-010-4444", "message": "Hello"},
        )
        self.assertEqual(res.status_code, 404)
        res = self.client.post("/api/call/start", json={"letter_id": 424242, "phone": "555-010-3333"})
        self.assertEqual(res.status_code, 404)

    def test_call_end_endpoint(self):
        call_letter = self.create_demo_call()
        self.client.post("/api/call/start", json={"letter_id": call_letter["id"], "phone": US_PHONE})
        self.client.post(
            "/api/call/chat",
            json={"letter_id": call_letter["id"], "phone": US_PHONE, "message": "Hello Santa!"},
        )
        end = self.client.post("/api/call/end", json={"letter_id": call_letter["id"], "phone": US_PHONE})
        self.assertEqual(end.status_code, 200)
        end_data = end.get_json()
        self.assertEqual(end_data["letter"]["status"], "completed")
        self.assertTrue(end_data["letter"]["call_completed"])
        self.assertGreaterEqual(len(end_data["messages"]), 3)

        # Ending again is idempotent.
        end2 = self.client.post("/api/call/end", json={"letter_id": call_letter["id"], "phone": US_PHONE})
        self.assertEqual(end2.status_code, 200)
        self.assertEqual(end2.get_json()["letter"]["status"], "completed")

        # Wrong phone cannot end someone else's call.
        res = self.client.post("/api/call/end", json={"letter_id": call_letter["id"], "phone": "555-010-8888"})
        self.assertEqual(res.status_code, 404)

    # -- Twilio webhooks ----------------------------------------------------

    def test_twilio_voice_webhook_unknown_token(self):
        res = self.client.post("/api/twilio/voice", query_string={"token": "not-a-real-token"})
        self.assertEqual(res.status_code, 200)
        self.assertIn("text/xml", res.content_type)
        body = res.get_data(as_text=True)
        self.assertIn("<Response>", body)
        self.assertIn("<Hangup/>", body)
        self.assertIn("expired", body.lower())

    def test_twilio_voice_and_gather_conversation(self):
        call_letter = self.create_demo_call()
        row = self.db.get_letter(call_letter["id"])
        token = row["call_token"]
        self.assertTrue(token)

        with mock.patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://santa.example.com"}):
            self._run_twilio_voice_and_gather(call_letter, token)

    def _run_twilio_voice_and_gather(self, call_letter, token):
        # Twilio fetches the voice webhook when the child answers.
        voice = self.client.post("/api/twilio/voice", query_string={"token": token})
        self.assertEqual(voice.status_code, 200)
        self.assertIn("text/xml", voice.content_type)
        xml = voice.get_data(as_text=True)
        self.assertIn("<Gather", xml)
        self.assertIn('language="en-US"', xml)
        self.assertIn('voice="Polly.Matthew"', xml)
        self.assertIn("Emma", xml)
        self.assertIn("bicycle", xml.lower())
        self.assertIn(f"/api/twilio/gather?token={token}", xml)

        # Twilio posts the child's speech to the gather webhook.
        gather = self.client.post(
            "/api/twilio/gather",
            query_string={"token": token, "attempt": "1"},
            data={"SpeechResult": "How is Rudolph?"},
        )
        self.assertEqual(gather.status_code, 200)
        xml2 = gather.get_data(as_text=True)
        self.assertIn("<Gather", xml2)
        self.assertIn('language="en-US"', xml2)
        self.assertIn("rudolph", xml2.lower())

        # Silence → polite retry, then hang up after three misses.
        silent1 = self.client.post(
            "/api/twilio/gather", query_string={"token": token, "attempt": "1"}, data={"SpeechResult": ""}
        )
        self.assertIn("didn't quite catch", silent1.get_data(as_text=True))
        self.assertIn("<Gather", silent1.get_data(as_text=True))
        silent3 = self.client.post(
            "/api/twilio/gather", query_string={"token": token, "attempt": "3"}, data={"SpeechResult": ""}
        )
        self.assertIn("<Hangup/>", silent3.get_data(as_text=True))

        # Goodbye ends the call.
        bye = self.client.post(
            "/api/twilio/gather",
            query_string={"token": token, "attempt": "2"},
            data={"SpeechResult": "Goodbye Santa, thank you!"},
        )
        self.assertEqual(bye.status_code, 200)
        self.assertIn("<Hangup/>", bye.get_data(as_text=True))
        self.assertEqual(self.db.get_letter(call_letter["id"])["status"], "completed")

        # A finished call rejects further Twilio requests gracefully.
        after = self.client.post(
            "/api/twilio/gather",
            query_string={"token": token, "attempt": "1"},
            data={"SpeechResult": "Hello?"},
        )
        self.assertIn("already ended", after.get_data(as_text=True))
        after_voice = self.client.get("/api/twilio/voice", query_string={"token": token})
        self.assertIn("<Hangup/>", after_voice.get_data(as_text=True))

        self.assertEqual(len(self.db.get_messages(call_letter["id"])), 5)

    def test_twilio_status_callback(self):
        first = self.create_demo_call(phone="555-010-5555")
        token1 = self.db.get_letter(first["id"])["call_token"]
        res = self.client.post(
            "/api/twilio/status", query_string={"token": token1}, data={"CallStatus": "completed"}
        )
        self.assertEqual(res.status_code, 204)
        self.assertEqual(self.db.get_letter(first["id"])["status"], "completed")

        second = self.create_demo_call(phone="555-010-6666")
        token2 = self.db.get_letter(second["id"])["call_token"]
        res = self.client.post(
            "/api/twilio/status", query_string={"token": token2}, data={"CallStatus": "no-answer"}
        )
        self.assertEqual(res.status_code, 204)
        row = self.db.get_letter(second["id"])
        self.assertEqual(row["status"], "delivered")
        self.assertIn("no-answer", row["call_error"])

        view = self.client.get("/api/mailbox", query_string={"phone": "555-010-6666"}).get_json()["letters"][0]
        self.assertIn("in the app", view["call_error"])
        self.assertNotIn("no-answer", view["call_error"])

    def test_twilio_voice_get_method_also_works(self):
        call_letter = self.create_demo_call(phone="555-010-7770")
        token = self.db.get_letter(call_letter["id"])["call_token"]
        res = self.client.get("/api/twilio/voice", query_string={"token": token})
        self.assertEqual(res.status_code, 200)
        self.assertIn("<Gather", res.get_data(as_text=True))

    # -- Twilio outbound call placement (mocked) -----------------------------

    @mock.patch("voice_call.pstn_enabled", return_value=True)
    @mock.patch("voice_call.place_call")
    def test_demo_call_places_twilio_call_when_configured(self, mock_place, _mock_pstn):
        mock_place.return_value = {"ok": True, "sid": "CA_TEST_123", "error": None}
        res = self.post_letter(delivery_type="call", demo=True)
        self.assertEqual(res.status_code, 201)
        mock_place.assert_called_once()
        to_number, token_arg = mock_place.call_args[0]
        self.assertEqual(to_number, "+15550101234")
        self.assertTrue(token_arg)
        row = self.db.get_letter(res.get_json()["letter"]["id"])
        self.assertEqual(row["call_sid"], "CA_TEST_123")
        self.assertIsNone(row["call_error"])

    @mock.patch("voice_call.pstn_enabled", return_value=True)
    @mock.patch(
        "voice_call.place_call",
        return_value={"ok": False, "sid": None, "error": "Twilio error 21211: bad number"},
    )
    def test_twilio_failure_keeps_browser_call_available(self, _mock_place, _mock_pstn):
        res = self.post_letter(delivery_type="call", demo=True)
        self.assertEqual(res.status_code, 201)
        letter = res.get_json()["letter"]
        self.assertEqual(letter["status"], "delivered")
        self.assertTrue(letter["call_ready"])
        self.assertIn("in the app", letter["call_error"])
        row = self.db.get_letter(letter["id"])
        self.assertIn("21211", row["call_error"])

    @mock.patch("voice_call.pstn_enabled", return_value=True)
    @mock.patch("voice_call.place_call", return_value={"ok": True, "sid": "CA_DUE_1", "error": None})
    def test_due_call_delivery_places_twilio_call_once(self, mock_place, _mock_pstn):
        call_letter = self.post_letter(delivery_type="call").get_json()["letter"]
        self.make_due(call_letter["id"], seconds_ago=1)
        delivered = process_due_letters(self.db)
        self.assertEqual(len(delivered), 1)
        mock_place.assert_called_once()
        row = self.db.get_letter(call_letter["id"])
        self.assertEqual(row["status"], "delivered")
        self.assertEqual(row["call_sid"], "CA_DUE_1")
        # A second tick must not dial again.
        process_due_letters(self.db)
        self.assertEqual(mock_place.call_count, 1)

    # -- rate limiting ------------------------------------------------------

    def test_rate_limits(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "ratelimit.db"),
            "DISABLE_SCHEDULER": True,
            "DEMO_ENABLED": True,
            "RATE_LIMIT_ENABLED": True,
            "RATE_LIMIT_LETTERS_PER_HOUR": 2,
            "RATE_LIMIT_LOOKUPS_PER_MINUTE": 2,
            "RATE_LIMIT_CHAT_PER_MINUTE": 100,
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


class InAppCallModeTests(unittest.TestCase):
    """The free in-app voice call is the default, even with TWILIO_* env vars."""

    TWILIO_ENV = {
        "TWILIO_ACCOUNT_SID": "AC" + "0" * 32,
        "TWILIO_AUTH_TOKEN": "test-auth-token",
        "TWILIO_PHONE_NUMBER": "+15551234567",
    }

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "inapp.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "DISABLE_SCHEDULER": True,
            "DEMO_ENABLED": True,
            "RATE_LIMIT_ENABLED": False,
            "CALL_DELAY_MIN_MINUTES": 10,
            "CALL_DELAY_MAX_MINUTES": 10,
        })
        self.client = self.app.test_client()
        self.db: Database = self.app.extensions["db"]
        tts.clear_cache()
        self._tts_patch = mock.patch("app.tts.synthesize", return_value=None)
        self.mock_tts = self._tts_patch.start()
        self.addCleanup(self._tts_patch.stop)

    def tearDown(self):
        self.tmpdir.cleanup()

    def _env_without_twilio(self, **extra):
        env = {
            k: v for k, v in os.environ.items()
            if k not in (
                "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER",
                "ENABLE_TWILIO_PSTN",
            )
        }
        env.update(extra)
        return env

    def _make_due(self, letter_id):
        with self.db.writer() as conn:
            conn.execute(
                "UPDATE letters SET scheduled_at = ? WHERE id = ?",
                (to_iso(utcnow() - timedelta(seconds=5)), letter_id),
            )

    def test_twilio_env_vars_alone_keep_in_app_call_mode(self):
        # Render has TWILIO_* env vars set, but no ENABLE_TWILIO_PSTN=true.
        with mock.patch.dict(os.environ, self.TWILIO_ENV), \
                mock.patch("voice_call.place_call") as mock_place:
            health = self.client.get("/api/health").get_json()
            self.assertTrue(health["twilio_configured"])   # credentials exist…
            self.assertFalse(health["pstn_enabled"])        # …but PSTN stays off
            self.assertEqual(health["call_mode"], "in_app")
            self.assertTrue(health["in_app_call_free"])

            res = self.client.post("/api/letters", json=make_payload(delivery_type="call", demo=True))
            self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
            body = res.get_json()
            letter = body["letter"]
            self.assertEqual(letter["status"], "delivered")
            self.assertTrue(letter["call_ready"])
            self.assertIsNone(letter["call_error"])
            self.assertEqual(body["message"], "Your call request is ready! Answer Santa's call now—it's free, right here in the app.")
            mock_place.assert_not_called()

            mailbox = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
            self.assertEqual(mailbox["call_mode"], "in_app")
            self.assertFalse(mailbox["pstn_enabled"])

            # The in-app call itself works: greeting + live conversation.
            start = self.client.post("/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE})
            self.assertEqual(start.status_code, 200)
            messages = start.get_json()["messages"]
            self.assertEqual(messages[0]["role"], "santa")
            self.assertIn("Emma", messages[0]["content"])
            chat = self.client.post(
                "/api/call/chat",
                json={"letter_id": letter["id"], "phone": US_PHONE, "message": "Hello Santa!"},
            )
            self.assertEqual(chat.status_code, 200)
            self.assertTrue(chat.get_json()["reply"])

    def test_scheduled_call_message_says_in_app_by_default(self):
        with mock.patch.dict(os.environ, self.TWILIO_ENV):
            res = self.client.post("/api/letters", json=make_payload(delivery_type="call"))
            self.assertEqual(res.status_code, 201)
            self.assertIn("in the app", res.get_json()["message"])
            self.assertNotIn("call your phone", res.get_json()["message"])

    def test_due_call_with_twilio_env_does_not_dial_pstn(self):
        with mock.patch.dict(os.environ, self.TWILIO_ENV), \
                mock.patch("voice_call.place_call") as mock_place:
            letter = self.client.post("/api/letters", json=make_payload(delivery_type="call")).get_json()["letter"]
            self.assertEqual(letter["status"], "scheduled")
            self._make_due(letter["id"])
            delivered = process_due_letters(self.db)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["status"], "delivered")
            view = letter_view(delivered[0])
            self.assertTrue(view["call_ready"])
            self.assertIsNone(view["call_error"])
            mock_place.assert_not_called()
            row = self.db.get_letter(letter["id"])
            self.assertIsNone(row["call_sid"])

    def test_pstn_only_activates_when_explicitly_enabled(self):
        env = dict(self.TWILIO_ENV)
        env["ENABLE_TWILIO_PSTN"] = "true"
        with mock.patch.dict(os.environ, env), \
                mock.patch("voice_call.place_call") as mock_place:
            mock_place.return_value = {"ok": True, "sid": "CA_PSTN_1", "error": None}
            health = self.client.get("/api/health").get_json()
            self.assertTrue(health["pstn_enabled"])
            self.assertEqual(health["call_mode"], "phone")

            res = self.client.post("/api/letters", json=make_payload(delivery_type="call", demo=True))
            self.assertEqual(res.status_code, 201)
            mock_place.assert_called_once()
            row = self.db.get_letter(res.get_json()["letter"]["id"])
            self.assertEqual(row["call_sid"], "CA_PSTN_1")

    def test_pstn_flag_without_twilio_credentials_stays_in_app(self):
        with mock.patch.dict(os.environ, self._env_without_twilio(ENABLE_TWILIO_PSTN="true"), clear=True):
            self.assertFalse(voice_call.pstn_enabled())
            self.assertFalse(voice_call.twilio_configured())
            health = self.client.get("/api/health").get_json()
            self.assertFalse(health["pstn_enabled"])
            self.assertEqual(health["call_mode"], "in_app")

    def test_pstn_env_flag_parsing(self):
        for flag in ("1", "true", "TRUE", "yes", "on"):
            with mock.patch.dict(os.environ, self._env_without_twilio(**self.TWILIO_ENV, ENABLE_TWILIO_PSTN=flag), clear=True):
                self.assertTrue(voice_call.pstn_enabled(), flag)
                self.assertEqual(voice_call.call_mode(), "phone")
        for flag in ("", "0", "false", "no", "off", "maybe"):
            with mock.patch.dict(os.environ, self._env_without_twilio(**self.TWILIO_ENV, ENABLE_TWILIO_PSTN=flag), clear=True):
                self.assertFalse(voice_call.pstn_enabled(), flag)
                self.assertEqual(voice_call.call_mode(), "in_app")
        # Missing flag entirely → in-app.
        with mock.patch.dict(os.environ, self._env_without_twilio(**self.TWILIO_ENV), clear=True):
            self.assertFalse(voice_call.pstn_enabled())

    def test_in_app_demo_calls_are_unlimited_and_all_can_be_answered(self):
        for i in range(4):
            res = self.client.post(
                "/api/letters",
                json=make_payload(delivery_type="call", demo=True, child_name=f"Demo {i}"),
            )
            self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
            self.assertTrue(res.get_json()["demo_applied"])
            letter = res.get_json()["letter"]
            start = self.client.post("/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE})
            self.assertEqual(start.status_code, 200)
            self.assertIn(f"Demo {i}", start.get_json()["messages"][0]["content"])
        mailbox = self.client.get("/api/mailbox", query_string={"phone": US_PHONE}).get_json()
        self.assertEqual(len(mailbox["letters"]), 4)
        self.assertFalse(mailbox["call_used_today"])

    def test_in_app_normal_mode_keeps_one_call_per_day_limit(self):
        first = self.client.post("/api/letters", json=make_payload(delivery_type="call"))
        self.assertEqual(first.status_code, 201)
        second = self.client.post(
            "/api/letters", json=make_payload(delivery_type="call", child_name="Emma Again")
        )
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.get_json()["error"], "DAILY_CALL_LIMIT")
        self.assertIn("only 1 phone call per day", second.get_json()["message"])
        # Demo-mode calls stay unlimited even while the real daily call is used.
        for i in range(2):
            demo = self.client.post(
                "/api/letters", json=make_payload(delivery_type="call", demo=True, child_name=f"Demo {i}")
            )
            self.assertEqual(demo.status_code, 201)


class VoiceCallPublicBaseUrlTests(unittest.TestCase):
    """Unit tests for how Twilio webhook URLs pick their public base URL."""

    def test_public_base_url_uses_public_base_url_when_set(self):
        with mock.patch.dict(os.environ, {
            "PUBLIC_BASE_URL": "https://santa.example.com/",
            "RENDER_EXTERNAL_URL": "https://santas-post-office.onrender.com",
        }):
            self.assertEqual(voice_call.public_base_url(), "https://santa.example.com")
            self.assertEqual(
                voice_call.voice_url("tok123"),
                "https://santa.example.com/api/twilio/voice?token=tok123",
            )

    def test_public_base_url_falls_back_to_render_external_url(self):
        env = {k: v for k, v in os.environ.items() if k != "PUBLIC_BASE_URL"}
        env["RENDER_EXTERNAL_URL"] = "https://santas-post-office.onrender.com/"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(voice_call.public_base_url(), "https://santas-post-office.onrender.com")
            self.assertEqual(
                voice_call.voice_url("tok123"),
                "https://santas-post-office.onrender.com/api/twilio/voice?token=tok123",
            )
            self.assertEqual(
                voice_call.status_url("tok123"),
                "https://santas-post-office.onrender.com/api/twilio/status?token=tok123",
            )

    def test_public_base_url_empty_without_either_env(self):
        env = {
            k: v for k, v in os.environ.items()
            if k not in ("PUBLIC_BASE_URL", "RENDER_EXTERNAL_URL")
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(voice_call.public_base_url(), "")
            self.assertEqual(voice_call.voice_url("tok123"), "")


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
        from app import BASE_DIR

        with mock.patch.dict(os.environ, self._env_without("DATABASE_PATH", "RENDER"), clear=True):
            self.assertEqual(default_database_path(), os.path.join(BASE_DIR, "santa.db"))

    def test_init_switches_existing_wal_database_to_delete(self):
        import sqlite3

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


class SantaAiFallbackTests(unittest.TestCase):
    """Unit tests for the built-in (no API key) English Santa persona."""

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

    def test_fallback_chat_is_context_aware(self):
        letter = {
            "id": 5,
            "child_name": "Emma",
            "age": "7",
            "letter_text": GOOD_LETTER,
        }
        greeting = santa_ai.call_greeting(letter)
        self.assertIn("Emma", greeting)
        self.assertIn("bicycle", greeting.lower())

        rudolph = santa_ai.chat_reply(letter, [], "How is Rudolph?")
        self.assertIn("rudolph", rudolph["reply"].lower())
        self.assertFalse(rudolph["end_call"])
        self.assertEqual(rudolph["source"], "fallback")

        present = santa_ai.chat_reply(letter, [], "What present will you bring me?")
        self.assertIn("bicycle", present["reply"].lower())

        letter_read = santa_ai.chat_reply(letter, [], "Did you read my letter?")
        self.assertIn("letter", letter_read["reply"].lower())

        bye = santa_ai.chat_reply(letter, [{"role": "santa", "content": greeting}], "Bye bye Santa!")
        self.assertTrue(bye["end_call"])
        self.assertIn("Emma", bye["reply"])

        thanks = santa_ai.chat_reply(letter, [], "Thank you Santa!")
        self.assertFalse(thanks["end_call"])

        generic = santa_ai.chat_reply(letter, [], "I built a giant castle out of blocks today")
        self.assertFalse(generic["end_call"])
        self.assertIn("?", generic["reply"])  # Santa asks a follow-up question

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
                chat = santa_ai.chat_reply(letter, [], "How is Rudolph?")
        self.assertIn("Ava", reply)
        self.assertIn("teddy bear", reply.lower())
        self.assertEqual(chat["source"], "fallback")
        self.assertIn("rudolph", chat["reply"].lower())

    def test_chat_prompt_describes_kind_70s_american_grandpa_persona(self):
        letter = {"id": 7, "child_name": "Emma", "age": "7", "letter_text": GOOD_LETTER}
        prompt = santa_ai._chat_system_prompt(letter)
        self.assertIn("70-year-old American grandfather", prompt)
        self.assertIn("Never sound like an AI assistant", prompt)
        self.assertIn("Well now...", prompt)
        self.assertIn("Take your time, kiddo", prompt)
        self.assertIn("<END>", prompt)
        self.assertIn("Emma", prompt)
        self.assertIn("bicycle", prompt.lower())
        self.assertIn("70-year-old American grandfather", santa_ai._letter_system_prompt())

    def test_fallback_greeting_sounds_like_a_kind_unhurried_grandpa(self):
        letter = {"id": 5, "child_name": "Emma", "age": "7", "letter_text": GOOD_LETTER}
        greeting = santa_ai.call_greeting(letter)
        self.assertTrue(greeting.startswith("Well now"), greeting)
        self.assertIn("Take your time, kiddo", greeting)
        self.assertIn("Emma", greeting)
        self.assertIn("bicycle", greeting.lower())
        self.assertLessEqual(len(greeting.split()), 70)
        # Plain spoken English — no emojis or markdown for Neural TTS.
        self.assertFalse(any(ord(ch) > 0x2500 for ch in greeting), greeting)

    def test_fallback_chat_keeps_warm_grandpa_voice(self):
        letter = {"id": 5, "child_name": "Emma", "age": "7", "letter_text": GOOD_LETTER}
        for message in (
            "Thank you Santa!",
            "I love you Santa",
            "Hello Santa",
            "I built a giant castle out of blocks today",
        ):
            reply = santa_ai.chat_reply(letter, [], message)
            self.assertTrue(reply["reply"])
            self.assertFalse(reply["end_call"])
            self.assertFalse(any(ord(ch) > 0x2500 for ch in reply["reply"]), reply["reply"])
            self.assertLessEqual(len(reply["reply"].split()), 55, reply["reply"])

        thanks = santa_ai.chat_reply(letter, [], "Thank you Santa!")["reply"].lower()
        self.assertTrue("welcome" in thanks or "grandpa" in thanks, thanks)
        age_reply = santa_ai.chat_reply(letter, [], "How old are you?")["reply"].lower()
        self.assertIn("seventy", age_reply)
        farewell = santa_ai.chat_reply(letter, [], "Goodbye Santa!")
        self.assertTrue(farewell["end_call"])
        self.assertIn("christmas", farewell["reply"].lower())
        self.assertIn("emma", farewell["reply"].lower())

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
        self.assertIn("call", lower)
        self.assertIn("heart", lower)
        self.assertIn("telescope", lower)
        self.assertIn("10 years old", lower)

    def test_growing_up_fallback_chat_reassures_with_heart_and_letters(self):
        letter = {
            "id": 5,
            "child_name": "Emma",
            "age": "10",
            "letter_text": GOOD_LETTER,
        }
        for message in (
            "I am turning 11 next week. Will you still visit me?",
            "My mom and dad are helping you now",
            "I am too old for Santa now",
            "I don't want to grow up",
        ):
            reply = santa_ai.chat_reply(letter, [], message)
            text = reply["reply"]
            self.assertEqual(reply["source"], "fallback")
            self.assertFalse(reply["end_call"])
            self.assertFalse(any(ord(ch) > 0x2500 for ch in text), text)
            self.assertLessEqual(len(text.split()), 55, text)
            lower = text.lower()
            self.assertTrue(
                "north pole helpers" in lower or "christmas magic" in lower, text
            )
            self.assertIn("always", lower)
            self.assertTrue("call" in lower and "letters" in lower, text)
            self.assertTrue("heart" in lower or "never forget" in lower, text)
            # 1-3 natural spoken sentences for the call.
            self.assertLessEqual(text.count("."), 3, text)

        miss = santa_ai.chat_reply(letter, [], "I miss you Santa")
        self.assertIn("miss", miss["reply"].lower())
        self.assertIn("always answer", miss["reply"].lower())
        self.assertIn("call", miss["reply"].lower())

        dream = santa_ai.chat_reply(
            {"id": 5, "child_name": "Emma", "age": "10", "letter_text": "I want a telescope."},
            [],
            "When I grow up I want to be a firefighter.",
        )
        self.assertIn("firefighter", dream["reply"].lower())
        self.assertNotIn("north pole helpers", dream["reply"].lower())

    def test_prompts_carry_growing_up_warmth_in_shared_persona(self):
        letter = {"id": 7, "child_name": "Emma", "age": "10", "letter_text": GOOD_LETTER}
        chat_prompt = santa_ai._chat_system_prompt(letter)
        letter_prompt = santa_ai._letter_system_prompt()
        for prompt in (chat_prompt, letter_prompt):
            self.assertIn(santa_ai.SANTA_PERSONA, prompt)
            self.assertIn("trusted North Pole helpers", prompt)
            self.assertIn("turns eleven", prompt)
            self.assertIn("always answer their letters", prompt)
            self.assertIn("70-year-old American grandfather", prompt)


class TtsModuleTests(unittest.TestCase):
    """Unit tests for Santa's server-side Neural TTS (all network calls mocked)."""

    def setUp(self):
        tts.clear_cache()

    def _env_without(self, *keys, **extra):
        env = {k: v for k, v in os.environ.items() if k not in keys}
        env.update(extra)
        return env

    def _edge_fake(self, calls=None, fail_times=0, stall_first=0.0):
        state = {"fail": fail_times, "calls": 0}

        async def fake_stream(text, voice, rate, pitch, first_audio_timeout=None):
            state["calls"] += 1
            if calls is not None:
                calls.append({"text": text, "voice": voice, "rate": rate, "pitch": pitch})
            if stall_first and state["calls"] == 1:
                await asyncio.sleep(stall_first)
            if state["fail"] > 0:
                state["fail"] -= 1
                raise ConnectionError("service closed the connection")
            return b"ID3-EDGE-MP3-AUDIO"

        return fake_stream

    def test_clean_text_strips_emojis_markdown_and_punctuation_noise(self):
        cleaned = tts.clean_text("  Ho ho ho! 🎄 **Well now** — take your time...  ")
        self.assertEqual(cleaned, "Ho ho ho! Well now, take your time…")

    def test_clean_text_truncates_overlong_text(self):
        cleaned = tts.clean_text("Well now. " * 400)
        self.assertLessEqual(len(cleaned), tts.MAX_TEXT_CHARS)
        self.assertTrue(cleaned.endswith("."))

    def test_default_provider_is_free_edge_when_no_openai_key(self):
        with mock.patch.dict(os.environ, self._env_without("OPENAI_API_KEY", "TTS_PROVIDER"), clear=True):
            self.assertEqual(tts.provider_chain(), ["edge"])
            info = tts.status_info()
            self.assertEqual(info["provider"], "edge")
            self.assertTrue(info["available"])
            self.assertEqual(info["voice"], "en-US-ChristopherNeural")
            self.assertEqual(info["rate"], "-12%")
            self.assertEqual(info["pitch"], "-26Hz")
            self.assertEqual(info["fallback"], "browser")

    def test_openai_tts_is_used_automatically_when_key_is_set(self):
        env = self._env_without("TTS_PROVIDER", OPENAI_API_KEY="sk-test-123")
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(tts.provider_chain(), ["openai", "edge"])
            info = tts.status_info()
            self.assertEqual(info["provider"], "openai")
            self.assertEqual(info["openai_model"], "gpt-4o-mini-tts")
            self.assertEqual(info["openai_voice"], "onyx")
            self.assertEqual(info["fallback"], "edge")

    def test_tts_provider_override_and_disable(self):
        env = self._env_without("TTS_PROVIDER", OPENAI_API_KEY="sk-test-123")
        env["TTS_PROVIDER"] = "edge"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(tts.provider_chain(), ["edge"])
        env["TTS_PROVIDER"] = "off"
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(tts.provider_chain(), [])
            self.assertEqual(tts.primary_provider(), "none")
            self.assertIsNone(tts.synthesize("Hello there"))

    def test_edge_synthesis_uses_tuned_grandpa_voice_and_streams_mp3(self):
        calls = []
        env = self._env_without(
            "OPENAI_API_KEY", "TTS_PROVIDER", "EDGE_TTS_VOICE", "EDGE_TTS_RATE", "EDGE_TTS_PITCH"
        )
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts._edge_stream", new=self._edge_fake(calls)):
            result = tts.synthesize("Well now, hello there, Emma.")
        self.assertEqual(result["provider"], "edge")
        self.assertEqual(result["mime"], "audio/mpeg")
        self.assertEqual(result["audio"], b"ID3-EDGE-MP3-AUDIO")
        self.assertEqual(result["voice"], "en-US-ChristopherNeural")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["voice"], "en-US-ChristopherNeural")
        self.assertEqual(calls[0]["rate"], "-12%")
        self.assertEqual(calls[0]["pitch"], "-26Hz")
        self.assertEqual(calls[0]["text"], "Well now, hello there, Emma.")

    def test_edge_voice_settings_can_be_overridden_by_env(self):
        calls = []
        env = self._env_without(
            "OPENAI_API_KEY", "TTS_PROVIDER", "EDGE_TTS_VOICE", "EDGE_TTS_RATE", "EDGE_TTS_PITCH"
        )
        env.update({
            "EDGE_TTS_VOICE": "en-US-BrianNeural",
            "EDGE_TTS_RATE": "-16%",
            "EDGE_TTS_PITCH": "-10Hz",
        })
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts._edge_stream", new=self._edge_fake(calls)):
            tts.synthesize("Hello there.")
        self.assertEqual(calls[0]["voice"], "en-US-BrianNeural")
        self.assertEqual(calls[0]["rate"], "-16%")
        self.assertEqual(calls[0]["pitch"], "-10Hz")

    def test_slow_edge_connection_is_hedged_with_a_parallel_attempt(self):
        calls = []
        env = self._env_without("OPENAI_API_KEY", "TTS_PROVIDER")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts._edge_stream", new=self._edge_fake(calls, stall_first=5.0)), \
                mock.patch.object(tts, "EDGE_HEDGE_DELAY", 0.05):
            started = time.time()
            result = tts.synthesize("Hello there, kiddo.")
            elapsed = time.time() - started
        self.assertEqual(result["provider"], "edge")
        self.assertEqual(len(calls), 2)
        self.assertLess(elapsed, 2.0)

    def test_edge_failure_returns_none_so_browser_voice_can_take_over(self):
        calls = []
        env = self._env_without("OPENAI_API_KEY", "TTS_PROVIDER")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts._edge_stream", new=self._edge_fake(calls, fail_times=5)), \
                mock.patch("tts.time.sleep"):
            result = tts.synthesize("Hello there, kiddo.")
        self.assertIsNone(result)

    def test_repeated_failures_open_a_circuit_breaker(self):
        calls = []
        env = self._env_without("OPENAI_API_KEY", "TTS_PROVIDER")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts._edge_stream", new=self._edge_fake(calls, fail_times=99)), \
                mock.patch("tts.time.sleep"):
            for _ in range(tts.BREAKER_THRESHOLD):
                self.assertIsNone(tts.synthesize("Hello there, kiddo."))
            attempts_before = len(calls)
            # Each failed line tries two hedged connections (the first fails fast,
            # which immediately launches the hedge).
            self.assertEqual(attempts_before, tts.BREAKER_THRESHOLD * 2)
            # While the breaker is open, no network attempt is made.
            self.assertIsNone(tts.synthesize("Hello there, kiddo."))
            self.assertEqual(len(calls), attempts_before)

    def test_synthesis_is_cached_for_repeated_lines(self):
        calls = []
        env = self._env_without("OPENAI_API_KEY", "TTS_PROVIDER")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts._edge_stream", new=self._edge_fake(calls)):
            first = tts.synthesize("Merry Christmas, kiddo.")
            second = tts.synthesize("Merry Christmas, kiddo.")
        self.assertEqual(len(calls), 1)
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(second["audio"], first["audio"])

    def test_synthesize_payload_returns_base64_mp3(self):
        env = self._env_without("OPENAI_API_KEY", "TTS_PROVIDER")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts._edge_stream", new=self._edge_fake()):
            payload = tts.synthesize_payload("Well now, hello there.")
        self.assertEqual(payload["mime"], "audio/mpeg")
        self.assertEqual(payload["provider"], "edge")
        self.assertEqual(base64.b64decode(payload["audio_base64"]), b"ID3-EDGE-MP3-AUDIO")
        self.assertNotIn("data_url", payload)

    def test_openai_tts_request_carries_grandpa_instructions(self):
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"ID3-OPENAI-MP3"

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["auth"] = request.headers.get("Authorization")
            return FakeResponse()

        env = self._env_without(
            "TTS_PROVIDER", "OPENAI_TTS_MODEL", "OPENAI_TTS_VOICE", "OPENAI_TTS_SPEED",
            OPENAI_API_KEY="sk-test-123",
        )
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts.urllib.request.urlopen", new=fake_urlopen):
            result = tts.synthesize("Well now, hello there.")
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["voice"], "onyx")
        self.assertTrue(captured["url"].endswith("/audio/speech"), captured["url"])
        self.assertEqual(captured["auth"], "Bearer sk-test-123")
        body = captured["body"]
        self.assertEqual(body["model"], "gpt-4o-mini-tts")
        self.assertEqual(body["voice"], "onyx")
        self.assertEqual(body["response_format"], "mp3")
        self.assertIn("70-year-old American grandfather", body["instructions"])
        self.assertIn("deep-voiced", body["instructions"])
        self.assertIn("low, rich, resonant", body["instructions"])
        self.assertEqual(body["speed"], 0.88)
        self.assertEqual(body["input"], "Well now, hello there.")

    def test_openai_failure_falls_back_to_edge_tts(self):
        def failing_urlopen(request, timeout=None):
            raise urllib.error.URLError("offline")

        env = self._env_without("TTS_PROVIDER", OPENAI_API_KEY="sk-test-123")
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("tts.urllib.request.urlopen", new=failing_urlopen), \
                mock.patch("tts._edge_stream", new=self._edge_fake()):
            result = tts.synthesize("Hello there, kiddo.")
        self.assertEqual(result["provider"], "edge")
        self.assertEqual(result["audio"], b"ID3-EDGE-MP3-AUDIO")


class CallTtsApiTests(unittest.TestCase):
    """API tests: Santa's Neural TTS audio rides along with call responses."""

    FAKE_AUDIO = b"ID3FAKE-SANTA-MP3"

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "tts.db")
        self.app = create_app({
            "TESTING": True,
            "DATABASE_PATH": self.db_path,
            "DISABLE_SCHEDULER": True,
            "DEMO_ENABLED": True,
            "RATE_LIMIT_ENABLED": False,
            "CALL_DELAY_MIN_MINUTES": 10,
            "CALL_DELAY_MAX_MINUTES": 10,
        })
        self.client = self.app.test_client()
        tts.clear_cache()
        self.synth = mock.patch("app.tts.synthesize", return_value=self._audio_entry()).start()
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(self.tmpdir.cleanup)

    def _audio_entry(self, provider="edge", voice="en-US-ChristopherNeural"):
        return {
            "audio": self.FAKE_AUDIO,
            "mime": "audio/mpeg",
            "provider": provider,
            "voice": voice,
            "cached": False,
        }

    def _create_demo_call(self, **overrides):
        res = self.client.post("/api/letters", json=make_payload(delivery_type="call", demo=True, **overrides))
        self.assertEqual(res.status_code, 201, res.get_data(as_text=True))
        return res.get_json()["letter"]

    def test_call_start_embeds_neural_greeting_audio(self):
        letter = self._create_demo_call()
        start = self.client.post("/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE})
        self.assertEqual(start.status_code, 200)
        data = start.get_json()
        self.assertTrue(data["new_greeting"])
        audio = data["greeting_audio"]
        self.assertIsNotNone(audio)
        self.assertEqual(audio["mime"], "audio/mpeg")
        self.assertEqual(audio["provider"], "edge")
        self.assertEqual(audio["voice"], "en-US-ChristopherNeural")
        self.assertEqual(base64.b64decode(audio["audio_base64"]), self.FAKE_AUDIO)
        synthesized_text = self.synth.call_args[0][0]
        self.assertIn("Well now", synthesized_text)
        self.assertIn("Emma", synthesized_text)

    def test_call_start_without_new_greeting_skips_audio(self):
        letter = self._create_demo_call()
        self.client.post("/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE})
        self.synth.reset_mock()
        again = self.client.post(
            "/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE}
        ).get_json()
        self.assertFalse(again["new_greeting"])
        self.assertIsNone(again["greeting_audio"])
        self.synth.assert_not_called()

    def test_call_chat_embeds_audio_for_santa_reply(self):
        letter = self._create_demo_call()
        self.client.post("/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE})
        chat = self.client.post(
            "/api/call/chat",
            json={"letter_id": letter["id"], "phone": US_PHONE, "message": "How is Rudolph?"},
        )
        self.assertEqual(chat.status_code, 200)
        data = chat.get_json()
        self.assertIsNotNone(data["audio"])
        self.assertEqual(data["audio"]["mime"], "audio/mpeg")
        self.assertEqual(base64.b64decode(data["audio"]["audio_base64"]), self.FAKE_AUDIO)
        self.assertEqual(self.synth.call_args[0][0], data["reply"])

    def test_call_still_works_when_tts_is_unavailable(self):
        self.synth.return_value = None
        letter = self._create_demo_call()
        start = self.client.post("/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE}).get_json()
        self.assertIsNone(start["greeting_audio"])
        self.assertTrue(start["messages"][0]["content"])
        chat = self.client.post(
            "/api/call/chat",
            json={"letter_id": letter["id"], "phone": US_PHONE, "message": "Hello Santa!"},
        )
        self.assertEqual(chat.status_code, 200)
        body = chat.get_json()
        self.assertIsNone(body["audio"])
        self.assertTrue(body["reply"])

    def test_call_still_works_when_tts_raises(self):
        self.synth.side_effect = RuntimeError("boom")
        letter = self._create_demo_call()
        start = self.client.post("/api/call/start", json={"letter_id": letter["id"], "phone": US_PHONE})
        self.assertEqual(start.status_code, 200)
        self.assertIsNone(start.get_json()["greeting_audio"])

    def test_tts_endpoint_returns_base64_mp3(self):
        res = self.client.post("/api/call/tts", json={"text": "Well now, hello there, kiddo."})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["available"])
        self.assertEqual(data["mime"], "audio/mpeg")
        self.assertEqual(data["provider"], "edge")
        self.assertEqual(base64.b64decode(data["audio_base64"]), self.FAKE_AUDIO)
        self.assertEqual(self.synth.call_args[0][0], "Well now, hello there, kiddo.")

    def test_tts_endpoint_reports_unavailable_voice(self):
        self.synth.return_value = None
        res = self.client.post("/api/call/tts", json={"text": "Hello there."})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertFalse(data["available"])
        self.assertIsNone(data["audio_base64"])
        self.assertEqual(data["provider"], "none")

    def test_tts_endpoint_validates_input(self):
        self.assertEqual(self.client.post("/api/call/tts", json={"text": "   "}).status_code, 400)
        too_long = "x" * (tts.MAX_TEXT_CHARS + 1)
        res = self.client.post("/api/call/tts", json={"text": too_long})
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.get_json()["error"], "VALIDATION")

    def test_health_reports_santa_voice_profile(self):
        env = {k: v for k, v in os.environ.items() if k not in ("OPENAI_API_KEY", "TTS_PROVIDER")}
        with mock.patch.dict(os.environ, env, clear=True):
            health = self.client.get("/api/health").get_json()
        info = health["tts"]
        self.assertEqual(info["provider"], "edge")
        self.assertEqual(info["voice"], "en-US-ChristopherNeural")
        self.assertEqual(info["rate"], "-12%")
        self.assertEqual(info["pitch"], "-26Hz")
        self.assertTrue(info["available"])

    def test_tts_endpoint_is_rate_limited(self):
        app = create_app({
            "TESTING": True,
            "DATABASE_PATH": os.path.join(self.tmpdir.name, "tts-limit.db"),
            "DISABLE_SCHEDULER": True,
            "RATE_LIMIT_ENABLED": True,
            "RATE_LIMIT_TTS_PER_MINUTE": 2,
        })
        client = app.test_client()
        for _ in range(2):
            self.assertEqual(client.post("/api/call/tts", json={"text": "Ho ho ho!"}).status_code, 200)
        limited = client.post("/api/call/tts", json={"text": "Ho ho ho!"})
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.get_json()["error"], "RATE_LIMITED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
