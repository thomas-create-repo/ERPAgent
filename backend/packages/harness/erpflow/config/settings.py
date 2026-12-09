"""业务配置：环境变量 → pydantic 模型 → 单例。

分工：
- 进程/部署参数（host/port/cors）在 ``app.gateway.config``，只读 env
- 业务参数（LLM/状态库/MCP/沙箱/Agent/追踪）在本模块
- 沙箱还有一层 TOML 覆盖，见 :mod:`erpflow.config.sandbox`

``get_settings()`` 返回单例；测试要改环境时用 ``reset_settings()`` 复位。
"""
from pydantic import BaseModel, Field

from .paths import get_env, get_env_bool, get_env_int
from .sandbox import SandboxSettings


class LLMSettings(BaseModel):
    model: str = "deepseek-flash"
    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    temperature: float = 0.1
    max_tokens: int = 4096
    reasoning_effort: str = "high"


DEFAULT_AGENT_DB_URL = (
    "postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent"
)


class AgentDbSettings(BaseModel):
    """PostgreSQL 状态库：会话、沙箱映射、LangGraph checkpoint/store 共用。"""

    url: str = DEFAULT_AGENT_DB_URL
    db_schema: str = "agent_state"
    # 远程库首次连接要走 DNS+TCP+认证，放宽避免误判不可用
    connect_timeout_seconds: int = 10


class DataSettings(BaseModel):
    """DataAgent 的只读业务数据源。

    默认复用 ERP_DB_URL（当前 Mock ERP 与业务表都在同一个 PostgreSQL 库），
    但执行层通过 SqlSource 适配器访问，不把 Postgres 写进 Agent 代码。
    """

    enabled: bool = True
    url: str = DEFAULT_AGENT_DB_URL
    db_schema: str = "public"
    dialect: str = ""
    max_rows: int = 50
    timeout_seconds: int = 5
    qdrant_url: str = ""
    qdrant_collection_prefix: str = "erp_agent"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    embedding_backend: str = "auto"


class ArtifactSettings(BaseModel):
    """RustFS / S3-compatible artifact storage.

    RustFS is the only durable store for generated artifacts and uploads.
    The local filesystem is used only as a short-lived runtime staging area.
    """

    enabled: bool = True
    endpoint: str = "http://localhost:9100"
    access_key: str = ""
    secret_key: str = ""
    bucket: str = "erp-agent-artifacts"
    region: str = "us-east-1"
    prefix: str = "users"
    connect_timeout_seconds: int = 5
    read_timeout_seconds: int = 60
    max_pool_connections: int = 10


class ErpSettings(BaseModel):
    """外部 ERP（真实系统或 Mock）的接入参数。"""

    base_url: str = "http://localhost:8081"
    http_timeout_seconds: int = 30
    http_max_connections: int = 20


class McpSettings(BaseModel):
    host: str = "0.0.0.0"
    port: int = 9000
    server_url: str = "http://localhost:9000"
    use_embedded: bool = True
    transport: str = "streamable-http"
    path: str = "/mcp"

    @property
    def url(self) -> str:
        return f"{self.server_url}{self.path}"


class AgentSettings(BaseModel):
    max_model_calls: int = 50
    max_tool_calls: int = 30
    # 上下文用到 85% 窗口时触发摘要
    summarization_threshold: float = 0.85
    interrupt_on_tools: dict = Field(default_factory=dict)


class TracingSettings(BaseModel):
    """LangSmith 追踪开关。

    默认关闭：本地开发/CI 不应因为一个 key 而反复连外网（曾经每次超时 10s）。
    """

    enabled: bool = False
    project: str = "erp-agent"


def _interrupt_policy() -> dict:
    """HITL 中断策略：订单与采购生命周期写操作都需要确认。"""
    return {
        "order_create": {"allowed_decisions": ["approve", "reject", "edit"]},
        "order_update": {"allowed_decisions": ["approve", "reject", "edit"]},
        # 状态变更只带 id 和目标状态，改参数没有意义
        "order_update_status": {"allowed_decisions": ["approve", "reject"]},
        "requisition_create": {"allowed_decisions": ["approve", "reject", "edit"]},
        "requisition_update_status": {"allowed_decisions": ["approve", "reject"]},
        "rfq_create": {"allowed_decisions": ["approve", "reject", "edit"]},
        "rfq_record_quote": {"allowed_decisions": ["approve", "reject", "edit"]},
        "rfq_award": {"allowed_decisions": ["approve", "reject"]},
        "receipt_create": {"allowed_decisions": ["approve", "reject", "edit"]},
        "receipt_post": {"allowed_decisions": ["approve", "reject"]},
        "inspection_create": {"allowed_decisions": ["approve", "reject", "edit"]},
        "return_create": {"allowed_decisions": ["approve", "reject", "edit"]},
        "return_update_status": {"allowed_decisions": ["approve", "reject"]},
    }


def _mcp_transport() -> str:
    return (get_env("MCP_TRANSPORT", "streamable-http") or "").strip().lower()


