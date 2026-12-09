# ERP 智能采购助手

面向摩托车零部件采购的对话工作台：查库存、比供应商、下单走审批。写操作不会直接落库，先弹审批卡片，人可以改参数、批准或拒绝。

![空状态](docs/images/01-welcome.png)

| 对话与数据表格 | 写入前的人工审批 |
|---|---|
| ![对话](docs/images/02-conversation.png) | ![审批](docs/images/03-approval.png) |

## 实测效果

| 新增采购订单：缺字段弹表单 → 补齐 → 审批 → 落库 | 零部件分析：沙箱生成图表并导出内嵌 |
|---|---|
| <img src="result/新增采购订单.png" width="420"> | <img src="result/零件分析.png" width="420"> |

## 能做什么

- **库存预警**：按安全库存算缺口，可直接生成补货建议
- **DataAgent（NL2SQL）**：自然语言转只读 SQL，返回 SQL + 结果表；图表仅在用户明确要求时生成
- **零部件 / 供应商查询**：价格、型号、关联供应商、信用评级
- **订单全流程**：创建、修改、状态推进（只能逐级前进），写入前必须人工确认
- **图表与文档**：26 种图表、Markdown / HTML / CSV / JSON 导出并可下载
- **记忆**：只记用户明确要求记住的事实与长期偏好；可按作用域注入，可改可删，默认不自动抽取
- **技能**：按需加载，不提前塞满上下文
- **沙箱**：生成的代码在隔离容器里执行

## 环境要求

