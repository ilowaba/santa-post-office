# 🎅 Santa's Post Office

A standalone, production-ready web app where children write a letter to Santa and get a **handwritten reply within the hour** in **Santa's Mailbox**.

- **✉️ Write to Santa** — the child's name, optional age, a parent's phone number, and the letter (written on lined letter paper).
- **📬 Santa's Mailbox** — open the mailbox with the phone number to see every letter, a live countdown ("Santa's reply arrives in about 23 min"), a progress bar, and the full **handwritten-style reply letter** (North Pole postmark, 25¢ postage stamp, crimson wax seal, cursive salutation and signature).

It runs with **zero API keys**: Santa's replies use a rich, keyword-aware English Santa persona — a kind, gentle, unhurried **70-year-old American grandfather** — and include a tender North Pole secret: when a child turns eleven, Mom and Dad become Santa's trusted North Pole helpers and carry the Christmas Eve magic for him, while Santa's heart stays with the child and he always answers their letters. Add an optional OpenAI key for even more personal letters.

The UI is **100% English**.

---

## ✨ Features

| Area | What it does |
|---|---|
| **Write to Santa** | Child's name, optional age, parent's phone number, and the letter on lined paper with a live character counter (5–1000 characters). |
| **Santa's Mailbox** | Look up by phone number. Shows every letter with a live countdown, a progress bar, and an automatic refresh when the hour is up (or sooner). Delivered letters open as a full handwritten letter card, with "Read the letter you sent" underneath. |
| **Delivery engine** | Every letter is scheduled 5–55 minutes ahead (always ≤ 1 hour, hard-capped at 60 minutes). A background thread delivers due letters on time; API reads also process due items for that phone number so the mailbox is always correct even without the thread. |
| **Santa's letters** | A personalised reply that quotes the child's own words, acknowledges a gift wish gently ("written in my golden book"), answers questions about Rudolph, the elves, the sleigh, the North Pole and more, praises good deeds, comforts after mistakes, and ends with a P.S. and the signature `With love, Santa Claus 🎅 North Pole Post Office`. |
| **Growing-up warmth** | When a child writes about turning 11, missing Santa's visits, growing older, or their mom and dad helping Santa, the reply gently shares the secret that Mom and Dad become Santa's trusted North Pole helpers for the Christmas Eve deliveries — and reassures the child that Santa never forgets them, his heart stays with them, and he will always answer their letters. |
| **Smarter writing (optional)** | If `OPENAI_API_KEY` is set, OpenAI writes the handwritten reply; any API error silently falls back to the built-in Santa persona. |
| **Safety & privacy** | Raw phone numbers are never returned by the API (masked as `••• ••• 1234`), all user text is rendered with `textContent` (no XSS), per-IP rate limits, security headers. |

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

1. Go to **✉️ Write to Santa**, fill in a name, a phone number (any number, e.g. `555-010-1234`), and a letter ("Dear Santa, I would love a LEGO set…").
2. Press **Send Letter to Santa** — the reply says Santa's handwritten letter will arrive in the mailbox within the hour, with the expected time.
3. Open **📬 Santa's Mailbox** and enter the same phone number to see the countdown. When the time comes, the page refreshes by itself and the letter opens as a handwritten reply.

Replies arrive after a random delay inside the hour (5–55 minutes by default). Watch the countdown — the page refreshes by itself when the time comes.

---

## ⚙️ How it works

```
Child ──POST /api/letters──▶ Flask ──▶ SQLite or PostgreSQL (status = scheduled, scheduled_at ≤ created_at + 1h)
                                          │
                 scheduler thread (or on-read) delivers when due
                                          ▼
                              santa_ai.generate_letter_reply
                              status = delivered, reply_text
                                          │
                              📬 Santa's Mailbox → handwritten letter card
```

- **Phone normalisation**: `(555) 010-1234`, `555-010-1234`, `1-555-010-1234` all map to the same key `15550101234`; Korean mobiles (`010-3746-9738`, `01037469738`, `+82 10-3746-9738`, `82 10 3746 9738`) all map to `821037469738`; any `+`-prefixed international number is accepted.
- **Storage**: PostgreSQL when `DATABASE_URL` is set (`postgres://` or `postgresql://`), otherwise local SQLite at `DATABASE_PATH`. The same phone number typed on any device or browser reads the same persistent database.
- **Scheduler**: a daemon thread ticking every `SCHEDULER_INTERVAL` seconds (default 15). With SQLite, a file lock next to the database file guarantees only **one** process runs the scheduler, even with multiple workers; with PostgreSQL, delivery is claimed atomically (`UPDATE … WHERE status = 'scheduled'`). On hosts without background threads, every mailbox read still processes due letters for that phone.
- **Delivery timing**: `scheduled_at = created_at + random(min, max)`; values are clamped so nothing ever exceeds **1 hour** (default window 5–55 min).

---

## 🔧 Configuration (`.env`)

