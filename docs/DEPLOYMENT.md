# Deployment runbook

How Ethara Inventory runs in production, why it is built that way, and the exact
steps to deploy it from scratch. Read the decisions once, then follow the steps.

## 1. Architecture

```
 Recruiter's browser
        │  HTTPS
        ▼
 ┌─────────────────┐   VITE_API_URL    ┌────────────────────────────┐
 │ Vercel (static) │ ────────────────▶ │ Render web service (free)  │
 │ React SPA       │   REST /api/v1    │ Docker: FastAPI + uvicorn  │
 └─────────────────┘                   │ kept awake by uptime pings │
                                       └─────────────┬──────────────┘
                                                     │ psycopg2, TLS
                                                     ▼
                                       ┌────────────────────────────┐
                                       │ Neon Postgres 16 (pooled)  │
                                       │ region: Singapore          │
                                       └────────────────────────────┘

 GitHub Actions: CI (tests, migrations, container smoke test) · keep-warm ping
 every 10 min + UptimeRobot · deep check twice a day · weekly demo-data reset.
```

**Production environment**

| | URL |
|---|---|
| Frontend | https://ethara-inventory-system-six.vercel.app |
| API | https://ethara-inventory-api-wi5a.onrender.com (Swagger: `/api/docs`) |

## 2. Decisions and the reasoning behind them

| Decision | Choice | Why | Rejected |
|---|---|---|---|
| Backend host | **Render** free web service, Docker | No card needed. One service running 24/7 uses 744 of the 750 free hours a month, and pings keep it from sleeping. The repo already ships a hardened Dockerfile. Its old problem (the free Postgres expiring after 30 days) is gone because the database moved to Neon. | Northflank (sign-ups disabled, card required). Fly.io (needs a card). Cloud Run (card). Koyeb (card, sleeps after 1 h). Cloudflare Workers (not a fit for SQLAlchemy + psycopg2). |
| Database | **Neon** Postgres, Singapore | Free tier never expires. It scales to zero when idle and wakes in about a second. Plain Postgres, so nothing is locked to a vendor. Singapore is the nearest region to India. | Supabase (free projects pause after 7 days idle). Render Postgres (expires). |
| Frontend | **Vercel** | Static SPA on a CDN, no sleeping. | none |
| Connections | App uses Neon's **pooled** host; Alembic uses the **direct** host (`DIRECT_DATABASE_URL`) | Poolers are for application traffic; DDL belongs on a direct connection. | One URL for everything |
| Migrations | Run on container start (`RUN_MIGRATIONS=true`) | Right for a single instance: deploy and schema stay in step. | See "Scaling out" for the multi-replica rule |
| Concurrency | Row locks (`SELECT … FOR UPDATE`) taken in ascending id order, order row locked before cancel/delete | Prevents overselling, double stock restore and deadlocks. Proven by tests against real Postgres in CI. | Optimistic retries |
| Public writes | No login; **per-IP write rate limit** + weekly data reset | A public demo needs frictionless clicking. The limiter bounds abuse; the reset heals the data. Authentication is a documented next step. | JWT/RBAC now (out of scope for the demo) |
| Config safety | App refuses to start in production with localhost CORS or placeholder DB credentials | A misconfigured deploy fails loudly instead of serving broken CORS. | Silent defaults |
| Probes and pings | Platform health check and keep-warm pings use `/api/health/live` (no DB). `/api/health/ready` (checks DB) is only for deep checks. | Pinging the database every few minutes would keep Neon awake 24/7 and exhaust its free compute hours. A DB blip also must not restart the container. | One probe for everything |
| Cold starts | Frontend retries failed **GET** requests with backoff (3/6/10/15 s) and shows a "waking up" banner; writes are never retried | A sleeping free-tier backend takes about a minute to wake. Retrying idempotent reads turns that into a slow first load instead of an error page. Replaying a POST could create duplicate orders. | Longer timeout only; retrying everything |
| Keep-alive budget | Two pingers (UptimeRobot every 5 min, GitHub Actions every 10 min) on `/api/health/live` only | Independent pingers survive one of them failing. Avoiding the database lets Neon scale to zero and stay inside its free compute hours. | One pinger; pinging `/ready` |
| Verification | One script, `backend/scripts/smoke_live.py`, used by CI (against the container), by the twice-daily check (against production) and by hand | The same checks gate a release and monitor production, so they cannot drift apart. | Ad-hoc curl commands |

