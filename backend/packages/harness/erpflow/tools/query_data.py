"""Agent-as-tool bridge used by report-writer.

The report agent never receives raw SQL/schema tools.  When its stored result
IDs are insufficient, it calls ``query_data``; this tool invokes the already
configured sql-analyst graph and returns the analyst's compact answer.
"""
from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.tools import tool


def _text_of(message: Any) -> str:
    content = getattr(message, "content", "") or ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(block.get("text", ""))
            for block in content
            if isinstance(block, dict) and block.get("text")
        )
    return str(content)


def build_query_data_tool(sql_spec: dict[str, Any]):
    """Compile the sql-analyst spec once and expose it as ``query_data``."""
    from langchain.agents import create_agent

    sql_agent = create_agent(
        model=sql_spec["model"],
        tools=sql_spec.get("tools", []),
        system_prompt=sql_spec.get("system_prompt", ""),
        middleware=sql_spec.get("middleware", []),
        name="sql-analyst-tool",
    )

    @tool
    async def query_data(question: str) -> str:
        """向数据 Agent 提问并获取查询结果；返回 SQL、表格和 result_id。

        只在 get_query_result 中没有所需数据时调用。问题里写清指标、时间范围、
        维度和筛选条件；不要自己写 SQL。
        """
        result = await sql_agent.ainvoke(
            {"messages": [HumanMessage(content=question)]}
        )
        messages = result.get("messages") or []
        for message in reversed(messages):
            if getattr(message, "type", "") == "ai":
                text = _text_of(message).strip()
                if text:
                    return text
        return "数据 Agent 未返回结果。"

    return query_data


__all__ = ["build_query_data_tool"]
