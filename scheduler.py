"""Delivery engine: turns scheduled letters / calls into delivered ones.

Two ways delivery happens:
  * on read   — API routes call ``process_due_letters(db, phone=...)`` so the
                mailbox is always correct even without a background thread
                (serverless hosts, multi-worker deployments, tests).
  * background— ``start_background_scheduler(app)`` runs a daemon thread that
                ticks every few seconds to deliver letters (and place Twilio
                phone calls when PSTN calling is explicitly enabled) at their
                scheduled time. Only one process runs it, guarded by a file
                lock next to the SQLite database.
"""
from __future__ import annotations

import logging
import os
import threading

import santa_ai
import voice_call
from db import Database, to_iso, utcnow

log = logging.getLogger("scheduler")


def deliver_letter(db: Database, letter: dict | None, now=None) -> dict | None:
    """Deliver a single scheduled letter or call immediately (idempotent)."""
    if letter is None:
        return None
    if letter["status"] != "scheduled":
        return db.get_letter(letter["id"])

    now = now or utcnow()

    if letter["delivery_type"] == "letter":
        reply = santa_ai.generate_letter_reply(letter)
        db.claim_letter_delivery(letter["id"], reply, now)
        return db.get_letter(letter["id"])

    # Phone call: move to 'delivered' (ready / ringing) atomically first so
    # two workers can never place the same call twice. The free in-app call
    # is the default; a Twilio PSTN call is only dialled when it is explicitly
    # enabled (ENABLE_TWILIO_PSTN=true + credentials).
    claimed = db.claim_call_delivery(letter["id"], now)
    if claimed and voice_call.pstn_enabled():
        result = voice_call.place_call(letter["phone_e164"], letter["call_token"])
        if result["ok"]:
            db.record_call_placed(letter["id"], result["sid"], None)
            log.info("Twilio call placed for letter #%s (sid=%s)", letter["id"], result["sid"])
        else:
            db.record_call_placed(letter["id"], None, result["error"])
            log.warning("Twilio call failed for letter #%s: %s", letter["id"], result["error"])
    return db.get_letter(letter["id"])


def process_due_letters(db: Database, now=None, phone: str | None = None) -> list[dict]:
    """Deliver every scheduled letter whose scheduled time has arrived."""
    now = now or utcnow()
    due = db.due_letters(to_iso(now), phone=phone)
    delivered: list[dict] = []
    for letter in due:
        try:
            updated = deliver_letter(db, letter, now=now)
            if updated and updated["status"] != "scheduled":
                delivered.append(updated)
        except Exception:  # keep processing the rest of the queue
            log.exception("Failed to deliver letter #%s", letter.get("id"))
    return delivered


# ---------------------------------------------------------------------------
# Background scheduler (daemon thread + single-process file lock)
# ---------------------------------------------------------------------------

def _acquire_lock(lock_path: str):
    """Try to take an exclusive non-blocking lock. Returns a handle or None."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - non-POSIX platform
        return object()
    try:
        handle = open(lock_path, "a+")
    except OSError:
        return object()
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def start_background_scheduler(app, interval: float | None = None):
    """Start the daemon scheduler thread unless it is disabled or already running."""
    if app.config.get("DISABLE_SCHEDULER"):
        return None
    if interval is None:
        interval = float(app.config.get("SCHEDULER_INTERVAL", 15))

    lock_path = os.path.abspath(app.config["DATABASE_PATH"]) + ".scheduler.lock"
    lock_handle = _acquire_lock(lock_path)
    if lock_handle is None:
        app.logger.info("Scheduler already running in another process; skipping.")
        return None

    stop_event = threading.Event()
    db: Database = app.extensions["db"]

    def loop():
        app.logger.info("Santa delivery scheduler started (interval=%ss)", interval)
        while not stop_event.is_set():
            try:
                delivered = process_due_letters(db)
                for item in delivered:
                    app.logger.info("Delivered %s #%s", item["delivery_type"], item["id"])
            except Exception:  # pragma: no cover - keep the thread alive
                app.logger.exception("Scheduler tick failed")
            stop_event.wait(interval)

    thread = threading.Thread(target=loop, name="santa-scheduler", daemon=True)
    thread.start()
    app.extensions["scheduler_stop"] = stop_event
    app.extensions["scheduler_thread"] = thread
    app.extensions["scheduler_lock"] = lock_handle
    return stop_event
