# Northstar

[Live demo](https://ai-customer-support-0j1q.onrender.com) ? [GitHub repository](https://github.com/Saurabh-Code88/AI-customer-support)

**An AI support workspace that turns order questions into policy-checked actions, with human approval when it matters.**

Built with FastAPI, LangGraph, Gemini, Groq and PostgreSQL. A controlled portfolio
sandbox using synthetic orders, not a service for real customers or payments.

## The workspace

![Customer workspace with account-specific examples](docs/screenshots/customer-workspace.png)

![Agent overview with stored request outcomes and approval activity](docs/screenshots/agent-overview.png)

<details>
<summary>Light theme</summary>

![Customer conversation in light theme](docs/screenshots/light-theme.png)

</details>

Screenshots use disposable synthetic test data. Dashboard values come from stored
requests; they are not fabricated production metrics.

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
local development; PostgreSQL is the deployment database.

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
clarification. Switch to the agent workspace to review pending approvals.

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

Validated release baseline: **117 SQLite tests, 117 PostgreSQL tests, 67 focused
browser checks and 19 mocked AI evaluations passed**. Bounded real-provider
verification also passed tracking, automatic refund, approval-required refund,
multi-turn clarification and unauthorized access: **10 total Gemini/Groq calls**.
These results describe the verified local environment, not a hosted-service SLA.

## Portfolio deployment

See [DEPLOY.md](DEPLOY.md) for configuration and operational instructions. The
[Render template](render.yaml) selects free web compute, disables automatic deploys
and provisions **no database**. Select existing durable PostgreSQL separately;
review current host/provider pricing and limits before authorizing any service.
Hosted at https://ai-customer-support-0j1q.onrender.com. Free Render compute can
sleep when idle: allow roughly a minute or longer for a cold start, then refresh
if necessary.

- Use exactly one worker and one instance; approval locks are process-local.
- Reviewer access requires a private customer code supplied by the owner; agent
  review requires a separate private agent code. Codes are entered at login and
  validated server-side, never published here. The legacy `PUBLIC_DEMO_AUTH` flag
  cannot bypass code checks in the release update. Ask the owner for access; do not
  enter personal information. This is not commercial authentication.
- **Rollout status:** the hosted version was observed issuing code-free customer and
  agent sessions. The access-control update in this repository still requires owner
  deployment and Render secret configuration; do not assume the live site is gated
  until the owner verifies missing/wrong codes are rejected.
- Visitors selecting the same demo customer share that customer's saved sandbox data.
- Ordinary escalation case management is not implemented. Approval polling is bounded;
  reopen a conversation to recheck after polling stops.
- Provider call caps are not dollar budgets. Configure provider-side spend/quota limits.
- Free compute may sleep; ephemeral local files are not durable storage. Back up the
  selected database before upgrades. Never use this demo with real orders or payments.

## Stack

Python 3.12 · FastAPI · LangGraph/LangChain · Gemini · Groq · SQLAlchemy ·
PostgreSQL · Alembic · Docker · HTML/CSS/JavaScript · pytest · Ruff


## Synthetic walkthrough recording

A 75-second 1440x900 walkthrough is generated locally under `demo/` (intentionally
excluded from Git). It uses FakeLLM and disposable SQLite, never the hosted database.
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
