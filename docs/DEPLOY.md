# Deploying Jugaad (staging)

Status: configuration only. **Nothing has been deployed.** Images are built in CI
(`containers` job); there is no Docker on the development host, so the compose stack
below is untested end to end.

## Components
| Service | Image | Notes |
|---|---|---|
| API (REST + WebSocket) | `infra/docker/api.Dockerfile` | one uvicorn worker per container; long-lived WebSockets — not request-limited serverless |
| Web | `infra/docker/web.Dockerfile` | `NEXT_PUBLIC_JUGAAD_API_URL` is compiled in (public value only) |
| Postgres 18 + pgvector | `pgvector/pgvector:0.8.7-pg18-trixie` | or managed Postgres with `vector` pre-created |
| Migrations | API image, `alembic upgrade head` | one-shot before the API starts |
| Code runner | — | **not deployed**: refused outside local/test (ADR 0024) |

## Steps
1. `cp .env.example infra/deploy/.env.staging` and fill it in on the server (gitignored;
   never commit or paste secrets). Staging requires OIDC auth settings, real providers
   with budget + prices if `JUGAAD_PROVIDER_MODE=real`, `JUGAAD_SECRETS_KEY` if GitHub
   is `app`, Stripe **test** keys if billing is `stripe`, and `JUGAAD_METRICS_TOKEN`.
   Set `JUGAAD_PG_PASSWORD` and `NEXT_PUBLIC_JUGAAD_API_URL`.
2. `docker compose -f infra/deploy/compose.staging.yml --env-file infra/deploy/.env.staging up -d --build`
3. Put a TLS reverse proxy in front of `127.0.0.1:8000` (API, with WebSocket upgrade)
   and `127.0.0.1:3000` (web). Set `JUGAAD_CORS_ORIGINS` to the web origin.
4. Stripe test mode: create a webhook endpoint `https://<api>/v1/billing/webhook/stripe`
   for `checkout.session.completed`, `customer.subscription.*`, `invoice.paid`,
   `invoice.payment_failed`; put its `whsec_` secret in the env file.
5. GitHub App: enable device flow, read-only Contents + Metadata, no webhooks needed.
6. Verify: `/health/ready` all `ok`/`disabled`; scrape `/metrics` with the bearer token;
   run `uv run python scripts/slo_run.py --base https://<api>` (creates throwaway
   sessions for `mock-local-dev:*` identities only in local/test — in staging, adapt
   it to real test accounts).

## Scaling notes
Session runtimes, screenshots, BYOK keys and unsaved interviews live in one API
process: use sticky sessions (affinity by session id) for WebSockets. Plan quotas, the
operator budget, the global session cap and billing state are shared via Postgres.
Per-user rate limits are per process.

## Rollback
Images are tagged (`JUGAAD_IMAGE_TAG`); migrations have downgrades
(`alembic downgrade -1`), but test them on a copy before using them on real data.
