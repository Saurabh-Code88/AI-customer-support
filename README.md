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

**Northstar is a stateful agentic AI customer support platform** with an accessible
public demonstration and protected real AI workflows. Persistent conversations,
policy-checked actions and human approval run on Render with Neon PostgreSQL.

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

**Explore Demo is the recommended starting point for recruiters.** Open the
[live application](https://ai-customer-support-0j1q.onrender.com), select a synthetic
customer and choose one of the three available entry options:

| Access mode | Authentication | Capabilities |
| --- | --- | --- |
| Explore Demo | No access code | Isolated synthetic workflow previews |
| Private Reviewer Access | Private reviewer code | Real LLM and LangGraph execution |
| Support Agent | Separate private agent code | Human approvals, analytics and audit records |

Public demonstrations use **deterministic simulation and zero LLM calls**. They do
not modify shared orders, execute real tools or submit real approval requests.
Execution traces are explicitly labeled simulated. Public conversation history is
isolated to the current browser tab and clears on refresh, logout or account change;
public tokens cannot authenticate to the private workflow APIs.

For actual AI execution, request a private reviewer code from the repository owner.
Agent access uses a separate private code. Codes are validated server-side, sessions
use short-lived JWTs, and credentials are never published here.

**Public mode is enabled on the hosted service** (`PUBLIC_CUSTOMER_DEMO=true`), so
Explore Demo is available immediately. The repository configuration remains disabled
by default for new environments.

Render may sleep when idle: allow roughly a minute or longer for a cold start,
then refresh if necessary. Shared synthetic customer history and persistent refund
mutations apply **only to private reviewer sessions**. Public previews use fresh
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

Use the account-specific prompts. In private reviewer mode, mutations persist, so
a previously refunded order reports its remaining balance rather than resetting.
Public mode previews these scenarios without changing shared balances.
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
| Public demo release targeted tests | 125 passed |
| Public demo browser journeys | 7 passed |

The release baselines are historical local/disposable-environment results. The
later access-control, maintenance and protected-login checks are security
regressions; suites overlap and are **not added into a combined test total**.
The latest public-demo targeted tests and browser journeys used disposable SQLite
and mocked models for private-workflow regressions; public simulation made no model
calls. These results also overlap earlier suites and are not summed. The five
bounded real-model scenarios used 10 total Gemini/Groq calls.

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
validation and short-lived JWT sessions. `PUBLIC_CUSTOMER_DEMO=true` is enabled
on the hosted service; its public previews are an isolated simulation, never a
bypass for the protected real AI workflow APIs.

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


## AI-assisted development

Northstar was developed using an AI-assisted engineering workflow with **Cursor and
OpenAI Codex**. These tools assisted with implementation, debugging, refactoring,
testing and documentation. Project requirements, architectural direction, design
decisions, functional validation and deployment were guided and reviewed by the
developer.
