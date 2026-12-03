# 架构图集

[文档中心](../README.md) / 架构图集

| 图示 | 内容 | 可编辑源文件 | 图片 |
| :--- | :--- | :--- | :--- |
| [技术框架图](#技术框架图) | 技术分层、模块与数据存储 | [draw.io](technical-framework.drawio) | [SVG](technical-framework.svg) · [PNG](technical-framework.png) |
| [技术逻辑图](#技术逻辑图) | 节点执行、状态分支与信号恢复 | [draw.io](technical-logic.drawio) | [SVG](technical-logic.svg) · [PNG](technical-logic.png) |
| [业务架构图](#业务架构图) | 业务角色、三类工作流与共享支撑 | [draw.io](business-architecture.drawio) | [SVG](business-architecture.svg) · [PNG](business-architecture.png) |

图示以当前实现为准，使用统一的分层、对齐与分区配色。详细实现见[架构文档](../architecture.md)。

## 技术框架图

![Trade Copilot 技术框架图](technical-framework.png)

CLI 直接构建业务运行时；HTTP 请求经过 FastAPI。三个工作流共享持久化工作流、
瀑布流、Agent、断言与本体记忆。默认存储为 SQLite，PostgreSQL 适配器尚未接入。
API Key 与 HMAC 校验仅在配置对应密钥时启用。

对应代码：[API](../../app/api/routes.py) · [业务编排](../../app/track_a/workflows.py) ·
[内核](../../app/kernel/) · [配置与安全](../../app/core/)

## 技术逻辑图

![Trade Copilot 技术逻辑图](technical-logic.png)

正常节点返回后保存检查点与运行状态；节点异常标记为 `FAILED`。
人工输入与显式定时扫描通过信号恢复执行，ESP 事件去重后按账号匹配取消活跃工作流，
并按事件更新抑制名单、域名健康与结果归因。

外部调用和检查点不在同一事务，系统不保证外部投递恰好一次。
定时扫描需由调用方显式触发，仓库尚未提供专用审批界面。

对应代码：[工作流引擎](../../app/kernel/workflow.py) · [定时扫描](../../app/track_a/worker.py) ·
[ESP 事件处理](../../app/track_a/esp_adapter.py)

## 业务架构图

![Trade Copilot 业务架构图](business-architecture.png)

客户开发、RFQ 研判、客户再激活共享工厂知识、联系策略和客户记忆。
琥珀色表示人工环节；参与角色表示业务职责，当前尚未实现角色权限体系。

RFQ 产出为回复草稿，不会自动发送报价邮件。客户开发到期后执行跟进检查，
完成时设置 `followup_ready`，不代表自动发送下一封邮件。客户再激活复用投递与跟进节点。
订单、合同、收款和物流交付不属于当前范围。

对应代码：[业务工作流](../../app/track_a/workflows.py) ·
[工厂事件与结果归因](../../app/track_a/nurture_and_eval.py) ·
[工厂知识模型](../../app/schemas/b2b.py)

## 编辑与导出

- **修改布局与内容**：编辑 [render_architecture.py](../../scripts/render_architecture.py)，重新生成三张图。
- **手动编辑**：在 diagrams.net / draw.io 中打开对应 `.drawio` 文件，可编辑模块、文字与连线。
- **引用图片**：SVG 适合缩放展示；3200 像素宽 PNG 适合文档、演示稿与直接分享。

生成脚本使用现有开发依赖 Pillow，需要系统安装 Microsoft YaHei、Noto Sans CJK 或 PingFang 中文字体。
在仓库根目录运行：

```bash
python -m pip install -e ".[dev]"
python scripts/render_architecture.py
```

脚本是仓库内图示的统一来源。手动修改 draw.io 文件后，后续重新生成会覆盖导出文件。