Copy `.env.example` to `.env`. Every key is optional.

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `5000` | Port for `python app.py`. |
| `FLASK_DEBUG` | `false` | Flask debug mode (keep off in production). |
| `DATABASE_URL` | *(empty)* | PostgreSQL connection URL (`postgres://` or `postgresql://`). When set, all letters and replies persist in PostgreSQL and `DATABASE_PATH` is ignored. |
| `DATABASE_PATH` | `./santa.db` (`/tmp/santa.db` on Render) | SQLite file location (fallback when `DATABASE_URL` is empty). |
| `LETTER_DELAY_MIN_MINUTES` / `LETTER_DELAY_MAX_MINUTES` | `5` / `55` | Random delivery window for Santa's replies (capped at 60). |
| `SCHEDULER_INTERVAL` | `15` | Scheduler tick in seconds. |
| `DAY_RESET_TIMEZONE` | `Asia/Seoul` | Timezone used for the mailbox's "today" label (e.g. `America/New_York`, `UTC`). |
| `OPENAI_API_KEY` | *(empty)* | Enables OpenAI-written replies. |
| `OPENAI_MODEL` | `gpt-4o-mini` | OpenAI model name. |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | For OpenAI-compatible endpoints. |
| `RATE_LIMIT_ENABLED` | `true` | Per-IP in-memory rate limits. |
| `RATE_LIMIT_LETTERS_PER_HOUR` | `30` | Letter submissions per IP per hour. |
| `RATE_LIMIT_LOOKUPS_PER_MINUTE` | `120` | Mailbox lookups per IP per minute. |
| `DISABLE_SCHEDULER` | `false` | Disable the background scheduler thread (tests). |

---

## 🤖 OpenAI (optional)

Set `OPENAI_API_KEY` (and optionally `OPENAI_MODEL`, default `gpt-4o-mini`). Then `santa_ai.generate_letter_reply` asks OpenAI for a 220–320-word handwritten letter that references the child's letter, names the gift wish gently (never a hard promise), carries the grandfather persona and the growing-up warmth, and ends with the Santa signature and a P.S.

Any network error, timeout, or missing key silently falls back to the built-in English Santa persona, so the service never breaks because of the API. Tests cover this fallback.

---

## ☁️ Deployment

The app is a standard WSGI Flask app. For production, attach a PostgreSQL database and set `DATABASE_URL` so letters survive restarts and spin-downs; without it the app falls back to SQLite, which needs a persistent disk. The scheduler is designed for **one worker process with threads**.

**Included files**
- `Procfile` — `gunicorn --workers 1 --threads 8 --bind 0.0.0.0:$PORT --timeout 120 app:app`
- `render.yaml` — one-click Render blueprint (free plan).

**Render (easiest)**
1. Push this folder to a GitHub repository.
2. Render → *New* → *Blueprint* → pick the repo (or create a Web Service manually and use the start command from `Procfile`).
3. Render → *New* → *Postgres* → create a free PostgreSQL instance in the same region.
4. On the Web Service → *Environment* → add `DATABASE_URL` with the Postgres instance's **Internal Database URL** (starts with `postgresql://`). `postgres://` URLs are also accepted and normalised automatically.
5. Add other environment variables as needed (only `OPENAI_API_KEY` is optional). `GET /api/health` reports `"database": "postgresql"` once the link is live.
6. Without `DATABASE_URL`, Render's free tier has an **ephemeral filesystem** — `/tmp/santa.db` resets on redeploy/restart. A paid persistent disk with `DATABASE_PATH` also works. Note that Render's free PostgreSQL instance expires after 30 days unless upgraded.

**Railway / Fly.io / any VPS**
- Build: `pip install -r requirements.txt`
- Start: `gunicorn --workers 1 --threads 8 --bind 0.0.0.0:$PORT --timeout 120 app:app`
- Mount a volume for `DATABASE_PATH`, or set `DATABASE_URL` to a PostgreSQL database.
- Serve over HTTPS.

> Why `--workers 1 --threads 8`? The scheduler thread and SQLite work great in a single process; a file lock prevents duplicate schedulers if you do run more workers. With PostgreSQL, delivery is claimed atomically (`UPDATE … WHERE status = 'scheduled'`), so extra workers are safe too. If you run on a serverless platform with no background threads, the on-read delivery logic still delivers letters on time whenever the mailbox is opened.

---

## 🔌 API reference

All JSON endpoints expect/return `application/json`. User text is plain text.

| Method & path | Description |
|---|---|
| `GET /` | The web app. |
| `GET /api/health` | Feature flags and limits: `database` (`sqlite` or `postgresql`), `openai_enabled`, `max_letter_length`, `min_letter_length`, `letter_delay_min_minutes`, `letter_delay_max_minutes`, `server_time`. |
| `POST /api/letters` | Create a letter. Body: `child_name`, `age` (optional), `phone`, `letter_text` (5–1000 chars). → `201 {letter, message}`. Errors: `400 VALIDATION/INVALID_PHONE`, `429 RATE_LIMITED`. |
| `GET /api/mailbox?phone=…` | Letters for the phone number, newest first, with `phone_masked`, `server_time`, `today_kst`. Delivers any due letters for that phone. Errors: `400 INVALID_PHONE`, `429 RATE_LIMITED`. |

