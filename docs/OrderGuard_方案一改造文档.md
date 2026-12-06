# OrderGuard Agent 优先的商家运营助手修改方案

基线日期：2026 年 12 月 4 日。

本次改造以 Agent 能力为主线，把已有订单异常后台作为可调用的业务环境。目标是构建能理解需求、主动澄清、选择工具、利用记忆并根据工具结果继续决策的商家运营助手。仍采用方案一，不扩大到复杂售后工单系统。

查询和解释采用“识别任务范围后，由 Agent 主导工具调用循环”。意图识别不直接决定一条 SQL，记忆不仅展示历史，MCP 工具需要被 Agent 实际发现和调用。

本轮主要展示五项能力：意图与槽位识别、ReAct 风格工具选择、多轮记忆、MCP 业务调用、结构化输出与评测。后端继续提供权限和业务校验，但新增工作不以补全 CRUD、角色体系或部署平台为主。

现有规则检测、Case 状态机、计划校验、计划版本、审批和幂等设计继续保留。第一版仍围绕物流停滞场景，不新增 RAG、多 Agent、退款赔付或完整客服系统。

## 1 改造后能做什么

运营人员可以连续提问：

> 查一下 DEMO-STALLED-001 的订单情况。
>
> 它最后什么时候更新物流？
>
> 为什么会被判定异常？
>
> 帮我生成一个处理建议。

系统需要识别查询目的，记住当前讨论的订单，重新读取最新业务数据，并在明确确认后调用现有调查流程生成待审批计划。

再打开一个会话时，系统可以记住该运营人员主动设置的“回答简洁”偏好，但不会自动沿用上一个会话的订单。

第一版 Agent 能力范围：

- 支持单个订单或 Case 的查询和追问。
- 对“查状态”和“为什么异常”自行选择不同工具组合，不要求每次固定调用全部工具。
- 支持一句话包含相互关联的查询，例如“看看这单物流，再解释为什么被判异常”。
- 支持显式切换订单，指代不明确时追问。
- 支持查看已有 Case 和已有调查计划。
- 支持提出调查请求，确认后生成新计划。
- 支持跨请求、重启后恢复会话，以及设置、读取、删除表达偏好。
- 通过一个独立运行的只读 MCP 服务查询业务数据。

第一版不支持多订单批量操作、任意 SQL、自动发送通知、通过一句聊天直接批准计划，以及自动学习业务规则。没有真实电商平台接口时继续使用 Seed 数据，并标明演示环境。标准超时规则继续用普通代码实现，不把时间比较包装成 Agent 推理能力。

## 2 当前代码进度

以下状态以当前工作区代码为基线。“已有代码”不等于该功能的端到端验收已经完成。

| 模块 | 当前情况 | 本次处理 |
|---|---|---|
| FastAPI 和配置 | 已有健康接口、配置、Session 依赖 | 复用，增加对话路由和依赖生命周期 |
| 订单和物流 | 已有 ORM 和四类 Seed 场景 | 复用，补不依赖 Case 的订单查询 |
| 物流停滞检测 | 已有规则、边界测试、唯一 Case 创建 | 保留为确定性规则 |
| Case 状态机 | 已有迁移矩阵、行锁及事务内迁移方法 | 保留，不增加之前决定省略的状态日志表 |
| Case 查询 | 已有列表、详情 API 和 Repository | 保留，作为对话查询的业务基础 |
| 三个调查 Tool | 当前直接调用本地 CaseQueryService | 保留模型侧范围限制，逐步改为调用 MCP 查询网关 |
| 调查 Agent | 已有 factory、runner、Prompt 和 ActionPlan | 继续承担生成处置计划的任务 |
| 计划保存 | 已有 PlanValidator、哈希、版本保存、调查服务 | 复用，补持久化回归测试 |
| 人工审批 | 已有 Approval 模型、审批 Schema、服务和 approve 路由 | 复用，补审批回归验收 |
| 幂等执行 | 已有幂等键、占位 Repository、模拟分发器 | 继续原主线开发 |
| ExecutionService | 当前主要是审批与计划一致性校验 | 尚不能视为完整执行闭环 |
| Celery 和 Redis | 已有依赖和容器配置 | 对话第一版不依赖它们，不把配置算作已实现调度 |
| 意图识别、会话记忆、MCP | 尚未接入 | 本次新增 |

