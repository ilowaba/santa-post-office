"""Santa's voice — server-side Neural TTS for a warm 70-year-old grandpa.

The browser's built-in ``speechSynthesis`` sounds robotic, so Santa's spoken
lines are synthesized on the server instead:

  1. **OpenAI TTS** (``gpt-4o-mini-tts`` with a gentle-grandpa instruction) when
     ``OPENAI_API_KEY`` is set.
  2. **edge-tts** (Microsoft Neural voices, free, no API key) — the default
     out-of-the-box provider. The tuned voice is ``en-US-ChristopherNeural``
     (News, Novel · Reliable, Authority — a deep, mature American storyteller)
     at ``rate=-12%`` and ``pitch=-26Hz``: about 100 Hz median pitch and
     ~136-141 words per minute — a genuinely deep, unhurried, kind
     70-year-old American grandfather reading to a child.
  3. If every provider fails, ``synthesize`` returns ``None`` and the front-end
     falls back to the browser voice as a last resort.

Only the Python standard library is required at import time; ``edge_tts`` is
imported lazily so the app still boots (and tests run) without it.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict

try:  # pragma: no cover - trivial import guard
    import edge_tts  # type: ignore
except Exception:  # pragma: no cover - edge-tts missing is tolerated
    edge_tts = None  # type: ignore

try:  # pragma: no cover - part of edge-tts's dependency tree
    import aiohttp  # type: ignore
except Exception:  # pragma: no cover
    aiohttp = None  # type: ignore

log = logging.getLogger("santa_tts")

# ---------------------------------------------------------------------------
# Voice tuning — a kind, unhurried 70-year-old American grandfather
# ---------------------------------------------------------------------------

DEFAULT_EDGE_VOICE = "en-US-ChristopherNeural"  # deep, mature US male storyteller (grandpa)
DEFAULT_EDGE_RATE = "-12%"                       # ~136-141 wpm — gently unhurried
DEFAULT_EDGE_PITCH = "-26Hz"                     # ~100 Hz median — deep 70s grandpa register

DEFAULT_OPENAI_TTS_MODEL = "gpt-4o-mini-tts"
DEFAULT_OPENAI_TTS_VOICE = "onyx"               # deepest, richest American male voice
DEFAULT_OPENAI_TTS_SPEED = "0.88"

SANTA_TTS_INSTRUCTIONS = (
    "Speak as Santa Claus: a deep-voiced, warm, gentle, unhurried 70-year-old American "
    "grandfather, the oldest and kindest voice in the room. Use a low, rich, resonant, "
    "slightly gravelly old-grandpa voice with natural pacing, gentle pauses between "
    "thoughts and a warm smile in the voice. Slow down and sound like a real loving "
    "grandpa talking on the phone to a young child — never like a narrator, announcer, "
    "robot or AI assistant."
)

MIME_TYPE = "audio/mpeg"
MAX_TEXT_CHARS = 1500
EDGE_TIMEOUT_SECONDS = 13.0       # per hedged round (after the first audio arrives)
EDGE_FIRST_AUDIO_TIMEOUT = 9.0    # a stalled connection fails fast
EDGE_HEDGE_DELAY = 1.8            # start a second parallel stream if the first is slow
EDGE_ATTEMPTS = 1                 # hedged rounds per line
OPENAI_TIMEOUT_SECONDS = 24.0
CACHE_LIMIT = 64
# Circuit breaker: after a few failed lines in a row, skip the network for a
# minute so calls switch to the browser voice immediately instead of stalling.
BREAKER_THRESHOLD = 3
BREAKER_COOLDOWN_SECONDS = 45.0


def _env(name: str, default: str = "") -> str:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


def speaker_enabled() -> bool:
    """False only when TTS_PROVIDER is explicitly turned off."""
    return _env("TTS_PROVIDER", "auto").lower() not in ("off", "none", "disabled", "false", "0")


def edge_settings() -> dict:
    return {
        "voice": _env("EDGE_TTS_VOICE", DEFAULT_EDGE_VOICE),
        "rate": _env("EDGE_TTS_RATE", DEFAULT_EDGE_RATE),
        "pitch": _env("EDGE_TTS_PITCH", DEFAULT_EDGE_PITCH),
    }


def openai_settings() -> dict:
    return {
        "model": _env("OPENAI_TTS_MODEL", DEFAULT_OPENAI_TTS_MODEL),
        "voice": _env("OPENAI_TTS_VOICE", DEFAULT_OPENAI_TTS_VOICE),
        "speed": _env("OPENAI_TTS_SPEED", DEFAULT_OPENAI_TTS_SPEED),
        "instructions": _env("OPENAI_TTS_INSTRUCTIONS", SANTA_TTS_INSTRUCTIONS),
    }


def openai_tts_enabled() -> bool:
    return bool(_env("OPENAI_API_KEY")) and speaker_enabled()


def edge_available() -> bool:
    return edge_tts is not None


def provider_chain() -> list[str]:
    """Ordered list of providers to try, best first."""
    if not speaker_enabled():
        return []
    choice = _env("TTS_PROVIDER", "auto").lower()
    chain: list[str] = []
    if choice == "edge":
        if edge_available():
            chain.append("edge")
        return chain
    if choice == "openai":
        if openai_tts_enabled():
            chain.append("openai")
        if edge_available():
            chain.append("edge")
        return chain
    # auto (default): OpenAI when a key is present, otherwise free edge-tts.
    if openai_tts_enabled():
        chain.append("openai")
    if edge_available():
        chain.append("edge")
    return chain


def primary_provider() -> str:
    chain = provider_chain()
    return chain[0] if chain else "none"


def status_info() -> dict:
    """Safe, non-secret description of Santa's voice for /api/health."""
    provider = primary_provider()
    info = {"provider": provider, "available": bool(provider_chain()), "mime": MIME_TYPE}
    if openai_tts_enabled():
        oa = openai_settings()
        info["openai_model"] = oa["model"]
        info["openai_voice"] = oa["voice"]
        info["openai_speed"] = oa["speed"]
    if edge_available():
        info.update({
            "voice": edge_settings()["voice"],
            "rate": edge_settings()["rate"],
            "pitch": edge_settings()["pitch"],
        })
    if provider == "openai":
        info["voice"] = openai_settings()["voice"]
    info["fallback"] = "edge" if provider == "openai" and edge_available() else "browser"
    return info


