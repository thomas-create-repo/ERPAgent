"""语义层：把数据库 schema 和业务口径变成 LLM 可读的上下文。

裸 schema 不足以让 NL2SQL 稳定：模型还需要知道
- 表之间怎么 join
- 采购金额、库存预警等指标怎么算
- 订单状态 0-4 分别是什么
- 哪些问法有参考 SQL

语义层用 YAML 维护，Postgres / MySQL 共用；方言差异交给
:mod:`erpflow.data.sql_guard` 和具体 :class:`SqlSource`。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_SEMANTIC_PATH = Path(__file__).resolve().parent / "semantic" / "erp.yaml"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_TOKEN_RE = re.compile(r"[a-zA-Z_][a-zA-Z0-9_.]*")


def _query_tokens(query: str) -> set[str]:
    text = (query or "").lower()
    tokens = {token.lower() for token in _TOKEN_RE.findall(text)}
    for sequence in _CJK_RE.findall(text):
        tokens.add(sequence)
        # 中文没有空格，用 2-gram 兜底，避免整句匹配不到。
        tokens.update(sequence[i : i + 2] for i in range(len(sequence) - 1))
    return {token for token in tokens if token}


@dataclass
class SemanticCatalog:
    """加载后的语义层。"""

    data: dict[str, Any]
    path: Path = DEFAULT_SEMANTIC_PATH
    _cards: list[dict[str, Any]] = field(default_factory=list, init=False)

    @classmethod
    def load(cls, path: str | Path | None = None) -> SemanticCatalog:
        target = Path(path) if path else DEFAULT_SEMANTIC_PATH
        with target.open(encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        catalog = cls(data=data, path=target)
        catalog._cards = catalog._build_cards()
        return catalog

    # ------------------------------------------------------------------
    # YAML view
    # ------------------------------------------------------------------
    @property
    def tables(self) -> dict[str, dict[str, Any]]:
        return self.data.get("tables") or {}

    @property
    def joins(self) -> list[dict[str, Any]]:
        return self.data.get("joins") or []

    @property
    def metrics(self) -> dict[str, dict[str, Any]]:
        return self.data.get("metrics") or {}

    @property
    def enums(self) -> dict[str, Any]:
        return self.data.get("enums") or {}

    @property
    def glossary(self) -> dict[str, dict[str, Any]]:
        return self.data.get("glossary") or {}

    @property
    def examples(self) -> list[dict[str, Any]]:
        return self.data.get("examples") or []

    @property
    def cards(self) -> list[dict[str, Any]]:
        """所有语义卡片（Qdrant ingest 使用）。"""
        return list(self._cards)

    def table(self, name: str) -> dict[str, Any] | None:
        return self.tables.get(name)

    # ------------------------------------------------------------------
    # cards / search
    # ------------------------------------------------------------------
    def _build_cards(self) -> list[dict[str, Any]]:
        cards: list[dict[str, Any]] = []

        for table_name, table in self.tables.items():
            table_aliases = "、".join(table.get("aliases") or [])
            cards.append(
                {
                    "kind": "table",
                    "table": table_name,
                    "text": (
                        f"表 {table_name}: {table.get('description', '')}"
                        + (f"；别名: {table_aliases}" if table_aliases else "")
                    ),
                }
            )
            for column_name, column in (table.get("columns") or {}).items():
                aliases = "、".join(column.get("aliases") or [])
                cards.append(
                    {
                        "kind": "column",
                        "table": table_name,
                        "column": column_name,
                        "text": (
                            f"{table_name}.{column_name}: "
                            f"{column.get('description', '')} "
                            f"({column.get('type', '')})"
                            + (f"；别名: {aliases}" if aliases else "")
                        ),
                    }
                )

        for metric_name, metric in self.metrics.items():
            cards.append(
                {
                    "kind": "metric",
                    "name": metric_name,
                    "tables": list(metric.get("tables") or []),
                    "text": (
                        f"指标 {metric_name}: {metric.get('description', '')}; "
                        f"口径 {metric.get('sql', '')}"
                    ),
                }
            )

        for index, join in enumerate(self.joins):
            cards.append(
                {
                    "kind": "join",
                    "index": index,
                    "text": (
                        f"关系 {join.get('left', '')} = {join.get('right', '')}: "
                        f"{join.get('description', '')}"
                    ),
                }
            )

        for enum_name, values in self.enums.items():
            rendered = ", ".join(f"{key}={value}" for key, value in values.items())
            cards.append(
                {
                    "kind": "enum",
                    "name": enum_name,
                    "text": f"枚举 {enum_name}: {rendered}",
                }
            )

        for glossary_name, item in self.glossary.items():
            term = str(item.get("term") or glossary_name)
            synonyms = "、".join(item.get("synonyms") or [])
            definition = str(item.get("definition") or "")
            tables = list(item.get("tables") or [])
            cards.append(
                {
                    "kind": "glossary",
                    "name": glossary_name,
                    "term": term,
                    "synonyms": list(item.get("synonyms") or []),
                    "tables": tables,
                    "text": (
                        f"业务术语 {term}"
                        + (f"（同义词: {synonyms}）" if synonyms else "")
                        + f": {definition}"
                    ),
                }
            )

        # 车型别名：用户常说「骑士150」，库里 model_name 是「骑士 150」；
        # 把常用别名做成 glossary 卡片，让 SQL Agent 直接拿到 model_code。
        for model_code, aliases in self.data.get("vehicle_aliases", {}).items():
            names = [str(item) for item in (aliases or []) if str(item).strip()]
            if not names:
                continue
            term = names[0]
            synonyms = "、".join(names[1:])
            cards.append(
                {
                    "kind": "glossary",
                    "name": f"vehicle_{model_code}",
                    "term": term,
                    "synonyms": names[1:],
                    "tables": ["vehicles", "bom", "parts"],
                    "text": (
                        f"业务术语 {term}"
                        + (f"（同义词: {synonyms}）" if synonyms else "")
                        + f": 车型编码 {model_code}；"
                        "查 BOM 时用 model_code 或 replace(model_name, ' ', '')。"
                    ),
                }
            )

        return cards

    _KIND_WEIGHT = {
        "table": 6,
        "metric": 5,
        "join": 4,
        "enum": 3,
        "column": 1,
    }

    def _score(self, query: str, text: str, kind: str = "column") -> int:
        tokens = _query_tokens(query)
        if not tokens:
            return 0
        haystack = text.lower()
        matched = sum(len(token) for token in tokens if token in haystack)
        return matched + self._KIND_WEIGHT.get(kind, 0) if matched else 0

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        if not self._cards:
            return []
        scored = [
            (
                self._score(query, card["text"], str(card.get("kind") or "column")),
                index,
                card,
            )
            for index, card in enumerate(self._cards)
        ]
        if not (query or "").strip():
            return [card for _, _, card in scored[: max(1, top_k)]]
        matched = [item for item in scored if item[0] > 0]
        matched.sort(key=lambda item: (-item[0], item[1]))
        return [card for _, _, card in matched[: max(1, top_k)]]

    def search_kind(
        self, query: str, kind: str, top_k: int = 5
    ) -> list[dict[str, Any]]:
        """Search within one card kind (e.g. glossary), without kind mix bias."""
        cards = [
            card for card in self._cards
            if str(card.get("kind") or "") == kind
        ]
        scored = [
            (self._score(query, card["text"], kind), index, card)
            for index, card in enumerate(cards)
        ]
        matched = [item for item in scored if item[0] > 0]
        matched.sort(key=lambda item: (-item[0], item[1]))
        return [card for _, _, card in matched[: max(1, top_k)]]

    def search_examples(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        if not self.examples:
            return []
        scored = []
        for index, example in enumerate(self.examples):
            text = f"{example.get('question', '')} {' '.join(example.get('tables') or [])}"
            scored.append((self._score(query, text), index, example))
        matched = [item for item in scored if item[0] > 0]
        matched.sort(key=lambda item: (-item[0], item[1]))
        if not matched:
            matched = scored
        return [example for _, _, example in matched[: max(1, top_k)]]

    # ------------------------------------------------------------------
    # prompt rendering
    # ------------------------------------------------------------------
    def _render_table(self, name: str) -> list[str]:
        table = self.tables.get(name) or {}
        lines = [f"- {name}: {table.get('description', '')}"]
        for column_name, column in (table.get("columns") or {}).items():
            lines.append(
                f"  - {column_name} {column.get('type', '')}: "
                f"{column.get('description', '')}"
            )
        return lines

    def render(
        self,
        query: str,
        max_chars: int = 9000,
        cards: list[dict[str, Any]] | None = None,
        examples: list[dict[str, Any]] | None = None,
        max_detail_tables: int = 8,
    ) -> str:
        """把与问题最相关的表、关系、指标、枚举和示例拼成 prompt 片段。

        ``cards`` / ``examples`` 可由 Qdrant 检索结果传入；为空时回退到
        本地关键词匹配，保证 Qdrant 不可用也能工作。
        """
        if cards is None:
            cards = self.search(query, top_k=8)
        if examples is None:
            examples = self.search_examples(query, top_k=2)
        table_names: list[str] = []
        for card in cards:
            for name in [card.get("table"), *(card.get("tables") or [])]:
                if name and name not in table_names:
                    table_names.append(name)
        for example in examples:
            for name in example.get("tables") or []:
                if name and name not in table_names:
                    table_names.append(name)

        # 没匹配到具体表时，至少给模型全部表名和描述，避免它臆造。
        if not table_names:
            table_names = list(self.tables)

        lines = ["<!-- SQL_CONTEXT -->", "## 可用数据（语义层）", "### 表清单"]
        # 全表索引：不展开列，只保证模型知道库里有哪些表。
        for name, table in self.tables.items():
            lines.append(f"- {name}: {table.get('description', '')}")

        lines.append("### 表详情")
        for name in table_names[:max_detail_tables]:
            lines.extend(self._render_table(name))

        if self.joins:
            detail_tables = set(table_names[:max_detail_tables])
            relevant = [
                join for join in self.joins
                if str(join.get("left", "")).split(".")[0] in detail_tables
                or str(join.get("right", "")).split(".")[0] in detail_tables
            ]
            joins = relevant or self.joins
            lines.append("### 关系")
            for join in joins:
                lines.append(
                    f"- {join.get('left', '')} = {join.get('right', '')}"
                    f" ({join.get('description', '')})"
                )

        metric_cards = [card for card in cards if card.get("kind") == "metric"]
        if metric_cards:
            lines.append("### 指标口径")
            for card in metric_cards[:8]:
                lines.append(f"- {card['text']}")

        if self.enums:
            lines.append("### 枚举")
            for enum_name, values in self.enums.items():
                rendered = ", ".join(f"{key}={value}" for key, value in values.items())
                lines.append(f"- {enum_name}: {rendered}")

        if examples:
            lines.append("### 参考 SQL")
            for example in examples:
                lines.append(f"问题: {example.get('question', '')}")
                lines.append(f"SQL: {example.get('sql', '')}")

        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n...（语义层上下文已截断）"
        return text


    def render_selected(
        self,
        query: str,
        *,
        tables: list[str],
        columns: list[dict[str, Any]],
        metrics: list[dict[str, Any]],
        joins: list[dict[str, Any]],
        glossary: list[dict[str, Any]],
        examples: list[dict[str, Any]],
        query_notes: list[str] | None = None,
        max_chars: int = 9000,
        max_detail_tables: int = 6,
    ) -> str:
        """Render only the reranked slice of the semantic layer.

        Unlike :meth:`render`, this does not dump every table/enum into the
        prompt. Callers pass the output of ``data.rerank.filter_cards`` plus
        optional query-understanding notes.
        """
        if not tables:
            return self.render(query, max_chars=max_chars)

        lines = ["<!-- SQL_CONTEXT -->"]
        if query_notes:
            lines.append("## 查询理解")
            lines.extend(query_notes)

        lines.append("## 可用数据（精排）")
        lines.append("### 选中表")
        for name in tables[:max_detail_tables]:
            lines.extend(self._render_table(name))

        if joins:
            lines.append("### 关系")
            seen: set[tuple[str, str]] = set()
            for join in joins:
                left = str(join.get("left", ""))
                right = str(join.get("right", ""))
                key = (left, right)
                if key in seen:
                    continue
                seen.add(key)
                lines.append(
                    f"- {left} = {right} ({join.get('description', '')})"
                )

        if metrics:
            lines.append("### 指标口径")
            for card in metrics[:8]:
                lines.append(f"- {card.get('text', '')}")

        if glossary:
            lines.append("### 业务术语")
            for card in glossary[:6]:
                lines.append(f"- {card.get('text', '')}")

        if self.enums:
            lines.append("### 枚举")
            for enum_name, values in self.enums.items():
                rendered = ", ".join(f"{key}={value}" for key, value in values.items())
                lines.append(f"- {enum_name}: {rendered}")

        if examples:
            lines.append("### 参考 SQL")
            for example in examples[:2]:
                lines.append(f"问题: {example.get('question', '')}")
                lines.append(f"SQL: {example.get('sql', '')}")

        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n...（语义层上下文已截断）"
        return text

__all__ = ["SemanticCatalog", "DEFAULT_SEMANTIC_PATH"]