# Deploy serverless: Cloud Run + Turso + Cloudflare Pages

EmployExpress runs on three free services, with no server of your own to look after:

| Piece | Service | Free allowance (December 2026) |
| --- | --- | --- |
| API (FastAPI) | Google Cloud Run, Mumbai (`asia-south1`) | 2M requests, 180K vCPU-seconds, 360K GiB-seconds a month |
| Scheduled jobs | Google Cloud Scheduler, calling the API | 3 jobs per billing account |
| Database | Turso (hosted SQLite) | 5 GB, 500M row reads and 10M row writes a month, 1 day point-in-time restore |
| Web UI | Cloudflare Pages | Unlimited static requests; 100K API proxy requests a day |
| Nightly backups | Cloudflare R2 | 10 GB |
| AI model | Groq free plan (unchanged) | About 1,000 requests and 200K tokens a day per model |

The API scales to zero when nobody is using it, so the first request after a quiet spell takes a
few seconds (a "cold start"). Everything you need to run is done in the browser, including the
deploy, which uses Google Cloud Shell. Allow about 40 minutes the first time.

How a request flows: your browser opens `https://<name>.pages.dev`. Cloudflare serves the UI and
forwards every `/api/...` call to Cloud Run (`web/functions/api/[[path]].ts`), so the UI and API
share one address and the login cookie just works. Cloud Run talks to Turso over HTTPS.

## 1. Create the Turso database

1. Sign up at <https://turso.tech> (GitHub sign-in works) and stay on the **Free** plan.
2. **Create database**, name it `employexpress`, and pick the location closest to India (Mumbai,
   `aws-ap-south-1`, if it's offered).
3. Open the database and copy its **URL** (`libsql://employexpress-<you>.<region>.turso.io`).
4. **Create token** with read and write access and no expiry. Copy it; it's shown once.

Keep both for step 3. The app creates its own tables the first time it starts.

## 2. Create the Google Cloud project

1. Go to <https://console.cloud.google.com>, sign in, and create a project such as
   `employexpress`.
2. Cloud Run needs a billing account even on the free tier: **Billing > Link a billing account**
   and add a card. You aren't charged while you stay within the free allowances above, which
   this app does by a wide margin with up to four users.
3. Set a safety net: **Billing > Budgets & alerts > Create budget**, amount ₹100, with email alerts
   at 50% and 100%.

## 3. Deploy the API from Cloud Shell

Open Cloud Shell (the `>_` button at the top right of the console) and run:

```bash
gcloud config set project <your-project-id>
git clone https://github.com/Devanand-pvt-04/employ-express.git
cd employ-express
bash deploy/cloudrun-deploy.sh
```

The repo is private, so `git clone` asks for your GitHub username and a password: use a
[fine-grained personal access token](https://github.com/settings/personal-access-tokens/new)
with read-only **Contents** access to this repo.

The first run asks for the Turso URL and token (and, optionally, a Groq key to share with
everyone), then:

- writes `.env.cloud` with fresh `EE_SESSION_SECRET`, `EE_ENCRYPTION_KEY` and `EE_CRON_SECRET`,
- gives the project's build service account the **Cloud Run Builder** role, which new Google
  Cloud projects don't grant by default (without it the build fails with `PERMISSION_DENIED ...
  default service account is missing required IAM permissions`),
- builds the backend container and deploys it to Cloud Run as `employexpress-api` (at most one
  instance, 512 MB, scales to zero),
- keeps only the two newest container images so storage stays free,
- creates the `employexpress-backup` Cloud Scheduler job for 03:00 IST every night.

It prints the API's address, like `https://employexpress-api-xxxxx-el.a.run.app`. Open
`<that address>/api/health` and you should see `{"status":"ok"}`.

**Copy `.env.cloud` into your password manager now** (`cat .env.cloud`). Without
`EE_ENCRYPTION_KEY`, stored app passwords, bot tokens and API keys can't be decrypted.

## 4. Put the web UI on Cloudflare Pages

1. Sign up at <https://dash.cloudflare.com> (free plan).
2. **Workers & Pages > Create > Pages > Connect to Git**, authorise GitHub for the
   `employ-express` repo, and pick it.
3. Build settings:

   | Setting | Value |
   | --- | --- |
   | Production branch | `main` |
   | Framework preset | None |
   | Build command | `npm run build` |
   | Build output directory | `dist` |
   | Root directory | `web` |

4. Under **Environment variables**, add `API_ORIGIN` = the Cloud Run address from step 3 (no
   trailing slash) and `NODE_VERSION` = `22`.
5. **Save and Deploy**. When it finishes, open `https://<project>.pages.dev`, create your account
   and follow the **Setup** screen.

Every push to `main` redeploys the UI automatically. If you change `API_ORIGIN` later, redeploy
from the Pages dashboard so the change takes effect.

Once you and your friends have accounts, set `EE_ALLOW_SIGNUP=false` in `.env.cloud` and rerun
`bash deploy/cloudrun-deploy.sh`.

## 5. Nightly backups to Cloudflare R2

Turso's free plan only keeps one day of point-in-time restore, so the nightly job also uploads a
full dump of the database to R2.

1. In Cloudflare: **R2 Object Storage > Create bucket**, name `employexpress-backups`. Cloudflare
   may ask for a card to turn R2 on; the free 10 GB isn't charged.
2. **R2 > Manage API tokens > Create API token** with **Object Read & Write** on that bucket.
   Note the access key ID, secret access key, and the S3 endpoint
   (`https://<account-id>.r2.cloudflarestorage.com`).
3. On the bucket: **Settings > Object lifecycle rules > Add rule**, delete objects after 30 days.
4. Fill in `.env.cloud` in Cloud Shell:

   ```
   EE_BACKUP_S3_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
   EE_BACKUP_S3_REGION=auto
   EE_BACKUP_S3_BUCKET=employexpress-backups
   EE_BACKUP_S3_ACCESS_KEY=...
   EE_BACKUP_S3_SECRET_KEY=...
   ```

5. Rerun `bash deploy/cloudrun-deploy.sh`, then test it: **Cloud Scheduler >
   employexpress-backup > Force run**. A file appears under `backups/` in the bucket.

Until storage is set up, the nightly job runs and reports `skipped`.

### Restoring a backup

Restores go into an empty database, never over a live one:

1. In Turso, create a new database and token.
2. In Cloud Shell, from the repo:

   ```bash
   cd backend && pip install -q . && cd ..
   export EE_DATABASE_URL=libsql://<new-db-url> EE_DATABASE_AUTH_TOKEN=<new-token>
   (cd backend && alembic upgrade head && python -m app.backup restore ../employexpress-<stamp>.json.gz)
   ```

3. Point `EE_DATABASE_URL` and `EE_DATABASE_AUTH_TOKEN` in `.env.cloud` at the new database and
   rerun the deploy script.

For a mistake made in the last 24 hours, Turso's own point-in-time restore (on the database's
page) is quicker.

## 6. Day-to-day

- **Update:** in Cloud Shell, `cd employ-express && git pull && bash deploy/cloudrun-deploy.sh`.
  The UI updates by itself on every push to `main`. Database migrations run when the API starts.
- **Logs:** Cloud Run > `employexpress-api` > Logs.
- **Job history:** Cloud Scheduler shows each run's result.
- **Usage:** Cloud Run's Metrics tab, Turso's Usage page and the Cloudflare dashboard. All three
  sit far below their free limits for a handful of users.