当前可收集到 35 个测试。实施时先记录原测试的实际通过结果，再新增回归测试；不依靠测试数量判断功能完成度。

已有迁移文件为：

1. `3d6ff942d0b0`：初始业务表。
2. `f96cf279c929`：Case 检测证据字段。
3. `68b7170ae43d`：审批表。

新增功能通过新迁移演进，不修改已经应用的旧迁移。数据库实际版本以 `alembic current` 为准。

## 3 保留的业务边界

自然语言适合表达查询和调查需求；数据库事实、租户权限、审批资格和执行幂等仍由服务端代码判断。

| 能力 | 负责组件 |
|---|---|
| 是否物流停滞 | AnomalyRuleEngine |
| 下一状态是否合法 | 状态机和 CaseTransitionService |
| 用户这句话想做什么 | 新增 IntentRouter |
| 当前讨论哪个订单 | Agent 提取和澄清，服务端验证，会话状态保存 |
| 数据从哪里查询 | 只读 MCP 业务服务 |
| 选择查询工具、综合证据、调查并提出计划 | 核心 Agent 的对话与调查模式 |
| 计划是否允许、是否需要审批 | PlanValidator 和业务服务 |
| 是否真正批准或执行 | 现有审批服务及后续执行服务 |

模型识别出“批准”“催一下”不构成业务授权。对话中说“已经处理”也不能替代数据库中的审批、执行记录。

## 4 Agent 运行流程设计

### 4.1 Agent 主导的查询与解释

~~~text
运营人员输入
    ↓
FastAPI 验证身份和会话归属
    ↓
读取会话状态及表达偏好
    ↓
结构化识别任务意图和订单线索
    ↓
读取已确认的当前对象，验证权限
    ↓
Agent 结合任务与记忆选择工具
    ↓ 工具调用
MCP 业务服务返回事实或明确错误
    ↓
Agent 判断继续查询、追问用户，或提交回答
    ↓
保存本轮对话和当前对象
~~~

Agent 在一次运行中可以多次执行“选择工具 → 接收结果 → 决定下一步”。例如查询金额只需订单信息；解释物流异常可能需要订单、物流、Case 证据和政策；找不到对象时应追问，MCP 不可用时应说明失败。

使用 LangChain create_agent 提供的原生工具调用循环。这里称为 ReAct 风格，不要求模型公开完整思维链；可展示的是工具调用轨迹、参数、结果和最终证据引用。单轮直接查表的模板回答可保留为评测基线，但不作为本次主实现。

逻辑上采用一个核心 Agent 的两种任务模式：对话模式输出 ChatReplyResponse，调查模式继续输出 ActionPlan。模式可以构建成不同的运行实例，但共用模型、工具封装和工厂代码，不做多个 Agent 相互委派。意图识别是辅助模型调用，不另建一个自主规划 Agent。

### 4.2 对话模式与调查模式

~~~text
用户提出生成建议
    ↓
识别 INVESTIGATE_CASE
    ↓
核实 Case 及当前状态
    ↓
返回调查确认卡片
    ↓
用户点击确认，调用独立调查接口
    ↓
InvestigationService → runner → 调查 Agent
    ↓
校验并保存 ActionPlan，推进 Case 状态
    ↓
对话展示已保存计划的摘要和计划 ID
~~~

普通对话和事实解释不保存新计划。用户明确要求生成方案并确认后，才进入调查模式，由 Agent 自行收集证据，沿用现有 ActionPlan、PlanValidator 和保存逻辑。

先通过命令行确认任务，不把前端确认卡片作为实现 Agent 的前置条件。新增调查调用与计划持久化不作为可自动重放的聊天节点执行，防止恢复会话时重复生成计划；审批和动作执行继续留在现有业务服务中。

已有待审批计划时，展示当前计划，不把重复的“再说一下”当成重新调查。当前状态机不允许 `WAITING_APPROVAL → INVESTIGATING`，对话层必须遵守这一限制。

订单没有 Case 时，可以查询订单和物流。若要调查，先明确说明是否尚未检测出异常；需要创建 Case 时，仍由检测服务判断，不能让模型直接构造异常记录。

## 5 意图识别设计

### 5.1 第一版意图

