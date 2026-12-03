# Deployment

[Documentation](README.md) / Deployment

The repository includes a non-root Python container and a Compose service with a
persistent SQLite volume. This is a development and evaluation configuration.

## Start the container

Requirements: Docker Engine and Docker Compose.

```bash
docker compose up --build
```

The Compose file publishes port `8000` on the host. Use it on a trusted development
machine; authentication is unset in the supplied service configuration.

| Item | Repository configuration |
| :--- | :--- |
| Process | Uvicorn serving `app.main:app` |
| Container user | `appuser`, UID `10001` |
| Database path | `/data/trade_copilot.db` |
| Persistence | Named volume `appdata`, mounted at `/data` |
| Health check | `GET /health` every 30 seconds |
| Restart policy | `unless-stopped` |

The runtime user needs write access to the data directory. Verify permissions for your
volume setup. The Dockerfile does not explicitly initialize ownership of `/data`.

## Configure container settings

The base Compose service only passes `SQLITE_DB_PATH`. To pass settings from your local
`.env`, create a local `compose.local.yml` containing:

```yaml
services:
  api:
    env_file:
      - .env
```

Then start with both files:

```bash
docker compose -f docker-compose.yml -f compose.local.yml up --build
```

Keep this local override untracked. Set `ADMIN_API_KEY` and `ESP_WEBHOOK_SECRET` before
connecting management clients or webhooks. Provider keys and campaign settings must
also be explicitly supplied; see [configuration](configuration.md).

## Persistence and timer processing

Keep the SQLite data volume across container replacement. Back up through a consistent
SQLite backup procedure and verify restoration before using real business data.

The API process does not start a timer loop. A scheduler must explicitly invoke
`POST /api/v1/scheduler/tick` or the `tick-timers` CLI command against the same database.

## Current limits

| Area | Current boundary |
| :--- | :--- |
| Database | API and CLI instantiate SQLite; setting `DATABASE_URL` does not switch storage |
| PostgreSQL | Schema and adapter exist; runtime wiring and migration operations remain future work |
| Authorization | One optional admin key; no user roles or tenant isolation |
| Webhooks | Optional HMAC verification; no timestamp/replay window validation |
| Scheduling | Explicit sweeps; no separately configured scheduler service in Compose |
| Concurrency | No distributed worker lease; do not assume parallel execution or exactly-once external delivery |
| Health | Process endpoint; no database or provider readiness probe |
| Packaging | Dockerfile provided; automated versioned image/package publishing is planned |

The PostgreSQL schema is in
[`migrations/001_postgres_kernel.sql`](../migrations/001_postgres_kernel.sql) and the
adapter is in [`app/kernel/postgres_store.py`](../app/kernel/postgres_store.py).
Applying the schema alone does not integrate it into the API.

See [SECURITY.md](../SECURITY.md) and the
[architecture guide](architecture.md) before extending deployment scope.
