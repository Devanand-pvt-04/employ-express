# EmployExpress

A job search copilot for a handful of people. It finds jobs that fit you, tailors your
resume to them and tracks every application, while you keep the final click on every submit.

It runs on one free Oracle Cloud VM, uses a hosted AI model (Groq's free plan by default, or any
OpenAI-compatible API), and costs nothing per month to run. Nothing runs on your laptop. It never
logs in to LinkedIn or Naukri and never submits an application for you.

> **Status: Milestone 1 (Foundation).** Accounts, Preferences, the Setup checklist and connection
> tests work today. Job discovery, matching, tailoring and tracking arrive in later milestones
> (see [Roadmap](#roadmap)).

## Deploy

Follow **[docs/deploy-oracle.md](docs/deploy-oracle.md)**. In short, on a fresh Oracle Cloud
Ubuntu VM:

```bash
git clone git@github.com:Devanand-pvt-04/employ-express.git
cd employ-express
bash deploy/oracle-setup.sh          # Docker, firewall, .env with secrets, free HTTPS hostname
sudo docker compose up -d --build
```

Open `https://<EE_DOMAIN>`, create your account, and follow the **Setup** screen.

Keep a private copy of `.env`. If you lose `EE_ENCRYPTION_KEY`, stored app passwords, bot tokens
and API keys can't be decrypted and you'll need to enter them again.

### What runs where

| Piece | Where | Cost |
| --- | --- | --- |
| API, web UI, worker, Caddy (HTTPS) | One Oracle Always Free Arm VM (2 OCPU, 12 GB) | $0 |
| Database | SQLite file on the VM, snapshotted nightly | $0 |
| Off-VM backups (optional) | Oracle Object Storage, 20 GB free | $0 |
| AI model | Groq free plan (about 1,000 requests and 200K tokens a day per model) | $0 |
| Digests | Your job Gmail (SMTP) and your own Telegram bot | $0 |

## Sharing with friends

One instance holds up to 4 accounts, each with separate data, at the same `https://` address.
Once everyone has an account, set `EE_ALLOW_SIGNUP=false` in `.env`. Put a shared Groq key in
`EE_LLM_API_KEY`, or let each person enter their own on the Setup screen.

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
| `EE_DOMAIN` | empty | Public hostname Caddy serves and gets an HTTPS certificate for. |
| `EE_LLM_BASE_URL` | `https://api.groq.com/openai/v1` | Default OpenAI-compatible API; each user can override it. |
| `EE_LLM_MODEL` | `openai/gpt-oss-20b` | Default model; each user can override it. |
| `EE_LLM_API_KEY` | empty | Optional key shared by users who haven't entered their own. |
| `EE_SECURE_COOKIES` | `false` (`true` in `docker-compose.yml`) | Cookies only over HTTPS. |
| `EE_TIMEZONE` | `Asia/Kolkata` | Timezone for scheduled jobs. |
| `EE_BACKUP_HOUR` / `EE_BACKUP_KEEP` | `3` / `7` | When the nightly backup runs, and how many to keep on the VM. |
| `EE_BACKUP_S3_*` | empty | Optional S3-compatible storage for off-VM backups. See the deploy guide. |

## What Milestone 1 includes

| Spec ID | What you get |
| --- | --- |
| SET-1 | Email and password accounts, up to 4 per instance, data isolated per user |
| SET-2 | Setup checklist: job Gmail, 2-Step Verification, app password, alert forwarding, Telegram bot, AI model key, Naukri, LinkedIn alerts, Wellfound, Instahyre, Cutshort, Work at a Startup. Each step has a how-to and can be ticked off |
| SET-3 | Connection tests for IMAP, SMTP (optionally sends you a test email), Telegram (finds your chat ID and sends a test message) and the AI model (checks the key and that the model is offered), with plain-language errors. A passing test ticks its checklist step |
| SET-4 | App passwords, bot tokens and API keys encrypted at rest with `EE_ENCRYPTION_KEY`; never sent back to the browser |
| PREF-1 to PREF-4 | Preferences screen for roles with synonyms, stacks, experience band, locations, work modes, notice period, CTC, include and exclude keywords, excluded companies, fit threshold, digest size, time, timezone and channels |

## Development

You can develop in a cloud dev environment (GitHub Codespaces, or a Claude Code cloud session);
nothing needs to run on your own machine.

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
    connections.py    IMAP, SMTP, Telegram and AI model testers
    worker.py         scheduled jobs (nightly backup; polling and digests later)
    backup.py         SQLite snapshot and optional upload to object storage
    setup_steps.py    the setup checklist content
    routers/          auth, preferences, setup
  migrations/         Alembic migrations
  tests/
web/
  src/pages/          Login, Setup, Preferences
  src/components/     TagInput, ConnectionCard
deploy/               Caddyfile and the Oracle VM setup script
docs/deploy-oracle.md step-by-step cloud deploy
docker-compose.yml    api + worker + web (nginx) + caddy (HTTPS)
```

## Roadmap

1. **Foundation** (this): accounts, Preferences, Setup checklist, connection tests, cloud deploy.
2. **Profile**: resume import, fact bank editor, master resume PDF, Claude prompt pack.
3. **Discovery**: ATS adapters, alert email parsers, dedupe, company watch list.
4. **Matching and digest**: JD parsing, fit score with reasons, jobs inbox, email and Telegram
   digest.
5. **Tailoring and coach**: tailored resume with fact tracing, keyword gap, LinkedIn coach.
6. **Tracking**: tracker board, email classifier, review queue, ghosting, instant alerts.

## Ground rules

- Human on submit: no unattended submissions, and no logins to LinkedIn or Naukri.
- Truth only: generated text must trace back to your own facts.
- Your data stays on your own VM and goes only to the AI provider you choose. No telemetry.
  Prefer providers that don't train on API data; Gemini's free tier does.
