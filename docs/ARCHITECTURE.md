# 架构与实现说明

面向要改代码的人。只想跑起来的话看 [README](../README.md)。

## 1. 系统结构

```
Frontend (Next.js :3000)
  │  SSE：thinking / token / tool_start / tool_result / phase / todo_update / interrupt / done
LangGraph Server (:2024)        ← uv run langgraph dev（Agent 跑在这一侧）
  │  图入口：langgraph.json → erpflow.graph:make_lead_agent
  │  checkpointer：erpflow/checkpointer.py（PostgreSQL 优先，失败回退内存）
  │  工具 / 子 Agent / 16 个中间件 / ERP 集成 / 沙箱预热池都在这一侧
Gateway (FastAPI :8000)         ← uv run python -m app.gateway.app
  │  routers/：chat.py（HTTP 语义）/ history.py（会话 CRUD）/ mcp.py（MCP 开关）
  │  services/：chat_stream（会话·锁·租约）chat_turn（chunk→SSE）hitl sse
  │  repositories/：conversations（会话/消息/追踪）
  │  ⚠️ 当前仍以进程内方式装配 Agent（agent_session）；切 langgraph-sdk 是迁移剩余项
ERP 后端 (:8081)
  │  仓库自带 Mock（FastAPI + PostgreSQL），实现 23 个基础接口 + 生命周期接口
  └ 也可以改 ERP_BASE_URL 指向真实 Java ERP
```

## 2. 一次对话的链路

1. `POST /api/chat/stream` 建立 SSE
2. 先落库用户消息（断流也不会丢），再推第一个 `thinking`
3. Agent 图执行：计划 → 工具/子 Agent → 输出（不再做 LLM 结果复审）
4. 生成过程中每 1.5 秒保存一次进度；`finally` 用 `asyncio.shield` 兜底
5. 需要人工确认时发 `interrupt`，前端渲染审批卡片，`POST /api/chat/{thread_id}/resume` 继续

## 3. 中间件栈

| # | 中间件 | 职责 |
|---|---|---|
| 0 | RuntimeBindingMiddleware | 绑定 run 级 user / store / sandbox |
| 1 | SandboxHealthMiddleware | 沙箱健康检查 + 自动重连 |
| 1.5 | ArtifactFlushMiddleware | 轮末扫描 outputs 并补传 RustFS |
| 2 | TodoListMiddleware | `write_todos`（deepagents 默认不装，前端 plan 依赖它） |
| 2.5 | HarnessPhaseMiddleware | 阶段状态机（planning / executing / result） |
| 3 | OrderIntakeMiddleware | 订单意图路由 + 缺字段确定性中断 |
| 3.5 | MemoryRetrievalMiddleware | 检索门控 + facts / episodes 注入（≤ MEMORY_INJECTION_CHARS） |
| 4 | ProgressiveSkillsMiddleware | 技能目录注入（**turn 级缓存**，不再每次模型调用重扫） |
| 4.5 | SkillsSyncMiddleware | 技能文件夹级增量同步 |
| 5 | UserSkillsRestoreMiddleware | 用户自定义技能恢复 |
| 6 | ToolsSummarizationMiddleware | 工具调用摘要 |
| 6.5 | MemoryJournalMiddleware | 轮末写 turn，worker 每 N 轮整合 facts + episode |
| 7 | SandboxCircuitBreakerMiddleware | 沙箱熔断 |
| 8 | ModelCallLimitMiddleware | 模型调用次数限制 |
| 9 | ToolCallLimitMiddleware | 工具调用次数限制 |

跨会话记忆已收敛为极简版：facts + episodes，没有偏好抽取、profile、pinned 或人工确认队列。

## 4. 工具与 DataAgent

- **主 Agent 只保留编排/展示工具**：chart_generator（26 种图表，**仅用户本轮明确要求时**）、web_fetch、install_skill、list_user_skills、download_sandbox_file、list_sandbox_files、generate_document、generate_table_report、技能读取、bing_search
- **49 个 ERP 工具**（MCP，默认进程内）：只给子 Agent，不注册到主 Agent
  - `procurement-order`：订单创建/修改/状态 + 零件/供应商查询
  - `procurement-lifecycle`：请购、RFQ、报价比较、收货、质检、退货、多仓库存、库存流水、BOM 缺料
  - `sql-analyst`：只读数据工具
  - `report-writer`：多步调研 + 长文写作 + 按需图表；只读，不写订单，不持有裸 SQL/schema
- **产物自导出**：`generate_chart` / `generate_document` 在 outputs 已挂载时直接上传 RustFS
  并返回 http 地址，不再要求模型再调一次 `download_sandbox_file`