## 3. Deploy step by step

Accounts needed: GitHub, Neon, Render, Vercel, UptimeRobot (all free, no card). Placeholders look like `<THIS>`.

### Step 1: Create the database (Neon)

1. Create a project. Region **AWS Asia Pacific (Singapore)**, Postgres 16.
2. Open **Connect**. Copy two connection strings, both with `sslmode=require`:
   - **Direct** (pooling toggle off) → `<DIRECT_URL>`
   - **Pooled** (pooling toggle on, host contains `-pooler`) → `<POOLED_URL>`
3. Store them in a password manager. Never commit them.

### Step 2: Create the schema and demo data (from your laptop, once)

```bash
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export DATABASE_URL='<DIRECT_URL>'                     # PowerShell: $env:DATABASE_URL='<DIRECT_URL>'
alembic upgrade head
python -m scripts.seed
```

Expected last line: `Seeded 24 products (7 low stock), 12 customers, 34 orders.`

### Step 3: Deploy the API (Render)

Render's free web service is the backend host. Use **one** free web service in the workspace: all free services share 750 hours a month, and one service running 24/7 already uses 744. Suspend or delete any other free Render services first, or Render suspends them all when the hours run out.

1. Open the existing API service (or **New → Web Service** from this repo). Language/runtime **Docker**.
2. Dockerfile path `backend/Dockerfile`, Docker build context directory `backend`. Instance type **Free**. Region: the closest to Singapore that is offered.
3. **Health Check Path:** `/api/health/live`. Do not use `/ready`; that queries the database on every check and keeps Neon awake.
4. Environment variables (mark the two URLs as secrets):

   | Variable | Value |
   |---|---|
   | `ENVIRONMENT` | `production` |
   | `DATABASE_URL` | `<POOLED_URL>` |
   | `DIRECT_DATABASE_URL` | `<DIRECT_URL>` |
   | `FRONTEND_URL` | your Vercel URL, e.g. `https://ethara-inventory-system-six.vercel.app` |
   | `WRITE_RATE_LIMIT_PER_MINUTE` | `60` |
   | `RUN_MIGRATIONS` | `true` |
   | `LOG_LEVEL` | `INFO` |

   Render injects `PORT` itself; the container entrypoint already listens on it.
5. Delete any old Render Postgres attached to the service (it expired anyway), then **Manual Deploy → Deploy latest commit**. Copy the public URL → `<API_URL>`.

If the service crashes at start, read its logs first. An `Unsafe production configuration`
message means `FRONTEND_URL` or `DATABASE_URL` is wrong. This is the guard doing its job.

### Step 3b: Keep it awake (two independent pingers)

A free Render service sleeps after 15 minutes without traffic and takes about a minute to wake.

1. **UptimeRobot** (free, no card): add an HTTP(s) monitor on `<API_URL>/api/health/live`, interval 5 minutes, with email alerts.
2. **GitHub Actions:** the `Uptime check` workflow pings the same URL every 10 minutes. Set the repository variables in Step 5.

If both pingers fail, the first visit is slow (about a minute) but it still works.

### Step 4: Point the frontend at the API (Vercel)

1. Project **Settings → Environment Variables**: `VITE_API_URL` = `<API_URL>/api/v1` (Production).
2. Redeploy the frontend. The value is baked in at build time, so a redeploy is required.
3. `frontend/vercel.json` already adds the SPA rewrite, so refreshing `/orders/12` works.

### Step 5: Turn on monitoring and the weekly reset (GitHub)

Repository **Settings → Secrets and variables → Actions**:

- Variables: `API_URL` = `<API_URL>`, `FRONTEND_URL` = your Vercel URL.
- Secret: `DATABASE_URL_DIRECT` = `<DIRECT_URL>`.

Then open **Actions → Uptime check → Run workflow** once to prove it is green.
A failing deep check emails you, so you hear about an outage before a recruiter does.

### Step 6: Verify (all must pass)

```bash
python backend/scripts/smoke_live.py \
  --api https://ethara-inventory-api-wi5a.onrender.com \
  --frontend https://ethara-inventory-system-six.vercel.app
```

It waits up to two minutes for a sleeping API to wake, then checks health, database
connectivity, demo data, the 404 response shape, CORS for the frontend origin (and
that other origins are refused), the frontend, SPA deep links and security headers.
Exit code 0 means everything required passed; warnings are listed but do not fail.

