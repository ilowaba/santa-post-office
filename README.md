# 🎅 Santa's Post Office

A standalone, production-ready web app where children write a letter to Santa and get a reply **within the hour**:

- **💌 Letter reply — Santa's Mailbox**: Santa writes a personalised, *handwritten-style* reply letter (with a postmark, postage stamp, and crimson wax seal) that appears in the child's mailbox.
- **📞 Santa's Call (free in-app voice call)**: Santa "calls" the child **right inside the app**—a smartphone-style incoming-call screen with a gentle jingle, green **Answer** / red **Decline**, live call timer, animated speaking/listening indicator, **Mute** (microphone), **Speaker** (Santa's voice), collapsible **Live Captions**, a one-tap **Tap to speak** voice button and a typed fallback. No phone charges and no Twilio needed. In normal mode calling is limited to **one call per phone number per day** ("Santa is extra busy getting gifts ready—only 1 phone call per day is available!"); **demo mode is unlimited**.

It runs with **zero API keys** and **zero phone bills**: Santa's replies and conversation use a rich, keyword-aware English Santa persona — a kind, gentle, unhurried **70-year-old American grandfather** — and his voice is a real human-sounding **Neural TTS** generated on the server (`edge-tts`, Microsoft neural voices, free and keyless; OpenAI TTS `gpt-4o-mini-tts` is used automatically when `OPENAI_API_KEY` is set). Speech recognition, hands-free auto-listen, live captions and typing are the browser side; the old robotic browser `speechSynthesis` is kept only as a last-resort fallback. Add an OpenAI key for even smarter writing. Real Twilio PSTN phone calls are an **opt-in extra** that only switches on with `ENABLE_TWILIO_PSTN=true` plus Twilio credentials.

---

## ✨ Features

| Area | What it does |
|---|---|
| **Write a Letter** | Child's name, optional age, parent's phone number, the letter (on lined letter paper), and a choice of *Letter reply* or *Santa's call*. Clear notice that calls are limited to 1 per phone number per day. |
| **Santa's Mailbox** | Look up by phone number. Shows every letter with a live countdown ("Santa's reply arrives in about 23 min"), a progress bar, and an automatic refresh when the hour is up (or sooner). Delivered letters open as a full handwritten letter card. |
| **Santa's Call** | Lists call requests: scheduled (countdown), ringing, or completed (with a saved transcript). The **free in-app voice call** shows a full-screen phone-style incoming call (Santa avatar, "North Pole · Free Voice Call", synthesized Web Audio jingle, green Answer / red Decline), then the active call screen: live timer (`00:00`), animated speaking/listening rings + voice bars ("Santa is speaking…" / "Listening to you…"), **Mute** mic, **Speaker** voice toggle, collapsible **Live Captions** (live subtitles of Santa's line), **Tap to speak** voice input with hands-free auto-listen after Santa finishes (`en-US`), **End Call**, and a typed fallback. **Santa's voice**: a warm, slow, kind 70-year-old American grandpa — `en-US-ChristopherNeural` at `rate=-12%`, `pitch=-26Hz` (~100 Hz, ~136–141 wpm), synthesized on the server as MP3 and played through one reused `<audio>` element unlocked on the Answer tap (iOS Safari-safe). |
| **Demo / test mode** | A clearly labelled toggle on the form ("Skip the 1-hour wait") plus "⚡ Get it now (demo)" / "⚡ Ring now (demo)" buttons for pending items, so the whole flow can be experienced instantly. **Demo-mode calls are unlimited** (no 1-per-day limit and they never consume the real daily call). Disable with `DEMO_MODE=false`. |
| **Delivery engine** | Letters and calls are scheduled 1–55 minutes ahead (always ≤ 1 hour). A background thread delivers them on time; API reads also process due items so the mailbox is always correct even without the thread. |
| **Real phone calls (opt-in)** | Twilio Voice outbound call + TwiML webhooks (`en-US`) driving a spoken, turn-by-turn conversation with `santa_ai.chat_reply`. Off by default — requires `ENABLE_TWILIO_PSTN=true` **and** Twilio credentials. |
| **Smarter writing (optional)** | If `OPENAI_API_KEY` is set, OpenAI writes the handwritten reply and the phone conversation; any API error silently falls back to the built-in Santa persona. |
| **Safety & privacy** | Raw phone numbers are never returned by the API (masked as `••• ••• 1234`), all user text is rendered with `textContent` (no XSS), per-IP rate limits, optional Twilio webhook signature validation, HTML escaping in TwiML, security headers. |

