<div align="center">

# Trade Copilot

**A workflow kernel for industrial B2B sales and RFQ triage.**

[English](README.md) · [简体中文](README.zh-CN.md) · [Documentation](docs/README.md) · [Architecture](docs/architecture.md)

[![CI](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml)
[![CodeQL](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

</div>

Trade Copilot provides Python workflows for buyer research, outreach review and quotation
preparation. It combines persisted execution state, factory knowledge and explicit human
review steps, exposed through a CLI and a FastAPI service.

> **Alpha · Python 3.12+** — For development and integration evaluation. The API currently
> uses SQLite; the PostgreSQL adapter is not connected to the runtime.

## Workflows

| Workflow | What it does | Human review |
| :--- | :--- | :--- |
| Account acquisition | Enrich contacts, draft grounded outreach and dispatch through an ESP | Missing contacts and outreach approval |
| RFQ triage | Extract requirements from text, PDF or drawings and prepare a quotation reply | Price, payment terms and lead time |
| Account reactivation | Use factory events to prepare outreach to dormant accounts | Reactivation approval |

## Design

```mermaid
flowchart LR
    Entry["CLI / HTTP API"] --> Workflows["Sales and RFQ workflows"]
    Workflows --> Kernel["Workflow kernel"]
    Kernel --> State["SQLite state and checkpoints"]
    Workflows --> Review["Human review"]
    Review --> Workflows
    Workflows --> Providers["LLM / email verification / ESP"]
```

- **Persisted execution** — checkpoints, approval pauses and timer-based resumption.
- **Grounded outreach** — factory-fact assertions, sending policies and suppression checks.
- **Controlled enrichment** — cost-ordered lookups with verification gates and cached facts.
- **Local evaluation** — no-op providers and an offline test and agent-evaluation suite.

Implementation details live in the [architecture guide](docs/architecture.md).

## Quick start

Use Python 3.12+ in a virtual environment. See [environment setup](docs/getting-started.md)
for Windows and macOS/Linux instructions.

```bash
git clone https://github.com/sdss-arch/trade-copilot.git
cd trade-copilot
python -m pip install -e ".[api,docs]"
python -m app.cli rfq-start --text "Quote 5000 SUS304 bolts, DIN 933"
```

The run pauses at `WAITING_HUMAN` with `required_action: CONFIRM_QUOTATION_TERMS`.
This text example needs no provider credentials. To start the local API:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [API docs](http://127.0.0.1:8000/docs), or continue with the
[workflow walkthrough](docs/getting-started.md#run-an-rfq-workflow).

## Documentation

| Guide | Contents |
| :--- | :--- |
| [Getting started](docs/getting-started.md) | Installation, CLI examples and verification |
| [Configuration](docs/configuration.md) | Environment variables and provider behavior |
| [HTTP API](docs/api.md) | Endpoints, authentication and request examples |
| [Deployment](docs/deployment.md) | Containers and current operational limits |
| [Architecture diagrams](docs/diagrams/README.md) | Three Chinese-labeled views: technical framework, execution logic and business architecture |
| [Architecture](docs/architecture.md) | Modules, data model and workflow internals |

The [documentation index](docs/README.md) includes reading paths and a repository map.

## Project status

Current release: **0.2.1**. APIs may change before 1.0. PostgreSQL runtime integration,
versioned image/package publishing and expanded invariant testing remain planned work.
See the [changelog](CHANGELOG.md).

Management authentication and webhook signatures are enforced only when their respective
secrets are configured. Review [configuration](docs/configuration.md) and
[deployment limits](docs/deployment.md#current-limits) before connecting external systems.

## Contributing

[Contribution guide](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Code of conduct](CODE_OF_CONDUCT.md)

Licensed under [Apache-2.0](LICENSE). See [dependency notices](THIRD_PARTY_NOTICES.md).