Then in the browser: the dashboard loads with data; create an order and watch the
product's stock drop; cancel it and watch the stock return; refresh a deep link such
as `/orders/1`; open `<API_URL>/api/docs`.

### Step 7: Before you send the link to a recruiter

1. Run **Actions → Uptime check → Run workflow** and confirm it is green.
2. Open the frontend once in a private window.
3. Optional: **Actions → Reset demo data** if the data looks messy (deletes all data and reseeds).

## 4. Operations

- **Deploy:** push to `main`. CI must pass first; Render and Vercel build from Git.
- **Roll back:** redeploy a previous successful deploy from the Render or Vercel dashboard. Migrations here are additive; if you ship a destructive one, plan a manual downgrade.
- **Rotate the DB password:** reset it in Neon, update `DATABASE_URL` and `DIRECT_DATABASE_URL` in Render and `DATABASE_URL_DIRECT` in GitHub, redeploy.
- **Logs:** structured JSON with a request id (`X-Request-ID` response header), visible in the Render log view.
- **Reset data:** Actions → **Reset demo data** (also runs weekly, Sunday 22:00 UTC).
- **Cold start:** if the API slept, the first request takes about a minute. The UI shows a banner and retries reads automatically; run `smoke_live.py` to wake it before a demo.
- **Neon wake-up:** after 5 idle minutes the first query takes about a second longer. `pool_pre_ping` and a 15 s connect timeout absorb it.

### When something is wrong

| Symptom | Likely cause | Action |
|---|---|---|
| Site shows the "waking up" banner for more than 2 minutes | API did not wake, or crashed at start | Render logs. `Unsafe production configuration` means `FRONTEND_URL` or `DATABASE_URL` is wrong. |
| Browser console shows a CORS error but the API is up | `FRONTEND_URL` on Render does not match the Vercel origin | Fix it (scheme and host, no trailing slash) and redeploy. `smoke_live.py` flags this. |
| `/api/health/ready` fails, `/live` passes | Neon unreachable or credentials rotated | Neon console; check `DATABASE_URL` in Render. |
| API suspended by Render | Monthly free hours or bandwidth exhausted, or another free service shares the workspace | Remove other free services from the workspace; wait for the new month. |
| Writes return 429 | The per-IP write limit | Wait a minute, or raise `WRITE_RATE_LIMIT_PER_MINUTE`. |
| Uptime emails stop arriving | GitHub disabled the schedule after 60 days without repository activity | Push a commit or run the workflow once. |

### Repository and CI practice

- **Scheduled workflows run only from the default branch.** Until a change to `uptime.yml` or `demo-reseed.yml` is merged into `main`, the old version keeps running.
- Merge through pull requests only, with the CI checks required. In GitHub: Settings → Branches → add a rule for `main` (require a pull request and passing status checks).
- Delete a branch once its pull request is merged, and start the next change on a fresh branch.
- Secrets live in Render, Vercel and GitHub settings only. `.env` files are git-ignored; the `.env.example` files hold placeholders.

### Scaling out

Everything above assumes **one instance**. With more than one replica:

1. Set `RUN_MIGRATIONS=false` and run `alembic upgrade head` once per release from CI.
2. Move the write rate limiter's counters to Redis (it is in-memory per instance).

## 5. Fallback: same image on another host

The Docker image is host-independent. If Render's free tier changes, or you add a card, deploy `backend/` to
Fly.io, Google Cloud Run or any Docker host (same environment variables, port from `$PORT`) and only
update `API_URL` / `VITE_API_URL` and `FRONTEND_URL`. Nothing else changes.

## 6. Known limitations

- **No authentication.** Anyone with the URL can read and write. This is deliberate for a public demo, and it is mitigated, not solved, by the rate limit and weekly reset. JWT and role-based access are the next feature.
- **In-memory rate limiter**, correct for one instance only (see Scaling out).
- **Writes are not retried on a cold start.** A POST that fails while the API is waking shows an error and the user retries; automatic replay could create duplicates. Reads retry automatically.
- **Render free tier:** the filesystem is ephemeral (the app writes nothing to disk), Render may restart free services at any time, and if the monthly hours or bandwidth run out all free services in the workspace are suspended until the next month.
- **Neon free tier:** it has a monthly compute-hour allowance, which is why keep-warm pings avoid the database.
- **Free-tier limits change.** Re-check Render's and Neon's current free limits before relying on them for anything beyond a portfolio demo.
