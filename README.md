# OrderGuard：具有记忆和证据约束的商家运营 Agent

面向电商运营的本地演示项目：查询订单与物流、解释异常检测证据、承接多轮追问，并在明确确认后生成处置建议。使用 LangChain 原生工具调用循环，确定性业务规则负责超时检测、状态迁移、计划校验和审批约束。

本项目是可运行的 Agent 工程 MVP。使用 Seed 数据和固定 local/test 身份，没有接入真实电商平台、正式登录系统或真实通知发送。

## 核心能力

- 一个公共 Agent 工厂、对话与调查两种输出模式：`ChatReplyResponse` 和 `ActionPlan`。
- 结构化意图、关联子问题、对象切换、缺失槽位补齐和歧义澄清。
- 标准 stdio MCP 独立子进程：启动时发现六个业务工具，对话和调查均通过网关查询；失败时不回退到本地 SQL。
- PostgreSQL Checkpointer 保存会话；PostgresStore 按租户和操作者保存可删除的表达偏好。
- 默认保留最近六轮完整工具交互；旧轮次生成有界的请求摘录摘要并实际删除消息。模型输入设置保守预算。
- 只用本轮工具结果验证来源；历史物流不替代最新查询。结构化输出失败最多进行一次独立格式整理。
- HMAC 调查确认凭据绑定会话、身份、Case 和版本，五分钟有效；确认动作在独立接口执行。
- 调查采用短事务领取、无锁模型调用、版本核验保存，记录 attempt ID，支持失败和过期任务恢复。
- 最小 FastAPI 接口、交互式命令行、20 条固定评测及自动化回归。

## 架构

```mermaid
flowchart TD
    U[CLI / FastAPI] --> S[会话归属与意图识别]
    S --> R[对象解析 / 偏好 / 当前任务]
    R --> A[create_agent 原生工具调用循环]
    A --> G[BusinessReadGateway]
    G --> M[独立 stdio MCP Server]
    M --> D[(PostgreSQL 业务表与政策)]
    A --> V[本轮证据及结构化输出校验]
    V --> U
    R <--> K[(PostgreSQL Checkpointer / Store)]
    U --> C[显式调查确认接口]
    C --> I[InvestigationService / 调查模式]
    I --> G
    I --> P[计划校验与版本保存]
```

MCP 规范的是跨进程工具发现和调用。模型负责选择工具；权限、租户、时间计算、确认凭据和数据库写入由程序控制。

## 启动

Python 3.12，Docker，项目的 uv 环境。PowerShell 中执行：

```powershell
uv sync --locked
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d postgres
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.db.seed --detect
.\.venv\Scripts\python.exe -m app.runtime
```

首次运行前，在 `.env` 中设置真实的 `LLM_MODEL` 和 `LLM_API_KEY`。默认使用 DeepSeek 客户端；模型名必须与所用服务兼容。`CONFIRMATION_SECRET` 请使用随机长字符串。`.env` 不应提交。

默认 `MEMORY_BACKEND=postgres`，首次启动会初始化 LangGraph 自管表；业务表仍由 Alembic 管理。`memory` 后端只适合临时开发，进程结束即丢失记忆。

默认演示时钟固定为 **2026-12-01 08:00 UTC**。DEMO-STALLED-001 的最后物流更新距离演示时钟 60 小时，规则阈值 48 小时。`DEMO_CLOCK=false` 切换系统时钟，结果将随真实时间变化。

Windows 请使用 `app.runtime` 统一入口：数据库使用 winloop，MCP 子进程使用专用 Proactor 线程，避免驱动和子进程事件循环不兼容。

启动前端工作台和 API：

```powershell
.\.venv\Scripts\python.exe -m app.runtime --serve
```

打开 <http://127.0.0.1:8000/> 使用运营工作台，<http://127.0.0.1:8000/docs> 为接口文档。默认绑定本机地址，单个 worker；当前固定演示身份不能用于公网多用户部署。