**Letter object** (returned everywhere): `id`, `child_name`, `age`, `phone_masked`, `status` (`scheduled` → `delivered`), `created_at`, `scheduled_at`, `delivered_at`, `letter_text`, `reply_text` (only once delivered).

**Database schema (SQLite and PostgreSQL)**

- `letters` — one row per letter (`id, child_name, age, phone, letter_text, status, scheduled_at, delivered_at, reply_text, created_at, updated_at`). PostgreSQL uses `SERIAL PRIMARY KEY`; SQLite uses `INTEGER PRIMARY KEY AUTOINCREMENT`. The same columns and indexes exist on both backends, and the same phone lookup/delivery logic runs on either. A legacy SQLite database from the earlier letters-and-calls version is rebuilt automatically on startup: existing letter rows are kept, old call requests and the call transcript table are dropped.

---

## 🧪 Tests

```bash
python3 -m unittest -v test_app.py
# or
python3 -m unittest discover -v
```

The suite (no network needed) uses Flask's test client and temporary SQLite databases, plus an in-memory fake PostgreSQL connection for the PostgreSQL code path, covering:

- page/health endpoints, security headers, JSON 404/405 handlers
- removed call and instant-delivery routes return 404
- HTML, CSS, and JS contain no demo toggle or call UI and the page is English with exactly two tabs (Write to Santa + Santa's Mailbox)
- removed modules (the old voice call helpers) and dependencies are gone
- validation errors (name, age, letter length, phone) and English messages
- phone normalisation (US, Korean, international) and masked output
- scheduling within 1 hour, the 60-minute cap, inverted windows, and the random window
- legacy `demo`/`delivery_type` payload fields are ignored (normal delivery always)
- mailbox lookup, ordering, on-read delivery for the requested phone only, scheduler idempotency
- rate limits
- database config: DELETE journal mode, WAL→DELETE switch, Render `/tmp` default, explicit path
- PostgreSQL support: `postgres://`→`postgresql://` normalisation, backend selection via `DATABASE_URL`, PostgreSQL DDL (`SERIAL`, indexes), `%s` placeholders and `RETURNING id`, and a full letter→mailbox flow over a fake PostgreSQL connection
- cross-format Korean phone lookup (`010-3746-9738` = `01037469738` = `+82 10 3746 9738` → `821037469738`)
- legacy database migration to the letters-only schema
- built-in Santa persona: letter analysis, personalised letter, OpenAI-unreachable fallback
- 70-year-old American grandpa persona in the letter prompt, no call/phone wording
- growing-up warmth: turning 11 / missing Santa's visits / Mom & Dad as Santa's trusted North Pole helpers → the secret is shared with love, "always answer their letters", no call promises; regular letters don't mention it

---

## 📁 Project structure

```
santa-letter-app/
├── app.py              # Flask app factory, routes, rate limiting
├── db.py               # SQLite/PostgreSQL storage layer, phone normalisation, legacy migration
├── santa_ai.py         # Santa's handwritten reply letters (OpenAI + English grandpa fallback)
├── scheduler.py        # Delivery engine + background scheduler thread (file-locked)
├── templates/index.html
├── static/style.css    # North Pole Post Office theme (pine, cream paper, wax seal, gold)
├── static/app.js       # Tabs, writing form, mailbox, countdown, handwritten letter card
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

- **Phone lookup is not proof of ownership.** Anyone who knows a phone number can open that mailbox and see letters. That is the simple design requested for this service; for a public launch with real children's data, add an SMS one-time code or a magic link before showing a mailbox.
- Only the child's first name, optional age, letter text, and parent's phone are stored. The API only ever returns a masked phone (`••• ••• 1234`).
- Delete a family's data by removing rows from `letters` for that `phone` key.
- Set `FLASK_DEBUG=false` in production.
- Add a privacy notice for parents (what is stored, how long, how to delete) before going live, and check local rules for children's data (e.g. COPPA / GDPR-K / Korea's PIPA).
- All child-supplied text is inserted with `textContent`.

---

## 🛠 Troubleshooting

| Symptom | Fix |
|---|---|
| Letters disappear after a redeploy | Your host's filesystem is ephemeral (e.g. Render free tier). Attach a Render PostgreSQL database and set `DATABASE_URL` (starts with `postgresql://`), or attach a persistent disk and point `DATABASE_PATH` there. Check `/api/health` → `database` shows `postgresql` when the database link is active. |
| The countdown never finishes | The mailbox refreshes itself every 10 seconds while a letter is pending; press **Refresh** to check immediately. On a sleeping host the first request may take 50 seconds to wake the server. |
| Scheduler logs show nothing in production | On serverless hosts there is no background thread; delivery happens when the mailbox is opened. For timed delivery, use a host that keeps a process running (Render/Railway/Fly/VPS). |
| OpenAI reply never appears | The app silently falls back to the built-in Santa persona when `OPENAI_API_KEY` is missing or the API is unreachable. Check `/api/health` → `openai_enabled`. |

---

Made with 🎅 & ❤️ at the North Pole Post Office. Happy Holidays!