| 依赖 | 版本 | 用途 |
|---|---|---|
| Docker | 24+ | PostgreSQL、Qdrant、RustFS、代码沙箱 |
| Python | 3.13+ | 后端与 Mock ERP |
| [uv](https://docs.astral.sh/uv/) | 最新 | 装 Python 依赖 |
| Node.js | 18+ | 前端 |
| DeepSeek API Key | — | 对话、联网搜索共用 |

## 快速开始

### 1. 起数据库（Docker）

```bash
cp .env.example .env          # 先填 DEEPSEEK_API_KEY / RUSTFS_ACCESS_KEY / RUSTFS_SECRET_KEY
docker compose up -d postgres qdrant rustfs
```

`.env` 里确认 PostgreSQL 连接（`.env.example` 默认值即可）：

```dotenv
ERP_DB_URL=postgresql+psycopg2://postgres:postgres123@localhost:5432/erp_agent
# Agent 状态库默认复用 ERP_DB_URL
AGENT_DB_SCHEMA=agent_state
```

会话、沙箱映射、LangGraph checkpoint、Store 与 artifact 元数据都在 PostgreSQL 的
`agent_state` schema 中。

产物（outputs）和上传文件（uploads）的唯一持久化存储是 RustFS：

```dotenv
RUSTFS_ENABLED=true
RUSTFS_ENDPOINT=http://localhost:9100   # 宿主端口避开 MCP 的 9000
RUSTFS_BUCKET=erp-agent-artifacts
```

本地 `/tmp/erp-agent-runtime` 只做沙箱 bind mount 的短期 staging；文件上传到
RustFS 后会删除。Gateway 通过 `/api/artifacts/{user_id}/{path}` 代理读取。
RustFS Console 默认只监听 `127.0.0.1:9101`。

DataAgent 的 schema / SQL 示例检索使用 Qdrant；首次启动后灌一次语义层：

```bash
cd backend
uv run python scripts/ingest_data_agent.py --recreate
```

不启动 Qdrant 也能用：`QDRANT_URL` 留空时自动退化为本地语义层关键词检索。

如果使用本地 PyTorch embedding 模型（例如 `backend/embedding/bge-large`）：

```bash
cd backend
uv sync --extra local-embeddings
```

`.env`：

```dotenv
QDRANT_EMBEDDING_BACKEND=sentence_transformers
QDRANT_EMBEDDING_MODEL=./embedding/bge-large
```

`QDRANT_EMBEDDING_BACKEND=auto` 时，模型路径存在就用 sentence-transformers，
否则按 fastembed 模型名加载。更换 embedding 模型后需要重新执行
`ingest_data_agent.py --recreate`，否则向量维度不一致。

### 2. 构建沙箱镜像

代码沙箱由后端通过 Docker API 按需创建，镜像要提前构建好：

```bash
docker build -f docker/Dockerfile.sandbox -t erp-agent-sandbox:latest docker/
```

> 只构建镜像，不需要常驻容器；每次对话后端自己起临时沙箱。
> 镜像名要和 `.env` 里的 `SANDBOX_IMAGE` 一致。

### 3. 初始化 ERP 数据库

首次启动 Mock ERP 会自动建表并灌入示例数据，**这一步可以跳过**。

如果要手动初始化空库（只建表 + 插入数据，不删除已有数据）：

```bash
docker compose exec -T postgres psql -U postgres -d erp_agent < backend/erp_mock/schema.sql
docker compose exec -T postgres psql -U postgres -d erp_agent < backend/erp_mock/seed_data.sql
```

数据集是摩托车整车厂模型：20 张业务表，约 300 家供应商、600+ 个零部件、30 个车型、3 个仓库、3000 张采购订单、1 万行明细，以及 BOM、报价、请购、RFQ、收货、质检、退货和库存流水。表结构、字段、关系和示例数据说明见 `backend/erp_mock/README.md`。

### 4. 安装 Python 依赖

```bash
cd backend
uv sync
```

> 后端是 uv workspace 两层：`backend/pyproject.toml`（网关，不打包）+ `packages/harness`（`erpflow-harness`，可安装）。`uv sync` 一次装好两者并建 `backend/.venv`；`erp_mock/` 是 Mock ERP 源码目录，随目录直接运行。

### 5. 启动三个进程

**终端 1：Mock ERP（:8081）**

```bash
cd backend
uv run python -m erp_mock.main
```

这是一个 FastAPI + PostgreSQL 的本地 ERP，保留 Agent 需要的 23 个基础接口，并新增车型/BOM、报价、请购、RFQ、收货、质检、退货、多仓库存和库存流水接口。要接真实 ERP 时这一步不用起，改 `.env` 的 `ERP_BASE_URL` 即可。

**终端 2：Agent 服务（LangGraph Server，:2024）**

```bash
cd backend
uv run langgraph dev --no-browser --no-reload
```

图入口在 `langgraph.json`：`erpflow.graph:make_lead_agent`，checkpointer 由 `erpflow/checkpointer.py` 提供。

**终端 3：后端网关（:8000）**

```bash
cd backend
uv run python -m app.gateway.app
```

> 两个入口都用 `python -m`，cwd 自动进 `sys.path`，不需要设置 `PYTHONPATH`。

49 个 ERP 工具默认进程内加载，不需要单独启动 MCP Server：23 个基础工具 + 车型/BOM、报价、请购、RFQ、收货、质检、退货、多仓库存和库存流水。它们只给子 Agent，不注册到主 Agent。

**终端 4：前端（:3000）**

```bash
cd frontend
npm install
npm run dev
```

### 6. 打开 http://localhost:3000

## 可选：接入外部 MCP

项目默认只加载内置的 ERP 工具。要接第三方 MCP 服务，新建 `backend/config/mcp.json`（该文件默认不存在）：

```json
{
  "mcpServers": {
    "bing-search": {
      "command": "bing-cn-mcp",
      "args": []
    },
    "amap-maps": {
      "type": "streamable_http",
      "url": "https://mcp.api-inference.modelscope.net/<your-id>/mcp"
    }
  }
}
```

- `command` 是本地进程方式，需要该命令已安装并可执行
- `streamable_http` 是远程服务，填对方给的 URL
- 接得越多，冷启动越慢（每个远程服务要建连，失败还会重试），工具也会挤占模型上下文。**不用的服务不要写进去。**
- 临时不想删配置时可以只禁用：`.env` 里加 `MCP_DISABLED_SERVERS=bing-search,amap-maps,12306`，重启即生效，内置 ERP 工具不受影响。

## 换成你自己的 ERP

改 `.env`：

```dotenv
ERP_BASE_URL=http://your-erp-host:8081
```

接口契约见 `backend/erp_mock/main.py`（基础接口）与 `backend/erp_mock/api_lifecycle.py`（生命周期接口）。接了真实 ERP 就不用启动 Mock。

## 目录结构

后端是 **两层单向依赖**：`app`（网关）可以 import `erpflow`，**`erpflow` 绝不能 import `app`**——由 `tests/test_harness_boundary.py` 静态扫描守住。

```
├── frontend/                    # Next.js 前端
├── backend/
│   ├── app/                     # 网关层 app.*（不打包，python -m app.gateway.app）
│   │   ├── gateway/             #   FastAPI 装配 + routers（chat / history / mcp）
│   │   ├── services/            #   应用服务：Agent 会话、SSE 编排
│   │   ├── repositories/        #   数据访问：PostgreSQL / 会话消息
│   │   └── mcp_server/          #   独立 MCP Server 进程（:9000，可选）
│   ├── packages/harness/        # 核心层 erpflow-harness（可安装、可独立演进）
│   │   └── erpflow/
│   │       ├── graph.py         #   LangGraph Server 图入口（make_lead_agent）
│   │       ├── checkpointer.py  #   checkpointer 工厂（PostgreSQL / 内存兜底）
│   │       ├── agent/           #   Agent 装配（build）+ 沙箱引导（bootstrap）
│   │       ├── middlewares/     #   中间件（phase / 沙箱 / 审批等）
│   │       ├── skills/          #   技能加载与渐进披露
│   │       ├── backends/        #   Docker 沙箱 + 池维护 + RustFS artifact service
│   │       ├── tools/           #   自定义工具 + MCP 客户端
│   │       ├── integrations/erp #   ERP HTTP 客户端 + 49 个领域工具（唯一实现）
│   │       ├── subagents/       #   YAML 声明式子 Agent
│   │       ├── store.py         #   PostgresStore + 进程级单例
│   │       └── config/          #   配置单一入口：paths / sandbox / settings / llm
│   ├── erp_mock/                # Mock ERP（FastAPI + PostgreSQL）+ 种子 SQL
│   ├── skills/                  # 技能数据资产（按需加载）
│   ├── config/                  # 沙箱 TOML、外部 MCP 配置
│   ├── tests/                   # 扁平 pytest + 架构边界守卫
│   ├── langgraph.json           # LangGraph Server 入口清单
│   ├── pyproject.toml           # workspace 根（网关依赖，不打包）
│   ├── ruff.toml
│   └── uv.lock
├── docker/                      # 沙箱镜像 Dockerfile
├── evals/                       # 业务验收
├── docs/                        # 架构说明与验收记录
├── compose.yaml                 # PostgreSQL / Qdrant / RustFS
└── .env.example
```

## 常见问题

**前端能打开，但发消息没反应**
后端没起或端口不对。先看 http://localhost:8000/health 是否返回 `{"status":"healthy"}`。

**报沙箱镜像不存在**
先执行第 2 步构建 `erp-agent-sandbox:latest`，并确认 `.env` 的 `SANDBOX_IMAGE` 与镜像名一致。

**回复不是流式，而是一次性蹦出来**
前端 `next.config.ts` 里的 `compress: false` 不能删。Next 的 gzip 会把 SSE 整条缓冲，改成压缩后就不再逐字输出。

**历史会话点进去是空的**
确认后端是当前版本：旧版本只在流正常结束时才保存消息，切换会话会丢。现在用户消息即时入库、生成中定时保存、断流也会兜底保存。

**数据库连不上**
`docker compose ps` 看 PostgreSQL 是否 healthy；`.env` 里的 `ERP_DB_URL`
必须指向同一个库（默认 `erp_agent`）。首次启动会自动创建
`agent_state` schema。

## 更多文档

- [架构与实现](docs/ARCHITECTURE.md)：中间件、工具、API 端点
- [Skills 渐进披露](docs/PROGRESSIVE_SKILLS.md)
- [业务验收记录](evals/business/README.md) 与 [Agent 能力实测](docs/AGENT_LIVE_TESTS_20261023.md)

## 已知问题

- 断流时保存的是半截回答，没有 `partial` 标记，后续追问会把它带进上下文
- 冷启动首条消息较慢：外部 MCP 连接、项目文件上传沙箱、Skills 首次全量同步各占数秒
