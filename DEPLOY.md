# Deployment

This repository builds one FastAPI image with its dashboard served by the app. The container listens on `0.0.0.0:$PORT` (`8000` by default). On startup, the app applies Alembic migrations and inserts any missing demo orders. `/health` checks that the process is serving requests; `/ready` returns success only when the database responds.

## Audit deployment profile (2026-12-12)

Review the [portfolio limitations](./README.md#portfolio-deployment) before public exposure. This is a
shared synthetic-data demo, not a production customer authentication system.
Production is detected if either APP_ENV or ENV indicates production, or RENDER=true.
Set independent random REVIEWER_ACCESS_CODE and AGENT_ACCESS_CODE values (at least
16 characters; use 32+ random characters). Share the reviewer code privately; reserve
the agent code for trusted reviewers. Codes are validated server-side after the
existing session rate limit. Missing, short or identical agent/customer codes fail
closed. PUBLIC_DEMO_AUTH no longer bypasses production code requirements. Production
reset remains disabled. Deploying this update invalidates legacy pre-code tokens.
Do not set ENV=development on Render; set APP_ENV=production and ENV=production.
Customer sessions are isolated by signed email identity, **not by browser/visitor**:
two sessions choosing the same demo email share tickets and orders.

The [Render blueprint](./render.yaml) now requests a Free web instance only, disables
automatic deployment, and creates no database. Supply an **already selected** durable
PostgreSQL URL and both model secrets manually; nothing is provisioned by this audit.
Set the exact `FRONTEND_ORIGIN`, a random 32+ character `AUTH_JWT_SECRET`,
`APP_ENV=production`, `WEB_CONCURRENCY=1`, and keep exactly one app instance.
The template requires the owner to supply both private access codes before reviewer
sessions can be issued; no external identity integration is needed for this sandbox.
For the synthetic reviewer demo, configure the two private codes above.

Render's [Free service limitations](https://render.com/docs/free) include idle sleep,
ephemeral files and expiring free Postgres. Free compute is a demo option, not a
durability guarantee. Review bandwidth/build overages and provider billing limits.
Use existing infrastructure or explicitly approve a database plan separately. Do not
attach a paid disk or create a paid database by accepting an unreviewed default.

The blueprint caps model calls at 100/day globally (UTC fixed windows); each retry
and fallback consumes a slot. Each response is capped at 1024 output tokens.
This is not a dollar budget or a provider RPM/TPM limiter. Configure provider-side
quotas and spend limits; verify access to the configured models before public use.
Provider 429/timeouts use bounded retries/fallback and then human escalation.
Only trust forwarded IP headers when direct access to the service is prevented.
Keep one worker/replica: approval locks are process-local. Back up PostgreSQL before
upgrades; startup runs Alembic and checkpoint migrations, with no automatic rollback.

### Reproduce the local PostgreSQL audit

These commands create only local containers in a separate Compose project. Ensure
port 8000 is available. Use the template env file so local secrets are not required.

```sh
docker compose --env-file .env.example -p support-readiness-audit up --build -d --wait
docker compose --env-file .env.example -p support-readiness-audit exec -T db createdb -U support_agent support_agent_test
docker compose --env-file .env.example -p support-readiness-audit -f docker-compose.yml -f docker-compose.audit.yml run --build --rm test
docker compose --env-file .env.example -p support-readiness-audit down
```

Create the test database only once; it must end in `_test`. Tests use a unique schema
per case and remove only that schema. The audit override assumes the template's
local PostgreSQL credentials, not custom production credentials. The test container
installs pinned development dependencies; the production image does not contain them.
`requirements.lock` constrains the tested Linux/Python 3.12 runtime dependency closure.
Rebuild and rerun this audit when updating pins. The lock has no wheel hashes and
base-image tags remain mutable; it is not a supply-chain attestation.

For a later authorized deployment: review this branch, set the variables above,
select database/backup arrangements, build the image, and deploy one instance
manually. Confirm `/health`, `/ready`, database revision `0002_usage_counters`,
ticket resolution and pending-approval recovery after restart. No deployment,
registry push, Git push or merge has been performed here.

## Environment variables

Set these in your container host's environment or secret manager:

| Variable | Required for production | Purpose |
|---|---:|---|
| `APP_ENV=production` | Yes | Enables production startup checks. |
| `AUTH_JWT_SECRET` | Yes | Signs short-lived customer and agent session tokens. Use a randomly generated secret. |
| `GOOGLE_API_KEY` | Yes | Gemini model access. |
| `GROQ_API_KEY` | Yes | Groq model access. |
| `DATABASE_URL` | Yes for durable deployment | PostgreSQL connection URL used for application data and LangGraph checkpoints. |
| `PORT` | Usually supplied by host | HTTP listen port; defaults to `8000` when unset. |

The app also accepts optional configuration variables such as `MAIN_PROVIDER`, `GEMINI_MODEL`, `GROQ_MODEL`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_RETRY_BASE_SECONDS`, `LLM_DAILY_CALL_CAP`, `SESSION_TOKEN_TTL_SECONDS`, `FRONTEND_ORIGIN`, `DATABASE_CONNECT_TIMEOUT`, and `LOG_LEVEL`. See [.env.example](./.env.example) for the documented defaults and the full set of settings. Never put live credentials in source control or image build arguments.

The production app requires both model credentials and `AUTH_JWT_SECRET` at startup. Use a managed or otherwise durable PostgreSQL database for a public deployment; local SQLite files are suitable for development only.

## Run the stack with Docker Compose

1. Install Docker with the Compose plugin.
2. Copy `.env.example` to `.env`. For local development, keep the Compose Postgres defaults or set `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. If overriding those values, Compose uses them in its default `DATABASE_URL`; an explicit `DATABASE_URL` takes precedence. URL-encode reserved characters in a custom database password when placing it in `DATABASE_URL`.
3. Add `GOOGLE_API_KEY` and `GROQ_API_KEY` for model-backed ticket processing. Replace `AUTH_JWT_SECRET` with a random local value if the sandbox will be accessible to others.
4. Start both services:

   ```sh
   docker compose up --build
   ```

5. Open <http://localhost:8000>. Check `/health` for process liveness and `/ready` for database readiness.
6. Stop the stack with `docker compose down`. The named Postgres volume remains. `docker compose down -v` removes that local data volume.

The app waits for Postgres to become healthy before starting. App startup runs migrations and seeds missing demo orders. No separate migration command is required for this image.

## Deploy the image to a container host

Build and push the same image to a registry your host can access:

```sh
docker build -t REGISTRY/PROJECT/support-agent:TAG .
docker push REGISTRY/PROJECT/support-agent:TAG
```

Configure the host to run that image with the environment variables above, expose the host-provided `PORT`, and attach a reachable PostgreSQL database through `DATABASE_URL`. Configure the host's readiness probe to call `/ready`; `/health` is suitable for a liveness probe. Store secrets in the platform's secret manager. Keep `WEB_CONCURRENCY=1` unless approval serialization is made safe across multiple worker processes.

## Railway

Create a project from this repository and let Railway build the root `Dockerfile`, or deploy the image from your registry. Add a Railway Postgres service, set the app's `DATABASE_URL` to the database's private connection URL, and add `APP_ENV=production`, `AUTH_JWT_SECRET`, `GOOGLE_API_KEY`, and `GROQ_API_KEY` to the app service variables. Enable public networking for the app and configure the deployment health check to use `/ready`. Railway documents [Dockerfile detection](https://docs.railway.com/builds/dockerfiles), [service variables](https://docs.railway.com/variables), and [health checks](https://docs.railway.com/deployments/healthchecks).

## Google Cloud Run

Build and push the image to Artifact Registry, create or select a Cloud Run service, then deploy the image. Cloud Run supplies `PORT` to the ingress container; this app listens on that value. Configure the required variables and secrets in the service revision, connect it to a reachable PostgreSQL database, and allow the service to receive public traffic only if that is intended for your sandbox. Use `/ready` as the readiness endpoint. See Google's [container deployment guide](https://docs.cloud.google.com/run/docs/deploying) and [container port configuration](https://docs.cloud.google.com/run/docs/configuring/services/containers).

Cloud Run can scale down to zero when idle by default; minimum instances can keep capacity warm and may affect cost. See its [instance scaling guide](https://docs.cloud.google.com/run/docs/about-instance-autoscaling).

## Plans, free tiers, and billing

Platform offers change over time. Free tiers or trials may sleep or scale to zero, impose small CPU, memory, storage, or usage limits, expire credits, or require a billing account or payment card for particular features. Check each provider's current terms and pricing before choosing a host. See the current [Railway plans](https://docs.railway.com/pricing/plans) and [Cloud Run pricing](https://cloud.google.com/run/pricing).

No deployment has been performed as part of preparing this guide.


## Owner-only synthetic fixture restoration

Do not run a reset from a browser or public endpoint. No automatic reset is provided.
The owner must explicitly approve a hosted restore, back up the database and stop all
application instances before running this command in a trusted maintenance environment
with this repository/dependencies. Never paste database credentials into shell history.
Supply OWNER_DEMO_DATABASE_URL through a private environment/secret mechanism; the
command deliberately ignores DATABASE_URL and never prints the URL or password.

```sh
python -m support_agent.owner_restore --expected-host HOST --expected-database DATABASE
```

This is a no-connection dry run. After explicit owner authorization and stopping the
application, apply against the exact reviewed target:

```sh
python -m support_agent.owner_restore --expected-host HOST --expected-database DATABASE --ack-app-stopped --confirm RESTORE-SYNTHETIC-DATABASE --apply
```

Replace HOST and DATABASE with the owner-reviewed hostname and database name, including
the database suffix in the confirmation. PostgreSQL table locks and a five-second lock
timeout protect the transaction; unfinished processing, approvals, clarifications or
failed tickets block restoration. No force option is provided. Resolve unfinished work
first, or use a separately approved fresh demo database; do not delete checkpoints to
bypass this check. Only the five known synthetic order rows are restored. Historical
refund ledgers, tickets, conversations, checkpoints, quotas and schema remain intact;
old completed refund requests still replay their historical result without executing.
Historical UI analytics will therefore remain historical, not reset to zero. Restart
the app, start a new conversation and verify the owned fixtures. This command was not
executed against the hosted database during release preparation.


## Optional public customer simulation

Deploy the public-demo update, then set `PUBLIC_CUSTOMER_DEMO=true` on the existing
Render web service to expose Explore Demo as the primary login action. The checked-in
value is false; no deployment or environment change happens automatically. Keep
`APP_ENV=production`, `ENV=production`, `WEB_CONCURRENCY=1`, the existing strong
`AUTH_JWT_SECRET`, separate `REVIEWER_ACCESS_CODE` / `AGENT_ACCESS_CODE`, provider keys,
Neon `DATABASE_URL`, exact `FRONTEND_ORIGIN`, and all quota settings unchanged.

Public tokens have a separate issuer/audience and cannot access private APIs. Public
requests read only bundled synthetic fixtures, never the live orders/history. Only
existing rate-limit counters are written; no migrations or new infrastructure are needed.
Refunds, addresses and high-value approvals are previews only, with no model calls,
real approval queue entries or shared state changes. Browser history is tab-memory-only;
refresh/logout/account switching clears it. Private reviewer and agent workflows remain
available and retain their existing guards. Set the flag back to false to disable all
public endpoints and reject existing public tokens. Verify guest/private separation,
login prompts, quota behavior and preview labels after an owner-approved rollout.
