# Trade Copilot — 外贸 AI 内核

**Track A：B2B 工业外贸 AI SDR + RFQ 智能研判。**

[![CI](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/ci.yml)
[![CodeQL](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml/badge.svg)](https://github.com/sdss-arch/trade-copilot/actions/workflows/codeql.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)

一个事件溯源、可持久化工作流的 B2B 工业外贸自动化内核。它把确定性的合规护栏与
按成本排序的信息补全、人工审核工作流结合起来，让 AI SDR 能够调研买家、验证联系人、
撰写有事实依据的开发信、处理复杂 RFQ 并持续跟进，同时不会丢失状态或编造工厂能力。

> 状态：**alpha**。内核与工作流已可运行，但 1.0 之前 API 仍可能调整。

[English README](README.md)

## 为什么需要它

工业 B2B 冷启动开发信经常败在几个可预测的问题上：联系人不对、文案空泛、承诺无法
验证、发信域名被共用、进程重启后跟进中断。本项目把这些当作内核问题而不是提示词问题：

- **持久化工作流**：每一步都有检查点，可跨进程重启、等待人工审批、由 webhook 或定时器唤醒。
- **确定性断言**：没有工厂硬事实支撑的承诺会被拒绝，并按司法辖区追加合规页脚。
- **按成本排序的瀑布流补全**：找到已验证联系人后立即短路，避免无谓开销。
- **可审计记忆**：硬事实、情景观察、流程经验分层存储；退订使用哈希抑制。
- **默认安全**：SSRF 防护、遇到验证码转人工而非绕过、HMAC webhook、常量时间密钥校验；
  未配置密钥时自动使用 `noop` 实现。

## 主要能力

- 事件溯源内核存储：默认 SQLite；另提供 PostgreSQL + `pgvector` 结构与适配器，供生产部署
  使用（尚未接入 API 运行时）。
- 实体图谱与三层记忆：`HARD_FACT` / `EPISODIC` / `PROCEDURAL`。
- 不可变信号账本，支持幂等键与 GDPR 哈希抑制。
- 声明式瀑布流引擎，支持 `RunCondition`、成本追踪与验证门。
- 持久化工作流：检查点、人工中断、`SleepUntil` 定时器、原子取消。
- 断言内核：硬事实白名单、反 AI 套话、合规页脚、7 天报价锁定、发信池隔离。
- Track A 工作流：海关信号、DNS/MX 探测、官网抓取、邮箱模式推断、验证门、SDR 起草、
  ESP 投递、回复处理与培育。
- RFQ 研判：文本、PDF、扫描图纸（VLM），支持人工复核。
- FastAPI 控制面：管理员 API Key 与 HMAC 签名的 ESP webhook。
- 离线黄金评测集与 22 个单元/集成测试。

## 技术栈

| 层次 | 选型 |
| :--- | :--- |
| 语言 / 运行时 | Python 3.12+、`asyncio` |
| HTTP 控制面 | FastAPI + Uvicorn |
| 数据模型 | Pydantic v2 |
| 默认存储 | SQLite（`sqlite3`），零配置、完全离线 |
| 生产存储 | PostgreSQL 16 + `pgvector` 结构与异步适配器（尚未接入 API 运行时） |
| HTTP / 抓取 | `httpx`、BeautifulSoup4 |
| 文档处理 | `pypdf`、`python-docx`、`pypdfium2`；测试图片用 Pillow |
| LLM / VLM | 任意 OpenAI 兼容的对话或视觉接口 |
| 触达提供商 | Instantly、Smartlead、MillionVerifier（默认 `noop`） |
| 交付 | Docker（非 root 镜像）与 Docker Compose |
| 质量 | `unittest`、GitHub Actions、CodeQL、Dependabot |

## 架构

```mermaid
flowchart TB
    subgraph Clients["客户端"]
        CLI["CLI<br/>app.cli"]
        HTTP["HTTP 客户端"]
        ESPWH["ESP webhook"]
    end

    subgraph ControlPlane["控制面"]
        API["FastAPI 路由<br/>管理员 API Key + HMAC"]
        SCHED["调度 tick<br/>定时器扫描"]
    end

    subgraph Kernel["内核 · app/kernel"]
        WF["持久化工作流引擎<br/>检查点 · 中断 · 定时器"]
        WFALL["瀑布流引擎<br/>按成本排序补全"]
        ASSERT["断言内核<br/>硬事实 · 合规"]
        AGENT["Agent 运行时<br/>工具 · 自修复"]
        ONTO["本体 + 记忆<br/>HARD_FACT · EPISODIC · PROCEDURAL"]
        STORE["KernelStore<br/>默认 SQLite"]
    end

    subgraph TrackA["Track A · app/track_a"]
        SDR["客户开发"]
        RFQ["RFQ 研判"]
        REACT["再激活"]
    end

    subgraph Providers["外部提供商 · 默认 noop"]
        LLM["OpenAI 兼容<br/>LLM / VLM"]
        VERIFY["邮箱验证<br/>MillionVerifier"]
        SEND["ESP<br/>Instantly / Smartlead"]
        WEB["官网 · DNS · 海关数据"]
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

```text
app/
  core/        配置、HMAC/API Key 安全、异步限流
  kernel/      存储、本体、瀑布流、持久化工作流、断言、Agent
  schemas/     Pydantic v2 模型
  services/    邮件、文档、RFQ、司法辖区与合规工具
  track_a/     B2B 工业外贸工作流与集成
  api/         FastAPI 控制面
  cli.py       命令行入口
```

模块级设计、数据模型与详细流程图见 [docs/architecture.md](docs/architecture.md)。

## 核心工作流

### 客户开发

```mermaid
flowchart TD
    A["开始<br/>公司域名 + 工厂知识库"] --> B["enrich_kp<br/>海关信号 + 实体写入"]
    B --> C["按成本排序的瀑布流<br/>缓存 → DNS/MX → 抓取 → 模式推断 → 人工表单"]
    C --> D{"找到已验证 KP 邮箱？"}
    D -- 否 --> E["中断<br/>PROVIDE_KP_EMAIL_OR_MANUAL_FORM"]
    E -- 人工提供邮箱 --> F
    E -- HUMAN_REJECTED --> X["取消"]
    D -- 是 --> F["draft_outreach<br/>SDR Agent + 断言自修复"]
    F --> G["assert_and_gate<br/>硬事实 · 页脚 · 报价锁定 · 发信池隔离"]
    G -- 违规 --> X
    G --> H["中断<br/>APPROVE_OUTREACH"]
    H -- HUMAN_REJECTED --> X
    H -- 批准 --> I["dispatch_and_schedule<br/>健康域名 + ESP 投递"]
    I --> J["SleepUntil<br/>跟进定时器"]
    J --> K{"已回复或退订？"}
    K -- 是 --> X
    K -- 否 --> L["完成"]
```

### RFQ 研判

```mermaid
flowchart TD
    A["RFQ<br/>文本 / PDF / 扫描图纸"] --> B["parse_rfq<br/>文档检查"]
    B --> C{"输入类型"}
    C -- 文本 / PDF --> D["规则解析器"]
    C -- 扫描图纸 --> E["VLM 抽取器<br/>no-op 兜底"]
    D --> F["结构化拆解<br/>+ 缺失信息提示"]
    E --> F
    F --> G["中断<br/>CONFIRM_QUOTATION_TERMS"]
    G -- HUMAN_REJECTED --> X["取消"]
    G -- 单价 / 付款 / 交期 --> H["finalize_quotation<br/>人工确认后的回复"]
    H --> I["完成"]
```

## 快速开始

要求 **Python 3.12+**。

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -e ".[api,docs,dev]"

cp .env.example .env   # 可选；切勿提交 .env
```

运行检查：

```bash
python -m unittest discover -s tests -v
python scripts/check_licenses.py --extras api,docs
```

启动 API：

```bash
uvicorn app.main:app --reload
# http://127.0.0.1:8000/health
# http://127.0.0.1:8000/docs
```

默认使用 SQLite 与 `noop` 提供商，无需任何 API Key 即可运行。

## Docker

```bash
docker compose up --build
```

会构建并启动 API，地址 `http://localhost:8000`，并用命名卷把 SQLite 数据库持久化到
`/data/trade_copilot.db`。

如需 PostgreSQL + `pgvector`，请执行 `migrations/001_postgres_kernel.sql` 并使用
`PostgresKernelStore`；该适配器已包含，但尚未接入 FastAPI 运行时。

## 命令行

```bash
# 分析海关出货 CSV，输出采购信号
python -m app.cli ingest-shipments examples/sample_shipments.csv

# 启动客户开发工作流
python -m app.cli run-account acme-industrial.example \
  --factory-json examples/sample_factory_kb.json

# 查看运行状态与检查点
python -m app.cli run-status <run_id>

# 用外部信号恢复暂停的工作流
python -m app.cli signal <run_id> HUMAN_APPROVED --payload '{"approved": true}'

# 从文本 / PDF / 图纸启动 RFQ 研判
python -m app.cli rfq-start --text "需要 5000 个 SUS304 外六角螺栓，DIN 933"
python -m app.cli rfq-start --file rfq.pdf --factory-json examples/sample_factory_kb.json

# 发信域名健康度
python -m app.cli domain-add send1.example.com --pool new_warmup --daily-limit 30
python -m app.cli domain-list

# 运维
python -m app.cli tick-timers
python -m app.cli eval-signals
python -m app.cli agent-eval --prompt-version sdr_v1_engineer
```

## 配置

复制 `.env.example` 为 `.env`，只填写需要的项。主要变量：

| 变量 | 用途 | 默认值 |
| :--- | :--- | :--- |
| `SQLITE_DB_PATH` | 本地内核数据库 | `./trade_copilot.db` |
| `DATABASE_URL` | PostgreSQL + pgvector 连接串（预留） | 本地开发串 |
| `REDIS_URL` | Redis 连接串（预留） | 未设置 |
| `EMAIL_VERIFIER_PROVIDER` | `noop` 或 `millionverifier` | `noop` |
| `ESP_PROVIDER` | `noop`、`instantly` 或 `smartlead` | `noop` |
| `ADMIN_API_KEY` | 管理接口鉴权 | 未设置 |
| `ESP_WEBHOOK_SECRET` | ESP webhook 的 HMAC 密钥 | 未设置 |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | OpenAI 兼容对话模型 | 未设置 |
| `VLM_MODEL` | 扫描图纸视觉模型 | `gpt-4o-mini` |

未配置的提供商使用 no-op 实现，因此测试无需网络和密钥。

## HTTP API

| 方法 | 路径 | 鉴权 |
| :--- | :--- | :--- |
| `GET` | `/health` | 无 |
| `POST` | `/api/v1/factories` | 管理员 |
| `POST` | `/api/v1/trade/shipments` | 管理员 |
| `POST` | `/api/v1/workflows/account/start` | 管理员 |
| `POST` | `/api/v1/workflows/rfq/start` | 管理员 |
| `POST` | `/api/v1/workflows/{run_id}/signal` | 管理员 |
| `POST` | `/api/v1/events/factory` | 管理员 |
| `GET` | `/api/v1/eval/signals` | 管理员 |
| `POST` / `GET` | `/api/v1/domains` | 管理员 |
| `POST` | `/api/v1/webhooks/esp/{provider}` | HMAC |
| `POST` | `/api/v1/scheduler/tick` | 管理员 |
| `GET` | `/api/v1/memory/search` | 管理员 |
| `POST` | `/api/v1/suppression` | 管理员 |

配置 `ADMIN_API_KEY` 后，管理接口接受 `X-API-Key: <key>` 或
`Authorization: Bearer <key>`。

## 项目结构

```text
app/                  应用代码
docs/                 架构文档
examples/             示例工厂知识库、出货 CSV、评测集
migrations/           PostgreSQL + pgvector 结构
scripts/              许可证审计
tests/                离线测试
Dockerfile            容器镜像（非 root 用户）
docker-compose.yml    API 服务与持久化 SQLite 卷
pyproject.toml        包元数据与依赖
```

## 路线图

- 将 PostgreSQL + `pgvector` 适配器接入 FastAPI 运行时，并补充迁移工具。
- 扩充离线评测集，为工作流/断言不变量增加属性测试。
- 发布带版本号的 Docker 镜像与 Python 包。
- 增加 Instantly、Smartlead、MillionVerifier、OpenAI 兼容模型之外的提供商适配器。

## 安全

请阅读 [SECURITY.md](SECURITY.md)。不要提交 `.env`、API Key、真实客户邮箱或私有域名。
安全漏洞请通过 GitHub Security Advisories 私下报告。

## 贡献

欢迎贡献。开发环境、检查项与评审要求见 [CONTRIBUTING.md](CONTRIBUTING.md)，并请遵守
[行为准则](CODE_OF_CONDUCT.md)。

## 许可证

本项目采用 [Apache License 2.0](LICENSE)。第三方依赖许可证见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
