"""把语义层写入 Qdrant。

用法::

    uv run python scripts/ingest_data_agent.py --recreate

不依赖 Agent 运行时，可以作为部署/数据更新脚本单独跑。
"""
from __future__ import annotations

from typing import Any

from .retrieval import QdrantRetriever
from .semantic import SemanticCatalog


def ingest_catalog(
    retriever: QdrantRetriever,
    catalog: SemanticCatalog,
    *,
    recreate: bool = False,
) -> dict[str, Any]:
    """写入 schema 卡片与 SQL few-shot；返回写入条数。"""
    if recreate:
        retriever.recreate()
    schema_count = retriever.upsert_schema(catalog.cards)
    example_count = retriever.upsert_examples(catalog.examples)
    return {
        "schema_cards": schema_count,
        "sql_examples": example_count,
    }


__all__ = ["ingest_catalog"]