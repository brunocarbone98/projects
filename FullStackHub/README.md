# Shipping Hub

International parcel shipping & tracking platform (UPS/FedEx style) with a bilingual
(es/en) public site. Anyone can track a package with its tracking number — no account
required — while registered users create shipments, pay for labels from a wallet, and
operations staff advance shipment states that feed the public timeline.

> Conventions in [`CLAUDE.md`](./CLAUDE.md).
> **Every phase under [Features by phase](#features-by-phase) is implemented.**

**▶ Live app:** <https://shipping-hub.up.railway.app/>

> **QA / testing:** an automated end-to-end QA & security suite for this platform lives in
> [`../SecureGate`](../SecureGate) (Java · Karate · Serenity Screenplay · Selenium · Cucumber). _(Karate API + Serenity/Screenplay UI, 34 scenarios in CI.)_

## Architecture

```mermaid
flowchart LR
    subgraph Clients
      V["Public visitor"]
      U["Customer / Staff"]
    end

    subgraph Web["apps/web — Next.js 16"]
      PUB["Public SSR site<br/>(tracking, quoter, coverage, FAQ)"]
      APP["Dashboards<br/>(httpOnly-cookie auth)"]
    end

    subgraph API["apps/api — Express + Prisma"]
      REST["REST API /api/v1<br/>auth · shipments · wallet · tracking · quote"]
    end

    DB[("PostgreSQL<br/>append-only ledger & events")]

    subgraph PY["services/* — FastAPI (stateless)"]
      PRICE["pricing — /quote"]
      LABEL["labels — /label (PDF)"]
    end

    NOTI[/"Notifications<br/>email (Resend) · webhooks"/]

    V --> PUB
    U --> APP
    PUB -->|server-side fetch| REST
    APP -->|server actions + bearer| REST
    REST <--> DB
    REST -->|internal HTTP| PRICE
    REST -->|internal HTTP| LABEL
    REST -.->|on courier or admin event| NOTI
```

**Golden rule:** only `apps/api` touches PostgreSQL. The Python microservices are
stateless — they receive data, compute/generate, and return a result.

## Screenshots

| Public tracking (SSR + route map)               | Wallet — double-entry ledger               |
| ----------------------------------------------- | ------------------------------------------ |
| ![Public tracking](screenshots/02-tracking.png) | ![Wallet](screenshots/05-wallet.png)       |
| **Landing**                                     | **Customer dashboard**                     |
| ![Landing](screenshots/01-landing.png)          | ![Dashboard](screenshots/04-dashboard.png) |
| **Quote calculator**                            | **Shipments**                              |
| ![Quote calculator](screenshots/03-quote.png)   | ![Shipments](screenshots/06-shipments.png) |

## Stack

| Area                       | Tech                                                                                   |
| -------------------------- | -------------------------------------------------------------------------------------- |
| Web (`apps/web`)           | Next.js 16 (App Router), React 19, TypeScript, Tailwind v4, next-intl (es/en), Leaflet |
| API (`apps/api`)           | Express 5, TypeScript, Prisma, PostgreSQL                                              |
| Services (`services/*`)    | FastAPI (pricing/ETA, PDF labels)                                                      |
| Shared (`packages/shared`) | Zod schemas, DTOs, enums, the shipment state machine, tracking-code (Luhn)             |
| Tooling                    | pnpm workspaces, Turborepo, ESLint, Prettier, Vitest, GitHub Actions                   |

## Features by phase

- **1 — Transactional API**: JWT auth (HS256 access tokens + single-use rotating refresh tokens
  with reuse detection: a token replayed after a 30-second grace window ends the sign-in it came
  from, its token family, and leaves the user's other sessions alone), roles (customer/courier/admin), shipment create/list/read, append-only tracking events validated
  against a **state machine**, public **rate-limited** tracking, rate-limited login, registration,
  refresh and logout (per visitor), zone pricing + business-day ETAs, OpenAPI docs.
- **2 — Public web**: bilingual landing, **SSR tracking** with a `ParcelDelivery` JSON-LD timeline,
  quote calculator, coverage, FAQ. Full SEO (dynamic metadata, OG + dynamic OG images, hreflang,
  sitemap, robots).
- **3 — Dashboards**: cookie-based auth; customer shipment history + create wizard; staff
  shipment search + register-event (valid transitions only).
- **4 — Python microservices**: `pricing` (`POST /quote`) and `labels` (`POST /label`, 4×6 PDF with
  Code-128 barcode + QR), consumed by the API over internal HTTP; the public quoter uses live pricing.
- **5 — Payments**: per-user **wallet** backed by a **double-entry ledger** (balance is the sum of
  append-only entries) and an `idempotency_key` on every money movement (double-click safe).
- **6 — Polish**: Leaflet route map on the tracking page, email (Resend) + outbound webhook
  notifications when a courier or admin registers a status change, container/Railway deploy configs.

`PTY-YYYY-NNNNNN-C` tracking numbers carry a Luhn check digit.

## Getting started

```bash
pnpm install

# 1. PostgreSQL (user/pass/db: shipping / shipping / shipping_hub), plus the pricing (:8001) and
#    labels (:8002) services in containers
docker compose up -d --wait

# 2. API settings. The API refuses to start with a JWT secret shorter than 32 characters,
#    so refresh an older copy (or put an `openssl rand -hex 32` value in it).
cp apps/api/.env.example apps/api/.env

# 3. Migrate + seed demo data (22 customers, 60 shipments across every state, with wallet activity)
pnpm --filter @shipping-hub/api db:deploy
pnpm --filter @shipping-hub/api db:seed

# 4. Run web (http://localhost:3000) + api (http://localhost:4000)
pnpm dev

# 5. (optional) the Python services from source instead: stop their containers first
#    (docker compose stop pricing labels), or ports 8001 and 8002 are already taken
cd services/pricing && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt && uvicorn main:app --port 8001
cd services/labels  && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt && uvicorn main:app --port 8002
```

Demo accounts (password `Password123!`): `admin@shippinghub.test`,
`courier@shippinghub.test`, `ana@example.com`, `luis@example.com` (plus 20 more
customer profiles, e.g. `maria.gonzalez@example.com`).

```bash
curl http://localhost:4000/api/v1/tracking/PTY-2026-001001-0   # public, no auth
# or open http://localhost:3000/en/tracking/PTY-2026-001001-0
```

API reference: <http://localhost:4000/api/v1/docs> (local only: in production the API listens
on 127.0.0.1 inside the container, `API_HOST` in the root Dockerfile; unset, as here, it listens on
every interface). The page runs one pinned file of the Scalar reference from jsDelivr, checked
by the browser against its SHA-384 (`SCALAR_SCRIPT_URL` and `SCALAR_SCRIPT_INTEGRITY` in
`apps/api/src/openapi.ts`, with the steps to move to another release).

## Scripts

| Command                                      | What it does                                           |
| -------------------------------------------- | ------------------------------------------------------ |
| `pnpm dev`                                   | Run web + api via Turborepo                            |
| `pnpm lint` / `pnpm typecheck`               | ESLint / `tsc --noEmit` across the repo                |
| `pnpm test`                                  | Shared unit + API integration tests (needs PostgreSQL) |
| `pnpm --filter @shipping-hub/api db:migrate` | Create/apply a Prisma migration                        |

## Deploy

Deployed **live at <https://shipping-hub.up.railway.app/>**. Runs as a **single container on Railway**
via the root [`../Dockerfile`](../Dockerfile): the web, API and both Python services run together, with
the Next.js web as the only public process and PostgreSQL on Railway's managed database. Step-by-step
walkthrough in [`../DEPLOY.md`](../DEPLOY.md). Local dev uses
`docker compose` (Postgres + the Python services' `services/*/Dockerfile`) plus `pnpm dev`.
Notification env vars (`RESEND_API_KEY`, `WEBHOOK_URL`, …) are optional — see `apps/api/.env.example`.

## Autonomous maintenance

Shipping Hub is maintained around the clock by Claude Code agents; a human reviews and merges every
PR except the Dependabot and agent PRs that pass the merge gate, which also builds the web for production first. **CI** (lint, format:check, typecheck, Vitest) runs on every push to `main` and every PR,
**Uptime patrol** probes the live app on a 30-minute schedule and opens an `incident` issue when it is
unhealthy, **SecureGate CI** runs the black-box suite nightly and on PRs, and Dependabot opens
weekly grouped dependency PRs for npm (label `dependencies`); the services' `requirements.txt` are
unpinned, so it has nothing to bump there and the weekly security review runs `pip-audit` on them
instead.

- Shifts covering this project ([`../.claude/shifts/`](../.claude/shifts)): **nightly maintenance**
  (daily 08:40 UTC — every check plus the Karate API suite against a locally started stack, at most
  one `chore(agents): nightly maintenance <date>` PR), **weekly security review** (Mondays 10:20 UTC —
  `pnpm audit`, `pip-audit`, helmet/CORS/rate-limit/JWT/cookie review) , **SRE patrol** (every 6 h —
  incidents and red pipelines) and the **merge gate** (daily 11:47 UTC — merges the Dependabot and agent PRs that pass its checks, including the production web build).
- Agents: the project subagents in [`.claude/agents/`](./.claude/agents) (`frontend-dev`,
  `backend-dev`, `python-services`, `code-reviewer`, `test-runner`) and the repo-wide ones in
  [`../.claude/agents/`](../.claude/agents) (`sre-patrol`, `repo-steward`, `qa-regression`,
  `security-auditor`, `docs-keeper` and the merge gate's `merge-steward`). The helper scripts in [`../.claude/scripts/`](../.claude/scripts)
  start PostgreSQL 16 and the API without Docker and run every check with one summary table.
- Operations manual (roster, shifts, runtimes, guardrails, incident flow):
  [`../OPERATIONS.md`](../OPERATIONS.md) · live demo runbook: [`../DEMO.md`](../DEMO.md).
