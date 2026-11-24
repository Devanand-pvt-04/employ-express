# EmployExpress

A local-first job search copilot for a handful of people. It finds jobs that fit you, tailors your
resume to them and tracks every application, while you keep the final click on every submit.

It runs on one laptop with Docker, uses a local [Ollama](https://ollama.com) model for the AI
work, and costs nothing per month to run. It never logs in to LinkedIn or Naukri and never
submits an application for you.

> **Status: Milestone 1 (Foundation).** Accounts, Preferences, the Setup checklist and connection
> tests work today. Job discovery, matching, tailoring and tracking arrive in later milestones
> (see [Roadmap](#roadmap)).

## Quick start

You need Docker (Docker Desktop on Windows or macOS) and Python 3 for the key script.

```bash
git clone https://github.com/Devanand-pvt-04/employ-express.git
cd employ-express
cp .env.example .env
python scripts/gen_keys.py >> .env     # adds a session secret and an encryption key
docker compose up -d --build
```

Open <http://localhost:8090>, create your account, and follow the **Setup** screen.

Keep `.env` safe. If you lose `EE_ENCRYPTION_KEY`, stored app passwords and bot tokens can't be
decrypted and you'll need to enter them again.

### Ollama

Ollama runs on the host, not in Docker, so it can use your GPU.

1. Install it from <https://ollama.com/download>.
2. Pull a 7B to 8B instruct model. On an 8 GB GPU such as the RTX 4060, the default 4-bit builds
   fit: `ollama pull llama3.1:8b` (or `qwen2.5:7b`).
3. On the Setup screen, the Ollama URL is `http://host.docker.internal:11434`. Press **Test**.

On **Linux**, Ollama listens on 127.0.0.1 only, which containers can't reach. Make it listen on
all interfaces: `sudo systemctl edit ollama`, add

```ini
[Service]
Environment="OLLAMA_HOST=0.0.0.0"
```

then `sudo systemctl restart ollama`. On Windows and macOS with Docker Desktop, no change is
needed.

### Day-to-day

```bash
docker compose up -d          # start
docker compose down           # stop (data stays in ./data)
git pull && docker compose up -d --build   # update; database migrations run on start
```

All data lives in `./data/employexpress.db` (SQLite). Back it up by copying that folder while the
app is stopped.

## Sharing with friends

One instance holds up to 4 accounts, each with separate data. The UI is bound to `localhost` by
default. To let others on your network use it, change the `web` port mapping in
`docker-compose.yml` to `"${EE_WEB_PORT:-8090}:80"`. Once everyone has an account, set
`EE_ALLOW_SIGNUP=false` in `.env`. Each friend can also run their own copy.

## Configuration

Instance settings live in `.env` (all prefixed `EE_`). Everything about *your* search (roles,
synonyms, tech stacks, experience, locations, work mode, CTC, keywords, excluded companies,
thresholds, digest time and channels) is set per user on the **Preferences** screen and stored in
the database. Nothing user-specific is hardcoded.

| Variable | Default | Purpose |
| --- | --- | --- |
| `EE_SESSION_SECRET` | dev value | Signs login cookies. Set a long random value. |
| `EE_ENCRYPTION_KEY` | empty | Fernet key that encrypts app passwords and bot tokens at rest. |
| `EE_MAX_USERS` | `4` | Accounts allowed on this instance. |
| `EE_ALLOW_SIGNUP` | `true` | Turn off once everyone has an account. |
| `EE_OLLAMA_URL` | `http://host.docker.internal:11434` in `.env.example` | Default Ollama URL; each user can override it. |
| `EE_OLLAMA_MODEL` | `llama3.1:8b` | Default model; each user can override it. |
| `EE_SECURE_COOKIES` | `false` | Set `true` if you serve the UI over HTTPS. |
| `EE_WEB_PORT` | `8090` | Host port for the web UI. Pick another free port if 8090 is taken. |

## What Milestone 1 includes

| Spec ID | What you get |
| --- | --- |
| SET-1 | Email and password accounts, up to 4 per instance, data isolated per user |
| SET-2 | Setup checklist: job Gmail, 2-Step Verification, app password, alert forwarding, Telegram bot, Ollama, Naukri, LinkedIn alerts, Wellfound, Instahyre, Cutshort, Work at a Startup. Each step has a how-to and can be ticked off |
| SET-3 | Connection tests for IMAP, SMTP (optionally sends you a test email), Telegram (finds your chat ID and sends a test message) and Ollama (checks the model is pulled), with plain-language errors. A passing test ticks its checklist step |
| SET-4 | App passwords and bot tokens encrypted at rest with `EE_ENCRYPTION_KEY`; never sent back to the browser |
| PREF-1 to PREF-4 | Preferences screen for roles with synonyms, stacks, experience band, locations, work modes, notice period, CTC, include and exclude keywords, excluded companies, fit threshold, digest size, time, timezone and channels |

## Development

Backend (Python 3.11+):

```bash
cd backend
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
alembic upgrade head                              # creates ./data/employexpress.db
uvicorn app.main:app --reload                     # http://localhost:8000/docs
pytest
ruff check . && ruff format .
```

Web UI (Node 22):

```bash
cd web
npm install
npm run dev        # http://localhost:5173, proxies /api to :8000
npm run lint && npm run build
```

After changing `backend/app/models.py`, create a migration:
`alembic revision --autogenerate -m "describe the change"`.

### Layout

```
backend/
  app/
    main.py           FastAPI app
    config.py         instance settings from EE_* env vars
    models.py         SQLAlchemy tables
    schemas.py        request and response models
    security.py       passwords, session cookies, secret encryption
    connections.py    IMAP, SMTP, Telegram and Ollama testers
    setup_steps.py    the setup checklist content
    routers/          auth, preferences, setup
  migrations/         Alembic migrations
  tests/
web/
  src/pages/          Login, Setup, Preferences
  src/components/     TagInput, ConnectionCard
docker-compose.yml    api + web (nginx); Ollama stays on the host
```

## Roadmap

1. **Foundation** (this): accounts, Preferences, Setup checklist, connection tests.
2. **Profile**: resume import, fact bank editor, master resume PDF, Claude prompt pack.
3. **Discovery**: ATS adapters, alert email parsers, dedupe, company watch list.
4. **Matching and digest**: JD parsing, fit score with reasons, jobs inbox, email and Telegram
   digest.
5. **Tailoring and coach**: tailored resume with fact tracing, keyword gap, LinkedIn coach.
6. **Tracking**: tracker board, email classifier, review queue, ghosting, instant alerts.

## Ground rules

- Human on submit: no unattended submissions, and no logins to LinkedIn or Naukri.
- Truth only: generated text must trace back to your own facts.
- Your data stays on your machine. No telemetry.