# ---------------------------------------------------------------------------
# Text clean-up for speech
# ---------------------------------------------------------------------------

_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u2190-\u21FF\u2B00-\u2BFF]"
)


def clean_text(text: str) -> str:
    """Turn a Santa line into clean speakable text (no emojis/markdown/SSML)."""
    value = str(text or "")
    value = _EMOJI_RE.sub(" ", value)
    value = re.sub(r"[*_`#<>]", " ", value)
    value = re.sub(r"\s*[—–]\s*", ", ", value)
    value = value.replace("...", "…")
    value = re.sub(r"\s+([,.!?;:])", r"\1", value)
    value = re.sub(r"(?:,\s*){2,}", ", ", value)
    value = re.sub(r"\s+", " ", value).strip()
    if len(value) > MAX_TEXT_CHARS:
        cut = value[:MAX_TEXT_CHARS]
        boundary = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"), cut.rfind(","))
        if boundary >= MAX_TEXT_CHARS // 2:
            cut = cut[: boundary + 1]
        value = cut.strip()
    return value


# ---------------------------------------------------------------------------
# In-memory LRU cache (repeated lines cost nothing)
# ---------------------------------------------------------------------------

_cache: "OrderedDict[str, dict]" = OrderedDict()
_cache_lock = threading.Lock()
_breaker_lock = threading.Lock()
_breaker = {"failures": 0, "cooldown_until": 0.0}


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
    with _breaker_lock:
        _breaker["failures"] = 0
        _breaker["cooldown_until"] = 0.0


def _breaker_open() -> bool:
    with _breaker_lock:
        return time.time() < _breaker["cooldown_until"]


def _record_success() -> None:
    with _breaker_lock:
        _breaker["failures"] = 0
        _breaker["cooldown_until"] = 0.0


def _record_failure() -> None:
    with _breaker_lock:
        _breaker["failures"] += 1
        if _breaker["failures"] >= BREAKER_THRESHOLD:
            _breaker["cooldown_until"] = time.time() + BREAKER_COOLDOWN_SECONDS


def _cache_get(key: str) -> dict | None:
    with _cache_lock:
        entry = _cache.get(key)
        if entry is not None:
            _cache.move_to_end(key)
        return entry


def _cache_put(key: str, entry: dict) -> None:
    with _cache_lock:
        _cache[key] = entry
        _cache.move_to_end(key)
        while len(_cache) > CACHE_LIMIT:
            _cache.popitem(last=False)


# ---------------------------------------------------------------------------
# edge-tts (Microsoft Neural voices — free, no API key)
# ---------------------------------------------------------------------------

