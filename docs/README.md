# Documentation / 文档中心

[English overview](../README.md) · [中文概览](../README.zh-CN.md)

Guides describe the current implementation. Technical guides are maintained in
English; the architecture diagram collection uses Chinese captions. Both repository
overviews follow the same structure.

## Reading paths / 阅读路径

| Your task / 你的目标 | Start here / 阅读入口 |
| :--- | :--- |
| Evaluate the project / 了解项目 | [Overview](../README.md) → [Current limits](deployment.md#current-limits) |
| Run a workflow / 运行工作流 | [Getting started](getting-started.md) → [Configuration](configuration.md) |
| Integrate a service / 对接服务 | [HTTP API](api.md) → [Configuration](configuration.md) |
| Understand the internals / 理解实现 | [Architecture diagrams / 架构图集](diagrams/README.md) → [Architecture](architecture.md) |
| Prepare a deployment / 准备部署 | [Deployment](deployment.md) → [Security policy](../SECURITY.md) |
| Contribute / 参与开发 | [Contributing](../CONTRIBUTING.md) → [Changelog](../CHANGELOG.md) |

## Guides / 文档目录

- [Getting started](getting-started.md): installation, RFQ walkthrough, CLI examples and checks.
- [Configuration](configuration.md): settings precedence, storage and provider variables.
- [HTTP API](api.md): authentication, endpoints and RFQ request examples.
- [Deployment](deployment.md): containers, persistence and operational boundaries.
- [Architecture diagrams / 架构图集](diagrams/README.md): technical framework, execution logic and business architecture.
- [Architecture](architecture.md): technology stack, modules, data model and state machines.

## Repository map / 仓库结构

```text
app/
  api/           HTTP routes and request models
  core/          Settings, security helpers and rate limiting
  kernel/        Storage, ontology, workflows, assertions and agent runtime
  schemas/       Shared business models
  services/      Document, email and RFQ utilities
  track_a/       B2B workflows and provider integrations
  cli.py         Command-line interface
  main.py        FastAPI entry point
docs/            Guides and reference documentation
examples/        Sample factory knowledge, shipments and evaluation cases
migrations/      PostgreSQL schema; not used by the current API runtime
scripts/         Dependency license audit
tests/           Offline unit and integration tests
.github/         CI, security analysis and contribution templates
```

## Policies / 项目规范

[Contributing](../CONTRIBUTING.md) · [Security](../SECURITY.md) ·
[Code of conduct](../CODE_OF_CONDUCT.md) · [License](../LICENSE) ·
[Dependency notices](../THIRD_PARTY_NOTICES.md)