前端由 FastAPI 直接提供，资源在 `app/web/`，不需要安装 Node 或执行前端构建。支持会话列表、创建/恢复/删除、连续提问、业务对象与来源展示、回答偏好及独立调查确认。宽屏使用三栏布局，窄屏使用会话与上下文抽屉。页面恢复时只展示最终回答，不展示模型未经校验的草稿。

前端联调可使用独立的离线预览入口，不调用外部模型：

```powershell
.\.venv\Scripts\python.exe -m tests.frontend_preview --port 8765
```

访问 <http://127.0.0.1:8765/>。此入口使用脚本回答和临时联调身份，启动时打印可用于确认流程的临时订单号；优雅退出会清理该身份的会话、偏好和临时订单、计划。正常使用请启动 `app.runtime --serve`。

## 连续演示

```text
查一下 DEMO-STALLED-001 的订单状态
它最后什么时候更新物流
为什么被判异常
以后回答详细一点
/prefs
/new
它的物流呢
```

新会话应追问订单号，表达偏好可继续保留。用 `/resume 会话UUID` 恢复旧会话，退出并重启程序后也可以恢复。

```text
查一下订单状态
DEMO-NORMAL-001
```

第二句补全上一轮任务。`/delete` 删除当前会话和检查点并新建会话；`/forget-style` 删除偏好。`/style concise`、`/style detailed` 可直接管理表达风格。

提出“为 DEMO-STALLED-001 生成处理建议”时：有计划则展示已有计划；可调查且没有计划时返回确认信息，只有执行 `/confirm` 才发起调查。已有 WAITING_APPROVAL 计划不会被重复调查覆盖。生成新计划不等于批准，也不会发送通知。

一次性查询和指定会话：

```powershell
.\.venv\Scripts\python.exe -m app.runtime "查 DEMO-NORMAL-001 的订单状态"
.\.venv\Scripts\python.exe -m app.runtime --conversation 你的会话UUID "它的物流呢"
```

独立 MCP 客户端示例与接口用法见 [验收与演示](docs/验收与演示.md)。

## 测试和评测

测试需要已迁移的本机 PostgreSQL；模型均离线替换，业务测试使用回滚事务。持久化及 stdio 测试会真实启动临时子进程并清理自己的数据。

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m alembic check
.\.venv\Scripts\python.exe -m evals.evaluate_assistant --mode offline --output evals/results/offline-agent.json
.\.venv\Scripts\python.exe -m evals.evaluate_assistant --mode offline --baseline no-memory --output evals/results/offline-no-memory.json
.\.venv\Scripts\python.exe -m evals.evaluate_assistant --mode offline --baseline fixed --output evals/results/offline-fixed.json
```

`offline` 使用脚本模型和规则识别器，验证编排、真实 MCP、数据库和记忆；其通过率不是 LLM 准确率，延迟也不是模型延迟。固定查询基线仅实现显式订单/物流查询；20 条用例含多轮和偏好，因此比较反映能力覆盖，不能推导生产收益。

真实模型评测会发送演示数据并消耗 API 费用，需自己明确决定运行范围：

```powershell
.\.venv\Scripts\python.exe -m evals.evaluate_assistant --mode live --limit 3 --output evals/results/live-smoke.json
```

本次已有三条真实查询冒烟结果；不足以证明泛化准确率。报告的 Token 来自已跟踪调用，独立格式整理和 SDK 内部重试可能不在统计范围内。

- [Agent 调优实战](docs/Agent调优实战.md)
- [验收与演示](docs/验收与演示.md)
- [原始改造方案](docs/OrderGuard_方案一改造文档.md)

## 边界

审批服务、计划哈希、幂等执行基础保留。完整动作执行、复查调度、真实通知、正式鉴权和分布式会话锁仍属于后端后续工作。Celery/Redis 依赖存在，不代表已实现任务调度。第一版没有向量检索或 Milvus，当前偏好和会话定位不需要向量数据库。