- **DataAgent**：
  - `data/source.py`：`SqlSource` 协议 + SQLAlchemy 实现（当前 PostgreSQL，可换 MySQL）
  - `data/semantic/erp.yaml`：表、字段别名、join、指标口径、状态枚举、业务术语、few-shot 示例
  - `tools/data_tools.py`：`list_tables / describe_table / run_readonly_sql / get_query_result / search_schema / search_sql_examples`
  - `run_readonly_sql`：sqlglot AST 校验 + 只读事务 + `statement_timeout` + 行数限制；
    执行时用 `no_parameters=True`（避免 `%` 被 DBAPI 当占位符），并拒绝
    `:name` / `%(name)s` / `$1` 绑定参数（DataAgent 只执行自包含 SQL）
  - `data/results.py`：查询结果按 `(user_id, thread_id, result_id)` 存入 Store，
    默认每线程保留 50 条、TTL 24h；`run_readonly_sql` 返回 `result_id`，
    `report-writer` 通过 `get_query_result` 读取，缺数据时用 `query_data`
    （agent-as-tool，内部走 `sql-analyst`），不持有裸 SQL/schema
  - `DelegationContextMiddleware`（主 Agent）：调 `task(report-writer/sql-analyst)` 时自动附上
    最近 3 轮对话和最近查询的 `result_id`；不加载 schema/Qdrant
  - `DataContextMiddleware`（仅 `sql-analyst`）：指代消解、确定性时间转换、业务术语召回、
    canonical query、检索扩展；Qdrant（按 `kind` 过滤）与关键词合并后走 `data/rerank.py` 精排
  - `data/query.py`：`DataQueryContext`、`resolve_time_range`、glossary/expansion；不改主 Agent
  - `sql-analyst` / `report-writer` / `procurement-lifecycle` 子 Agent 带 `ToolCallLimit` + `ModelCallLimit`
    硬上限，`exit_behavior="end"`；主 Agent 的 limit 不会自动传进子 Agent
  - Qdrant（可选）：只做 table/column/metric/glossary/example 检索，不参与 SQL 执行；
    预热完成前检索直接回退 `SemanticCatalog` 关键词，避免首请求等待模型加载
  - embedding：`QDRANT_EMBEDDING_BACKEND=auto|fastembed|sentence_transformers`；
    本地 PyTorch 模型（如 `backend/embedding/bge-large`）用 `sentence_transformers`
- **外部 MCP（可选）**：`config/mcp.json` 配置的第三方服务
- **记忆工具**：`read_memory` / `remember` / `manage_memory`；没有前端确认队列

启动日志会打印主 Agent 与子 Agent 各自的实际工具数量。

## 5. 跨会话记忆（显式写入）

| 内容 | 介质 | 策略 |
|---|---|---|
| 偏好 preferences | `agent_memory.preferences` | `scope + key + value`，按任务类型直接注入，不过检索 |
| 事实 facts | `agent_memory.facts` | 只由用户显式 `remember` 写入，FTS 检索 |
| 近期经历 episodes | `agent_memory.episodes` | 保留表结构，自动写入默认关闭 |

设计原则：**默认什么都不记**。

- 写：只有用户明确说“记住……”（`remember`）或设定长期规则（`set_preference`）才写入。
  系统不从对话里自动抽取，`MEMORY_AUTO_CONSOLIDATE=false`（默认）。
- 读：偏好按 `scope` 直接注入主 Agent 提示；事实只在用户提到“上次/之前/还记得”时
  由 `read_memory` 显式检索。`MEMORY_GATE_MODE=off`（默认）表示不做自动检索，
  因此正常对话零额外 LLM 调用。
- 不记 ERP 已有的数据（金额、库存、BOM、订单明细）；查询结果随时可重做。

因此默认配置下，记忆系统在对话过程中不产生任何 LLM 调用：
每轮既不写 journal，也不跑检索门控，也不做后台蒸馏。

开启自动整合（`MEMORY_AUTO_CONSOLIDATE=true`）后才会恢复
`turns → worker → facts/episode` 的后台蒸馏路径。

其余持久化：

| 内容 | 介质 | 策略 |
|---|---|---|
| 当前会话消息、工具结果、todo | LangGraph 状态 + PostgreSQL checkpoint | 供恢复用，归档不删原消息 |
| Skills、产物元数据 | PostgreSQL `agent_state` Store | 按用户隔离 |
| 产物文件与上传 | RustFS | 唯一持久化层 |

## 6. 沙箱

- 7 层防护：只读根文件系统、`--tmpfs /tmp`、内存/CPU 上限、网络隔离、`cap-drop ALL`、seccomp、PID 限制
- 容器以宿主 UID:GID 运行（`SANDBOX_RUN_USER`）；bind mount 产物归后端用户，避免 root 写文件后宿主无法删除导致重复上传
- 可写 tmpfs 显式声明 `mode=0777`，确保非 root 运行用户可写 workspace/skills/pydeps
- 安全容器创建失败默认 **fail closed**；只有 `allow_insecure_fallback=true` 才允许开发回退
- 网络模式只允许 `none` / `bridge`，默认 `none`
- 用户数据目录（每个用户一个容器）：
  - 宿主机：`/tmp/erp-agent-runtime/users/{user_id}/user-data/{uploads,outputs}`（仅 runtime staging）
  - 容器：`/mnt/user-data/uploads`、`/mnt/user-data/outputs`（rw bind mount）
  - `/mnt/user-data/workspace` 是 tmpfs，不持久化
  - 产物/上传文件的持久化存储在 RustFS；staging 在容器销毁/启动清理时上传后删除
  - `user-data_mounts=true` 时 warm pool 自动停用（认领后无法补挂载）
