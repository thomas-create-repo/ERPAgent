"""DataAgent 数据访问层。

对外暴露数据源、语义层和可选 Qdrant 检索器。Agent 与工具不直接依赖
PostgreSQL；以后换 MySQL 只需要替换 ``SqlAlchemySource`` 的 URL/方言处理。
"""
from __future__ import annotations

import threading

from ..config import (
    DATA_DB_SCHEMA,
    DATA_DB_URL,
    DATA_EMBEDDING_BACKEND,
    DATA_EMBEDDING_MODEL,
    DATA_QDRANT_COLLECTION_PREFIX,
    DATA_QDRANT_URL,
    DATA_SQL_MAX_ROWS,
    DATA_SQL_TIMEOUT_SECONDS,
)
from .semantic import SemanticCatalog
from .source import SqlAlchemySource, SqlSource

_source: SqlSource | None = None
_catalog: SemanticCatalog | None = None
_retriever = None
_lock = threading.Lock()


def get_data_source() -> SqlSource:
    """返回进程级数据源单例（首次调用时创建，不立即连接数据库）。"""
    global _source
    if _source is not None:
        return _source
    with _lock:
        if _source is None:
            _source = SqlAlchemySource(
                DATA_DB_URL,
                schema=DATA_DB_SCHEMA,
                timeout_seconds=DATA_SQL_TIMEOUT_SECONDS,
                max_rows=DATA_SQL_MAX_ROWS,
            )
    return _source


def get_semantic_catalog() -> SemanticCatalog:
    """返回进程级语义层单例。"""
    global _catalog
    if _catalog is not None:
        return _catalog
    with _lock:
        if _catalog is None:
            _catalog = SemanticCatalog.load()
    return _catalog


def get_data_retriever():
    """返回 Qdrant 检索器；未配置或依赖不可用时返回 None。"""
    global _retriever
    if _retriever is not None:
        return _retriever
    if not (DATA_QDRANT_URL or "").strip():
        return None
    with _lock:
        if _retriever is None:
            try:
                from .retrieval import QdrantRetriever

                _retriever = QdrantRetriever(
                    DATA_QDRANT_URL,
                    collection_prefix=DATA_QDRANT_COLLECTION_PREFIX,
                    embedding_model=DATA_EMBEDDING_MODEL,
                    embedding_backend=DATA_EMBEDDING_BACKEND,
                )
                # 模型加载很慢，放到后台线程；不阻塞建图/首条 SQL 之外的其他工作。
                threading.Thread(
                    target=_retriever.warmup,
                    name="qdrant-embedding-warmup",
                    daemon=True,
                ).start()
            except Exception as exc:  # Qdrant 是可选增强，不能阻断启动
                from ..log_utils import agent_logger

                agent_logger.warning(f"Qdrant retriever unavailable ({exc})")
                return None
    return _retriever


def reset_data_context() -> None:
    """测试/进程关停用：释放连接池并清空单例。"""
    global _source, _catalog, _retriever
    with _lock:
        if _source is not None:
            _source.close()
        if _retriever is not None:
            close = getattr(_retriever, "close", None)
            if callable(close):
                close()
        _source = None
        _catalog = None
        _retriever = None


__all__ = [
    "SqlSource",
    "SqlAlchemySource",
    "SemanticCatalog",
    "get_data_source",
    "get_semantic_catalog",
    "get_data_retriever",
    "reset_data_context",
]