# EmployExpress

A job search copilot for a handful of people. It finds jobs that fit you, tailors your
resume to them and tracks every application, while you keep the final click on every submit.

It runs serverless on free tiers (Google Cloud Run, Turso and Cloudflare Pages), uses a hosted AI
model (Groq's free plan by default, or any OpenAI-compatible API), and costs nothing per month to
run. There is no server to look after, and nothing runs on your laptop. It never
logs in to LinkedIn or Naukri and never submits an application for you.

> **Status: Milestone 2 (Profile).** Accounts, Preferences, the Setup checklist, connection tests,
> resume import, the fact bank, the master resume PDF and the Claude prompt pack work today. Job
> discovery, matching, tailoring and tracking arrive in later milestones (see [Roadmap](#roadmap)).

## Deploy

Follow **[docs/deploy-serverless.md](docs/deploy-serverless.md)**. In short:

1. Create a free Turso database and copy its URL and token.
2. In Google Cloud Shell: `git clone` this repo, then `bash deploy/cloudrun-deploy.sh`. It deploys
   the API to Cloud Run (Mumbai) and schedules the nightly backup.
3. Connect the repo to Cloudflare **Pages**, not Workers (root `web`, build `npm run build`, output `dist`), and set
   `API_ORIGIN` to the Cloud Run address.

Open `https://<project>.pages.dev`, create your account, and follow the **Setup** screen.

Keep a private copy of `.env.cloud`. If you lose `EE_ENCRYPTION_KEY`, stored app passwords, bot
tokens and API keys can't be decrypted and you'll need to enter them again.

### What runs where

| Piece | Where | Cost |
| --- | --- | --- |
| API | Google Cloud Run, Mumbai, scales to zero | $0 (free tier) |
| Scheduled jobs (backup now; polling and digests later) | Cloud Scheduler calling `POST /api/jobs/<name>` | $0 (3 free jobs) |
| Database | Turso (hosted SQLite), 5 GB free | $0 |
| Web UI | Cloudflare Pages, which also forwards `/api` to Cloud Run | $0 |
| Nightly backups | Cloudflare R2, 10 GB free | $0 |
| AI model | Groq free plan (about 1,000 requests and 200K tokens a day per model) | $0 |
| Digests | Your job Gmail (SMTP) and your own Telegram bot | $0 |

## Sharing with friends

One instance holds up to 4 accounts, each with separate data, at the same `https://` address.
Once everyone has an account, set `EE_ALLOW_SIGNUP=false` in `.env.cloud` and redeploy. Put a shared Groq key in
`EE_LLM_API_KEY`, or let each person enter their own on the Setup screen.

## Configuration

Instance settings live in `.env.cloud` for the cloud, or `.env` when running it yourself (all
prefixed `EE_`). Everything about *your* search (roles,
synonyms, tech stacks, experience, locations, work mode, CTC, keywords, excluded companies,
thresholds, digest time and channels) is set per user on the **Preferences** screen and stored in
the database. Nothing user-specific is hardcoded.

| Variable | Default | Purpose |
| --- | --- | --- |
| `EE_SESSION_SECRET` | dev value | Signs login cookies. Set a long random value. |
| `EE_ENCRYPTION_KEY` | empty | Fernet key that encrypts app passwords and bot tokens at rest. |
| `EE_MAX_USERS` | `4` | Accounts allowed on this instance. |
| `EE_ALLOW_SIGNUP` | `true` | Turn off once everyone has an account. |
| `EE_DATABASE_URL` | local SQLite file | `libsql://...` URL of the Turso database in the cloud. |
| `EE_DATABASE_AUTH_TOKEN` | empty | Turso database token. |
| `EE_LLM_BASE_URL` | `https://api.groq.com/openai/v1` | Default OpenAI-compatible API; each user can override it. |
| `EE_LLM_MODEL` | `openai/gpt-oss-20b` | Default model; each user can override it. |
| `EE_LLM_API_KEY` | empty | Optional key shared by users who haven't entered their own. |
| `EE_SECURE_COOKIES` | `false` (`true` in the cloud) | Cookies only over HTTPS. |
| `EE_TIMEZONE` | `Asia/Kolkata` | Timezone for scheduled jobs. |
| `EE_CRON_SECRET` | empty | Shared secret Cloud Scheduler sends to run scheduled jobs. |
| `EE_BACKUP_S3_*` | empty | S3-compatible storage (Cloudflare R2) for nightly backups. See the deploy guide. |

## What Milestone 1 includes

| Spec ID | What you get |
| --- | --- |
| SET-1 | Email and password accounts, up to 4 per instance, data isolated per user |
| SET-2 | Setup checklist: job Gmail, 2-Step Verification, app password, alert forwarding, Telegram bot, AI model key, Naukri, LinkedIn alerts, Wellfound, Instahyre, Cutshort, Work at a Startup. Each step has a how-to and can be ticked off |
| SET-3 | Connection tests for IMAP, SMTP (optionally sends you a test email), Telegram (finds your chat ID and sends a test message) and the AI model (checks the key and that the model is offered), with plain-language errors. A passing test ticks its checklist step |
| SET-4 | App passwords, bot tokens and API keys encrypted at rest with `EE_ENCRYPTION_KEY`; never sent back to the browser |
| PREF-1 to PREF-4 | Preferences screen for roles with synonyms, stacks, experience band, locations, work modes, notice period, CTC, include and exclude keywords, excluded companies, fit threshold, digest size, time, timezone and channels |

## What Milestone 2 includes

All on the **Profile** screen.

| Spec ID | What you get |
| --- | --- |
| FB-1 | Import a resume (PDF or .docx) or a LinkedIn profile PDF. The AI model reads it into facts: roles with their achievements, projects, skill groups, education, certifications and links. You tick what to keep before anything is saved; numbers that aren't in your file are flagged. Without an AI key, a simpler section-based reader gives a rough draft. The file itself is never stored |
| FB-2 | Fact bank editor: add, edit and delete facts, add achievements under a role or project, mark a fact "still true", and choose what goes in the resume. Each fact shows its source (resume, LinkedIn, you, Claude) and when it was last checked |
| FB-3 | Master resume PDF built from the fact bank in an ATS-safe single-column layout (Typst, rendered in memory) |
| FB-4 | Claude prompt pack: your facts, up to 5 target job descriptions and instructions to paste into Claude. Paste Claude's reply back and approve each proposed change; new numbers or skills are flagged so only true facts get in |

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
    llm.py            JSON calls to the user's AI model
    resume_text.py    text from resume PDFs and .docx files, in memory
    resume_parse.py   resume text to draft facts (AI, with a simple fallback)
    resume_pdf.py     master resume PDF via Typst
    prompt_pack.py    Claude prompt pack and reading Claude's reply
    jobs.py           scheduled jobs, run via POST /api/jobs/<name> (backup; digests later)
    backup.py         database dump and restore, upload to object storage
    libsql_dialect.py SQLAlchemy driver for Turso
    setup_steps.py    the setup checklist content
    routers/          auth, preferences, setup, jobs, profile
  migrations/         Alembic migrations
  tests/
web/
  src/pages/          Login, Setup, Preferences, Profile
  src/profile/        fact bank, import and prompt pack pieces of the Profile screen
  src/components/     TagInput, ConnectionCard
  functions/api/      Cloudflare Pages Function that forwards /api to Cloud Run
deploy/               cloudrun-deploy.sh, run from Google Cloud Shell
docs/deploy-serverless.md  step-by-step cloud deploy
docker-compose.yml    optional local run: api + web (nginx) on a SQLite file
```

## Roadmap

1. **Foundation**: accounts, Preferences, Setup checklist, connection tests, cloud deploy.
2. **Profile** (this): resume import, fact bank editor, master resume PDF, Claude prompt pack.
3. **Discovery**: ATS adapters, alert email parsers, dedupe, company watch list.
4. **Matching and digest**: JD parsing, fit score with reasons, jobs inbox, email and Telegram
   digest.
5. **Tailoring and coach**: tailored resume with fact tracing, keyword gap, LinkedIn coach.
6. **Tracking**: tracker board, email classifier, review queue, ghosting, instant alerts.

## Ground rules

- Human on submit: no unattended submissions, and no logins to LinkedIn or Naukri.
- Truth only: generated text must trace back to your own facts.
- Your data stays in your own cloud accounts and goes only to the AI provider you choose. No telemetry.
  Prefer providers that don't train on API data; Gemini's free tier does.