---

## 🚀 Quick start (local)

Requires **Python 3.10+** (uses `zoneinfo`).

```bash
cd santa-letter-app
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # optional — everything works without keys
python app.py
```

Open **http://localhost:5000**.

### Try it in 30 seconds

1. Go to **✉️ Write a Letter**, fill in a name, a phone number (any number, e.g. `555-010-1234`), and a letter ("Dear Santa, I would love a LEGO set…").
2. Turn on **Demo / test mode** in the form, then press **Send Letter to Santa**.
3. Choose **💌 Letter reply** → the handwritten letter opens immediately; or choose **📞 Santa's call** → press the green **Answer** button on the ringing screen and chat with Santa in the app (talk after Santa finishes, tap **Tap to speak**, or type below). Use **Mute**, **Speaker** and **Live Captions** during the call.
4. Open **📮 Santa's Mailbox** or **📞 Santa's Call** and enter the same phone number to see everything later.

With Demo mode **off**, replies/calls arrive after a random delay inside the hour (5–55 min for letters, 1–15 min for calls by default). Watch the countdown — the page refreshes by itself when the time comes.

> Tip: microphone/speech features work best in **Chrome, Edge, or Safari** over `http://localhost` or HTTPS. Typing always works in every browser.

---

## ⚙️ How it works

```
Child ──POST /api/letters──▶ Flask ──▶ SQLite (status = scheduled, scheduled_at ≤ created_at + 1h)
                                          │
                 scheduler thread (or on-read) delivers when due
                          ┌───────────────┴────────────────┐
                  letter reply                         Santa's call
          santa_ai.generate_letter_reply          claim → status delivered ("ringing")
          → status delivered, reply_text          → FREE in-app voice call (default)
                          │                          /api/call/start · /api/call/chat · /api/call/end
              📮 Santa's Mailbox                        └─ Twilio PSTN call only if ENABLE_TWILIO_PSTN=true
              📄 handwritten letter card                   /api/twilio/voice + /gather
```

- **Daily call limit**: enforced *atomically* (SQLite `BEGIN IMMEDIATE`) per normalised phone number per calendar day. The day resets at midnight in `DAY_RESET_TIMEZONE` (default `Asia/Seoul`). A 2nd call request gets **HTTP 429** with a friendly message.
- **Phone normalisation**: `(555) 010-1234`, `555-010-1234`, `1-555-010-1234` all map to the same key `15550101234`; Korean mobiles (`010-1234-5678`, `+82 10-1234-5678`) map to `821012345678`; any `+`-prefixed international number is accepted.
- **Scheduler**: a daemon thread ticking every `SCHEDULER_INTERVAL` seconds (default 15). A file lock next to the SQLite file guarantees only **one** process runs the scheduler, even with multiple workers. On hosts without background threads, every mailbox/call-list read still processes due items for that phone.
- **Delivery timing**: `scheduled_at = created_at + random(min, max)`; values are clamped so nothing ever exceeds **1 hour** (letters default 5–55 min, calls default 1–15 min).

---

## 🎙 Santa's voice (Neural TTS)

Santa sounds like a warm, unhurried, deeply kind **70-year-old American grandfather** — never like a robotic browser voice:

1. **OpenAI TTS** (`gpt-4o-mini-tts`, voice `onyx`, speed `0.88`) with the instruction *"Speak as Santa Claus: a deep-voiced, warm, gentle, unhurried 70-year-old American grandfather, the oldest and kindest voice in the room…"* — used automatically when `OPENAI_API_KEY` is set.
2. **edge-tts** (Microsoft Neural voices, free, no API key) — the default. Tuned to `en-US-ChristopherNeural` (News, Novel · Reliable, Authority — a deep, mature American storyteller) with `rate="-12%"` and `pitch="-26Hz"`: ~100 Hz median pitch and ~136–141 wpm — a genuinely deep, slow, warm 70s grandfather.
3. **Browser `speechSynthesis`** (`pitch = 0.52`, `rate = 0.84`) — only as a last-resort fallback if both providers fail.

