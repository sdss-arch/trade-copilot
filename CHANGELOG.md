# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Documentation

- Added technical framework, execution logic and business architecture diagrams with
  editable draw.io sources and SVG/PNG exports.
- Simplified the English and Chinese READMEs and organized detailed guides under `docs/`.

## [0.2.1] - 2026-12-03

### Changed

- Sample fixtures and tests now use reserved `.example` domains instead of
  real-looking company domains. No behavioural change.

### Documentation

- Added a technology stack table, system architecture diagram, request lifecycle,
  ER diagram, workflow state machine, account-acquisition and RFQ-triage flowcharts,
  waterfall flow and deployment topology.
- Added matching architecture and workflow diagrams to both READMEs.

## [0.2.0] - 2026-12-02

### Added

- Event-sourced kernel store with SQLite and PostgreSQL + `pgvector` backends.
- Entity graph, triple memory (`HARD_FACT` / `EPISODIC` / `PROCEDURAL`) and immutable
  signal ledger with GDPR hash suppression.
- Declarative cost-ordered waterfall engine with verification gates.
- Durable workflow engine with checkpoints, human-in-the-loop interrupts, timers and
  atomic cancellation.
- Deterministic assertion kernel with hard-fact whitelisting, anti-cliché checks,
  legal footer, 7-day rate lock and sending-pool isolation.
- Track A workflows: trade signals, DNS/MX probing, SDR agent, ESP adapters, RFQ
  parsing (text, PDF and scanned drawings) and nurture/reactivation.
- FastAPI control plane with HMAC webhook authentication and `X-API-Key` admin guard.
- Offline golden evaluation harness and 22 unit/integration tests.
- Apache-2.0 license, contribution guide, security policy and changelog.
- GitHub Actions CI, CodeQL, Dependabot and issue/PR templates.