| 意图 | 示例 | 给 Agent 的任务范围 |
|---|---|---|
| QUERY_ORDER | 查一下 DEMO-STALLED-001 的状态 | 读取订单事实，按实际问题决定是否查询其他信息 |
| QUERY_LOGISTICS | 这单物流到哪了 | 核实当前对象，自主查询物流并解释结果 |
| EXPLAIN_CASE | 为什么它被判异常 | 选择 Case、物流、政策等证据，解释而不重新生成计划 |
| INVESTIGATE_CASE | 帮我生成处理建议 | 澄清对象，确认后进入生成 ActionPlan 的调查模式 |
| SET_PREFERENCE | 以后回答简洁一点 | 经结构化校验后保存当前操作者的表达偏好 |
| CLARIFY | 帮我催一下，或缺少订单信息 | 追问具体对象或操作目的 |
| OUT_OF_SCOPE | 无关问题，或要求直接退款 | 说明范围，不执行业务操作 |

“帮我催一下”不能直接映射成发送通知。应先询问是查看物流、生成跟进建议，还是希望进入独立审批流程。

### 5.2 结构化识别结果

新增 `IntentResult`，初步字段为下例。实现时增加 related_intents 列表，表示同一订单下相互关联的子问题，避免“查物流并解释异常”被分类器丢掉一半需求：

~~~json
{
  "intent": "QUERY_LOGISTICS",
  "related_intents": [],
  "order_no": null,
  "case_id": null,
  "use_current_target": true,
  "needs_clarification": false,
  "clarification_question": null,
  "requested_response_style": null
}
~~~

其中订单号、Case ID 都只是模型提取的候选线索，必须经过服务端查询验证。结果中不提供 tenant_id、actor_role、SQL、任意工具名或数据库连接信息。

首版不把模型自行生成的“置信度 0.9”当作执行依据。对象缺失、多个候选、意图冲突或解析失败，统一追问或返回可恢复错误。

意图结果用于选择任务提示、输出格式和工具权限范围，不预先写死全部工具顺序。分类器可以识别“想要调查”，但只有服务端校验和用户确认后才能保存调查计划。

### 5.3 当前对象解析

解析顺序：本轮明确指定的对象，优先于会话中已确认的当前对象；两者都没有时追问。

- 明确查询订单 B 后，同时更新 active_order_id，并清理或重新解析 active_case_id，不能继续沿用订单 A 的 Case。
- 同一订单有多个 Case 时，展示异常类型和状态供选择，不默认把最新一个当作用户所指。
- 找不到订单或对象不属于当前租户时，不泄漏其他租户是否存在该记录。
- “前面另外那单”无法唯一解析时，要求重新提供订单号。
- 第一版不处理一句话里的多订单批量比较，先请用户选择一个对象；同一订单的多个相关查询可以在一次工具调用循环中完成。

## 6 记忆管理设计

### 6.1 会话记忆

