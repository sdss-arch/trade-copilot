<div align="center">

# Trade Copilot

**面向工业 B2B 客户开发与 RFQ 研判的工作流内核。**

[English](README.md) · [简体中文](README.zh-CN.md) · [文档中心](docs/README.md) · [架构设计](docs/architecture.md)

[![CI](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml)
[![CodeQL](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

</div>

Trade Copilot 为买家调研、开发信审核与报价准备提供 Python 工作流。
通过持久化执行状态、工厂知识库和明确的人工审核节点，连接外贸业务与 AI 能力，
提供命令行和 FastAPI 接口。

> **Alpha · Python 3.12+** — 当前适合开发与集成验证。API 使用 SQLite；
> PostgreSQL 适配器尚未接入运行时。

## 业务场景

| 工作流 | 处理内容 | 人工审核 |
| :--- | :--- | :--- |
| 客户开发 | 补全联系人、生成有事实依据的开发信，通过 ESP 投递 | 联系人补录、开发信批准 |
| RFQ 研判 | 从文本、PDF 或图纸中提取需求，准备报价回复 | 单价、付款条件与交期确认 |
| 客户再激活 | 根据工厂事件，为沉睡客户准备再次触达 | 再激活批准 |

## 设计概览

```mermaid
flowchart LR
    Entry["命令行 / HTTP API"] --> Workflows["客户开发与 RFQ 工作流"]
    Workflows --> Kernel["工作流内核"]
    Kernel --> State["SQLite 状态与检查点"]
    Workflows --> Review["人工审核"]
    Review --> Workflows
    Workflows --> Providers["模型 / 邮箱验证 / ESP"]
```

- **状态持久化**：保存检查点，支持暂停审批与定时恢复。
- **事实约束**：通过工厂事实断言、发送策略和抑制名单检查开发信。
- **成本控制**：按成本顺序查询，结合验证门与事实缓存减少重复补全。
- **本地验证**：提供 no-op 实现、离线测试与 Agent 评测集。

模块设计、数据模型与详细流程图见[架构文档](docs/architecture.md)。

## 快速开始

使用 Python 3.12+ 与虚拟环境。Windows 和 macOS/Linux 的环境设置见
[安装指南](docs/getting-started.md)。详细技术文档目前以英文维护。

```bash
git clone https://github.com/sdss-arch/trade-copilot.git
cd trade-copilot
python -m pip install -e ".[api,docs]"
python -m app.cli rfq-start --text "Quote 5000 SUS304 bolts, DIN 933"
```

工作流将停在 `WAITING_HUMAN`，待办动作为 `CONFIRM_QUOTATION_TERMS`。
此文本示例不需要提供商密钥。启动本地 API：

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

打开[交互式接口文档](http://127.0.0.1:8000/docs)，或继续阅读
[工作流操作示例](docs/getting-started.md#run-an-rfq-workflow)。

## 文档导航

| 文档 | 内容 |
| :--- | :--- |
| [安装与使用](docs/getting-started.md) | 环境配置、命令行示例、验证方法 |
| [配置参考](docs/configuration.md) | 环境变量与提供商行为 |
| [HTTP API](docs/api.md) | 接口清单、鉴权与请求示例 |
| [部署说明](docs/deployment.md) | 容器启动与当前运行限制 |
| [架构图集](docs/diagrams/README.md) | 技术框架图、技术逻辑图、业务架构图 |
| [架构设计](docs/architecture.md) | 模块职责、数据模型与工作流原理 |

[文档中心](docs/README.md)提供阅读路径与仓库结构说明。

## 项目状态

当前版本为 **0.2.1**，1.0 之前 API 兼容性可能调整。
PostgreSQL 运行时集成、版本化镜像与软件包发布、工作流不变量测试仍是后续工作。
版本变化见[更新日志](CHANGELOG.md)。

管理接口鉴权和 webhook 签名校验仅在配置对应密钥后启用。
连接外部系统前，请阅读[配置参考](docs/configuration.md)与
[运行限制](docs/deployment.md#current-limits)。

## 参与贡献

[贡献指南](CONTRIBUTING.md) · [安全政策](SECURITY.md) · [行为准则](CODE_OF_CONDUCT.md)

采用 [Apache-2.0](LICENSE) 许可证。第三方依赖见[依赖声明](THIRD_PARTY_NOTICES.md)。
