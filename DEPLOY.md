# Deploying Shipping Hub on Railway

PersonalWebsite is static (GitHub Pages). **Shipping Hub (`FullStackHub/`)** is a
full-stack app (Next.js SSR + Express API + PostgreSQL + two Python services). It
deploys to **[Railway](https://railway.app)** as **one service**: the root
[`Dockerfile`](./Dockerfile) builds and runs all four processes in a single
container — the Next.js **web** is the only public process (on Railway's `$PORT`),
and the API + the two Python services run on fixed `localhost` ports inside the
container. PostgreSQL is Railway's managed database.

```
        ┌──────── one Railway service (the root Dockerfile) ────────┐
Internet ─▶ web :$PORT (public)
        │      └─ http://127.0.0.1:4000 ─▶ api                       │
        │                                   ├─▶ 127.0.0.1:8001 pricing
        │                                   └─▶ 127.0.0.1:8002 labels │
        └───────────────────────────────────────────────────────────┘
                                  └─▶ Postgres (managed · DATABASE_URL)
```

## 0. Prerequisites
- A Railway account connected to your GitHub.
- This repo on GitHub.

## 1. Create the project + database
1. Railway → **New Project → Deploy from GitHub repo** → pick this repo. Railway
   auto-detects the root **`Dockerfile`** and **`railway.json`** beside it — no root
   directory or Dockerfile path to set. The config pins the Dockerfile builder,
   no-sleep, restart-on-failure, the SFO region, and **watch paths** so only
   changes under `FullStackHub/**` (or the Dockerfile/start script) trigger a redeploy.
2. **New → Database → Add PostgreSQL.**

## 2. Environment variables
On the **app** service (not the database) → **Variables**, add just two:
```
DATABASE_URL       = ${{Postgres.DATABASE_URL}}
JWT_ACCESS_SECRET  = <a long random string, at least 32 characters>
```

> **The API does not read `JWT_REFRESH_SECRET`.** Refresh tokens are opaque random strings that
> the API stores as SHA-256 hashes, so they need no key. A deployment that still has the variable
> starts normally (the API ignores variables it does not read). **Keep it** as long as you may roll
> back to an earlier release that reads it: those releases refuse to start without it (at least 32
> characters), so a rollback would never take traffic. Delete it from the service's **Variables**
> once no rollback that far back can be needed.

> **Get `DATABASE_URL` right — this is the #1 deploy gotcha.** `${{Postgres.…}}`
> only resolves if `Postgres` is the **exact** name of your database service; if
> yours is called `PostgreSQL` (or anything else) a hand-typed reference resolves
> to an **empty string** and the API crash-loops. So don't type it by hand:
> click **New Variable**, name it `DATABASE_URL`, and in the value field type
> `${{` — Railway pops a **dropdown**; pick your Postgres service → `DATABASE_URL`.
> After saving, the variable should show a resolved `postgresql://…` value, not
> the literal `${{…}}` text. (If it's empty, the boot log says exactly this.)

That's all — the internal URLs (web→api, api→pricing/labels) are hard-wired to
loopback (`127.0.0.1`) inside the image, and the Dockerfile sets `API_HOST=127.0.0.1`, so the API
listens on loopback only, like the Python services: nothing outside the container, Railway's
private network included, reaches it except through the web. (Optional: `PUBLIC_WEB_URL` /
`CORS_ORIGINS` = your public domain, used for tracking links / CORS.) Generate the secret with e.g.
`openssl rand -hex 32` (64 characters): the API refuses to start with a secret shorter than 32
characters, and its boot log names the variable.

## 3. One port, one domain
The container exposes the web on port **8080**. Service → Settings →
**Networking → Generate Domain** (if it asks for the port, enter **8080**).
**That domain is your public URL.** 🎉

## 4. Deploy, migrate, seed
- Railway builds the image and starts it. The container **runs `prisma migrate
  deploy` on boot**, so the schema is created automatically.
- **Health check:** `railway.json` makes Railway wait for `GET /api/health` to answer `200`
  — the web server and the API behind it both up — before a new deployment takes traffic
  (up to 300 s). A release that cannot start (a missing variable, a short JWT secret, a failed
  migration) never replaces the running one; its deploy log says why.
- Load the demo data (22 customers, 60 shipments, wallet activity) once from your
  machine, using the database's **public** URL (Railway → your Postgres →
  Variables → `DATABASE_PUBLIC_URL`):
  ```bash
  cd FullStackHub && pnpm install
  DATABASE_URL="<paste DATABASE_PUBLIC_URL>" JWT_ACCESS_SECRET="$(openssl rand -hex 32)" \
    pnpm --filter @shipping-hub/api db:seed
  ```

## Verify
This project is deployed live at **<https://shipping-hub.up.railway.app/>**. On your own
domain:
- `https://<your-domain>/en/tracking/PTY-2026-001001-0` → the SSR tracking page
- Sign in with a demo account (`ana@example.com` / `Password123!`) and open the wallet.

## Monitoring & incidents
The live app is watched by the **Uptime patrol** workflow
([`.github/workflows/uptime-patrol.yml`](./.github/workflows/uptime-patrol.yml)): scheduled every 30
minutes (GitHub starts schedules best-effort, often hours late), and on demand from the Actions tab (Uptime patrol → **Run workflow**). It checks out one commit (`fetch-depth: 1`) only to run
[`.github/scripts/uptime-probe.sh`](./.github/scripts/uptime-probe.sh) — the probe logic, runnable
locally with `BASE_URL=https://shipping-hub.up.railway.app .github/scripts/uptime-probe.sh` — needs
no repository secrets, and only probes `https://shipping-hub.up.railway.app`:

| Probe | Expected |
| --- | --- |
| `/en` | 200 — the landing page renders |
| `/en/tracking/PTY-2026-001001-0` | 200 **and** the body contains `PTY-2026-001001-0` — SSR plus a real database read of the seeded demo shipment |
| `/es/quote` | 200 — the Spanish quote page |
| `/sitemap.xml` | 200 — the generated sitemap |

Each probe is a `curl` with two retries. The results (endpoint · status · time · result) go to
the run's step summary, and the run fails when any probe fails, so the README badge turns red.

**Incident issue lifecycle.** When a probe fails, the workflow opens
`🚨 Production incident: Shipping Hub is unhealthy` (label `incident`) with the probe table,
the run link and what a human should check. Every further failing run adds one comment with
the new table — never a second issue. The next healthy run (every probe passed) comments
`Recovered — all probes green at <UTC time>` with the run link and closes the issue as completed.

**Unobserved runs.** Railway's edge (server `railway-hikari`) may answer automated clients with
its bot protection instead of the app: HTTP 429, or an HTTP 200 "Checking your browser…" page.
The probe reports such answers as `🛡️ challenged`; when no probe failed and at least one was
challenged, the run ends as **Unobserved** (`healthy=unknown`): the job ends green with a warning annotation and an
explanation in its summary, no incident is opened, updated or closed, and the badge turns red only
on a confirmed failure. Open
the app in a browser to see its real state, and decide in Railway's service settings whether
automated monitors should be allowed through.

**What a human does.**

1. Railway → the app service → **Deployments** → read the latest deploy log. If the boot log
   says `FATAL: DATABASE_URL is empty`, fix the variable as described in section 2 (pick the
   Postgres service from the `${{` dropdown; never type the reference by hand) and redeploy.
2. Otherwise **Restart** the latest deployment (or redeploy) and watch the log until the web
   answers on `/en`. The container already restarts itself when a process exits
   (`restartPolicyType: ON_FAILURE` in `railway.json`), so a persistent incident usually means
   configuration or the database.
3. If the database is the problem, open the Postgres service in Railway and check its status.
4. Nothing to do on GitHub: the issue closes itself on the next healthy run.

The **SRE patrol** shift (every 6 hours) reads these results: when the cause is in the
repository (the workflow, a URL, `start.sh`, `Dockerfile`) it opens a fix PR; when it is the
hosting it comments the diagnosis and the human action once on the incident issue. The whole
loop is described in [`OPERATIONS.md`](./OPERATIONS.md) → Incident flow.

## Notes
- **One container, several processes:** the web, API and Python services run
  together (the web is the public entrypoint, the rest stay on `localhost`). It's a
  pragmatic packaging at this scale — the code is still four separate apps. If
  any process exits, the container restarts. Every process runs as the image's unprivileged
  `node` user, never root. The build context leaves out every `.env` and `.env.*` file
  (`.dockerignore`), the committed `.env.example` and `.env.test` too (no build step reads them), so
  a local `docker build` never bakes a secret into the image; Railway builds from git, where the
  local ones are ignored anyway.
- **Rate limits per visitor:** the web reaches the API over `localhost` (Railway publishes only
  the web's port), so the web forwards each visitor's address and the API trusts it from loopback only. The address is
  the public one Railway's edge puts in `X-Real-IP` (Railway docs: Networking → Public Networking →
  Specs & Limits → Request Headers); `X-Forwarded-For` is not read. Tracking and quotes are limited
  per visitor; every 15 minutes a visitor gets 10 failed logins per account and 30 in all, 10
  registrations, 60 session refreshes and 60 sign-outs (a signed-in browser refreshes about once
  every 15 minutes). Every limit counts per visitor address, so nobody can lock anyone else out of
  an account (the public demo accounts included). Visitors who share one public address (an office
  network, a mobile carrier's NAT) share its budget too: past 60 refreshes in 15 minutes from that
  address, the next visitor whose access token expires is sent to the login page (a `429` is not
  a lost session: the expiring access cookie goes, the refresh cookie stays, and the next visit
  tries again) and signing in again works, because login counts only failures. Past 60 sign-outs
  the browser's cookies are still deleted, but the API does not revoke that refresh token, which
  then lapses on its own (`REFRESH_TOKEN_TTL_DAYS`). The limits live in memory: a restart clears
  them. To check after a deploy:
  the 11th wrong password in a row for one account answers "Too many attempts", and the right
  password still signs in from another network (a phone on mobile data).
- **Passwords:** scrypt hashes, written as a PHC string, `$scrypt$ln=15,r=8,p=3$<salt>$<key>`
  (a 16-byte salt and a 64-byte key in base64 without padding): N=2^15, r=8, p=3, so a derivation
  holds 32 MiB and does 6 times the work of Node's default cost. Accounts still holding the older
  `scrypt$<salt>$<key>` (Node's default cost, which releases wrote before PHC strings) keep
  signing in, and their next successful sign-in stores a new hash at the new cost. Every login runs
  the same two derivations at once, one at the older cost and then one at the new, whatever the
  email and its stored hash. So the response time tells neither whether an email is registered nor
  whether its account still holds an older hash, even on a busy server. A login spends about
  0.28 s of CPU on scrypt and a registration about 0.24 s (0.04 s at the older cost). A login
  answers in about 0.25 s while two cores are free. Node's thread pool runs four derivations at
  once, about 128 MiB of scrypt buffers. The allocator keeps up to about 100 MiB of them afterwards
  (glibc's per-thread heaps hold the 16 MiB buffers; with one derivation per login at the older
  cost, the API would keep about 50 MiB the same way). So a burst of logins can take the API about
  230 MiB above its idle size. Login limits count only failures, so a visitor who keeps signing in
  to their own accounts keeps those threads busy, and every other login waits.
  Measured: about 0.7 s with nine sign-ins in flight and about 2.3 s with thirty (one address can
  keep up to ten in flight on one account, thirty in all).
  Rolling back is safe as far as the last release that wrote the older format: it already reads
  these hashes (there, the accounts written or re-hashed since answer a wrong password more slowly
  than an unknown email). Never roll back past it: earlier releases refuse PHC strings (no account
  opens, but those accounts cannot sign in until a release that reads them is back).
- **Local dev:** `docker compose up -d` (Postgres + the Python
  services) and `pnpm dev` (web + api) — see `FullStackHub/README.md`. An `apps/api/.env` copied
  from an older `.env.example` still holds its 27-character example `JWT_ACCESS_SECRET`, which the
  API refuses (it needs 32 or more): copy that line from `.env.example` again (SecureGate's
  `run-local-stack.ps1` replaces the old example value itself). A
  `JWT_REFRESH_SECRET` line left in it is ignored.
- **Sessions:** the web's session cookies live exactly as long as their tokens: the API sends both
  lifetimes with every token pair (`expiresIn`, and `refreshExpiresIn` from
  `REFRESH_TOKEN_TTL_DAYS`, 7 days by default). A refresh token is single use, and the tokens one
  sign-in produces by rotation form a family. A token presented again more than 30 seconds after it
  was used or revoked is taken for a stolen copy: the live refresh token of its family is revoked, so
  that sign-in ends; the user's other sign-ins, and other visitors of a shared demo account, are not
  touched. Access tokens already issued stay valid until they expire (`ACCESS_TOKEN_TTL`, 15 minutes
  by default). The API log says `reuse of a revoked refresh token of user <id>`. A refresh token that
  can never work again (unknown, expired, or replayed past those 30 seconds) gets
  `401 SESSION_ENDED`, and the web then deletes the session cookies, so a browser stops sending it.
  The web shares one refresh among the requests one browser sends at once (two tabs included), and
  hands the new pair only to requests from the same address and `User-Agent`. Any other use of the
  old token within the 30 seconds (a copy sent from another address or `User-Agent`, or a request
  the other container serves during a deploy) reaches the API and gets a plain
  `401 INVALID_TOKEN`: nothing else is revoked, and the web keeps that browser's refresh cookie.
  The token family is a database column: the migration `20261111120000_refresh_token_families`
  runs on deploy (`pnpm db:deploy` in `start.sh`), and each token issued before it is a
  family of its own. The column gets a database default in the same transaction, so a release from
  before the families keeps signing people in while a newer one boots, and again after a **rollback**
  (Railway's redeploy of an earlier deployment, or a revert): migrations are never reverted, and
  nothing in the database needs undoing by hand. A release from before the families also needs
  `JWT_REFRESH_SECRET` in the service's Variables (see above). Each refresh such a release
  makes starts a family of its own, so a token from before such a refresh, replayed later, ends
  nothing (the log says `revoked the 0 live refresh token(s)`); detection covers that sign-in again
  from its next refresh on this release.
- Railway is usage-based (a small trial credit, then pay-as-you-go); nothing sleeps.
- **Notifications** (`RESEND_API_KEY`, `WEBHOOK_URL`, …) are optional — see
  `FullStackHub/apps/api/.env.example`.
