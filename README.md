# EmployExpress

A job search copilot for a handful of people. It finds jobs that fit you, tailors your
resume to them and tracks every application, while you keep the final click on every submit.

It runs serverless on free tiers (Google Cloud Run, Turso and Cloudflare Pages), uses a hosted AI
model (Groq's free plan by default, or any OpenAI-compatible API), and costs nothing per month to
run. There is no server to look after, and nothing runs on your laptop. It never
logs in to LinkedIn or Naukri and never submits an application for you.

> **Status: Milestone 6 (Tracking), the last MVP milestone.** Accounts, Preferences, the Setup
> checklist, connection tests, the fact bank, the master resume PDF, the Claude prompt pack, the
> company watch list, job alert emails, fit scores with reasons, the jobs inbox, the daily email
> and Telegram digest, tailored resumes per job, the LinkedIn coach and application tracking
> (tracker board, replies read from the job inbox, review queue, ghosting, follow-ups, instant
> interview and offer alerts) work today (see [Roadmap](#roadmap)).

## Deploy

Follow **[docs/deploy-serverless.md](docs/deploy-serverless.md)**. In short:

1. Create a free Turso database and copy its URL and token.
2. In Google Cloud Shell: `git clone` this repo, then `bash deploy/cloudrun-deploy.sh`. It deploys
   the API to Cloud Run (Mumbai) and schedules the nightly backup and the hourly discovery run.
3. Connect the repo to Cloudflare **Pages**, not Workers (root `web`, build `npm run build`, output `dist`), and set
   `API_ORIGIN` to the Cloud Run address.

Open `https://<project>.pages.dev`, create your account, and follow **Settings › Connections** (new accounts land there).

Keep a private copy of `.env.cloud`. If you lose `EE_ENCRYPTION_KEY`, stored app passwords, bot
tokens and API keys can't be decrypted and you'll need to enter them again.

### What runs where

| Piece | Where | Cost |
| --- | --- | --- |
| API | Google Cloud Run, Mumbai, scales to zero | $0 (free tier) |
| Scheduled jobs: nightly `backup`, hourly `tick` (discovery, tracking, scoring, digests) | Cloud Scheduler calling `POST /api/jobs/<name>` | $0 (2 of the 3 free jobs) |
| Database | Turso (hosted SQLite), 5 GB free | $0 |
| Web UI | Cloudflare Pages, which also forwards `/api` to Cloud Run | $0 |
| Nightly backups | Cloudflare R2, 10 GB free | $0 |
| AI model | Groq free plan (daily request and token limits per model; see Groq's limits page) | $0 |
| Digests | Your job Gmail (SMTP) and your own Telegram bot | $0 |

## Sharing with friends

One instance holds up to 4 accounts, each with separate data, at the same `https://` address.
Once everyone has an account, set `EE_ALLOW_SIGNUP=false` in `.env.cloud` and redeploy. Put a shared Groq key in
`EE_LLM_API_KEY`, or let each person enter their own under Settings › Connections.

## Configuration

Instance settings live in `.env.cloud` for the cloud, or `.env` when running it yourself (all
prefixed `EE_`). Everything about *your* search (roles,
synonyms, tech stacks, experience, locations, work mode, CTC, keywords, excluded companies,
thresholds, digest time and channels) is set per user under **Settings › Search and digest** and stored in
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
| `EE_DISCOVERY_BUDGET_SECONDS` | `600` | How long one hourly discovery run may work before leaving the rest for the next. |
| `EE_MATCH_BUDGET_SECONDS` | `150` | How long scoring may work in each hourly run. |
| `EE_MATCH_AI_PER_RUN` | `3` | Job descriptions the AI model reads per hourly run, per API key (about 72 a day, inside Groq's free daily tokens). Reading pauses when under a quarter of the day's requests, as the provider reports them, is left. The rest are scored on keywords until their turn. |
| `EE_APP_URL` | empty | The web UI's address (for example `https://employexpress.pages.dev`), linked from digests. |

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

## What Milestone 3 includes

On the **Jobs** screen and the **Companies** tab of Preferences.

| Spec ID | What you get |
| --- | --- |
| DISC-1 | Company watch list: paste a careers page or job link, or type the name, and the app finds the company's Greenhouse, Lever, Ashby, Workable, SmartRecruiters or Workday board |
| DISC-2 | Watched boards are read once a day through their public job feeds (hourly run, each company at most daily, slower retries when a board fails). New, changed and closed postings are recorded, and each board's health is shown |
| DISC-3 | Job alert emails in your job inbox are read over IMAP, read-only (they stay unread): LinkedIn, Naukri, Indeed, Wellfound, Instahyre and Cutshort, plus any email with Greenhouse, Lever, Ashby or Workable job links. Forwarded alerts work too. When a card can't be read, the AI model fills in the title and company; alerts that still can't be read are listed on the Jobs screen |
| DISC-4 | The full description comes from the ATS feed, or from a public job page's structured data where robots.txt allows. LinkedIn, Naukri and Indeed pages are never fetched; those jobs keep the alert snippet and show "Not checked" |
| DISC-5 | The same job from several places (an alert and the company's board, say) is one job with all its links, matched on company, title and city |
| DISC-6 | Companies in your alerts that have a readable board are suggested for the watch list |
| DISC-7 | Add a job by its link, or paste the description (the AI model reads title and company from it) |
| DISC-11 | Browser extension (Chrome, Edge, Brave): click it on a job page you have open to save the job with its full description. A job already found by an alert gains the description and a new score instead of appearing twice. It reads only the open page, only when clicked, and never browses a site. Download and steps: **Settings › Connections › Browser extension** |

## Proactive discovery

The app also finds jobs without being pointed at them, under **Preferences > Finding jobs on
its own**. See [docs/proactive-discovery.md](docs/proactive-discovery.md) for how job sites do
this and what the app does.

| Spec ID | What you get |
| --- | --- |
| DISC-8 | Daily job-site searches for your target roles in your locations: Himalayas (remote jobs, no key), Adzuna and Jooble (free keys, added on Setup) |
| DISC-9 | Explore: the boards of companies the app comes across (alerts, searches, other people's watch lists, the startup list) are read daily, and postings that fit your target roles and pass your filters join your inbox |
| DISC-10 | Hiring startups in your country from Y Combinator's public list are added to the companies explored, and their boards are found from their websites. Tech companies with open jobs in your country join from [open-jobs-data](https://github.com/ConorsCode/open-jobs-data), a public list that already names their boards |

## What Milestone 4 includes

On the **Jobs** screen and the **Daily digest** section of Preferences.

| Spec ID | What you get |
| --- | --- |
| MATCH-1 | The AI model reads each full job description once (shared by everyone whose inbox has it) into required and nice-to-have skills, years of experience, location, work mode, pay and seniority. The parsed fields show when you open a job |
| MATCH-2 | Every job gets a fit score from 0 to 100: how well the title fits your target roles, times how well its experience fits your band, times how many of its skills you know, led by the core skills the job is about. The reasons are shown and the inbox sorts best match first. A job whose requirements aren't known is marked **Not checked** and scores 50 at most. [How the score works](docs/scoring.md) |
| MATCH-3 | Hard filters from Preferences run first: excluded companies, exclude keywords, locations, work modes and experience band. Ruled-out jobs drop to the bottom with the reason (hidden unless you tick **Show ruled out**) and never reach the digest |
| MATCH-4 | Company size and brand are never looked at |
| NOT-1 | A daily digest at your time, in your timezone: the top new matches at or above your minimum score, with score and reasons. Each job is sent once. Up to 5 jobs with the right title that couldn't be checked are listed separately. Preview it or send a test from Preferences |
| NOT-2 | Delivered by email from your job Gmail to itself, and by your Telegram bot (phone push through the Telegram app) |
| NOT-4 | Email and Telegram can each be turned off |

The AI's free daily limit is spent where it counts: a keyword prefilter scores every job first,
and only the best-scoring jobs that pass the hard filters go to the AI, a few per hourly run.
Until then a job shows as **Not checked**. The digest also lists your applications' status
changes, replies, follow-ups due, interviews in the next two days and emails waiting for review.

Polling is polite: one request per company per day, a descriptive User-Agent, and no logins
anywhere. Jobs are shared between accounts on an instance only as postings; each person's
inbox, alert jobs and statuses are their own.

## What Milestone 5 includes

**Tailor resume** on any job in the Jobs screen, and the **LinkedIn coach** screen.

| Spec ID | What you get |
| --- | --- |
| TAIL-1 | One click builds a resume for the job: the bullets, projects and skills that match the job's terms come first, weaker bullets of older roles and the least relevant projects are left out, and (with an AI model) bullets and the summary are rewritten in the job's words. One AI call, well under a minute |
| TAIL-2 | Every bullet is tied to the fact it came from. A truth check turns down any rewrite that adds a number, a skill or a technology name its facts don't state, and keeps your wording with the reason shown. The server runs the check again on save, so nothing untraceable can be saved |
| TAIL-3 | The master and tailored resumes side by side, with word-level changes highlighted and bullets left out struck through. Switch any rewrite back to your wording. Nothing is saved until you press **Approve and save** |
| TAIL-4 | Keyword gap report: the job's terms on the resume, true but missing (shown in your fact bank, for example in a project left out; tick to add to the skills), and skill gaps (not in your fact bank, so never added) |
| TAIL-5 | Every saved version keeps the exact text it was rendered from and its fact ids, so its PDF is the same every time. Tick **Sent with my application** and that version is kept for good; Milestone 6's tracker links applications to it |
| COACH-1 | Upload LinkedIn's **Save to PDF** file or the data export ZIP. The app never visits LinkedIn |
| COACH-2 | Audit: headline with your current role, top skills and target role; About section length and numbers; missing roles and positions without descriptions; location; top (pinned) skills; education |
| COACH-3 | The skills most asked for in the jobs you saved in the last 30 days (topped up with your best matches when you've saved few), marked on LinkedIn or not, in your fact bank or a skill gap |
| COACH-4 | Copy-paste edits per section, each built from (and naming) your facts. Tick **Done on LinkedIn**; ticks carry over when you upload again or press **Check again** |
| COACH-5 | Where the fact bank, resume and LinkedIn disagree: titles, dates, a missing current position, locations, and LinkedIn skills or positions not in your fact bank (one click adds them, if true) |
| COACH-6 | The daily digest reminds you to re-upload a month after the last audit, or sooner (after a week) when skills your saved jobs keep asking for weren't there last time. At most one reminder a week |

## What Milestone 6 includes

**Apply** and **I applied** on every job, the **Tracker** board and the **Review** queue.

| Spec ID | What you get |
| --- | --- |
| APP-1 | **Apply** opens the original posting in a new tab and marks the job Applying. You submit it yourself, then press **I applied** and pick the tailored resume version you sent |
| TAIL-5 | The version picked is linked to the application and marked sent, so it's kept exactly as sent |
| TRK-1 | A board with Saved, Applying, Applied, Screening, Interview, Offer and Closed (Rejected, Withdrawn, Ghosted). Drag a card, or pick its status. Jobs saved in the inbox show under Saved with an Apply button. **Remove** (or dismissing the job on Jobs, Today or Telegram) takes off a job you haven't applied to; restoring the job brings it back with its notes. Jobs you applied to stay, and leave the Jobs page: from Applied on, the tracker is the only place they show |
| TRK-2 | The hourly inbox read also looks at emails that aren't job alerts: application received, rejection, assessment, interview invite, offer, or a plain reply. Plain-code rules read the usual phrases; the AI model reads the unclear ones that look like hiring mail. Each is linked to an application by company (sender domain, display name, subject, body), then role. Senders become contacts |
| TRK-3 | A clear email about a clearly identified application moves its status on its own (forward only; turn this off in Preferences). Anything unsure, unplaced or backwards (a rejection after an offer) waits in **Review**: accept, pick another application or status, or ignore. The app's own changes can be undone from the timeline |
| TRK-4 | Applied jobs with no reply for your ghosting period (21 days by default) become Ghosted. A later reply brings them back to Applied |
| TRK-5 | Notes, contacts, interview dates and a follow-up date per application, and a timeline of every status change, email and reminder. The follow-up date defaults to 7 days after applying (Preferences); the digest reminds you once when it's due |
| NOT-1 | The daily digest gains a "Your applications" section |
| NOT-3 | An instant Telegram message for interview invites and offers, sent on the hourly run that reads them (Preferences can turn it off) |
| NOT-5 | An instant Telegram message for each strong new match (80 or more by default), with **Save** and **Dismiss** buttons that work in the chat. At most 3 an hour and 10 a day, silent between 22:00 and 08:00. Preferences set the score or turn it off |

The job inbox only sees replies sent to the job Gmail, so apply with that address for tracking
to pick them up. Gmail stays read-only: messages are never marked read or moved.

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
npm run lint && npm test && npm run build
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
    tailor.py         tailored resume: fact selection, AI rewrite, truth check, keyword gap
    linkedin.py       reading a LinkedIn profile PDF or data export
    coach.py          LinkedIn audit, consistency check, saved-job skills, re-upload reminder
    tracking/         application pipeline, email classifier and linking, inbox handling,
                      ghosting, instant alerts, the digest's applications section
    telegram_bot.py   the Save and Dismiss buttons under Telegram job alerts
    jobs.py           scheduled jobs, run via POST /api/jobs/<name> (backup, tick)
    discovery/        ATS adapters, alert email parsers, JD fetch, dedupe, the hourly run,
                      job-search feeds and proactive discovery (feeds.py, explore.py)
    backup.py         database dump and restore, upload to object storage
    libsql_dialect.py SQLAlchemy driver for Turso
    setup_steps.py    the setup checklist content
    routers/          auth, preferences, setup, jobs, profile, discovery, matching, tailor,
                      coach, tracker
  migrations/         Alembic migrations
  tests/
web/
  src/pages/          Login, Jobs, Tailor, Tracker, Review, Setup, Preferences, Profile, Coach
  src/tracker/        the Apply / I applied button
  src/discovery/      the Companies tab (watch list and suggestions)
  src/profile/        fact bank, import and prompt pack pieces of the Profile screen
  src/components/     TagInput, ConnectionCard
  extension/          the browser extension; the build zips it to /employexpress-extension.zip
  functions/api/      Cloudflare Pages Function that forwards /api to Cloud Run
deploy/               cloudrun-deploy.sh, run from Google Cloud Shell
docs/deploy-serverless.md  step-by-step cloud deploy
docker-compose.yml    optional local run: api + web (nginx) on a SQLite file
```

## Roadmap

1. **Foundation**: accounts, Preferences, Setup checklist, connection tests, cloud deploy.
2. **Profile**: resume import, fact bank editor, master resume PDF, Claude prompt pack.
3. **Discovery**: ATS adapters, alert email parsers, dedupe, company watch list.
4. **Matching and digest**: JD parsing, fit score with reasons, jobs inbox, email and Telegram
   digest.
5. **Tailoring and coach**: tailored resume with fact tracing, keyword gap, LinkedIn coach.
6. **Tracking** (this): tracker board, email classifier, review queue, ghosting, instant alerts.

## Ground rules

- Human on submit: no unattended submissions, and no logins to LinkedIn or Naukri.
- Truth only: generated text must trace back to your own facts.
- Your data stays in your own cloud accounts and goes only to the AI provider you choose. No telemetry.
  Prefer providers that don't train on API data; Gemini's free tier does.
