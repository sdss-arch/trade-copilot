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

## Tech stack

| Layer | Technology | Role |
| :--- | :--- | :--- |
| Runtime | Python 3.12+, `asyncio` | async workflow nodes and I/O |
| Control plane | FastAPI + Uvicorn | HTTP API, OpenAPI docs, webhook ingress |
| Models | Pydantic v2 | request/response and kernel records |
| Default store | SQLite (`sqlite3`) | local kernel database, offline tests |
| Production store | PostgreSQL + `pgvector` | schema and async adapter, not yet wired into the API runtime |
| HTTP / parsing | `httpx`, BeautifulSoup4 | website crawl, provider calls, HTML parsing |
| Documents | `pypdf`, `python-docx`, `pypdfium2` | PDF/DOCX text and page rendering |
| LLM / VLM | OpenAI-compatible endpoints | SDR drafting, RFQ extraction, evaluation |
| Outreach | Instantly / Smartlead / MillionVerifier | ESP dispatch and email verification |
| Tooling | `unittest`, GitHub Actions, CodeQL, Dependabot | tests, CI, static security analysis |

Every provider client has a `noop` implementation, so the kernel and test suite run without
network access or credentials.

## System overview

```mermaid
flowchart TB
    subgraph Clients["Clients"]
        CLI["CLI<br/>app.cli"]
        HTTP["HTTP clients"]
        ESPWH["ESP webhooks"]
    end

    subgraph ControlPlane["Control plane"]
        API["FastAPI routes<br/>admin API key + HMAC"]
        SCHED["Scheduler tick<br/>timer sweep"]
    end

    subgraph Kernel["Kernel"]
        WF["Durable workflow engine<br/>checkpoints · interrupts · timers"]
        WFALL["Waterfall engine<br/>cost-ordered enrichment"]
        ASSERT["Assertion kernel<br/>hard facts · compliance"]
        AGENT["Agent runtime<br/>tools · self-repair"]
        ONTO["Ontology + memory<br/>HARD_FACT · EPISODIC · PROCEDURAL"]
        STORE["KernelStore<br/>SQLite by default"]
    end

    subgraph TrackA["Track A workflows"]
        SDR["Account acquisition"]
        RFQ["RFQ triage"]
        REACT["Reactivation"]
    end

    subgraph Providers["External providers (noop by default)"]
        LLM["OpenAI-compatible<br/>LLM / VLM"]
        VERIFY["Email verifier"]
        SEND["ESP"]
        WEB["Websites · DNS · customs data"]
    end

    CLI --> WF
    CLI --> ONTO
    HTTP --> API
    ESPWH --> API
    API --> WF
    API --> ONTO
    SCHED --> WF

    WF --> SDR
    WF --> RFQ
    WF --> REACT
    SDR --> WFALL
    SDR --> AGENT
    SDR --> ASSERT
    RFQ --> AGENT
    REACT --> SEND

    WFALL --> ONTO
    ASSERT --> ONTO
    AGENT --> ONTO
    ONTO --> STORE

    SDR --> WEB
    SDR --> VERIFY
    SDR --> SEND
    AGENT --> LLM
    RFQ --> LLM
```

### Request lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant A as FastAPI route
    participant E as DurableWorkflowEngine
    participant S as KernelStore
    participant N as Node handler

    C->>A: POST /api/v1/workflows/account/start
    A->>E: start(workflow_name, initial_state)
    E->>S: INSERT workflow_runs (RUNNING)
    loop until Interrupt / SleepUntil / Complete / Cancel
        E->>N: await node(state)
        N-->>E: transition
        E->>S: INSERT workflow_checkpoints
        E->>S: UPDATE workflow_runs status
    end
    E-->>A: WorkflowRun(run_id, status)
    A-->>C: JSON response
