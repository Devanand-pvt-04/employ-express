# Deploy on Oracle Cloud Always Free

EmployExpress runs on one free Oracle Cloud VM: the API, the web UI, a worker for scheduled jobs
and Caddy for HTTPS. The AI work goes to a hosted model (Groq's free plan by default). Nothing
runs on your laptop, and the running cost is $0 within Oracle's and Groq's free limits.

Allow about 45 minutes the first time.

## 1. Create the Oracle account

1. Sign up at <https://www.oracle.com/cloud/free/>. Oracle asks for a card to verify you; Always
   Free resources are not charged.
2. Pick your **home region** carefully, because Always Free compute only runs there. Mumbai or
   Hyderabad are closest for India. If a region later says "Out of host capacity" for Arm VMs,
   retry at another time of day.
3. Recommended: once the account is active, **upgrade to Pay As You Go** (Billing > Upgrade).
   Oracle can reclaim Always Free VMs that stay idle for 7 days (CPU, network and memory all
   under 20%), which a small app like this is. Pay As You Go accounts aren't reclaimed, and you
   still pay nothing while you stay within the Always Free limits. Set a budget alert of $1
   (Billing > Budgets) so any charge is caught early.

## 2. Create the VM

In the console: **Compute > Instances > Create instance**.

| Setting | Value |
| --- | --- |
| Image | Canonical Ubuntu 24.04 |
| Shape | Ampere `VM.Standard.A1.Flex`, 2 OCPU, 12 GB memory (the whole Always Free allowance) |
| Networking | Create a new VCN with a public subnet, assign a public IPv4 address |
| SSH keys | Upload your public key, or let Oracle generate a pair and save the private key |
| Boot volume | Default (about 50 GB) is plenty; the free allowance is 200 GB in total |

If Arm capacity is unavailable, `VM.Standard.E2.1.Micro` (1 GB RAM) also works but builds are
slow; add 2 GB of swap first.

Then open the web ports in the cloud firewall: **Networking > Virtual cloud networks > your VCN >
Security Lists > Default Security List > Add Ingress Rules**, source `0.0.0.0/0`, TCP, destination
ports `80,443`.

## 3. Install EmployExpress

SSH in (`ssh ubuntu@<public-ip>`), then give the VM read access to the private repo with a deploy
key:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
cat ~/.ssh/id_ed25519.pub
```

Add that key on GitHub under the repo's **Settings > Deploy keys** (read-only). Then:

```bash
git clone git@github.com:Devanand-pvt-04/employ-express.git
cd employ-express
bash deploy/oracle-setup.sh            # or: bash deploy/oracle-setup.sh jobs.example.com
```

The script installs Docker, opens ports 80 and 443 in the VM's own firewall (Oracle's Ubuntu
image blocks them by default), writes `.env` with fresh secrets, and sets `EE_DOMAIN` to
`<your-ip>.sslip.io`, a free hostname that points at your IP so Caddy can get a real HTTPS
certificate. Use your own domain or a free DuckDNS name instead if you prefer.

Optional, in `.env`:

- `EE_LLM_API_KEY`: a Groq key shared by everyone on this instance (get one at
  <https://console.groq.com/keys>). Without it, each user enters their own on the Setup screen.
- `EE_BACKUP_S3_*`: off-VM backups, see step 5.

Start it:

```bash
sudo docker compose up -d --build
```

Open `https://<EE_DOMAIN>`, create your account and follow the **Setup** screen. Once you and
your friends have accounts, set `EE_ALLOW_SIGNUP=false` in `.env` and run
`sudo docker compose up -d`.

## 4. Day-to-day

```bash
cd ~/employ-express
git pull && sudo docker compose up -d --build   # update; migrations run on start
sudo docker compose logs -f api worker          # logs
sudo docker compose ps                          # status
```

## 5. Backups

The worker snapshots the database every night at `EE_BACKUP_HOUR` (03:00 in `EE_TIMEZONE` by
default) into `data/backups/`, keeping the newest `EE_BACKUP_KEEP`. Run one now with
`sudo docker compose exec worker python -m app.backup`.

To also copy them off the VM to Oracle Object Storage (20 GB free):

1. **Storage > Buckets > Create bucket**, e.g. `employexpress-backups` (Standard tier, private).
2. **Profile > My profile > Customer secret keys > Generate secret key**. Save the access key and
   secret.
3. Find your namespace under **Profile > Tenancy**.
4. In `.env`:

   ```
   EE_BACKUP_S3_ENDPOINT=https://<namespace>.compat.objectstorage.<region>.oraclecloud.com
   EE_BACKUP_S3_REGION=<region, e.g. ap-mumbai-1>
   EE_BACKUP_S3_BUCKET=employexpress-backups
   EE_BACKUP_S3_ACCESS_KEY=...
   EE_BACKUP_S3_SECRET_KEY=...
   ```

5. `sudo docker compose up -d`, then run a backup by hand to check it uploads.

Add a lifecycle rule on the bucket to delete objects older than 30 days so it never fills up.

To restore: stop the app, `gunzip` a snapshot over `data/employexpress.db`, start the app.

## 6. Also keep safe

Copy `.env` somewhere private (a password manager). Without `EE_ENCRYPTION_KEY`, stored app
passwords and bot tokens can't be decrypted after a rebuild.
