# Business solutions showcase

Solutions for parcel logistics — built, tested and operated end to end, with the platform live in production:

- **Shipping Hub** — a bilingual (es/en) parcel shipping and tracking platform, live on Railway: public tracking without an account, quotes with business-day delivery estimates, customer and staff dashboards, downloadable PDF shipping labels, email and webhook notifications, and a wallet backed by a double-entry ledger with idempotent payments.
- **SecureGate** — the black-box QA and security suite that verifies Shipping Hub through its public API and UI on every pull request that touches either project, and every night: Karate API scenarios, Serenity/Screenplay UI scenarios and a Postman/Newman collection.
- **Automated operations** — CI on every change, an uptime patrol on a 30-minute schedule that opens and closes incident issues, nightly regression, grouped dependency updates, and Claude Code agents that run maintenance, security-review and merge-gate shifts plus an on-call agent. Every change goes through a pull request and its checks; a human merges everything except the Dependabot and agent pull requests that pass the merge gate.

[![CI](https://github.com/brunocarbone98/projects/actions/workflows/ci.yml/badge.svg)](https://github.com/brunocarbone98/projects/actions/workflows/ci.yml)
[![SecureGate CI](https://github.com/brunocarbone98/projects/actions/workflows/securegate-ci.yml/badge.svg)](https://github.com/brunocarbone98/projects/actions/workflows/securegate-ci.yml)
[![Uptime patrol](https://github.com/brunocarbone98/projects/actions/workflows/uptime-patrol.yml/badge.svg)](https://github.com/brunocarbone98/projects/actions/workflows/uptime-patrol.yml)
[![Claude on-call](https://github.com/brunocarbone98/projects/actions/workflows/claude.yml/badge.svg)](https://github.com/brunocarbone98/projects/actions/workflows/claude.yml)
[![Live app](https://img.shields.io/badge/live-shipping--hub.up.railway.app-22d3ee?logo=railway&logoColor=white)](https://shipping-hub.up.railway.app/)
[![Autonomous maintenance · 24/7](https://img.shields.io/badge/autonomous%20maintenance-24%2F7-a78bfa)](./OPERATIONS.md)

## What's inside

| Project | What it is | Stack | Links |
| --- | --- | --- | --- |
| [`FullStackHub/`](./FullStackHub) — **Shipping Hub** | International parcel shipping & tracking platform: public SSR tracking, quotes, customer/staff dashboards, a wallet backed by a double-entry ledger | Next.js 16 · Express 5 + Prisma · PostgreSQL · FastAPI ×2 · Zod contracts · pnpm 10 + Turborepo | [Live app](https://shipping-hub.up.railway.app/) · [README](./FullStackHub/README.md) · [![CI](https://github.com/brunocarbone98/projects/actions/workflows/ci.yml/badge.svg)](https://github.com/brunocarbone98/projects/actions/workflows/ci.yml) |
| [`SecureGate/`](./SecureGate) — **QA & security suite** | Black-box tests for Shipping Hub: 28 Karate API scenarios (+1 opt-in `@ratelimit` check), 6 Serenity/Screenplay UI scenarios, a Postman/Newman collection, a token-gated SonarQube analysis step | Java 21 · Maven · Karate · Serenity BDD + Screenplay · Selenium · Cucumber · Newman | [README](./SecureGate/README.md) · [![SecureGate CI](https://github.com/brunocarbone98/projects/actions/workflows/securegate-ci.yml/badge.svg)](https://github.com/brunocarbone98/projects/actions/workflows/securegate-ci.yml) |
| [`PersonalWebsite/`](./PersonalWebsite) — **Profile** | The author's one-page professional profile, served by GitHub Pages | Vanilla HTML/CSS/JS, no dependencies | [`MainPage.html`](./PersonalWebsite/MainPage.html) |

## Architecture

```mermaid
flowchart TB
  subgraph PROD["Production · one Railway container · shipping-hub.up.railway.app"]
    direction LR
    WEB["web · Next.js · :8080 public"] --> API["api · Express + Prisma · :4000"]
    API --> PRICING["pricing · FastAPI · :8001"]
    API --> LABELS["labels · FastAPI · :8002"]
    API --> DB[("PostgreSQL · Railway managed")]
  end

  subgraph QA["Quality · SecureGate"]
    direction LR
    SGCI["GitHub Actions · SecureGate CI · on PRs + nightly"] --> SG["Karate API · Serenity Screenplay UI · Newman"]
    SG -->|"black-box HTTP"| SUT["Shipping Hub stack started in CI"]
  end

  subgraph AM["Autonomous maintenance · 24/7"]
    direction LR
    GHA["GitHub Actions · Uptime patrol scheduled every 30 min · Claude on-call · Dependabot · CI"] --> OUT["Pull requests and issues"]
    CC["Claude Code cloud · SRE patrol every 6 h · nightly maintenance · weekly security review · merge gate"] --> OUT
    OUT --> GATE["Merge gate (merge-steward) or human review"] --> MERGE["Merge to main · Railway redeploys"]
  end
```

## Autonomous maintenance

The repository is maintained around the clock by Claude Code agents on two runtimes: **GitHub Actions** for anything that must reach the live app, a browser or a GitHub event, and **Claude Code cloud scheduled tasks** for the agent shifts — each a standing session resumed on a schedule, whose prompt is a Markdown file in [`.claude/shifts/`](./.claude/shifts), reviewed like code.

| Shift | Cadence | Runtime | What it does | Output |
| --- | --- | --- | --- | --- |
| CI | every push to `main`, every PR | GitHub Actions · `ci.yml` | Lint, format check, typecheck, Vitest (shared + API against PostgreSQL); every job has a `timeout-minutes` well above its slowest observed run, so a hung job ends red | Green/red check |
| SecureGate CI | PRs touching `SecureGate/` or `FullStackHub/`; nightly 06:00 UTC | GitHub Actions · `securegate-ci.yml` | Starts Postgres + API + web + Chrome; runs Karate API + Serenity UI + Newman | `securegate-reports` artifact (Serenity, Karate, surefire) |
| Uptime patrol | every 30 min (best-effort GitHub schedule) + manual | GitHub Actions · `uptime-patrol.yml` | Probes `/en`, the demo tracking page, `/es/quote` and `/sitemap.xml` on the live app | Opens, updates and auto-closes `🚨 Production incident: Shipping Hub is unhealthy` (label `incident`) |
| Claude on-call | on `@claude` in an issue, PR comment or review | GitHub Actions · `claude.yml` | Reads the request, works on a branch, answers in a comment | Comments; `claude/…` branches with a ready-to-open PR link |
| Dependabot | npm, pip and Maven weekly, Mondays 04:00 America/Panama (grouped minor/patch; at most 5 open PRs per directory entry); GitHub Actions monthly, grouped | GitHub · `dependabot.yml` | Grouped minor/patch bumps for npm and Maven (majors one by one), every Actions bump in one group | PRs labelled `dependencies` |
| SRE patrol | every 6 h (`28 */6 * * *` UTC) | Claude Code cloud · `.claude/shifts/sre-patrol.md` | Reads the last 24 h of workflow runs and open incidents; diagnoses from logs | `fix(agents): …` PR when the cause is in-repo; one diagnosis comment on the incident issue when it is the hosting |
| Nightly maintenance | daily 08:40 UTC (`40 8 * * *`) | Claude Code cloud · `.claude/shifts/nightly-maintenance.md` | Runs every check and the Karate API suite against a local stack, reviews Dependabot PRs, fixes docs drift, picks at most one small improvement | `chore(agents): nightly maintenance <date>` PR or `🧪 Nightly maintenance failed: <date>` issue — nothing when nothing is needed |
| Weekly security review | Mondays 10:20 UTC (`20 10 * * 1`) | Claude Code cloud · `.claude/shifts/weekly-security-review.md` | `pnpm audit`, `pip-audit`, Maven updates, secret grep, auth/CORS/rate-limit/Dockerfile/workflow-permissions review | `chore(deps): weekly security bumps <date>` PR; `🔐 Weekly security review: <date>` issue for everything else |
| Merge gate | daily 11:47 UTC (`47 11 * * *`) | Claude Code cloud · `.claude/shifts/merge-gate.md` | After the maintenance shifts: for each finished Dependabot or agent PR with a green, conflict-free head, runs the project checks itself (Shipping Hub's production web build included) and `merge-steward` merges it, one at a time, waiting up to 90 minutes for `main`'s CI run and reverting the merge if it concludes red (a run still going is reported, never reverted) | Merge commits on `main`; `Merge gate: needs a human — …` comments; a revert PR and `🚦 Merge gate reverted #<N>: <date>` if needed |

**Guardrails** (the full eight rules are in [`AGENTS.md`](./AGENTS.md)):

- Agents never push to `main` and never force-push. Only `merge-steward`, inside the merge gate, merges — Dependabot and agent PRs that pass every check, one at a time, reverted if `main` turns red; a human merges everything else.
- One small PR per shift run; if nothing is needed, nothing is opened — no empty PRs, no "all good" issues.
- The project's own checks run before any PR and the real results are reported — a SecureGate run with 0 failures and N skipped is not a pass.
- No test is weakened, skipped or quarantined to get green, and each project's architectural rules are respected.
- Schema, money, auth, deploy-config and dependency-major decisions go to a human through an issue (an agent never opens a PR for a major); the merge gate merges a Dependabot major only after checking its release notes against the code — one with a breaking change that applies goes to a human.

**How to watch it**

- [Actions tab](https://github.com/brunocarbone98/projects/actions) — every workflow run with its step summary (the Uptime patrol probe table lives there).
- [Pull requests `label:agent`](https://github.com/brunocarbone98/projects/pulls?q=is%3Apr+label%3Aagent) — what the agents proposed; [`label:dependencies`](https://github.com/brunocarbone98/projects/pulls?q=is%3Apr+label%3Adependencies) for Dependabot.
- Issues [`label:incident`](https://github.com/brunocarbone98/projects/issues?q=label%3Aincident) · [`label:security`](https://github.com/brunocarbone98/projects/issues?q=label%3Asecurity) · [`label:maintenance`](https://github.com/brunocarbone98/projects/issues?q=label%3Amaintenance).
- The scheduled-task sessions in [claude.ai/code](https://claude.ai/code), in the owner's account — every shift run is a session with its full transcript; visitors see what the shifts produce as the pull requests, issues and comments above.

The operations manual — roster, shifts, runtimes, incident flow, FAQ — is [`OPERATIONS.md`](./OPERATIONS.md).

## Live demo

Shipping Hub runs at <https://shipping-hub.up.railway.app/>: track `PTY-2026-001001-0` without an account, get a quote, or sign in as `ana@example.com` / `Password123!` (customer) or `admin@shippinghub.test` / `Password123!` (admin) to see the dashboards and the wallet. A 12-minute demo runbook — what to show, in which order, and what to do if something breaks — is [`DEMO.md`](./DEMO.md).

## Quick start

Shipping Hub — web on :3000, API on :4000; needs Node 22, pnpm 10 and PostgreSQL:

```bash
cd FullStackHub && pnpm install
docker compose up -d --wait                            # PostgreSQL + pricing/labels — or ../.claude/scripts/local-postgres.sh without Docker
cp apps/api/.env.example apps/api/.env                 # API settings: DATABASE_URL and JWT_ACCESS_SECRET
pnpm --filter @shipping-hub/api db:deploy && pnpm --filter @shipping-hub/api db:seed
pnpm dev
```

SecureGate — black-box, so it needs the API on :4000; the UI profile also needs the web on :3000 and Chrome:

```bash
cd SecureGate
./mvnw verify                                          # 28 Karate API scenarios (skipped, not failed, when no stack is up)
./mvnw verify -Pui -Dheadless.mode=true                # + 6 Serenity/Screenplay UI scenarios
```

Website — no build step, no dependencies:

```bash
open PersonalWebsite/MainPage.html                     # xdg-open on Linux
```

## Repository layout

```text
.
├── .claude/
│   ├── agents/              sre-patrol · repo-steward · qa-regression · security-auditor · docs-keeper · merge-steward
│   ├── shifts/              sre-patrol.md · nightly-maintenance.md · weekly-security-review.md · merge-gate.md
│   ├── scripts/             local-postgres.sh · local-api.sh · run-checks.sh
│   ├── hooks/               format-on-save.sh — Prettier on FullStackHub files after every edit
│   └── settings.example.json  pre-allowed commands + the PostToolUse hook — copy to settings.json and commit to enable
├── .github/
│   ├── workflows/           ci.yml · securegate-ci.yml · uptime-patrol.yml · claude.yml · labels.yml
│   ├── scripts/             uptime-probe.sh (the Uptime patrol probe, runnable locally)
│   ├── ISSUE_TEMPLATE/      agent-task.yml · bug-report.yml · config.yml
│   ├── dependabot.yml · labels.json
│   └── pull_request_template.md
├── FullStackHub/            Shipping Hub — apps/web · apps/api · services/pricing · services/labels · packages/shared · .claude/agents
├── SecureGate/              QA & security suite — src/test/resources/karate · src/test/java/com/securegate · postman · .claude/agents
├── PersonalWebsite/         MainPage.html · favicon.svg
├── Dockerfile · start.sh · railway.json     one-container Railway deployment of Shipping Hub
└── README.md · CLAUDE.md · AGENTS.md · OPERATIONS.md · DEMO.md · DEPLOY.md
```

## Conventions & docs

Everything is in English; conventional commits; strict TypeScript with no `any`; Markdown, JSON and YAML under `FullStackHub/` must pass Prettier (printWidth 100).

| Document | For |
| --- | --- |
| [`AGENTS.md`](./AGENTS.md) | Tool-agnostic instructions for any coding agent: map, commands, definition of done, the eight guardrails, branch/PR/issue conventions |
| [`CLAUDE.md`](./CLAUDE.md) | Claude Code sessions at the repo root: routing, roster, shifts, notes for autonomous runs (imports `AGENTS.md`) |
| [`FullStackHub/CLAUDE.md`](./FullStackHub/CLAUDE.md) · [`SecureGate/CLAUDE.md`](./SecureGate/CLAUDE.md) | Per-project rules, commands and subagents |
| [`DEPLOY.md`](./DEPLOY.md) | Railway deployment, monitoring & incidents |
| [`OPERATIONS.md`](./OPERATIONS.md) | The autonomous-maintenance operations manual |
| [`DEMO.md`](./DEMO.md) | The live demo runbook |