def _mcp_path() -> str:
    default = "/sse" if _mcp_transport() == "sse" else "/mcp"
    return get_env("MCP_PATH", default)


class Settings(BaseModel):
    """全部业务配置的聚合视图。"""

    llm: LLMSettings
    agent_db: AgentDbSettings
    data: DataSettings
    artifacts: ArtifactSettings
    erp: ErpSettings
    mcp: McpSettings
    sandbox: SandboxSettings
    agent: AgentSettings
    tracing: TracingSettings


def _build_settings() -> Settings:
    transport = _mcp_transport()
    return Settings(
        llm=LLMSettings(
            model=get_env("LLM_MODEL", "deepseek-flash"),
            base_url=get_env("LLM_BASE_URL", "https://api.deepseek.com"),
            api_key=get_env("DEEPSEEK_API_KEY", ""),
            temperature=0.1,
            max_tokens=4096,
            reasoning_effort=get_env("LLM_REASONING_EFFORT", "high"),
        ),
        agent_db=AgentDbSettings(
            url=(
                get_env("AGENT_DB_URL", "")
                or get_env("ERP_DB_URL", "")
                or DEFAULT_AGENT_DB_URL
            ),
            db_schema=get_env("AGENT_DB_SCHEMA", "agent_state"),
            connect_timeout_seconds=get_env_int(
                "AGENT_DB_CONNECT_TIMEOUT_SECONDS", 10
            ),
        ),
        data=DataSettings(
            enabled=get_env_bool("DATA_AGENT_ENABLED", True),
            url=(
                get_env("DATA_DB_URL", "")
                or get_env("ERP_DB_URL", "")
                or get_env("AGENT_DB_URL", "")
                or DEFAULT_AGENT_DB_URL
            ),
            db_schema=get_env("DATA_DB_SCHEMA", "public"),
            dialect=get_env("DATA_DB_DIALECT", ""),
            max_rows=get_env_int("DATA_SQL_MAX_ROWS", 50),
            timeout_seconds=get_env_int("DATA_SQL_TIMEOUT_SECONDS", 5),
            qdrant_url=get_env("QDRANT_URL", ""),
            qdrant_collection_prefix=get_env(
                "QDRANT_COLLECTION_PREFIX", "erp_agent"
            ),
            embedding_model=get_env(
                "QDRANT_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5"
            ),
            embedding_backend=get_env("QDRANT_EMBEDDING_BACKEND", "auto"),
        ),
        artifacts=ArtifactSettings(
            enabled=get_env_bool("RUSTFS_ENABLED", True),
            endpoint=get_env("RUSTFS_ENDPOINT", "http://localhost:9100") or "",
            access_key=get_env("RUSTFS_ACCESS_KEY", "") or "",
            secret_key=get_env("RUSTFS_SECRET_KEY", "") or "",
            bucket=get_env("RUSTFS_BUCKET", "erp-agent-artifacts") or "erp-agent-artifacts",
            region=get_env("RUSTFS_REGION", "us-east-1") or "us-east-1",
            prefix=get_env("RUSTFS_PREFIX", "users") or "users",
            connect_timeout_seconds=get_env_int("RUSTFS_CONNECT_TIMEOUT_SECONDS", 5),
            read_timeout_seconds=get_env_int("RUSTFS_READ_TIMEOUT_SECONDS", 60),
            max_pool_connections=get_env_int("RUSTFS_MAX_POOL_CONNECTIONS", 10),
        ),
        erp=ErpSettings(
            base_url=get_env("ERP_BASE_URL", "http://localhost:8081"),
            http_timeout_seconds=get_env_int("HTTP_TIMEOUT", 30),
            http_max_connections=get_env_int("HTTP_MAX_CONNECTIONS", 20),
        ),
        mcp=McpSettings(
            host=get_env("MCP_HOST", "0.0.0.0"),
            port=get_env_int("MCP_PORT", 9000),
            server_url=get_env("MCP_SERVER_URL", "http://localhost:9000"),
            use_embedded=get_env_bool("MCP_USE_EMBEDDED", True),
            transport=transport,
            path=_mcp_path(),
        ),
        sandbox=SandboxSettings(),
        agent=AgentSettings(
            max_model_calls=get_env_int("MAX_MODEL_CALLS", 50),
            max_tool_calls=get_env_int("MAX_TOOL_CALLS", 30),
            interrupt_on_tools=_interrupt_policy(),
        ),
        tracing=TracingSettings(
            enabled=get_env_bool("LANGSMITH_TRACING", False),
            project=get_env("LANGSMITH_PROJECT", "erp-agent"),
        ),
    )


_settings: Settings | None = None


def get_settings() -> Settings:
    """返回进程级配置单例（首次调用时构建）。"""
    global _settings
    if _settings is None:
        _settings = _build_settings()
    return _settings


def reset_settings() -> None:
    """测试用：丢弃缓存，下次调用重新读环境。"""
    global _settings
    _settings = None
