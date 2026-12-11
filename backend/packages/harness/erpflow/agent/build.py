"""Agent 装配：LLM + 沙箱后端 + 工具 + 子 Agent + 中间件 + 提示词。

沙箱引导（文件上传）在 :mod:`erpflow.agent.bootstrap`；图入口在
:mod:`erpflow.graph`（LangGraph Server 用 ``make_lead_agent`` 调用本模块）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, LocalShellBackend, StoreBackend
from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    TodoListMiddleware,
    ToolCallLimitMiddleware,
)

from ..config import (
    DATA_AGENT_ENABLED,
    INTERRUPT_ON_TOOLS,
    MAX_MODEL_CALLS,
    MAX_TOOL_CALLS,
    SANDBOX_HEALTH_CHECK_INTERVAL_SECONDS,
    SKILLS_DIR,
    get_llm,
    skills_store_namespace,
)
from ..log_utils import agent_logger
from ..memory.config import DEFAULT_MEMORY_CONFIG
from ..memory.injection import MEMORY_SLOT
from ..memory.preferences import PREFERENCES_SLOT
from ..memory.repository import get_memory_repository
from ..prompts import get_prompt
from ..schema import ProcurementContext
from .bootstrap import bootstrap_sandbox

if TYPE_CHECKING:
    from langgraph.checkpoint.base import BaseCheckpointSaver
    from langgraph.store.base import BaseStore


# 主 Agent 只保留编排/展示/技能工具。
# ERP 查询与 SQL 都下沉到子 Agent，避免主上下文携带 30+ 个工具 schema。
_MAIN_TOOL_ALLOWLIST = frozenset(
    {
        "generate_document",
        "generate_table_report",
        "download_sandbox_file",
        "list_sandbox_files",
        "web_fetch",
        "install_skill",
        "list_user_skills",
        "read_memory",
        "remember",
        "manage_memory",
        "set_preference",
        "manage_preference",
    }
)
_SKILL_TOOL_PREFIXES = ("read_skill", "list_skills")

# 子 Agent 的运行上限：主 Agent 的 ToolCallLimit / ModelCallLimit 不会自动
# 传进子 Agent，一次 SQL 错误曾在 sql-analyst 内部放大成 96 次工具调用。
# exit_behavior="end" 是关键：默认的 "continue" 只拦工具，模型还会继续。
_SUBAGENT_LIMITS = {
    "sql-analyst": (10, 12),
    "report-writer": (16, 20),
    "procurement-lifecycle": (16, 18),
}


def _apply_subagent_limits(spec):
    """给已知子 Agent 加硬上限，返回是否应用。"""
    limits = _SUBAGENT_LIMITS.get(str(spec.get("name") or ""))
    if limits is None:
        return False
    tool_limit, model_limit = limits
    spec.setdefault("middleware", []).extend(
        [
            ToolCallLimitMiddleware(run_limit=tool_limit, exit_behavior="end"),
            ModelCallLimitMiddleware(run_limit=model_limit, exit_behavior="end"),
        ]
    )
    return True


def _select_main_tools(tools):
    """主 Agent 工具白名单；技能读取工具按前缀动态放行。"""
    selected = []
    for tool in tools:
        name = str(getattr(tool, "name", ""))
        if (
            name in _MAIN_TOOL_ALLOWLIST
            or name.startswith(_SKILL_TOOL_PREFIXES)
            or "bing" in name.lower()
        ):
            selected.append(tool)
    return selected


def create_main_agent(
    user_context: ProcurementContext | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    *,
    enable_sandbox: bool = True,
):
    """
    创建主 Agent 实例

    组装顺序（严格遵循文档）：
    1. LLM（DeepSeek）
    2. CompositeBackend 三层路由（default=sandbox, /memories/=Store, /persisted-skills/=Store）
    3. 工具加载（MCP + chart + hitl）
    4. 子Agent配置（YAML声明式）
    5. 中间件栈（7自定义 + 框架内置）
    6. 创建 Agent

    Args:
        user_context: 用户上下文（用户 ID / 用户名）
        checkpointer: LangGraph checkpointer（会话持久化）
        store: LangGraph store（跨会话存储）
        enable_sandbox: 是否领取/创建用户沙箱。state 读取等非执行路径应传 False。

    Returns:
        CompiledStateGraph - 可执行的 Agent 图
    """
    if user_context is None:
        user_context = ProcurementContext()

    agent_logger.info(f"Creating main agent for user: {user_context.user_id}")

    # ===== 1. LLM =====
    llm = get_llm()
    # 订单意图分类只需要快速、非思考模型
    intent_llm = get_llm(thinking=False)

    # ===== 2. Backend - Manager + Stable Proxy + CompositeBackend =====
    # Manager 负责用户级领取/恢复/重建；Proxy 保持 Agent 已持有的后端引用稳定。
    sandbox_manager_instance = None
    managed_sandbox = False
    claimed_sandbox = False
    manager_for_cleanup = None
    if enable_sandbox:
        try:
            from ..backends.sandbox_holder import set_sandbox
            from ..backends.sandbox_manager import sandbox_manager
            from ..backends.sandbox_proxy import SandboxBackendProxy

            manager_for_cleanup = sandbox_manager
            raw_sandbox = sandbox_manager.get_sandbox(user_context.user_id)
            claimed_sandbox = True
            sandbox_backend = SandboxBackendProxy(raw_sandbox)
            bootstrap_sandbox(sandbox_backend)
            sandbox_manager_instance = sandbox_manager
            managed_sandbox = True
            # 注册的是稳定 Proxy，而不是会在重建后失效的原始 Docker 连接。
            set_sandbox(sandbox_backend, user_context.user_id)
            agent_logger.info(
                f"Using managed Docker sandbox for {user_context.user_id}: "
                f"{sandbox_backend.container_name}"
            )
        except Exception as e:
            # bootstrap / 注册失败时，刚领取的容器不能留在缓存里变孤儿。
            if claimed_sandbox and manager_for_cleanup is not None:
                try:
                    manager_for_cleanup.destroy_user_sandbox(user_context.user_id)
                    agent_logger.info(
                        f"Destroyed unusable claimed sandbox for {user_context.user_id}"
                    )
                except Exception as cleanup_error:
                    agent_logger.warning(
                        f"Failed to clean up claimed sandbox for "
                        f"{user_context.user_id}: {cleanup_error}"
                    )
            agent_logger.warning(
                f"Managed Docker sandbox unavailable ({e}), falling back to LocalShell"
            )
            sandbox_backend = LocalShellBackend(virtual_mode=True)
            from ..backends.sandbox_holder import set_sandbox
            set_sandbox(None, user_context.user_id)
    else:
        # state 读取等非执行上下文：不领取容器，也不启动预热池。
        sandbox_backend = LocalShellBackend(virtual_mode=True)
        from ..backends.sandbox_holder import set_sandbox
        set_sandbox(None, user_context.user_id)
        agent_logger.info(
            f"Sandbox disabled for non-executing graph ({user_context.user_id})"
        )

    # deepagents >= 0.7 要求传入已初始化的 Backend 实例，
    # 不再接受旧版的 backend factory。
    backend_routes = {}
    if store is not None:
        backend_routes["/memories/"] = StoreBackend(
            namespace=lambda _rt: (user_context.user_id,),
        )
        backend_routes["/persisted-skills/"] = StoreBackend(
            namespace=lambda _rt: skills_store_namespace(user_context.user_id),
        )
    composite_backend = CompositeBackend(
        default=sandbox_backend,
        routes=backend_routes,
    )

    # ===== 3. 加载工具 =====
    from ..tools.chart_generator import generate_chart
    from ..tools.document_generator import generate_document, generate_table_report
    from ..tools.download_sandbox_file import download_sandbox_file, list_sandbox_files
    from ..tools.hitl_tools import request_order_info
    from ..tools.mcp_client import load_mcp_tools_sync
    from ..tools.skill_management import list_user_skills
    from ..tools.web_fetch import install_skill, web_fetch

    mcp_tools = load_mcp_tools_sync()
    custom_tools = [generate_chart, web_fetch, install_skill, list_user_skills, request_order_info,
                    download_sandbox_file, list_sandbox_files,
                    generate_document, generate_table_report]

    all_tools = mcp_tools + custom_tools

    # 极简跨会话记忆：事实 + 近期经历，没有偏好抽取/画像/确认队列。
    memory_repo = (
        get_memory_repository(DEFAULT_MEMORY_CONFIG)
        if DEFAULT_MEMORY_CONFIG.enabled
        else None
    )
    if memory_repo is not None:
        from ..memory.tools import (
            manage_memory,
            manage_preference,
            read_memory,
            remember,
            set_preference,
        )
        custom_tools.extend([
            read_memory,
            remember,
            manage_memory,
            set_preference,
            manage_preference,
        ])
        all_tools = mcp_tools + custom_tools

    # ===== 3.5 DataAgent 只读工具（只给 sql-analyst） =====
    data_tools = []
    data_catalog = None
    data_retriever = None
    DataContextMiddleware = None
    if DATA_AGENT_ENABLED:
        try:
            from ..data import (
                get_data_retriever,
                get_data_source,
                get_semantic_catalog,
            )
            from ..data.middleware import DataContextMiddleware as _DataContextMiddleware
            from ..tools.data_tools import build_data_tools

            data_catalog = get_semantic_catalog()
            data_retriever = get_data_retriever()
            data_tools = build_data_tools(
                get_data_source(), data_catalog, retriever=data_retriever
            )
            DataContextMiddleware = _DataContextMiddleware
            agent_logger.info(
                f"DataAgent tools loaded: {[t.name for t in data_tools]}"
            )
        except Exception as exc:
            agent_logger.warning(f"DataAgent disabled ({exc})")
            data_tools = []
            data_catalog = None

    # Prompt disclosure is independent from physical sandbox file synchronization.
    from ..skills import (
        SLOT,
        ProgressiveSkillsMiddleware,
        SkillCatalog,
        attach_to_subagents,
    )
    skill_catalog = SkillCatalog(SKILLS_DIR, store=store, user_id=user_context.user_id,
                                 sandbox=managed_sandbox)
    skill_read_tools = skill_catalog.tools()
    all_tools.extend(skill_read_tools)

    agent_logger.info(
        f"Tools loaded: {len(mcp_tools)} MCP + {len(custom_tools)} custom + "
        f"{len(skill_read_tools)} skill readers = {len(all_tools)} total"
    )

    # ===== 4. 加载子Agent配置 =====
    from ..subagents.loader import load_subagent_configs, resolve_subagent_tools
    subagent_configs = load_subagent_configs()
    if data_catalog is None:
        # 数据源不可用时不要留下一个没有工具的空 sql-analyst。
        subagent_configs = [
            config for config in subagent_configs if config["name"] != "sql-analyst"
        ]
    subagent_tools = all_tools + data_tools
    subagents = resolve_subagent_tools(subagent_configs, subagent_tools)

    # sql-analyst 保持单一职责：不挂 skill 目录，只注入语义层上下文；
    # report-writer 需要数据上下文 + 技能，但同样不挂渐进披露目录；
    # 其他子 Agent 继续使用渐进式 Skills。
    skill_subagents = []
    for spec in subagents:
        if spec["name"] == "sql-analyst":
            # 画图时结果表要转成 JSON 作为工具参数，1024 容易截断。
            spec["model"] = get_llm(thinking=False, max_tokens=2048)
            if data_catalog is not None and DataContextMiddleware is not None:
                # Query rewrite + Qdrant/keyword recall + rerank live only in
                # the data subagent; the main agent never loads this middleware.
                spec.setdefault("middleware", []).append(
                    DataContextMiddleware(data_catalog, data_retriever)
                )
            # 数据 Agent 不需要 shell/write；只保留 read_file 读取环境资料。
            spec.setdefault("middleware", []).append(
                FilesystemMiddleware(
                    backend=composite_backend,
                    system_prompt="",
                    tools=["read_file"],
                )
            )
            _apply_subagent_limits(spec)
        elif spec["name"] == "report-writer":
            _apply_subagent_limits(spec)
            # 报告 Agent 不背 schema：结果通过 get_query_result/query_data 获取。
            # 也不给它 execute/write：报告导出走 generate_document。
            spec.setdefault("middleware", []).append(
                FilesystemMiddleware(
                    backend=composite_backend,
                    system_prompt="",
                    tools=["read_file"],
                )
            )
            skill_subagents.append(spec)
        else:
            _apply_subagent_limits(spec)
            skill_subagents.append(spec)

    # report-writer 不拿裸 SQL/schema；缺数据时通过 agent-as-tool 调 sql-analyst。
    sql_spec = next((spec for spec in subagents if spec["name"] == "sql-analyst"), None)
    report_spec = next((spec for spec in subagents if spec["name"] == "report-writer"), None)
    if sql_spec is not None and report_spec is not None:
        from ..tools.query_data import build_query_data_tool

        query_data_tool = build_query_data_tool(sql_spec)
        report_spec.setdefault("tools", []).append(query_data_tool)
        agent_logger.info("report-writer query_data tool enabled")

    attach_to_subagents(skill_subagents, skill_catalog, skill_read_tools)

    # ===== 5. 组装中间件栈 =====
    # 自定义中间件
    # Harness 阶段状态机（仅 phase / plan，不做结果审查）
    from ..middlewares.artifact_flush import ArtifactFlushMiddleware
    from ..middlewares.delegation_context import DelegationContextMiddleware
    from ..middlewares.final_format import FinalFormatMiddleware
    from ..middlewares.order_intake import OrderIntakeMiddleware
    from ..middlewares.phase import HarnessPhaseMiddleware
    from ..middlewares.runtime_binding import RuntimeBindingMiddleware
    from ..middlewares.sandbox_breaker import SandboxCircuitBreakerMiddleware
    from ..middlewares.sandbox_health import SandboxHealthMiddleware
    from ..middlewares.skills_sync import SkillsSyncMiddleware
    from ..middlewares.tools_summarization import ToolsSummarizationMiddleware
    from ..middlewares.user_skills_restore import UserSkillsRestoreMiddleware

    memory_before: list[Any] = []
    memory_after: list[Any] = []
    if memory_repo is not None:
        from ..middlewares.memory_journal import MemoryJournalMiddleware
        from ..middlewares.memory_retrieval import MemoryRetrievalMiddleware

        memory_before = [
            MemoryRetrievalMiddleware(memory_repo, user_context.user_id)
        ]
        memory_after = [
            MemoryJournalMiddleware(memory_repo, user_context.user_id)
        ]

    # 注意：create_deep_agent 内部已自动添加：
    # - SummarizationMiddleware（自动摘要 + compact_conversation 工具）
    # - FilesystemMiddleware, SkillsMiddleware, SubAgentMiddleware
    # - TodoListMiddleware, PatchToolCallsMiddleware（deepagents 内置）
    # 我们只需添加自定义中间件 + 调用限制
    # 沙箱重建后不仅替换底层 Docker 连接，还要重新填充项目、基础 Skills 和
    # 用户持久化 Skills。两个中间件持有同一个稳定 Proxy，缓存必须一起失效。
    skills_sync_middleware = SkillsSyncMiddleware(
        skills_dir=SKILLS_DIR,
        sandbox_backend=sandbox_backend if managed_sandbox else None,
    )
    user_skills_restore_middleware = UserSkillsRestoreMiddleware(
        store=store,
        user_id=user_context.user_id,
        sandbox_backend=sandbox_backend if managed_sandbox else None,
    )

    # bootstrap 刚把整个项目（含 backend/skills）拷进沙箱，这里直接认账，
    # 省掉首轮逐文件同步的 14 次 RPC；沙箱重建时仍会走全量回填。
    if managed_sandbox:
        skills_sync_middleware.assume_synced()

    def _rehydrate_after_sandbox_rebuild(_replacement) -> None:
        bootstrap_sandbox(sandbox_backend)
        skills_sync_middleware.invalidate()
        user_skills_restore_middleware.invalidate()
        # 立即回填，避免本次失败后的下一条请求才重新拥有 Skills。
        skills_sync_middleware.sync_now()
        user_skills_restore_middleware.restore_now()

    middlewares = [
        # Replace the framework default so the main agent only sees read_file.
        # Keeping execute/write/edit/delete/grep/glob would add ~8k chars of
        # tool schema and expose the virtual->host shell routing prompt.
        FilesystemMiddleware(
            backend=composite_backend,
            system_prompt="",
            tools=["read_file"],
        ),
        # Final Markdown rules are injected only on the synthesis call after a
        # tool result; simple answers never pay for them.
        FinalFormatMiddleware(),
        # --- 自定义中间件 ---
        # 必须最外层：先绑定本 run 的 user/store/sandbox，内层工具和子 Agent 才能取到。
        RuntimeBindingMiddleware(
            user_id=user_context.user_id,
            store=store,
            sandbox=sandbox_backend if managed_sandbox else None,
        ),
        # Must sit inside RuntimeBindingMiddleware: _block() reads the current
        # user/store ContextVars to list recent query results.
        DelegationContextMiddleware(),
        SandboxHealthMiddleware(
            sandbox_manager=sandbox_manager_instance,
            user_id=user_context.user_id,
            sandbox_backend=sandbox_backend if managed_sandbox else None,
            on_rebuild=_rehydrate_after_sandbox_rebuild if managed_sandbox else None,
            check_interval=SANDBOX_HEALTH_CHECK_INTERVAL_SECONDS,
        ),                                                            # 1. 沙箱健康检查 + 重建
        ArtifactFlushMiddleware(user_id=user_context.user_id),        # 1.5 每轮结束补传 outputs
        # 规划是可选工具，不是强制流程：保留 todo 状态给前端 plan/phase，
        # 但不把默认的 1.4k system prompt + 3.9k tool description 塞进每轮。
        TodoListMiddleware(
            system_prompt="复杂多步任务用 write_todos 维护计划；简单任务不用。",
            tool_description="创建/更新任务清单；复杂多步任务使用，不要并行调用。",
        ),                                                            # 2. write_todos（前端 plan 依赖）
        HarnessPhaseMiddleware(),                                     # 2.5 阶段状态机（不审查）
        OrderIntakeMiddleware(router_model=intent_llm),                # 3.5 订单意图路由 + 缺字段确定性中断
        *memory_before,
        ProgressiveSkillsMiddleware(skill_catalog),
        skills_sync_middleware,                                       # 4. 基础 Skills 同步
        user_skills_restore_middleware,                               # 5. 用户 Skills 恢复
        ToolsSummarizationMiddleware(),                               # 6. 摘要监控
        *memory_after,
        SandboxCircuitBreakerMiddleware(failure_threshold=3, recovery_timeout=60),  # 7. 熔断器
        # 结果审查（RubricMiddleware）已移除：不再自动重写用户答案。
        # --- 框架内置中间件（调用限制）---
        ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS),          # 模型调用上限
        ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS),            # 工具调用上限
    ]

    # ===== 6. 构建系统提示词 =====
    # 用逐项替换而不是 str.format：提示词里可能包含 LaTeX 花括号（如 \sqrt{d_k}），
    # str.format 会把 {d_k} 误当成占位符并抛 KeyError。
    system_prompt = get_prompt("agent/main")
    system_prompt = system_prompt.replace(
        MEMORY_SLOT, MEMORY_SLOT if memory_repo is not None else ""
    )
    system_prompt = system_prompt.replace(
        PREFERENCES_SLOT, PREFERENCES_SLOT if memory_repo is not None else ""
    )
    # 工具/委派手册：原来是 deepagents ``memory=[AGENTS.md]``，会额外注入
    # ~5.1k 字符的英文指南。
    system_prompt += "\n" + get_prompt("agent/tooling")
    if memory_repo is not None:
        system_prompt += "\n" + get_prompt("agent/memory_usage")

    # ===== 6.5 仅注入动态目录占位符，正文/资源由只读工具按需返回 =====
    system_prompt += "\n" + SLOT

    # ===== 7. 创建 Agent =====
    # 自定义渐进披露支持中文路径；不再把全部 SKILL.md 放入系统提示。
    # skills=None 防止框架与本项目双重加载；文件仍由原同步/恢复中间件准备。
    main_tools = _select_main_tools(all_tools)
    agent = create_deep_agent(
        model=llm,
        tools=main_tools,
        system_prompt=system_prompt,
        middleware=middlewares,
        subagents=subagents if subagents else None,
        skills=None,
        backend=composite_backend,
        interrupt_on=INTERRUPT_ON_TOOLS,
        checkpointer=checkpointer,
        store=store,
        name="procurement-main-agent",
    )

    agent_logger.info(
        f"Main agent created: {len(main_tools)} tools "
        f"(from {len(all_tools)}), {len(subagents)} subagents, "
        f"{len(middlewares)} middlewares"
    )
    return agent