_loop: asyncio.AbstractEventLoop | None = None
_loop_thread: threading.Thread | None = None
_loop_lock = threading.Lock()
_edge_connector = None  # shared IPv4 TCPConnector on the loop thread (DNS cache + reuse)


def _get_loop() -> asyncio.AbstractEventLoop:
    """A long-lived event loop on a daemon thread, shared by edge requests."""
    global _loop, _loop_thread
    with _loop_lock:
        if _loop is None or _loop_thread is None or not _loop_thread.is_alive():
            loop = asyncio.new_event_loop()
            thread = threading.Thread(target=loop.run_forever, name="santa-tts-loop", daemon=True)
            thread.start()
            _loop, _loop_thread = loop, thread
        return _loop


def _shared_connector():
    """One IPv4-only connector (with DNS cache) shared by all edge requests.

    Forcing IPv4 avoids long stalls when IPv6 looks reachable but is not, and
    reusing the connector keeps DNS and TCP setup warm between calls.
    """
    global _edge_connector
    if aiohttp is None:
        return None
    if _edge_connector is None or _edge_connector.closed:
        _edge_connector = aiohttp.TCPConnector(family=socket.AF_INET)
    return _edge_connector


async def _edge_stream(
    text: str, voice: str, rate: str, pitch: str,
    first_audio_timeout: float = EDGE_FIRST_AUDIO_TIMEOUT,
) -> bytes:
    """Stream an MP3 from the edge-tts service into memory.

    The free service occasionally accepts a connection and then stalls with no
    audio. Waiting only a few seconds for the *first* audio chunk turns that
    into a quick retry instead of a long silence.
    """
    if edge_tts is None:
        raise RuntimeError("edge-tts is not installed")
    communicate = edge_tts.Communicate(
        text, voice, rate=rate, pitch=pitch, connector=_shared_connector()
    )
    agen = communicate.stream()
    chunks: list[bytes] = []
    try:
        while True:
            try:
                if not chunks:
                    chunk = await asyncio.wait_for(agen.__anext__(), timeout=first_audio_timeout)
                else:
                    chunk = await agen.__anext__()
            except StopAsyncIteration:
                break
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
    finally:
        try:
            await agen.aclose()
        except Exception:  # pragma: no cover - best-effort cleanup
            pass
    return b"".join(chunks)


def _synthesize_edge(text: str, settings: dict, timeout: float = EDGE_TIMEOUT_SECONDS) -> bytes:
    """Run edge-tts on the background loop with a timeout and hedged retry."""
    voice, rate, pitch = settings["voice"], settings["rate"], settings["pitch"]
    last_error: Exception | None = None
    for attempt in range(EDGE_ATTEMPTS):
        loop = _get_loop()
        future = asyncio.run_coroutine_threadsafe(
            _hedged_edge_stream(text, voice, rate, pitch), loop
        )
        try:
            audio = future.result(timeout=timeout)
        except TimeoutError as exc:
            future.cancel()
            last_error = exc
            log.warning("edge-tts timed out (attempt %s/%s)", attempt + 1, EDGE_ATTEMPTS)
        except Exception as exc:  # noqa: BLE001 - network / service errors
            last_error = exc
            log.warning("edge-tts failed (attempt %s/%s): %s", attempt + 1, EDGE_ATTEMPTS, exc)
        else:
            if audio:
                return audio
            last_error = RuntimeError("edge-tts returned no audio")
            log.warning("edge-tts returned no audio (attempt %s/%s)", attempt + 1, EDGE_ATTEMPTS)
        if attempt + 1 < EDGE_ATTEMPTS:
            time.sleep(0.4)
    raise RuntimeError(f"edge-tts failed: {last_error}")


