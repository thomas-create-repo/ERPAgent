"""Harness 阶段状态机：只记录 planning / executing / result，不做结果审查。

评审器（RubricMiddleware）已移除；这里仅保留前端需要的阶段与计划状态。
"""
from __future__ import annotations

from typing import Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState, Runtime
from langchain.agents.middleware.todo import Todo

from ..schema import Phase, Plan, PlanStep


class HarnessPhaseState(AgentState):
    """在 AgentState 上增加阶段与计划字段。"""

    todos: NotRequired[list[Todo]]
    phase: NotRequired[str]
    plan: NotRequired[dict[str, Any]]


def _build_plan_from_todos(todos: list[Todo] | None) -> dict[str, Any] | None:
    """把 TodoListMiddleware 的 todos 转成结构化 Plan。"""
    if not todos:
        return None

    steps: list[PlanStep] = []
    current_step: str | None = None
    for index, todo in enumerate(todos):
        if not isinstance(todo, dict):
            continue
        status = todo.get("status", "pending")
        step_id = f"step-{index}"
        steps.append(
            PlanStep(id=step_id, content=todo.get("content", ""), status=status)
        )
        if status == "in_progress" and current_step is None:
            current_step = step_id

    return Plan(steps=steps, current_step=current_step).model_dump()


class HarnessPhaseMiddleware(AgentMiddleware[HarnessPhaseState, None, Any]):
    """维护 phase/plan，不注入 rubric，也不触发任何模型复审。"""

    state_schema = HarnessPhaseState

    @property
    def name(self) -> str:
        return "HarnessPhaseMiddleware"

    def before_agent(
        self, state: HarnessPhaseState, runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        return {"phase": Phase.planning.value}

    async def abefore_agent(
        self, state: HarnessPhaseState, runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        return {"phase": Phase.planning.value}

    def after_model(
        self, state: HarnessPhaseState, runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        """有工具调用就进入 executing；todos 同步成结构化 plan。"""
        updates: dict[str, Any] = {}
        messages = state.get("messages", [])
        if messages and getattr(messages[-1], "tool_calls", None):
            updates["phase"] = Phase.executing.value

        plan = _build_plan_from_todos(state.get("todos"))
        if plan:
            updates["plan"] = plan
        return updates or None

    def after_agent(
        self, state: HarnessPhaseState, runtime: Runtime[None]
    ) -> dict[str, Any] | None:
        """本轮结束：停在 result，不读取/生成任何评审状态。"""
        updates: dict[str, Any] = {"phase": Phase.result.value}
        plan = _build_plan_from_todos(state.get("todos"))
        if plan:
            updates["plan"] = plan
        return updates
