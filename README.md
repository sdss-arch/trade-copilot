# Trade Copilot — Foreign Trade AI Kernel

**Track A: B2B industrial AI SDR + RFQ triage.**

[![CI](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml)
[![CodeQL](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)

An event-sourced, durable-workflow kernel for B2B industrial foreign-trade automation. It
combines a deterministic compliance core with cost-aware enrichment and human-in-the-loop
workflows, so an AI SDR can research buyers, verify contacts, write grounded outreach,
triage complex RFQs and follow up without losing state or hallucinating capabilities.

> Status: **alpha**. The kernel and workflows are usable, but APIs may change before 1.0.

[中文说明](README.zh-CN.md)

## Why this exists

Cold outreach in industrial B2B fails for predictable reasons: wrong contacts, generic
copy, unverifiable claims, shared sending domains and follow-ups that die when a worker
restarts. This project treats those as kernel problems rather than prompt problems:

- **Durable workflows** checkpoint every step, survive restarts, wait for human approval
  and resume on webhooks or timers.
- **Deterministic assertions** reject claims that are not backed by whitelisted factory
  facts, and enforce a jurisdiction-aware legal footer.
- **Cost-ordered waterfall enrichment** stops as soon as a verified contact is found.
- **Auditable memory** separates hard facts, episodic observations and procedural learning,
  with hash-based suppression for opt-outs.
- **Safe by default** — SSRF guards, CAPTCHA escalation instead of bypass, HMAC webhooks,
  constant-time API-key checks, and `noop` providers when nothing is configured.

## Features

- Event-sourced kernel store on SQLite, plus a PostgreSQL + `pgvector` schema and
  adapter for production deployments (adapter not yet wired into the API runtime).
- Entity graph and triple memory: `HARD_FACT`, `EPISODIC`, `PROCEDURAL`.
- Immutable signal ledger with idempotency keys and GDPR hash suppression.
- Declarative waterfall engine with `RunCondition`, cost tracking and verification gates.
- Durable workflow engine with checkpoints, interrupts, `SleepUntil` timers and atomic
  cancellation.
- Assertion kernel: hard-fact whitelist, anti-cliché checks, legal footer, 7-day rate lock
  and sending-pool isolation.
- Track A workflows: customs signals, DNS/MX probing, website crawling, email pattern
  inference, verification gates, SDR drafting, ESP dispatch, reply handling and nurture.
- RFQ triage for text, PDF and scanned engineering drawings (VLM), with human review.
- FastAPI control plane with admin API-key auth and HMAC-signed ESP webhooks.
- Offline golden eval harness and 22 unit/integration tests.

## Architecture

```text
app/
  core/        config, HMAC/API-key security, async rate limiter
  kernel/      storage, ontology, waterfall, durable workflow, assertions, agent
  schemas/     Pydantic v2 models
  services/    email, document, RFQ, jurisdiction and compliance helpers
  track_a/     B2B industrial workflows and integrations
  api/         FastAPI control plane
  cli.py       command-line runner
```

See [docs/architecture.md](docs/architecture.md) for the module-by-module design.

## Quick start

Requirements: **Python 3.12+**.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -e ".[api,docs,dev]"

cp .env.example .env   # optional; never commit .env
```

Run the checks:

```bash
python -m unittest discover -s tests -v
python scripts/check_licenses.py --extras api,docs
```

Start the API:

```bash
uvicorn app.main:app --reload
# http://127.0.0.1:8000/health
# http://127.0.0.1:8000/docs
```

The default configuration uses SQLite and `noop` providers, so no API keys are required.

## Docker

```bash
docker compose up --build
```

This builds the API image and serves it on `http://localhost:8000`, with a named volume
for the SQLite database at `/data/trade_copilot.db`.

For PostgreSQL + `pgvector`, apply `migrations/001_postgres_kernel.sql` and use
`PostgresKernelStore`. That adapter is included but is not yet wired into the FastAPI
runtime.

## CLI

```bash
# Analyse a customs shipment CSV and emit buying signals
python -m app.cli ingest-shipments examples/sample_shipments.csv

# Start an account-acquisition workflow
python -m app.cli run-account acme-industrial.example \
  --factory-json examples/sample_factory_kb.json

# Inspect a run and its checkpoints
python -m app.cli run-status <run_id>

# Resume a paused run with an external signal
python -m app.cli signal <run_id> HUMAN_APPROVED --payload '{"approved": true}'

# Start RFQ triage from text, a PDF or a drawing
python -m app.cli rfq-start --text "Need 5,000 SUS304 hex bolts, DIN 933"
python -m app.cli rfq-start --file rfq.pdf --factory-json examples/sample_factory_kb.json

# Sending-domain health
python -m app.cli domain-add send1.example.com --pool new_warmup --daily-limit 30
python -m app.cli domain-list

# Operations
python -m app.cli tick-timers
python -m app.cli eval-signals
python -m app.cli agent-eval --prompt-version sdr_v1_engineer
```

## Configuration

Copy `.env.example` to `.env` and fill in only what you need. Key variables:

| Variable | Purpose | Default |
| :--- | :--- | :--- |
| `SQLITE_DB_PATH` | Local kernel database | `./trade_copilot.db` |
| `DATABASE_URL` | PostgreSQL + pgvector DSN (reserved) | local dev DSN |
| `REDIS_URL` | Redis DSN (reserved) | unset |
| `EMAIL_VERIFIER_PROVIDER` | `noop` or `millionverifier` | `noop` |
| `ESP_PROVIDER` | `noop`, `instantly` or `smartlead` | `noop` |
| `ADMIN_API_KEY` | Protects management endpoints | unset |
| `ESP_WEBHOOK_SECRET` | HMAC secret for ESP webhooks | unset |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | OpenAI-compatible chat model | unset |
| `VLM_MODEL` | Vision model for scanned drawings | `gpt-4o-mini` |

When a provider is unset the kernel uses a no-op implementation, so workflows still run
end-to-end in tests.

## HTTP API

| Method | Path | Auth |
| :--- | :--- | :--- |
| `GET` | `/health` | none |
| `POST` | `/api/v1/factories` | admin |
| `POST` | `/api/v1/trade/shipments` | admin |
| `POST` | `/api/v1/workflows/account/start` | admin |
| `POST` | `/api/v1/workflows/rfq/start` | admin |
| `POST` | `/api/v1/workflows/{run_id}/signal` | admin |
| `POST` | `/api/v1/events/factory` | admin |
| `GET` | `/api/v1/eval/signals` | admin |
| `POST` / `GET` | `/api/v1/domains` | admin |
| `POST` | `/api/v1/webhooks/esp/{provider}` | HMAC |
| `POST` | `/api/v1/scheduler/tick` | admin |
| `GET` | `/api/v1/memory/search` | admin |
| `POST` | `/api/v1/suppression` | admin |

Admin endpoints accept `X-API-Key: <key>` or `Authorization: Bearer <key>` when
`ADMIN_API_KEY` is configured.

## Project layout

```text
app/                  application code
docs/                 architecture notes
examples/             sample factory KB, shipment CSV and eval dataset
migrations/           PostgreSQL + pgvector schema
scripts/              license audit
tests/                offline test suite
Dockerfile            container image (non-root user)
docker-compose.yml    API service with a persistent SQLite volume
pyproject.toml        package metadata and dependencies
```

## Roadmap

- Wire the PostgreSQL + `pgvector` adapter into the FastAPI runtime and add migration
  tooling.
- Expand the offline eval suite and add property-based tests for workflow/assertion
  invariants.
- Publish versioned Docker images and a Python package.
- Add provider adapters beyond Instantly, Smartlead, MillionVerifier and OpenAI-compatible
  models.

## Security

Please read [SECURITY.md](SECURITY.md). Do not commit `.env`, API keys, real customer
emails or private domains. Report vulnerabilities privately through GitHub Security
Advisories.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks and
review expectations. Please also read the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

Licensed under the [Apache License 2.0](LICENSE). Third-party dependency licenses are
listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
