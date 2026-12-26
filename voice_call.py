"""Twilio Voice integration for real PSTN Santa phone calls (English, en-US).

The free **in-app voice call** (browser microphone + speech synthesis, see
``static/app.js`` and the ``/api/call/*`` routes in ``app.py``) is the default
Santa call experience and needs no phone network or paid minutes.

Twilio PSTN calling is an *opt-in* extra: it only switches on when BOTH the
credentials (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER) are
present AND ``ENABLE_TWILIO_PSTN=true`` is set explicitly. Credentials that
merely happen to sit in the host's environment (for example on Render) never
turn paid phone calls on by themselves.

When PSTN calling is enabled, due "call" letters are dialled with the Twilio
REST API. Twilio then fetches the TwiML webhooks in ``app.py``
(/api/twilio/voice, /api/twilio/gather, /api/twilio/status), which run a
turn-by-turn spoken conversation with the child using ``santa_ai.chat_reply``.

No Twilio SDK is required—only the Python standard library.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape as xml_escape, quoteattr

DEFAULT_VOICE = "Polly.Matthew"   # warm US English male voice (good for Santa)
DEFAULT_LANGUAGE = "en-US"


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def twilio_configured() -> bool:
    """True when Twilio credentials are present in the environment."""
    return all(
        _env(key)
        for key in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_PHONE_NUMBER")
    )


def pstn_enabled() -> bool:
    """True only when real Twilio phone calls are explicitly switched on.

    The free in-app voice call is always the default. ``ENABLE_TWILIO_PSTN``
    must be set to true/1/yes/on *and* the Twilio credentials must exist;
    otherwise every Santa call stays in the app (no paid minutes, no PSTN).
    """
    flag = _env("ENABLE_TWILIO_PSTN", "false").lower()
    return flag in ("1", "true", "yes", "on") and twilio_configured()


def call_mode() -> str:
    """'phone' when PSTN calling is explicitly enabled, otherwise 'in_app'."""
    return "phone" if pstn_enabled() else "in_app"


def voice_name() -> str:
    return _env("TWILIO_VOICE", DEFAULT_VOICE)


def public_base_url() -> str:
    # PUBLIC_BASE_URL wins when set; otherwise use Render's built-in URL so a
    # Render deployment can place real Twilio calls with no extra config.
    return (_env("PUBLIC_BASE_URL") or _env("RENDER_EXTERNAL_URL")).rstrip("/")


def _webhook_base_for(token: str, path: str) -> str:
    """Build an absolute webhook URL, honouring TWILIO_VOICE_WEBHOOK_URL if set."""
    explicit = _env("TWILIO_VOICE_WEBHOOK_URL")
    if explicit:
        # Replace the path while keeping scheme + host from the explicit URL.
        parts = urllib.parse.urlsplit(explicit)
        base = f"{parts.scheme}://{parts.netloc}"
        if path == "/api/twilio/voice":
            return f"{explicit.split('?')[0]}?token={urllib.parse.quote(token)}"
        return f"{base}{path}?token={urllib.parse.quote(token)}"
    base = public_base_url()
    if not base:
        return ""
    return f"{base}{path}?token={urllib.parse.quote(token)}"


def voice_url(token: str) -> str:
    return _webhook_base_for(token, "/api/twilio/voice")


def gather_url(token: str, attempt: int = 1) -> str:
    url = _webhook_base_for(token, "/api/twilio/gather")
    if not url:
        return ""
    return f"{url}&attempt={int(attempt)}"


def status_url(token: str) -> str:
    return _webhook_base_for(token, "/api/twilio/status")


# ---------------------------------------------------------------------------
# Outbound call (Twilio REST API)
# ---------------------------------------------------------------------------

def place_call(to_e164: str, token: str) -> dict:
    """Place an outbound Santa call. Returns {'ok', 'sid', 'error'}."""
    if not twilio_configured():
        return {"ok": False, "sid": None, "error": "Twilio is not configured."}
    url = voice_url(token)
    if not url:
        return {
            "ok": False,
            "sid": None,
            "error": "PUBLIC_BASE_URL / RENDER_EXTERNAL_URL (or TWILIO_VOICE_WEBHOOK_URL) is not set, so Twilio cannot reach the voice webhook.",
        }

    sid = _env("TWILIO_ACCOUNT_SID")
    auth = _env("TWILIO_AUTH_TOKEN")
    from_number = _env("TWILIO_PHONE_NUMBER")
    endpoint = f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(sid)}/Calls.json"

    form = {
        "To": to_e164,
        "From": from_number,
        "Url": url,
        "Method": "POST",
        "Timeout": "35",
    }
    st_url = status_url(token)
    if st_url:
        form["StatusCallback"] = st_url
        form["StatusCallbackMethod"] = "POST"

    data = urllib.parse.urlencode(form).encode("utf-8")
    auth_header = base64.b64encode(f"{sid}:{auth}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        endpoint,
        data=data,
        headers={
            "Authorization": f"Basic {auth_header}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        call_sid = payload.get("sid")
        if not call_sid:
            return {"ok": False, "sid": None, "error": "Twilio did not return a call SID."}
        return {"ok": True, "sid": call_sid, "error": None}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = json.loads(exc.read().decode("utf-8"))
            detail = body.get("message") or ""
        except Exception:  # pragma: no cover - defensive
            pass
        return {"ok": False, "sid": None, "error": f"Twilio error {exc.code}: {detail or exc.reason}"}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "sid": None, "error": f"Could not reach Twilio: {exc}"}


# ---------------------------------------------------------------------------
# TwiML builders (English, en-US)
# ---------------------------------------------------------------------------

def xml_document(body: str) -> str:
    return '<?xml version="1.0" encoding="UTF-8"?>' + body


def _say(text: str) -> str:
    return (
        f'<Say voice={quoteattr(voice_name())} language="{DEFAULT_LANGUAGE}">'
        f"{xml_escape(text)}</Say>"
    )


def twiml_error(message: str) -> str:
    return xml_document(f"<Response>{_say(message)}<Hangup/></Response>")


def _gather(prompt: str, token: str, attempt: int) -> str:
    action = gather_url(token, attempt)
    attrs = (
        f'input="speech" action={quoteattr(action)} method="POST" '
        f'language="{DEFAULT_LANGUAGE}" speechTimeout="auto" timeout="8" '
        'hints="Rudolph,reindeer,elves,sleigh,presents,cookies,Christmas,North Pole"'
    )
    return f"<Gather {attrs}>{_say(prompt)}</Gather>"


def twiml_greeting(greeting: str, token: str, attempt: int = 1) -> str:
    return xml_document(f"<Response>{_gather(greeting, token, attempt)}</Response>")


def twiml_reply(reply: str, token: str, attempt: int, end_call: bool) -> str:
    if end_call:
        return xml_document(f"<Response>{_say(reply)}<Hangup/></Response>")
    return xml_document(f"<Response>{_gather(reply, token, attempt)}</Response>")


def twiml_silence_retry(name: str, token: str, attempt: int) -> str:
    """Twilio posts to the gather URL with an empty SpeechResult on silence."""
    if attempt >= 3:
        return twiml_error(
            f"Ho ho ho, I am sorry I could not hear you, {name}. Santa will try calling again later. Merry Christmas!"
        )
    prompt = f"Ho ho ho, I didn't quite catch that, {name}. Can you tell Santa again?"
    return xml_document(f"<Response>{_gather(prompt, token, attempt + 1)}</Response>")


# ---------------------------------------------------------------------------
# Optional webhook signature validation
# ---------------------------------------------------------------------------

def validate_signature(url: str, params: dict, signature: str, auth_token: str | None = None) -> bool:
    """Validate X-Twilio-Signature (https://www.twilio.com/docs/usage/security)."""
    auth_token = auth_token or _env("TWILIO_AUTH_TOKEN")
    if not auth_token or not signature or not url:
        return False
    data = url
    for key in sorted(params.keys()):
        data += key + str(params[key])
    digest = hmac.new(auth_token.encode("utf-8"), data.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature)


def signature_validation_enabled() -> bool:
    return _env("TWILIO_VALIDATE_SIGNATURE", "false").lower() in ("1", "true", "yes", "on")