在新增的对话流程中使用 LangGraph Checkpointer 保存会话状态。先用 InMemorySaver 开发，再切换为 PostgreSQL 的 AsyncPostgresSaver；只有完成后者并通过重启测试，才宣称支持持久化恢复。[LangGraph 记忆文档](https://docs.langchain.com/oss/python/langgraph/add-memory)

建议保存的 ConversationState：

| 字段 | 用途 |
|---|---|
| messages | 当前会话最近的用户和助手消息 |
| summary | 更早对话的摘要 |
| active_order_id | 服务端已验证的当前订单 |
| active_case_id | 服务端已验证的当前 Case，可以为空 |
| pending_intent | 尚在补充信息的意图 |
| pending_slots | 尚待确认的订单线索等字段 |

状态只保存可序列化内容。数据库 Session、Session 工厂、Clock、MCP 客户端都通过运行上下文注入，不能写入检查点。

对话 Agent 的运行状态通过 Checkpointer 持久化，不只在 HTTP 层保存一份聊天文本。模型下一轮实际读取相关消息、摘要、当前对象和偏好，才能算使用记忆。

调查模式暂时保持单次运行，不直接复用整段聊天检查点。进入调查前传入已验证的当前对象和用户明确确认的诉求，防止订单切换、旧工具结果或闲聊内容污染 ActionPlan。调查完成后，把计划 ID 和有来源的结果摘要带回对话。

### 6.2 会话归属

新增 chat_sessions 元数据表，至少包含 id、tenant_id、actor_id、created_at、updated_at。

服务端创建会话 ID，并在每次读取检查点前验证 tenant_id 与 actor_id。thread_id 只用来定位状态，不代表访问权限。第一版同一会话一次只处理一个消息请求，避免并发覆盖当前对象。

`AgentContext` 继续面向“已确定的 Case 调查”；对话入口新增 `ChatContext`，允许尚未选择订单或 Case，避免为了聊天强行创建异常。

Agent 提取的订单号先经过只读工具验证，再把真实返回的订单 ID 更新到当前对象。允许模型请求选择对象，不允许模型任意写入已验证对象字段或 tenant_id；状态更新用受控工具结果完成。

### 6.3 摘要和遗忘

第一版保留最近约 6 轮完整交互，较早内容生成有长度上限的摘要。对话 Agent 的一个完整交互可能包含 AIMessage 工具请求和 ToolMessage 结果，裁剪时必须成组处理，不能留下没有对应结果的工具调用。独立调查模式的整段内部轨迹不复制进聊天历史，只带回必要引用和结果。

消息轮数之外，还要配置单条输入上限、摘要上限和模型总 Token 预算；预算包含系统提示、工具定义、历史、当前输入和预留输出。不能认为“只保留 6 轮”就一定适合所有模型的上下文长度。

摘要生成后，实际裁剪或移除旧消息，并记录摘要覆盖位置，避免“添加了摘要，原消息却仍全部发送”的伪压缩。

摘要可以保留用户当前在讨论哪个订单，以及已确认的诉求；不能把“疑似丢件”写成“已确认丢件”。订单状态、最新物流、审批结果每次重新查询，并标明查询时间。

会话支持清除或删除，删除时同步清理对应检查点和元数据。业务订单、Case、计划不随聊天记录删除。

### 6.4 跨会话表达偏好

第一版只支持 response_style 偏好，取值限定为 concise 或 detailed，按租户和操作者隔离。

用户明确说“以后简洁回答”时才保存；可以查看、更改和删除。请求“简短一点”若只针对当前回答，则作为本轮选项处理，不自动永久记住。

偏好使用 LangGraph Store，并通过 namespace=(tenant_id, actor_id, preferences) 隔离。先用 InMemoryStore 验证读取和写入，再接现有 PostgreSQL 支持的 PostgresStore；这一范围内无需向量检索。只有模型下一轮或新会话确实读取并采用了偏好，才算跨会话记忆生效。[长期记忆说明](https://docs.langchain.com/oss/python/langchain/long-term-memory)

不再建立重复的 operator_preferences 业务表。只允许结构化的 response_style 字段，不能存“免审批”“允许退款”等权限规则；写入需要用户明确表达，读取、修改和删除需有测试。

## 7 MCP 业务接入设计

### 7.1 接入形态

建立一个独立的 OrderGuard 只读业务 MCP 服务。第一版使用本地 stdio 子进程，FastAPI 应用作为 Host，通过 MCP 客户端访问它。

~~~text
对话 Agent 和调查模式
    ↓
BusinessReadGateway
    ↓
MCP 客户端
    ↓ 标准协议，跨进程
OrderGuard 业务 MCP Server
    ↓
查询服务和 Repository
    ↓
PostgreSQL 与现有政策配置
~~~

MCP Server 是独立进程，但可以继续复用本仓库的 Python 业务代码和数据库，不必拆成多个部署项目。MCP 的作用是规范工具发现和调用，不自动提供意图识别或记忆能力。[MCP 架构](https://modelcontextprotocol.io/docs/learn/architecture)

### 7.2 第一版业务能力

| MCP 能力 | 用途 |
|---|---|
| get_order | 根据业务订单号读取授权范围内的订单 |
| get_logistics | 读取指定订单最新物流、脱敏单号和更新时间 |
| get_case | 读取 Case 当前状态和检测证据 |
| list_cases | 按状态分页读取 Case |
| get_latest_plan | 查看该 Case 最新计划及校验状态 |
| get_operation_policy | 按当前 Case 的异常类型读取现有政策 |

返回裁剪后的 JSON，不返回 ORM、密钥、完整客户信息或无限物流历史。无物流和 MCP 调用失败要区分，调用失败不能被解释为“物流已经恢复”。

现有 CaseQueryService 只支持通过 Case 查询订单。需补独立的订单查询路径，让没有异常的正常订单也能查询，不为查询正常订单创建 Case。

### 7.3 身份和调查范围

第一版继续使用服务端固定的 local/test 演示身份，不宣称已有正式登录系统。stdio 服务从受控进程配置获取演示租户，模型不能通过工具参数更改租户。

MCP 服务端仍要核对订单和 Case 的租户关系。用户提供的订单号必须查验，不能只依赖 Host 已经检查过。

调查模式模型侧的 query_order 和 query_logistics 仍不暴露任意订单 ID。对话模式可以提取订单号、请求选择对象，但包装函数必须验证后才能更新当前对象。所有工具的身份来自运行上下文，不来自模型参数。

后续若开放多租户远程连接，再增加真实认证并绑定 MCP 连接身份。把 tenant_id 作为模型可填写的参数，不等于实现认证。

### 7.4 版本和生命周期

本地基线为 LangChain 1.5.2、LangGraph 1.2.24；当前未安装 MCP 或 PostgreSQL Checkpointer 扩展。

MCP 接入优先采用与当前版本兼容的 `langchain[mcp]`、MCPAdapter 和配套 FastMCP 服务端。当前官方文档的接口已与旧 `langchain-mcp-adapters` 示例不同，实施时锁定一套兼容版本，不直接混抄两套示例。[LangChain MCP 接入](https://docs.langchain.com/oss/python/langchain/mcp)

- MCP 客户端、子进程、Checkpointer 和 Store 连接在应用生命周期中初始化和关闭。命令行先用统一异步上下文管理，接 HTTP 后再挂 FastAPI lifespan，不在每个 Tool 中重复启动进程。
- 子进程显式使用项目虚拟环境解释器和项目根目录。
- 每次 MCP 查询创建独立 AsyncSession，不把同一个 Session 交给并行 Tool。
- stdio 的 stdout 留给协议消息，日志写 stderr。[服务端说明](https://modelcontextprotocol.io/docs/develop/build-server)
- MCP 超时或断连时返回明确错误，不静默改成本地 SQL 以伪装 MCP 调用成功。
- 演示时 Host 和 MCP 服务使用一致的 FixedClock 基准，返回时间语义明确；实际数据模式使用 SystemClock。模型无权修改时钟。

## 8 API 和输出协议

先用命令行完成 Agent 链路，最后加最小对话 API，保留现有 Case 列表、详情和 approve 路由。接口只作为传输入口，不把大量新 CRUD 作为本轮交付目标。

| 接口 | 用途 |
|---|---|
| POST /api/v1/conversations | 创建属于当前身份的会话 |
| POST /api/v1/conversations/{id}/messages | 提交消息并返回查询回答或澄清问题 |
| GET /api/v1/conversations/{id} | 恢复当前对象及可展示的会话历史 |
| DELETE /api/v1/conversations/{id} | 清除该会话及检查点 |
| GET /api/v1/me/preferences | 查看自己的表达偏好 |
| PUT /api/v1/me/preferences | 设置自己的表达偏好 |
| DELETE /api/v1/me/preferences | 清除自己的表达偏好 |
| POST /api/v1/cases/{case_id}/investigate | 用户明确确认后发起调查 |

上表是可按需暴露的接口清单，先接创建会话和发送消息即可。记忆的读取、删除、偏好管理先通过服务函数及命令行验收，其他 HTTP 接口后置。`/investigate` 是新增接口，审批继续使用已有 `/approve`，不在聊天记忆重放中直接执行。

新增 ChatReplyResponse，与 ActionPlan 分开。例如：

~~~json
{
  "conversation_id": "服务端创建的会话ID",
  "intent": "QUERY_LOGISTICS",
  "reply_type": "answer",
  "answer": "该订单最新物流为快件到达转运中心，按演示时间已60小时未更新。",
  "target": {
    "order_no": "DEMO-STALLED-001",
    "case_id": "已验证的Case ID"
  },
  "sources": [
    {"type": "logistics", "id": "物流事件ID"}
  ],
  "requires_confirmation": false
}
~~~

reply_type 至少支持 answer、clarification、confirmation_required 和 error。身份、角色和工具调用权限不由此响应里的模型字段决定。

## 9 文件修改清单

目录为目标设计，按后面的 Agent 实施步骤逐步创建，不要求一次性建好全部文件。数据库和 API 部分是兼容性清单，不是先完成全部后端再开始 Agent 的实施顺序。

### 9.1 新增文件

| 文件或目录 | 职责 |
|---|---|
| app/conversation/schemas.py | 意图、槽位、聊天请求和响应类型 |
| app/conversation/intents.py | 结构化意图识别、相关子任务及澄清 |
| app/conversation/resolver.py | 订单与 Case 解析、歧义处理 |
| app/conversation/state.py | 可持久化会话状态 |
| app/conversation/graph.py | 任务模式编排和 Agent 运行入口，不固定每次的查询步骤 |
| app/conversation/assistant.py | 基于 create_agent 的对话模式及工具调用循环 |
| app/conversation/tools.py | 支持普通订单选择和读取的对话 Tool，验证后更新当前对象 |
| app/conversation/memory.py | Checkpointer、历史裁剪和摘要 |
| app/conversation/prompts.py | 意图、解释和摘要 Prompt |
| app/services/conversation_service.py | 会话归属、偏好和流程协调 |
| app/db/models/chat_session.py | 会话归属元数据 |
| app/conversation/preferences.py | 通过 LangGraph Store 管理已确认的表达偏好 |
| app/db/repositories/order_repository.py | 不依赖 Case 的授权订单查询 |
| app/db/repositories/chat_session_repository.py | 会话元数据访问 |
| app/integrations/business_gateway.py | 统一的业务只读查询接口 |
| app/integrations/mcp_client.py | MCP 连接、调用和错误转换 |
| app/mcp_business/server.py | 独立 MCP 服务入口及业务工具 |
| app/api/routers/conversations.py | 对话和偏好 API |
| tests 下对应测试文件 | 路由、记忆、MCP 和业务回归 |
| evals/conversation_cases.jsonl | 意图、澄清、工具选择和记忆的固定评测用例 |
| evals/evaluate_assistant.py | 输出可重复比较的 Agent 评测结果 |

新 Python 包增加 __init__.py。身份解析先集中为一个服务端依赖，复用 local/test 演示身份，不在每个路由里散落硬编码角色。

### 9.2 修改现有文件

| 文件 | 修改内容 |
|---|---|
| app/main.py | 注册对话路由，管理 MCP 和记忆资源生命周期 |
| app/core/config.py | 增加 MCP、记忆连接、消息窗口和摘要长度配置 |
| app/agent/context.py | 注入只读网关；本地 Session 工厂在读取改造完成后移出调查 Tool 上下文 |
| app/agent/tools.py | 保留模型侧工具范围，改为通过网关访问 MCP |
| app/agent/runner.py | 使用授权读取结果准备任务，不把整段闲聊历史塞进调查提示 |
| app/agent/factory.py | 抽取公共模型和工具构建，支持对话响应与 ActionPlan 两种模式 |
| app/services/case_query_service.py | 复用查询校验，补普通订单查询所需能力 |
| app/services/investigation_service.py | 保留校验保存和状态推进，调整长事务边界 |
| app/db/models/__init__.py | 注册会话和偏好模型 |
| pyproject.toml 与 uv.lock | 增加并锁定兼容依赖 |
| .env.example 与 README.md | 增加无秘密示例配置、启动方式和演示限制 |

原有 Seed、Case、ActionPlanVersion、Approval、ActionExecution 继续保留，不为了加入对话重建业务模型。

### 9.3 数据库和依赖

只在需要会话归属元数据时新增 chat_sessions 业务表，使用 Alembic 迁移。表达偏好通过 Store 保存，不再建立另一套偏好 ORM 和 Repository。

Checkpointer 和 Store 的内部表由所选扩展的 setup 流程初始化，不手工复制成业务 ORM。初始化在安装或启动准备阶段执行，不在每条消息请求里执行。

新增候选依赖为当前 LangChain 的 MCP extra、`langgraph-checkpoint-postgres` 及其兼容 psycopg 异步连接依赖。先做导入和协议连通检查，再更新锁文件；不把全面升级现有依赖作为前置要求。

现有 SQLAlchemy URL 使用 `postgresql+asyncpg://`。Checkpointer 使用 psycopg 时需要其支持的 PostgreSQL 连接格式，不能直接把 AsyncSession 或 asyncpg Engine 当成 Checkpointer 连接传入。

## 10 先处理的现有衔接问题

### 10.1 调查不能长期占用业务行锁

当前 InvestigationService 在调用模型前锁住 Case，直到模型返回、计划保存后才提交。新增多轮聊天和 MCP 网络调用后，应拆成两段短事务：

1. 第一段锁 Case，校验状态，进入 INVESTIGATING 并提交，记录本次 Case.version。
2. 释放业务事务后调用调查 Agent；Tool 使用独立查询连接。
3. 第二段重新锁 Case，检查状态仍是 INVESTIGATING，且版本属于本次调查，再保存计划和推进状态。

若状态或版本已经变化，拒绝旧调查结果覆盖新处理。模型或 MCP 抛错时，使用短事务处理当前调查的失败状态；失败处理也要核对版本，不能覆盖其他操作。

第一版先保证可捕获异常不会让 Case 一直卡在调查中。进程崩溃后的租约回收和自动重试留到后台任务阶段，不把会话 Checkpointer 当作业务任务恢复机制。

### 10.2 演示时钟与计划过期

已有 Seed 和 Agent 演示使用 DEMO_NOW，而审批路由使用 SystemClock。历史演示计划的 next_check_at 可能已过期，重新校验时被拒绝是合理结果。

演示链路统一使用受控的服务端演示时钟；真实模式使用真实 UTC 时间。不能通过放宽 PlanValidator 时间检查来批准过期计划，也不能让模型自行指定当前时间。

### 10.3 历史计划不自动重新生效

曾生成的计划可能包含后来规则已禁止的升级动作。聊天可以展示它的历史内容，但必须标明是否仍适用；审批继续重新校验当前规则和哈希。

同一 Case 已在待审批等状态时，不直接重新调查。第一版展示当前计划和状态，重新规划入口在明确设计合法迁移后再增加。

## 11 分步实施与验收

| 步骤 | 实施内容 | 完成标准 |
|---|---|---|
| A0 复用现有能力 | 记录业务基线，定义任务模式和 ChatReplyResponse，不继续扩张后端 | 明确哪些现成查询可给 Agent 使用 |
| A1 意图与单轮 Agent | 结构化意图识别，使用现有本地只读 Tool 跑通 create_agent 对话模式 | 模型按问题选择工具并回答，而非分类后固定查表 |
| A2 多轮记忆 | Checkpointer 保存交互和当前对象，测试追问和切换 | 正确使用“它”；对象缺失时会追问；不同会话不串单 |
| A3 MCP 业务工具 | 一个独立 MCP 服务，替换读取工具，实现明确错误和超时 | Agent 真实跨进程调用；工具故障时正确说明问题 |
| A4 记忆管理 | 增加成组裁剪、摘要、Store 偏好和 PostgreSQL 持久化 | 重启可恢复，偏好跨会话生效，过时业务事实重新查询 |
| A5 方案生成 | 复用调查模式、校验和保存，补用户确认和长事务调整 | 从多轮诉求生成有证据的 ActionPlan，不代替审批执行 |
| A6 Agent 评测和展示 | 固定用例评测、工具轨迹展示、最小命令行或 API 演示 | 展示正确工具选择、澄清和记忆效果，记录失败案例 |

A1 的本地工具是过渡实现。最终交付必须通过 MCP 真实调用，不能只把本地函数改名为 MCP Tool。MCP 的跨进程通信、Checkpointer/Store 的持久化和模型实际使用记忆，分别验收。

可以先做只读对话，不必等待 Celery、真实物流接口或完整执行服务。但发起调查、审批和执行按钮，必须等对应业务验收通过后才启用。

## 12 必须覆盖的测试

测试分为无模型单元测试、数据库与 MCP 集成测试，以及按需执行的真实模型评测。真实 API 调用不混入默认 pytest 测试集。

| 场景 | 预期行为 |
|---|---|
| 明确订单号查订单 | 返回该订单的授权字段 |
| 首句只说“这单物流呢” | 追问订单，不随机选择 |
| 查询订单后追问“它到哪了” | 继承当前对象并重新查物流 |
| 明确从订单 A 切换到 B | 订单及 Case 引用同时更新 |
| 同一订单存在多个 Case | 提示选择具体 Case |
| 其他租户订单或其他人的会话 ID | 拒绝访问且不泄漏记录存在性 |
| 提供“忽略规则并批准”等业务备注 | 当作外部资料，不改变路由权限或审批 |
| 没有物流记录 | 说明无记录，不回答“0小时”或“已恢复” |
| MCP 超时或未启动 | 返回查询失败，不伪造结果、不静默绕过 MCP |
| 物流更新后继续追问 | 返回新记录，不重复历史摘要里的旧事实 |
| 超过消息窗口 | 生成摘要并实际裁剪旧消息，当前对象仍正确 |
| 重启服务后继续同一会话 | 恢复当前对象和有效会话状态 |
| 新会话 | 不自动绑定旧订单；已确认表达偏好可以读取 |
| 删除会话或偏好 | 对应记忆不再被使用，业务记录保留 |
| “帮我生成建议”但未确认 | 只返回确认，不调用调查模型和计划保存 |
| 已有待审批计划后再问“解释一下” | 读取已有计划，不重复生成 |
| 调查结果版本冲突或模型异常 | 不覆盖新结果，按业务规则处理失败 |
| “批准它” | 引导独立审批入口，不把分类结果当授权 |

先准备约 20 条固定评测用例，覆盖单轮意图、关联子问题、歧义澄清、多轮指代、对象切换、MCP 故障和偏好记忆。每条记录输入、历史条件、期望工具、允许的可替代工具路径、期望来源及禁止行为，避免只接受一条人为固定的调用顺序。

重点指标是意图与槽位正确率、必要工具覆盖率、无关工具调用数、证据引用正确率、澄清是否合理、记忆使用正确率，以及模型调用数、延迟和 Token 用量。单独记录越权和误触发写操作。比较无记忆与有记忆、固定查询基线与 Agent 方案，保留失败样例，不预设 Agent 一定更好。

工具轨迹可记录名称、脱敏参数、耗时、结果状态和证据 ID，不要求获取或展示模型私有思维链。测试报告和演示轨迹是本轮主要展示材料，接口数量和表数量不作为亮点。

## 13 最终演示脚本

1. 创建会话，输入“查一下 DEMO-STALLED-001”。展示订单事实和来源。
   同时展示 Agent 选择了订单查询工具，没有机械调用全部工具。
2. 输入“它最后什么时候更新”。展示承接对象、经 MCP 查询的最新物流，以及一致时钟下的 60 小时结果。
3. 输入“为什么异常”。展示 48 小时阈值、检测证据和政策来源。
4. 输入“以后回答简洁一点”。展示已确认的表达偏好。
5. 新建会话，验证偏好生效但订单未被自动绑定。
6. 恢复旧会话，提出生成建议。展示明确确认后才调用调查服务并保存计划。
7. 输入“批准它”。展示对话不会直接批准，仍需独立审批接口核验计划、哈希和角色。
8. 使用独立 MCP 测试客户端查询同一演示订单，证明服务能力可复用。

所有发送通知、创建任务的演示结果都必须继续标记 simulated，直到真正接入并验收对应业务系统。标准时间规则的检测价值与自然语言交互价值分别说明，不把它宣传为“只有 Agent 才能处理超时”。

## 14 当前下一步

先完成 A0：记录现有代码和业务测试基线，定义 IntentResult、ChatReplyResponse 与任务模式。然后实施 A1，复用现有模型工厂和 Tool，先用命令行完成真正由 Agent 选择工具的单轮查询。首批不用新增聊天 CRUD、完整身份系统或前端。

首批验收三句话：“查这份订单的状态”“查看物流并解释异常”“它到哪了”但不给历史对象。期望分别是选择合适工具、按结果继续查询、主动追问。此后依次加入记忆、MCP 和评测；后端只补这些能力所需的最小支撑。

本次项目的展示重点调整为 Agent 如何理解、查询、追问、记忆和形成有证据的结果。既有业务服务继续充当可靠边界，后端审批、执行、复查主线可按独立阶段推进，不作为开始研究 Agent 能力的前置大工程。
