# Northstar

### Agentic AI Customer Support Platform

[![Live Demo](https://img.shields.io/badge/Live_Demo-Render-20785f?style=flat)](https://ai-customer-support-0j1q.onrender.com)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat)
![LangGraph](https://img.shields.io/badge/LangGraph-36454F?style=flat)
![LangChain](https://img.shields.io/badge/LangChain-36454F?style=flat)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat)
[![MIT License](https://img.shields.io/badge/License-MIT-59636e?style=flat)](LICENSE)

**v1.0 is live:** policy-checked order support with persistent conversations and
human approval, hosted on Render with Neon PostgreSQL persistence.

[GitHub repository](https://github.com/Saurabh-Code88/AI-customer-support)

A controlled portfolio sandbox using synthetic orders, not a service for real
customers or payments.

## The workspace

![Customer workspace with account-specific examples](docs/screenshots/customer-workspace.png)

![Agent overview with stored request outcomes and approval activity](docs/screenshots/agent-overview.png)

<details>
<summary>Light theme</summary>

![Customer conversation in light theme](docs/screenshots/light-theme.png)

</details>

Screenshots use disposable synthetic test data. Dashboard values come from stored
requests; they are not fabricated production metrics.

## Try the hosted demo

Three entry options share the same Northstar workspace design:

1. Open the [live application](https://ai-customer-support-0j1q.onrender.com).
2. Select a synthetic customer and choose **Explore Demo** when available. No code
   is required: tracking, contextual clarification and refund/approval previews are
   deterministic simulations with **no LLM calls or permanent order changes**.
3. For the real AI workflow, choose **Private Reviewer Access** and enter a private
   reviewer code obtained from the repository owner.
4. **Support Agent** requires a separate private agent code, validated server-side.

The public experience is explicitly labeled synthetic. Its transcripts exist only
in the current tab's memory and disappear on refresh, logout or account change.
It cannot read shared conversations, execute tools or submit approval requests to
agents. Execution traces are labeled simulated, not LangGraph/model execution.
Public signed sessions expire; they cannot authenticate to the real workflow APIs.

The public feature ships **disabled by default** (`PUBLIC_CUSTOMER_DEMO=false`).
The owner must deploy this update and enable the flag to expose Explore Demo; until
then use private reviewer access. No deployment is performed by changing this README.
Codes and credentials are never published here. Private sessions use short-lived JWTs.

Render may sleep when idle: allow roughly a minute or longer for a cold start,
then refresh if necessary. **Private** reviewers choosing the same synthetic account
share its saved history and persistent refund mutations. Public previews use fresh
fixture snapshots regardless of those balances; no hosted reset is needed for them.

## What it demonstrates

- Order tracking, eligible full/partial refunds and pre-shipping address changes.
- Persistent customer-owned conversations, missing-information clarification and context.
- Human approval for eligible high-value refunds, with automatic customer updates.
- Deterministic ownership and refund policy checks independent of model suggestions.
- Transactional refund safeguards, request idempotency, safe retries and draft recovery.
- Customer/agent views, execution traces and stored-ticket analytics in dark/light themes.

## Architecture

```mermaid
flowchart LR
    UI[HTML / CSS / JavaScript] --> API[FastAPI / signed demo sessions]
    API --> Graph[LangGraph workflow]
    Graph --> Model[Groq classification / Gemini decisions]
    Model --> Policy[Deterministic ownership and policy checks]
    Policy -->|approval required| Human[Agent approval]
    Policy -->|allowed| Tools[Database-backed tools]
    Human --> Tools
    Tools --> DB[(PostgreSQL / SQLAlchemy)]
    Graph --> State[(Durable checkpoints)]
    DB --> API
```

Models propose structured actions; Python policy and tool-level checks authorize
execution. Refund eligibility and balances are checked again within the transaction.
Alembic manages additive schema migrations. SQLite supports disposable tests and
local development; Neon PostgreSQL persists deployed orders, conversations, tickets,
audit records and resumable workflow state. Render serves the FastAPI application
and its static frontend from one Docker service.

## Run locally

Requirements: Docker with Compose. From the repository root:

1. Create your own local `.env` from `.env.example` **only if it does not exist**.
2. Configure `GOOGLE_API_KEY`, `GROQ_API_KEY` and a random `AUTH_JWT_SECRET`.
3. Start the application:

```sh
docker compose up --build -d --wait
```

Open http://localhost:8000. Startup applies migrations and seeds only missing demo
orders. `/health` checks liveness; `/ready` checks database connectivity. API schemas
are available at `/docs`. Never commit credentials or enter real personal data.

### Suggested demo paths

| Synthetic customer | Order | Scenario |
| --- | --- | --- |
| a@example.com | A1001 | Tracking or automatic refund |
| b@example.com | A1002 | High-value refund requiring agent approval |
| c@example.com | A1003 | Delivery address update |
| d@example.com | A1004 | Refund-window restriction |
| e@example.com | A1005 | Shipped-order restriction |

Use the account-specific prompts. Existing mutations persist, so a previously
refunded order correctly reports its remaining balance rather than resetting.
Try “I want a refund”, then provide your owned order ID to see intent-preserving
clarification. Reviewing pending approvals in the agent workspace requires the
separate privileged agent access code.

## Verification

Install Python 3.12 development dependencies using the checked-in constraints:

```sh
python -m pip install -r requirements-dev.txt -c requirements.lock
python -m ruff check .
python -m pytest -q
python evals/run_evals.py --fake
```

Set `PYTHONPATH=src` for these commands (`$env:PYTHONPATH='src'` in PowerShell).
Tests use disposable databases and mocked models; PostgreSQL testing accepts a
separate `TEST_DATABASE_URL`. Never point tests at the live application database.

### Recorded verification results

| Verification | Result |
| --- | --- |
| SQLite release baseline | 117 passed |
| PostgreSQL release baseline | 117 passed |
| Browser release checks | 67 passed |
| Mocked AI evaluations | 19 passed |
| Real-model scenarios | 5 passed |
| Access-control release targeted tests | 91 passed |
| Focused access and maintenance tests | 6 passed |
| Protected login browser checks | 4 passed |

The release baselines are historical local/disposable-environment results. The
later access-control, maintenance and protected-login checks are security
regressions; suites overlap and are **not added into a combined test total**.
The five bounded real-model scenarios used 10 total Gemini/Groq calls.

### Hosted v1.0 verification

The deployed application passed the following workflow and access checks:

- Order tracking and contextual multi-turn conversations.
- Missing-information clarification and automatic refund processing.
- Unauthorized order protection.
- High-value refund approval and human-in-the-loop workflow completion.
- Customer outcome synchronization after agent review.
- Agent execution traces and audit history.
- Reviewer and separate privileged agent access enforcement.

These are recorded verification results, not a hosted-service SLA or a claim of
commercial production readiness.

## Portfolio deployment

The operational v1.0 deployment uses **Render Docker hosting and Neon PostgreSQL**.
Private reviewer and privileged agent access remain code-protected with server-side
validation and short-lived JWT sessions. Public customer previews are a separate,
optional simulation, never a bypass for those APIs.

See [DEPLOY.md](DEPLOY.md) for configuration, backups and owner-only fixture
restoration. The [Render template](render.yaml) disables automatic deploys and
provisions no database; the hosted release uses a separately configured Neon
PostgreSQL connection. Review host/provider pricing and quotas before changing
infrastructure or enabling additional services.

### Known limitations

- Use exactly one worker and one instance; approval locks are process-local.
- Reviewer access requires a private customer code supplied by the owner; agent
  review requires a separate private agent code. Codes are entered at login and
  validated server-side, never published here. The legacy `PUBLIC_DEMO_AUTH` flag
  cannot bypass code checks in the release update. Ask the owner for access; do not
  enter personal information. This is not commercial authentication.
- Private reviewers selecting the same demo customer share saved sandbox data;
  public simulations never load or persist that shared history.
- Ordinary escalation case management is not implemented. Approval polling is bounded;
  reopen a conversation to recheck after polling stops.
- Provider call caps are not dollar budgets. Configure provider-side spend/quota limits.
- Free compute may sleep; ephemeral local files are not durable storage. Back up the
  selected database before upgrades. Never use this demo with real orders or payments.

## Stack

Python 3.12 · FastAPI · LangGraph/LangChain · Gemini · Groq · SQLAlchemy ·
PostgreSQL · Alembic · Docker · HTML/CSS/JavaScript · pytest · Ruff


## Synthetic walkthrough recording

A **75-second, 1440x900 synthetic walkthrough** was recorded with Playwright,
mocked models (FakeLLM) and disposable SQLite data, never the hosted database.
The video exists locally under `demo/` and is intentionally excluded from Git;
no public video link is available.
With development dependencies, local Playwright and Microsoft Edge available:

```sh
python scripts/demo_server.py
# In a separate terminal, against this freshly started disposable server only:
node scripts/record-demo.cjs
```

The recording covers guided examples, tracking, refund clarification, automatic
refund, human approval, customer confirmation, execution trace and analytics. The
output is `demo/northstar-synthetic-walkthrough.webm` with selected stills alongside.
No hosted reset is needed to reproduce it. FFmpeg is optional for MP4 conversion.


## AI-assisted development

Northstar was developed with AI assistance using **Cursor and Codex**, supported by
regression tests, mocked evaluations and bounded real-model verification. The public
simulation is not evidence of live model execution; use private reviewer access for that.
The synthetic walkthrough video remains a separate local asset for LinkedIn, not an
embedded or publicly linked recording in this README.