The MP3 is returned as base64 inside `/api/call/start` (`greeting_audio`) and `/api/call/chat` (`audio`) — no filesystem, no extra round-trip — and played through one reused `<audio>` element that is unlocked silently inside the **Answer** tap (iOS Safari autoplay policy). Live Captions follow the audio's real playback progress; **Speaker** mutes it; **End Call** stops it instantly; listening starts automatically when the audio ends. Synthesized lines are cached in memory (LRU, 64 lines) so repeats are instant. edge-tts uses one shared IPv4 connection (DNS cached), a short first-audio deadline, and a hedged parallel stream when the first connection stays silent — so Microsoft's occasional stalled connection is hidden or fails fast. After three failed lines in a row a 45-second circuit breaker lets calls drop straight to the browser voice instead of making anyone wait.

---

## 🔧 Configuration (`.env`)

Copy `.env.example` to `.env`. Every key is optional.

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `5000` | Port for `python app.py`. |
| `FLASK_DEBUG` | `false` | Flask debug mode (keep off in production). |
| `DATABASE_PATH` | `./santa.db` | SQLite file location. |
| `PUBLIC_BASE_URL` | *(empty)* | Public HTTPS URL of your deployment — used to build Twilio webhook URLs for real calls. On Render, `RENDER_EXTERNAL_URL` is used automatically when this is empty. |
| `LETTER_DELAY_MIN_MINUTES` / `LETTER_DELAY_MAX_MINUTES` | `5` / `55` | Random delivery window for letter replies (capped at 60). |
| `CALL_DELAY_MIN_MINUTES` / `CALL_DELAY_MAX_MINUTES` | `1` / `15` | Random window for Santa's call (capped at 60). |
| `SCHEDULER_INTERVAL` | `15` | Scheduler tick in seconds. |
| `DEMO_MODE` | `true` | Show the Demo / test mode toggle and instant-delivery buttons (demo calls are unlimited). Set `false` for launch. |
| `DAY_RESET_TIMEZONE` | `Asia/Seoul` | Where midnight resets the daily 1-call limit (e.g. `America/New_York`, `UTC`). |
| `OPENAI_API_KEY` | *(empty)* | Enables OpenAI-written replies & conversation, and switches Santa's voice to OpenAI TTS (`gpt-4o-mini-tts`). |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI model name. |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | For OpenAI-compatible endpoints (Azure proxies, etc.). |
| `TTS_PROVIDER` | `auto` | Santa's voice engine: `auto` (OpenAI TTS when `OPENAI_API_KEY` is set, else free `edge-tts`), `edge`, `openai`, or `off` (browser voice only). |
| `EDGE_TTS_VOICE` | `en-US-ChristopherNeural` | edge-tts voice — deep, mature US male storyteller (70s grandpa). Try `en-US-EricNeural` for a lower, drier alternative. |
| `EDGE_TTS_RATE` | `-12%` | Speaking rate — gently unhurried (~136–141 wpm). |
| `EDGE_TTS_PITCH` | `-26Hz` | Pitch — deep 70s grandpa register (~100 Hz) without distortion. |
| `OPENAI_TTS_MODEL` | `gpt-4o-mini-tts` | OpenAI TTS model (supports natural-language tone `instructions`). |
| `OPENAI_TTS_VOICE` | `onyx` | OpenAI TTS voice (deepest, richest US male). |
| `OPENAI_TTS_SPEED` | `0.88` | OpenAI TTS speed — slowed down for a grandpa feel. |
| `RATE_LIMIT_TTS_PER_MINUTE` | `90` | `/api/call/tts` voice lines per IP per minute. |
| `ENABLE_TWILIO_PSTN` | `false` | Set to `true` to opt in to real Twilio **PSTN** phone calls (requires the three Twilio credentials below). When unset/false the free in-app voice call is always used, even if `TWILIO_*` env vars exist. |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_PHONE_NUMBER` | *(empty)* | Twilio credentials for the opt-in PSTN phone call. `TWILIO_PHONE_NUMBER` in `+1…` format. |
| `TWILIO_VOICE` | `Polly.Matthew` | Twilio `<Say>` voice (US English male — a jolly Santa). |
| `TWILIO_VOICE_WEBHOOK_URL` | *(empty)* | Alternative to `PUBLIC_BASE_URL` for the voice webhook URL. |
| `TWILIO_VALIDATE_SIGNATURE` | `false` | Verify `X-Twilio-Signature` on Twilio webhooks (needs an exact `PUBLIC_BASE_URL`). |
| `RATE_LIMIT_ENABLED` | `true` | Per-IP in-memory rate limits. |
| `RATE_LIMIT_LETTERS_PER_HOUR` | `30` | Letter submissions per IP per hour. |
| `RATE_LIMIT_LOOKUPS_PER_MINUTE` | `120` | Mailbox/call-list lookups per IP per minute. |
| `RATE_LIMIT_CHAT_PER_MINUTE` | `180` | Call-chat messages per IP per minute. |
| `DISABLE_SCHEDULER` | `false` | Disable the background scheduler thread (tests). |

---

## ☎️ Real phone calls with Twilio (opt-in, off by default)

**By default every Santa call is the free in-app voice call** — no phone network, no Twilio, no per-minute charges. The app uses `/api/call/start`, `/api/call/chat` and `/api/call/end` with server-side Neural TTS (a human-sounding grandpa voice) + speech recognition in the browser.

Twilio PSTN calling is an explicit opt-in: it only activates when **both** `ENABLE_TWILIO_PSTN=true` **and** the Twilio credentials are set. Leftover `TWILIO_*` environment variables (for example on Render from an earlier setup) never turn paid phone calls on by themselves — `/api/health` reports `call_mode: "in_app"`, `pstn_enabled: false` in that case.

When opted in, Santa **really calls the parent's phone** within the hour, and Twilio fetches TwiML webhooks from this app to hold the spoken conversation (`language="en-US"`, `voice="Polly.Matthew"`). The in-app call stays available as a fallback if a real call cannot be placed.

1. **Create a Twilio account** and buy a voice-capable phone number (trial accounts can only call *verified* numbers — verify your own number under *Verified Caller IDs* first).
2. **Expose this app over HTTPS**
   - Local testing: `ngrok http 5000` (or any tunnel) and use the `https://…` URL.
   - Production: deploy (see below), e.g. `https://santas-post-office.onrender.com`.
