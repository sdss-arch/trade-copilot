# Architecture

This document describes how the kernel is put together and how the Track A workflows use
it. It is intentionally implementation-oriented; product and business material lives
outside this repository.

## Goals

- **Durable by default.** Any multi-step automation can be checkpointed, interrupted for
  human review, resumed by an external signal, or woken up by a timer after a process
  restart.
- **Deterministic guardrails.** Facts, compliance rules and sending policy are enforced by
  code, not by prompt instructions. LLM output is treated as untrusted input.
- **Cost-aware enrichment.** External lookups run as a declarative waterfall ordered by
  cost, short-circuiting on verification gates and caching facts that are already known.
- **Auditable memory.** Entities, relations, facts and outreach signals are stored in an
  append-only ledger, with hash-based suppression for GDPR erasure requests.

## Package layout

```text
app/
  core/            configuration, HMAC/API-key security, async rate limiter
  kernel/          storage, ontology, waterfall, durable workflow, assertions, agent
  schemas/         Pydantic v2 models shared across services
  services/        email, document, RFQ, jurisdiction and compliance helpers
  track_a/         B2B industrial foreign-trade workflows and integrations
  api/routes.py    FastAPI control plane
  cli.py           command-line runner
migrations/        PostgreSQL + pgvector schema
examples/          sample factory knowledge base, shipment CSV, eval dataset
tests/             offline unit and integration tests
```

## Kernel

### Storage (`app/kernel/storage.py`, `app/kernel/postgres_store.py`)

`KernelStore` is the SQLite implementation used by the API and CLI; it stores entities,
relations, memory facts, signal events, workflow runs/checkpoints, suppression hashes and
domain health. `PostgresKernelStore` is an async adapter for the schema in
`migrations/001_postgres_kernel.sql`, including `pgvector` columns. It is included for
production deployment work but is **not yet wired into the FastAPI runtime**.
`VectorMemoryService` implements chunk upsert and cosine-similarity search on SQLite with
a deterministic hash embedding, so tests remain offline.

### Ontology and memory (`app/kernel/ontology.py`)

`OntologyService` exposes an entity graph plus three memory tiers:

| Tier | Meaning | Example |
| :--- | :--- | :--- |
| `HARD_FACT` | Verified, whitelisted facts | certifications, MOQ, lead time |
| `EPISODIC` | Observations tied to one interaction | a reply, a website visit |
| `PROCEDURAL` | Learned workflow/policy knowledge | which signal converted |

`SignalEventRecord` is an immutable ledger keyed by an idempotency key. Suppression is
stored as a SHA-256 hash of the normalised email, so the raw address never needs to be
retained for opt-outs.

### Waterfall (`app/kernel/waterfall.py`)

`WaterfallEngine` runs `WaterfallStep` objects in ascending cost order. Each step can
declare a `RunCondition`, emit a `StepOutput`, and be followed by a `VerificationGate`
that either accepts the value or aborts the remaining steps. `WaterfallTrace` records the
cost and outcome of every step for evaluation.

### Durable workflow (`app/kernel/workflow.py`)

`DurableWorkflowEngine` executes a `WorkflowDefinition` step by step, persisting a
checkpoint after each step. A step may return:

- `Next(...)` to continue,
- `Interrupt(...)` to pause for human input (resumed with `send_signal`),
- `SleepUntil(...)` to pause until a timestamp (swept by `run_scheduler_tick`),
- `Complete(...)` or `Cancel(...)` to finish.

Cancellation and checkpoint writes are atomic, so a crash or duplicate worker cannot
double-send an outreach email.

### Assertions (`app/kernel/assertions.py`)

`AssertionKernel` is the zero-bypass gate applied to generated outreach:

- claims must reference whitelisted `HARD_FACT` values;
- AI clichés and unsupported promises are rejected;
- a jurisdiction-appropriate legal footer is required;
- company-level rates are locked for 7 days;
- gateway and catch-all mailbox pools are isolated.

