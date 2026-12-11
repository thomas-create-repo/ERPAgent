"""召回后精排：对 SemanticCatalog.search() 的结果做阈值过滤 + 外键展开。

借鉴 data-agent-tutorial 的 TableRelationNode 逻辑：
1. 统计召回卡片中各表的累计得分
2. 动态阈值：候选表 > target_tables 时逐步收紧
3. 通过 join 关系展开关联表
4. 只输出与选中表相关的列 + join
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .semantic import SemanticCatalog

_DEFAULT_BASE_THRESHOLD = 1  # 最小匹配 token 长度
_DEFAULT_TARGET_TABLES = 4


def _table_names_from_cards(
    cards: list[dict[str, Any]],
) -> list[str]:
    """从卡片列表里提取独有的表名（保持出现顺序）。"""
    seen: set[str] = set()
    names: list[str] = []
    for card in cards:
        for name in [card.get("table"), *(card.get("tables") or [])]:
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    return names


def _score_by_table(
    catalog: SemanticCatalog,
    query: str,
    cards: list[dict[str, Any]],
) -> dict[str, int]:
    """按表汇总卡片得分：用 catalog._score() 重新计算每张卡片的关键词命中分，再按表累加。

    返回 {table_name: total_score}。
    """
    scores: dict[str, float] = defaultdict(float)
    for card in cards:
        kind = str(card.get("kind") or "column")
        keyword_score = catalog._score(query, card.get("text", ""), kind)
        vector_score = float(card.get("_vector_score") or 0.0)
        # 关键词命中是稀疏信号；向量分是稠密信号。两者都保留，
        # 让 Qdrant 召回但关键词未命中的卡片也有机会进入精排。
        card_score = keyword_score + (vector_score * 10.0)
        for name in [card.get("table"), *(card.get("tables") or [])]:
            if name:
                scores[name] += card_score
    return dict(scores)


def _dynamic_threshold(
    table_names: list[str],
    table_scores: dict[str, float],
    target_tables: int = _DEFAULT_TARGET_TABLES,
    base_threshold: int = _DEFAULT_BASE_THRESHOLD,
) -> list[str]:
    """动态阈值过滤：如果命中表数 > target_tables，逐步抬高阈值直到候选表数 ≤ target_tables。

    与 TableRelationNode.selectThreshold 逻辑一致：不会收到 0 张表。
    """
    if not table_names:
        return []

    threshold = base_threshold
    while threshold <= 20:
        filtered = [name for name in table_names if table_scores.get(name, 0) >= threshold]
        if len(filtered) <= target_tables:
            if not filtered:
                # 阈值太高收到 0 张，回退到得分最高的 target_tables 张
                filtered = sorted(
                    table_names, key=lambda n: table_scores.get(n, 0), reverse=True
                )[:target_tables]
            return filtered
        threshold += 1

    # 阈值到顶仍未满足，取 top target_tables
    return sorted(
        table_names, key=lambda n: table_scores.get(n, 0), reverse=True
    )[:target_tables]


def _expand_joins(
    table_names: list[str],
    joins: list[dict[str, Any]],
) -> list[str]:
    """通过 join 关系展开关联表：返回原表 + join 另一侧的表名。"""
    all_names = set(table_names)
    for join in joins:
        left = str(join.get("left", "")).split(".")[0]
        right = str(join.get("right", "")).split(".")[0]
        if left in all_names or right in all_names:
            all_names.add(left)
            all_names.add(right)
    # 保持原表顺序，join 展开的新表追加
    result = list(table_names)
    for name in sorted(all_names - set(table_names)):
        result.append(name)
    return result


def filter_cards(
    catalog: SemanticCatalog,
    query: str,
    cards: list[dict[str, Any]],
    *,
    target_tables: int = _DEFAULT_TARGET_TABLES,
) -> dict[str, Any]:
    """对一次召回结果做精排，返回裁剪后的结构。

    Returns:
        dict with keys:
        - ``tables``: list[str] 选中的表名
        - ``columns``: list[dict] 仅保留选中表相关的 column 卡片
        - ``metrics``: list[dict] 仅保留命中表的指标卡片
        - ``joins``: list[dict] 仅保留选中表之间的 join
        - ``enums``: list[dict] 所有枚举（始终保留）
    """
    table_names = _table_names_from_cards(cards)
    table_scores = _score_by_table(catalog, query, cards)

    if len(table_names) <= target_tables:
        selected = list(table_names)
    else:
        selected = _dynamic_threshold(table_names, table_scores, target_tables)

    selected = _expand_joins(selected, catalog.joins)

    # 展开后如果仍然超出 target_tables，再做一轮得分排序裁剪
    if len(selected) > target_tables:
        re_scored = {
            name: table_scores.get(name, 0) for name in selected
        }
        selected = sorted(
            selected, key=lambda n: re_scored.get(n, 0), reverse=True
        )[:target_tables]

    # 过滤 column 卡片
    column_cards = [
        card for card in cards
        if card.get("kind") == "column" and card.get("table") in selected
    ]

    # 过滤 metric 卡片
    metric_cards = [
        card for card in cards
        if card.get("kind") == "metric"
        and any(name in selected for name in (card.get("tables") or []))
    ]

    # 过滤 join（两侧都在选中表内）
    join_cards = [
        join for join in catalog.joins
        if str(join.get("left", "")).split(".")[0] in selected
        or str(join.get("right", "")).split(".")[0] in selected
    ]

    glossary_cards = [
        card for card in cards if card.get("kind") == "glossary"
    ]

    return {
        "tables": selected,
        "columns": column_cards,
        "metrics": metric_cards,
        "joins": join_cards,
        "glossary": glossary_cards,
        "enums": catalog.enums,
    }


def rerank(
    catalog: SemanticCatalog,
    query: str,
    cards: list[dict[str, Any]] | None = None,
    *,
    target_tables: int = _DEFAULT_TARGET_TABLES,
    top_k: int = 8,
) -> dict[str, Any]:
    """完整的召回→精排流水线。

    ``cards`` can be a pre-fetched Qdrant+keyword union; when omitted this
    falls back to ``SemanticCatalog.search``.
    """
    if cards is None:
        cards = catalog.search(query, top_k=top_k)
    return filter_cards(catalog, query, cards, target_tables=target_tables)


__all__ = [
    "filter_cards",
    "rerank",
    "_table_names_from_cards",
    "_score_by_table",
    "_dynamic_threshold",
    "_expand_joins",
]