3. **Set `.env`** (including the explicit opt-in flag):
   ```env
   ENABLE_TWILIO_PSTN=true
   PUBLIC_BASE_URL=https://your-public-url
   TWILIO_ACCOUNT_SID=ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   TWILIO_AUTH_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
   TWILIO_PHONE_NUMBER=+15551234567
   TWILIO_VOICE=Polly.Matthew
   ```
4. **How the call flows** (nothing else to configure — the URLs are built from `PUBLIC_BASE_URL`, or from Render's `RENDER_EXTERNAL_URL` when `PUBLIC_BASE_URL` is empty):
   - When a call request becomes due, the app places the call via `POST https://api.twilio.com/2010-04-01/Accounts/{SID}/Calls.json` with `Url = {PUBLIC_BASE_URL}/api/twilio/voice?token=<random call token>` and `StatusCallback = …/api/twilio/status?token=…`.
   - When the child answers, Twilio requests **`POST/GET /api/twilio/voice`** → the app greets the child by name using their letter → `<Gather input="speech" language="en-US">`.
   - Twilio posts the child's speech to **`POST /api/twilio/gather`** → `santa_ai.chat_reply` (OpenAI if configured, otherwise the built-in Santa) → `<Say>` + next `<Gather>`; a goodbye ends with `<Hangup/>`.
   - **`POST /api/twilio/status`** marks the call completed (`CallStatus=completed`) or records failures (`no-answer`, `busy`, `failed`) — the letter then shows a friendly note and remains answerable in the browser.
5. **If the real call fails** (wrong number, Twilio outage, not configured), the letter stays "delivered / ringing" with a friendly explanation, and the child can still answer Santa's call in the browser. No call is ever dialled twice (status transition is atomic).
6. **Security**: every webhook URL carries an unguessable 32-character `token`. For extra protection set `TWILIO_VALIDATE_SIGNATURE=true` (requires `PUBLIC_BASE_URL` to match the URL Twilio calls exactly, including `https`).
7. **Tip**: Set `DEMO_MODE=false` in production so nobody can trigger instant real calls from the demo buttons.

> **Cost note**: Twilio charges per minute for calls, and Twilio Speech Recognition (`<Gather input="speech">`) is billed per recognition request. OpenAI usage is billed by tokens. The app itself has no other paid dependencies.

---

## 🤖 OpenAI (optional)

Set `OPENAI_API_KEY` (and optionally `OPENAI_MODEL`, default `gpt-4o-mini`). Then:

- `santa_ai.generate_letter_reply` asks OpenAI for a 220–320-word handwritten letter that references the child's letter, names the gift wish gently (never a hard promise), and ends with the Santa signature and a P.S.
- `santa_ai.call_greeting` / `santa_ai.chat_reply` ask for short, warm, child-friendly phone lines with `<END>` when the child says goodbye.

Any network error, timeout, or missing key silently falls back to the built-in English Santa persona, so the service never breaks because of the API. Tests cover this fallback.

---

## ☁️ Deployment

The app is a standard WSGI Flask app. SQLite needs a persistent disk, and the scheduler is designed for **one worker process with threads**.

**Included files**
- `Procfile` — `gunicorn --workers 1 --threads 8 --bind 0.0.0.0:$PORT --timeout 120 app:app`
- `render.yaml` — one-click Render blueprint (free plan).

**Render (easiest)**
1. Push this folder to a GitHub repository.
2. Render → *New* → *Blueprint* → pick the repo (or create a Web Service manually and use the start command from `Procfile`).
3. Add environment variables in the Render dashboard (OpenAI/Twilio keys). `PUBLIC_BASE_URL` is optional on Render — `RENDER_EXTERNAL_URL` is used automatically when it is empty.
4. Note: Render's free tier has an **ephemeral filesystem** — letters reset on redeploy/restart. Attach a persistent disk (paid) and set `DATABASE_PATH` to a path on it (e.g. `/var/data/santa.db`) to keep letters.

**Railway / Fly.io / any VPS**
- Build: `pip install -r requirements.txt`
- Start: `gunicorn --workers 1 --threads 8 --bind 0.0.0.0:$PORT --timeout 120 app:app`
- Mount a volume for `DATABASE_PATH`, set `PUBLIC_BASE_URL=https://your-domain`.
- Ensure HTTPS (required for mic access in browsers and for Twilio).

> Why `--workers 1 --threads 8`? The scheduler thread and SQLite work great in a single process; a file lock prevents duplicate schedulers if you do run more workers. If you run on a serverless platform with no background threads, the on-read delivery logic still delivers letters on time whenever the mailbox is opened.

---

## 🔌 API reference

All JSON endpoints expect/return `application/json`. User text is plain text.

| Method & path | Description |
|---|---|
| `GET /` | The web app. |
| `GET /api/health` | Feature flags: `demo_enabled`, `openai_enabled`, `tts` (provider, voice, rate, pitch), `call_mode` (`in_app` \| `phone`), `pstn_enabled`, `in_app_call_free`, `twilio_configured`, limits. |
| `POST /api/letters` | Create a letter. Body: `child_name`, `age` (optional), `phone`, `letter_text` (5–1000 chars), `delivery_type` (`letter` \| `call`), `demo` (bool). → `201 {letter, demo_applied, message}`. Errors: `400 VALIDATION/INVALID_PHONE`, `429 DAILY_CALL_LIMIT`, `429 RATE_LIMITED`. |
| `GET /api/mailbox?phone=…` | Letters for the phone number, `call_used_today`, `phone_masked`, `demo_enabled`, `call_mode`, `pstn_enabled`, `twilio_configured`. Delivers due items for that phone. |
| `POST /api/letters/<id>/deliver-now` | Demo only: deliver a scheduled letter/call immediately. Body: `{phone}`. `403 DEMO_DISABLED` if demo mode is off. |
| `POST /api/call/start` | Start/continue the free in-app voice call. Body: `{letter_id, phone}`. Returns `messages` (history), `new_greeting`, and `greeting_audio` (`{audio_base64, mime, provider, voice}` MP3 for the new greeting, or `null` if TTS is unavailable). `409 CALL_NOT_READY / CALL_FINISHED`. |
| `POST /api/call/chat` | Child's turn in the call. Body: `{letter_id, phone, message}` → `{reply, audio, end_call, status, source}`. `audio` is Santa's Neural TTS MP3 (base64) for the reply, or `null`. When `end_call` is true the call is marked `completed`. |
| `POST /api/call/tts` | Synthesize a line in Santa's grandpa voice. Body: `{text}` → `{ok, available, audio_base64, mime: "audio/mpeg", provider, voice, cached}`. When unavailable, returns `200 {available: false}` so the browser voice can take over. |
| `POST /api/call/end` | End the call. Body: `{letter_id, phone}` → `{letter, messages}`. |
| `GET /api/call/history?letter_id=…&phone=…` | Saved transcript for a call. |
| `POST/GET /api/twilio/voice?token=…` | TwiML greeting + `<Gather>` (Twilio webhook). |
| `POST/GET /api/twilio/gather?token=…&attempt=n` | TwiML reply + next `<Gather>`, or `<Hangup/>`. Handles silence with polite retries. |
| `POST/GET /api/twilio/status?token=…` | Twilio call status callback. |

**Letter object** (returned everywhere): `id`, `child_name`, `age`, `phone_masked`, `delivery_type`, `status` (`scheduled` → `delivered` → `completed` for calls), `created_at`, `scheduled_at`, `delivered_at`, `letter_text`, `reply_text` (letters once delivered), `demo`, `call_ready`, `call_completed`, `call_error`.

**SQLite tables**

- `letters` — one row per request (`child_name, age, phone, phone_e164, letter_text, delivery_type, status, scheduled_at, delivered_at, reply_text, call_token, call_sid, call_error, demo, created_at, updated_at`).
- `call_messages` — conversation transcript (`letter_id, role ('child'|'santa'), content, created_at`).

---

## 🧪 Tests

```bash
python3 -m unittest -v test_app.py
# or
python3 -m unittest discover -v
```

The suite (77 tests, no network needed) uses Flask's test client and a temporary SQLite database, covering:

- page/health endpoints and validation errors
- phone normalisation (US, Korean, international) and masked output
- scheduling within 1 hour (including the 60-minute cap)
- demo instant letter delivery + handwritten reply personalisation
- `deliver-now` verification and idempotency, demo-disabled mode
- mailbox lookup, on-read delivery, scheduler idempotency
- daily call limit (429, same number in different formats, next-day reset)
- free in-app call flow: greeting, real-time chat referencing the letter, goodbye → completed, transcript, guards
- default in-app call mode even when `TWILIO_*` env vars are present (no `ENABLE_TWILIO_PSTN`) — no PSTN dialling
- `ENABLE_TWILIO_PSTN=true` opt-in + credentials → `call_mode: "phone"` and one mocked Twilio dial
- demo-mode unlimited calls (in-app) and the normal-mode 1-call-per-day limit
- mobile HTML/CSS regressions: in-app call UI markers and the single-child `limit-notice-text` wrapper
- Twilio voice/gather/status webhooks (`en-US` TwiML, silence retry, hangup, friendly errors)
- mocked Twilio outbound call placement on demo and on schedule (once only, failure fallback)
- rate limits
- built-in Santa persona (letter analysis, personalised letter, context-aware chat) and OpenAI-unreachable fallback
- 70-year-old American grandpa persona (prompt rules, fallback greeting and chat voice, no emojis for TTS)
- growing-up warmth: when a child mentions turning 11, missing Santa's visits, or Mom & Dad helping Santa, Santa gently shares the North Pole secret that Mom & Dad become his trusted helpers for Christmas Eve deliveries — and reassures the child that his heart is always with them and that he will always answer their letters and call them (in prompts and fallback letter/chat)
- server Neural TTS: provider selection (edge by default, OpenAI when a key is set, `off`), tuned grandpa voice settings, retries, cache, base64 payload, OpenAI `instructions`, edge fallback
- TTS API: `greeting_audio` on `/api/call/start`, `audio` on `/api/call/chat`, `POST /api/call/tts`, graceful browser-voice fallback when TTS fails, validation and rate limit

---

## 📁 Project structure

```
santa-letter-app/
├── app.py              # Flask app factory, routes, rate limiting, Twilio webhooks
├── db.py               # SQLite layer, phone normalisation, atomic daily call limit
├── santa_ai.py         # Santa's handwritten letters & real-time chat (OpenAI + English grandpa fallback)
├── tts.py              # Santa's Neural TTS voice (edge-tts default / OpenAI TTS) — 70s grandpa tuning
├── voice_call.py       # Opt-in Twilio PSTN call placement + TwiML builders (en-US)
├── scheduler.py        # Delivery engine + background scheduler thread (file-locked)
├── templates/index.html
├── static/style.css    # North Pole Post Office theme (pine, cream paper, wax seal, gold)
├── static/app.js       # Tabs, forms, mailbox, letter card, free in-app voice call (Neural TTS audio + Web Speech recognition)
├── test_app.py         # unittest suite
├── requirements.txt
├── .env.example
├── Procfile
├── render.yaml
└── README.md
```

Fonts (Google Fonts, English handwriting): **Caveat** for letter body, **Dancing Script** for salutations/signatures, **Nunito** for UI. If Google Fonts is unreachable, the app falls back to system cursive/sans fonts.

---

## 🔒 Privacy & safety notes

- **Phone lookup is not proof of ownership.** Anyone who knows a phone number can open that mailbox and see letters. That is the simple design requested for this service; for a public launch with real children's data, add an SMS one-time code (Twilio Verify) or a magic link before showing a mailbox.
- Only the child's first name, optional age, letter text, and parent's phone are stored. The API only ever returns a masked phone (`••• ••• 1234`).
- Delete a family's data by removing rows from `letters` / `call_messages` (cascade) for that `phone` key.
- Set `DEMO_MODE=false` and `FLASK_DEBUG=false` in production.
- Add a privacy notice for parents (what is stored, how long, how to delete) before going live, and check local rules for children's data (e.g. COPPA / GDPR-K / Korea's PIPA).
- All child-supplied text is inserted with `textContent`, and TwiML uses XML escaping.