Violations raise `AssertionViolation`; the agent runtime can repair the draft and retry.

### Agent runtime (`app/kernel/agent.py`, `app/kernel/eval_harness.py`)

`ConfigurableAgentRunner` wraps an OpenAI-compatible chat driver with sandboxed tools,
assertion self-repair and prompt-version tracking. `compute_human_edit_ratio` records how
much a human changed a generated draft, which feeds prompt calibration. The offline
golden suite in `examples/agent_eval_dataset.json` runs without network access.

## Track A workflows (`app/track_a/`)

`register_track_a_workflows` builds two durable workflows:

1. **`b2b_account_acquisition`** — customs signal → DNS/MX probe → website crawl → email
   pattern inference → verification gate → human form escalation (optional) → SDR draft
   → assertion gate → ESP dispatch → reply/bounce webhook handling → nurture.
2. **`rfq_triage`** — text/PDF/drawing input → document inspection → RFQ parser or VLM
   extractor → structured breakdown → human review interrupt → reply draft.

Supporting modules:

- `trade_signals.py`: shipment time-series analysis (`SINGLE_SUPPLIER_RISK`,
  `SHIPMENT_DROP`).
- `dns_probe.py`: MX fingerprinting and email permutation.
- `link_extractor.py`: SSRF-safe page fetching, obfuscated email extraction and CAPTCHA
  detection (escalates to manual review instead of bypassing).
- `esp_adapter.py`: Instantly/Smartlead clients, domain warm-up pools, circuit breaker and
  signed webhook processing.
- `nurture_and_eval.py`: dormant-account reactivation on factory events and
  signal-to-conversion attribution.
- `vlm_rfq.py`: multimodal extraction for scanned drawings, with a no-op fallback.

## Control plane

`app/api/routes.py` exposes the kernel over HTTP:

| Method | Path | Auth |
| :--- | :--- | :--- |
| `GET` | `/health` | none |
| `POST` | `/api/v1/factories` | admin key |
| `POST` | `/api/v1/trade/shipments` | admin key |
| `POST` | `/api/v1/workflows/account/start` | admin key |
| `POST` | `/api/v1/workflows/rfq/start` | admin key |
| `POST` | `/api/v1/workflows/{run_id}/signal` | admin key |
| `POST` | `/api/v1/events/factory` | admin key |
| `GET` | `/api/v1/eval/signals` | admin key |
| `POST` / `GET` | `/api/v1/domains` | admin key |
| `POST` | `/api/v1/webhooks/esp/{provider}` | HMAC signature |
| `POST` | `/api/v1/scheduler/tick` | admin key |
| `GET` | `/api/v1/memory/search` | admin key |
| `POST` | `/api/v1/suppression` | admin key |

Admin authentication accepts `X-API-Key: <key>` or `Authorization: Bearer <key>` and is
only enforced when `ADMIN_API_KEY` is set. ESP webhooks require an HMAC-SHA256 signature
over the raw request body using `ESP_WEBHOOK_SECRET`.

## Configuration

Configuration is read from environment variables, falling back to `.env` (see
`.env.example`). Important groups:

- storage: `SQLITE_DB_PATH`, `DATABASE_URL`, `REDIS_URL`
- outreach: `ESP_PROVIDER`, `ESP_API_KEY`, `ESP_CAMPAIGN_ID`, `ESP_WEBHOOK_SECRET`
- verification: `EMAIL_VERIFIER_PROVIDER`, `EMAIL_VERIFIER_API_KEY`
- LLM/VLM: `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `VLM_MODEL`
- security: `ADMIN_API_KEY`

Every external provider defaults to `noop`; the kernel remains fully testable without
keys or network access.

## Testing

```bash
python -m unittest discover -s tests -v
```

The suite covers crash recovery, checkpoint/idempotency, GDPR erasure, SSRF rejection,
CAPTCHA escalation, assertion violations, HMAC auth, vector memory fallback, VLM RFQ
handling and HTTP integration. Tests are offline by design.