async def _hedged_edge_stream(
    text: str,
    voice: str,
    rate: str,
    pitch: str,
    *,
    first_audio_timeout: float | None = None,
    hedge_delay: float | None = None,
) -> bytes:
    """One edge stream, plus a parallel hedge if it stays silent too long.

    The free Microsoft endpoint sometimes accepts a connection and then sits
    silent. Rather than waiting on it, a second stream starts after
    ``hedge_delay`` seconds; whichever finishes first wins and the other is
    cancelled.
    """
    if first_audio_timeout is None:
        first_audio_timeout = EDGE_FIRST_AUDIO_TIMEOUT
    if hedge_delay is None:
        hedge_delay = EDGE_HEDGE_DELAY
    loop = asyncio.get_running_loop()
    results: asyncio.Queue = asyncio.Queue()
    tasks: list[asyncio.Task] = []
    launched = 0

    async def run_one() -> None:
        try:
            audio = await _edge_stream(text, voice, rate, pitch, first_audio_timeout)
        except Exception:  # noqa: BLE001 - reported as an empty result
            audio = None
        results.put_nowait(audio or None)

    def launch() -> None:
        nonlocal launched
        launched += 1
        tasks.append(asyncio.create_task(run_one()))

    launch()
    hedge_handle = loop.call_later(hedge_delay, launch)
    finished = 0
    try:
        while True:
            timeout = None
            if launched < 2:
                timeout = max(0.01, hedge_handle.when() - loop.time())
            try:
                if timeout is None:
                    audio = await results.get()
                else:
                    audio = await asyncio.wait_for(results.get(), timeout=timeout)
            except TimeoutError:
                continue  # the hedge timer fires and starts the second stream
            finished += 1
            if audio:
                return audio
            if finished >= 2:
                break
            if launched < 2:
                # The first stream failed early: start the hedge right away.
                hedge_handle.cancel()
                launch()
        raise RuntimeError("all edge-tts attempts failed")
    finally:
        hedge_handle.cancel()
        for task in tasks:
            task.cancel()


# ---------------------------------------------------------------------------
# OpenAI TTS (used automatically when OPENAI_API_KEY is set)
# ---------------------------------------------------------------------------

def _openai_tts_request(text: str, settings: dict) -> urllib.request.Request:
    api_key = _env("OPENAI_API_KEY")
    base = _env("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = settings["model"]
    payload: dict = {
        "model": model,
        "voice": settings["voice"],
        "input": text,
        "response_format": "mp3",
    }
    # gpt-4o(-mini)-tts understands natural-language tone instructions.
    if "gpt-4o" in model:
        payload["instructions"] = settings["instructions"]
    speed = settings.get("speed")
    if speed:
        try:
            value = float(speed)
        except ValueError:
            value = 0.0
        if 0.25 <= value <= 4.0 and abs(value - 1.0) > 1e-6:
            payload["speed"] = value
    return urllib.request.Request(
        f"{base}/audio/speech",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )


def _synthesize_openai(text: str, settings: dict, timeout: float = OPENAI_TIMEOUT_SECONDS) -> bytes:
    request = _openai_tts_request(text, settings)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        audio = response.read()
    if not audio:
        raise RuntimeError("OpenAI TTS returned no audio")
    return audio


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def synthesize(text: str) -> dict | None:
    """Synthesize Santa's voice for ``text``.

    Returns ``{"audio": bytes, "mime": "audio/mpeg", "provider": ...,
    "voice": ..., "cached": bool}`` or ``None`` when no provider succeeded.
    """
    plain = clean_text(text)
    if not plain:
        return None
    chain = provider_chain()
    if not chain:
        return None

    edge = edge_settings()
    openai_cfg = openai_settings()
    cache_key = hashlib.sha1(
        "|".join([
            ",".join(chain), plain,
            edge["voice"], edge["rate"], edge["pitch"],
            openai_cfg["model"], openai_cfg["voice"], openai_cfg["speed"],
        ]).encode("utf-8")
    ).hexdigest()
    cached = _cache_get(cache_key)
    if cached is not None:
        return {**cached, "cached": True}
    if _breaker_open():
        return None

    for provider in chain:
        try:
            if provider == "openai":
                audio = _synthesize_openai(plain, openai_cfg)
                voice = openai_cfg["voice"]
            else:
                audio = _synthesize_edge(plain, edge)
                voice = edge["voice"]
        except Exception as exc:  # noqa: BLE001 - try the next provider
            log.warning("TTS provider %s failed: %s", provider, exc)
            continue
        entry = {
            "audio": audio,
            "mime": MIME_TYPE,
            "provider": provider,
            "voice": voice,
            "cached": False,
        }
        _cache_put(cache_key, {k: v for k, v in entry.items() if k != "cached"})
        _record_success()
        return entry
    _record_failure()
    return None


def synthesize_payload(text: str) -> dict | None:
    """JSON-friendly audio payload for the call API (base64 MP3, no files)."""
    result = synthesize(text)
    if not result:
        return None
    return {
        "audio_base64": base64.b64encode(result["audio"]).decode("ascii"),
        "mime": result.get("mime") or MIME_TYPE,
        "provider": result.get("provider") or "none",
        "voice": result.get("voice") or "",
        "cached": bool(result.get("cached")),
    }