---

## 🛠 Troubleshooting

| Symptom | Fix |
|---|---|
| No ringtone when the call screen opens | Browsers block audio until you interact with the page. Tap anywhere once or press **Answer** to unlock audio and hear the jingle and Santa's voice; the visual ringing screen always works. |
| 🎤 button says voice is unavailable | Your browser lacks Web Speech recognition (e.g. Firefox). Use Chrome/Edge/Safari, or simply **type** replies — Santa answers in text. |
| Santa's voice is silent | Check the **Speaker** toggle and your device volume (on iPhone, the side mute switch silences web audio too). Santa's voice is a server-generated MP3 — `/api/health` → `tts.available` should be `true`; if `edge-tts` cannot be reached the app automatically falls back to the browser's English voice, which needs a tap on **Answer** first. |
| No phone call arrives | By design: Santa's call is the **free in-app call** — it rings inside the app. Real phone calls only happen if you set `ENABLE_TWILIO_PSTN=true` plus Twilio credentials. |
| Microphone permission denied | Allow microphone access for the site, or keep typing your replies. |
| Twilio says the call can't connect | Check `PUBLIC_BASE_URL` is the public HTTPS URL, the Twilio number is voice-capable, trial accounts have verified the destination number, and `TWILIO_PHONE_NUMBER` is in `+1…` format. See the server log for the Twilio error message. |
| Real call failed but the letter says "ringing" | Expected: the app marks the call as ready in the browser and shows a friendly note. The child can answer in the browser. |
| Daily limit seems to reset at a strange time | It resets at midnight in `DAY_RESET_TIMEZONE` (default `Asia/Seoul`). Change it to your users' timezone. |
| Letters disappear after a redeploy | Your host's filesystem is ephemeral (e.g. Render free tier). Attach a persistent disk and point `DATABASE_PATH` there. |
| Scheduler logs show nothing in production | On serverless hosts there is no background thread; delivery happens when the mailbox is opened. For timed Twilio calls, use a host that keeps a process running (Render/Railway/Fly/VPS). |

---

Made with 🎅 & ❤️ at the North Pole Post Office. Happy Holidays!