- Python 依赖安装在 `/opt/pydeps`（exec tmpfs），不能用 noexec 的 workspace
- 五态生命周期：预热池 → 认领 → PostgreSQL 缓存 → 新建 → 销毁
- 镜像由 `docker/Dockerfile.sandbox` 构建
- 工具调用通过 `RuntimeBindingMiddleware` 绑定当前 run 的 user/store/sandbox，并在 `finally` 复位
- Agent run 通过 `SandboxHealthMiddleware` 持有 lease，空闲回收不会误删运行中的容器
- 启动期同时清理未登记的 warm 容器与超过安全年龄的孤儿用户容器
- `sandbox_cache` 以 `user_id` 为主键；健康检查会实际 exec `true`
- RustFS artifact 元数据在 `agent_state.artifacts`；同一 `(user_id, kind, relative_path)` 只有一条 `ready` 记录
- `install_skill` 只写当前用户沙箱 + PostgreSQL 用户级 Store，不再写宿主全局 skills
- `web_fetch` / `install_skill` 默认拒绝私网/loopback/链路本地地址，并限制下载与解压大小
- 下载文件名统一经 `tools/path_safety.py` 做单文件名 + containment 校验；宿主机本地回退默认关闭
- 上传接口流式写 RustFS，并在当前沙箱 staging 留一份；`max_upload_mb` 限制单文件大小
- `backends/artifact_service.py` 负责 S3/RustFS 上传、元数据、代理读取、删除、uploads 水合
- `artifact_id` 每次唯一，`(user_id, kind, relative_path)` 只有一条 `ready` 记录；旧版本保留到会话/用户删除
- `user_data_cleanup.py` 在容器销毁/启动清理时先 flush outputs 到 RustFS，再删除 staging
- `backends/` 内按关注点分工：
  - `sandbox_manager.py` 状态机与编排（池、认领、重建、租约、健康、空闲回收）
  - `sandbox_entry.py` 条目元数据 + 容器创建 + user-data 挂载路径
  - `sandbox_cache.py` `agent_state.sandbox_cache` 表读写（user→container 映射）
  - `sandbox_reaper.py` 启动期孤儿 warm 容器清理（只读命名前缀 + 缓存）
  - `artifact_service.py` RustFS 持久化、uploads 水合、outputs flush、删除

## 7. API 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/chat/stream` | SSE 流式对话 |
| POST | `/api/chat/{thread_id}/resume` | 中断恢复（approve / reject / edit / 补充信息） |
| GET | `/api/chat/{thread_id}/state` | 是否处于中断中 |
| GET | `/api/history?user_id=` | 会话列表 |
| GET | `/api/history/{thread_id}/messages` | 会话消息 |
| DELETE | `/api/history/{thread_id}` | 删除会话（硬删除，含该会话的 RustFS artifacts） |
| GET | `/api/artifacts?user_id=&thread_id=&kind=` | 列出当前用户的产物/上传文件 |
| GET | `/api/artifacts/{user_id}/{path}` | 从 RustFS 代理读取产物（支持 Range） |
| GET | `/api/download/{user_key}/{filename}` | 旧路由；RustFS 开启时返回 410 |
| POST | `/api/uploads` | 上传文件到 RustFS（form：`user_id` + 可选 `thread_id` + `files`） |
| GET | `/api/uploads?user_id=` | 列出当前用户的上传文件 |
| DELETE | `/api/uploads/{filename}?user_id=` | 删除上传文件 |
| GET | `/api/mcp/servers` | MCP server 列表及启用状态 |
| POST | `/api/mcp/servers/{name}/toggle` | 启用/禁用某个 MCP server（body：`{"enabled": bool}`，下一条对话生效） |
| GET | `/api/memory?user_id=&kind=fact\|episode` | 列出事实或经历 |
| GET | `/api/memory/search?q=&user_id=&kind=` | 检索事实或经历 |
| POST | `/api/memory/facts` | 手动新增一条事实 |
| PATCH | `/api/memory/facts/{id}` | 修改一条事实 |
| DELETE | `/api/memory/facts/{id}` | 删除一条事实 |
| DELETE | `/api/memory/episodes/{id}` | 删除一条经历 |
| GET | `/health` | 健康检查 |

`resume` 的 `edit` 决策由后端补成框架要求的 `edited_action`，并把散参数包回 `order_data`。

## 8. 关键配置

- `backend/packages/harness/erpflow/subagents/configs/*.yaml`：子 Agent 工具集与提示词
- `backend/config/sandbox_config.toml`：沙箱资源与镜像
- `.env`：模型、数据库、ERP 地址、RustFS、记忆（见 `.env.example`）
- RustFS：`RUSTFS_ENDPOINT`（默认 `http://localhost:9100`）、`RUSTFS_BUCKET`、`RUSTFS_ACCESS_KEY`、`RUSTFS_SECRET_KEY`

## 9. 评测与验收

见 `evals/`（业务验收）与 `docs/` 下的验收记录。所有数字都是本地有限样本，不代表线上 SLA。