```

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

### Data model

The SQLite schema is created on startup from `app/kernel/storage.py`:

```mermaid
erDiagram
    ENTITIES ||--o{ ENTITY_RELATIONS : "source"
    ENTITIES ||--o{ ENTITY_RELATIONS : "target"
    ENTITIES ||--o{ SIGNAL_EVENTS : "emits"
    ENTITIES ||--o{ MEMORY_FACTS : "owns"
    ENTITIES ||--o{ ENTITY_EMBEDDINGS : "indexes"
    ENTITIES ||--o{ WORKFLOW_RUNS : "subject"
    WORKFLOW_RUNS ||--o{ WORKFLOW_CHECKPOINTS : "snapshots"
    WORKFLOW_RUNS ||--o{ WORKFLOW_SIGNALS : "signals"

    ENTITIES {
        text id PK
        text entity_type
        text canonical_key
        text display_name
        text priority_tier
    }

    ENTITY_RELATIONS {
        text id PK
        text source_id FK
        text target_id FK
        text relation_type
        real weight
    }

    SIGNAL_EVENTS {
        text id PK
        text entity_id FK
        text signal_type
        text idempotency_key
        real signal_strength
    }

    MEMORY_FACTS {
        text id PK
        text entity_id FK
        text memory_kind
        text fact_key
        text fact_value
        real confidence
    }

    WORKFLOW_RUNS {
        text run_id PK
        text workflow_name
        text subject_entity_id FK
        text current_node
        text status
        text wake_at
    }

    WORKFLOW_CHECKPOINTS {
        text id PK
        text run_id FK
        int step_seq
        text node_name
    }

    WORKFLOW_SIGNALS {
        text id PK
        text run_id FK
        text signal_name
    }

    ENTITY_EMBEDDINGS {
        text id PK
        text entity_id FK
        text chunk_key
        text content
    }
```

`suppression_hashes` and `sending_domains` are standalone tables keyed by
`(email_hash, scope)` and `domain` respectively.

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
that either accepts a candidate and short-circuits the remaining steps, or lets the
waterfall continue. `WaterfallTrace` records the cost and outcome of every step.

```mermaid
flowchart TD
    CTX["WaterfallContext<br/>domain · website · target person"] --> SORT["Sort steps by cost_units"]
    SORT --> LOOP{"Step left?"}
    LOOP -- no --> NONE["Trace<br/>no verified value"]
    LOOP -- yes --> COND{"should_run?"}
    COND -- no --> LOOP
    COND -- yes --> LIMIT{"Rate limit ok?"}
    LIMIT -- no --> LOOP
    LIMIT -- yes --> RUN["Execute step<br/>accumulate cost + metadata"]
    RUN --> CAND{"Candidates?"}
    CAND -- no --> LOOP
    CAND -- yes --> GATE{"VerificationGate"}
    GATE -- fail --> LOOP
    GATE -- pass --> FOUND["Trace<br/>verified value · winning step · short-circuited"]
```

Track A uses this cost ladder:

| Order | Step | Cost units |
| :--- | :--- | :--- |
| 1 | `cache_fact_lookup` | 0.0 |
| 2 | `dns_mx_gateway_probe` | 0.1 |
| 3 | `company_website_crawl` | 1.0 |
| 4 | `domain_pattern_permutator` | 2.0 |
| 5 | `human_contact_form_escalation` | 5.0 |

### Durable workflow (`app/kernel/workflow.py`)

`DurableWorkflowEngine` executes a `WorkflowDefinition` step by step, persisting a
checkpoint after each step. A step may return:

- `Next(...)` to continue,
- `Interrupt(...)` to pause for human input (resumed with `send_signal`),
- `SleepUntil(...)` to pause until a timestamp (swept by `run_scheduler_tick`),
- `Complete(...)` or `Cancel(...)` to finish.

The persisted run state machine is:

```mermaid
stateDiagram-v2
    [*] --> RUNNING
    RUNNING --> RUNNING : Next
    RUNNING --> WAITING_HUMAN : Interrupt
    RUNNING --> WAITING_TIMER : SleepUntil
    RUNNING --> COMPLETED : Complete
    RUNNING --> CANCELLED : Cancel
    RUNNING --> FAILED : unhandled exception
    WAITING_HUMAN --> RUNNING : send_signal
    WAITING_TIMER --> RUNNING : scheduler tick
    WAITING_HUMAN --> CANCELLED : cancel_active_for_entity
    WAITING_TIMER --> CANCELLED : cancel_active_for_entity
    COMPLETED --> [*]
    CANCELLED --> [*]
    FAILED --> [*]
```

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

### Account acquisition flow

```mermaid
flowchart TD
    START(["start<br/>company_domain + factory_entity_id"]) --> ENRICH["enrich_kp<br/>upsert account · run waterfall"]
    ENRICH --> TRACE{"trace.verified_value?"}
    TRACE -- yes --> DRAFT["draft_outreach<br/>SDR agent drafts · assertion self-repair"]
    TRACE -- no --> HUMAN_KP["WAITING_HUMAN<br/>PROVIDE_KP_EMAIL_OR_MANUAL_FORM"]
    HUMAN_KP -- "signal: kp_email" --> DRAFT
    HUMAN_KP -- "HUMAN_REJECTED" --> CANCEL(["Cancelled"])
    DRAFT --> ASSERT["assert_and_gate<br/>hard facts · footer · rate lock · pool isolation"]
    ASSERT -- "violation" --> CANCEL
    ASSERT --> APPROVE["WAITING_HUMAN<br/>APPROVE_OUTREACH"]
    APPROVE -- "HUMAN_REJECTED" --> CANCEL
    APPROVE -- "approved" --> DISPATCH["dispatch_and_schedule<br/>select domain · ESP send · record signal"]
    DISPATCH -- "no healthy domain / ESP error" --> PROVISION["WAITING_HUMAN<br/>PROVISION_OR_RESET_SENDING_DOMAIN"]
    PROVISION --> DISPATCH
    DISPATCH --> TIMER["WAITING_TIMER<br/>SleepUntil(wake_at)"]
    TIMER --> FOLLOW["followup_check"]
    FOLLOW -- "reply / unsubscribe" --> CANCEL
    FOLLOW -- "no reply" --> DONE(["Completed"])
```

### RFQ triage flow

```mermaid
flowchart TD
    START(["rfq-start<br/>raw_text or file_path"]) --> PARSE["parse_rfq<br/>inspect document"]
    PARSE --> KIND{"artifact type"}
    KIND -- "text / PDF" --> RULE["Rule-based RFQ parser"]
    KIND -- "scanned drawing" --> VLM["VLM extractor<br/>no-op fallback"]
    RULE --> BREAKDOWN["Structured RFQ breakdown<br/>+ missing-info warnings"]
    VLM --> BREAKDOWN
    BREAKDOWN --> REVIEW["WAITING_HUMAN<br/>CONFIRM_QUOTATION_TERMS"]
    REVIEW -- "HUMAN_REJECTED" --> CANCEL(["Cancelled"])
    REVIEW -- "price / payment / lead time" --> FINAL["finalize_quotation<br/>human-verified reply"]
    FINAL --> DONE(["Completed"])
```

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

## Deployment topology

```mermaid
flowchart LR
    USER["Operator / API client"] --> API["api container<br/>uvicorn · non-root"]
    ESP["ESP provider"] -->|signed webhook| API
    API --> VOL[("appdata volume<br/>trade_copilot.db")]
    API -.-> EXT["LLM · verifier · ESP<br/>optional credentials"]
    API -.-> PG[("PostgreSQL + pgvector<br/>adapter available, not wired")]
```

`docker compose up --build` starts the API with a named volume for SQLite. The PostgreSQL
adapter and migration are present for production work, but the FastAPI runtime currently
uses `KernelStore` (SQLite).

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
