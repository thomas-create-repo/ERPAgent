"""把语义层 / SQL 示例灌入 Qdrant。

用法::

    uv run python scripts/ingest_data_agent.py --recreate

首次运行会下载 fastembed 模型（默认 BAAI/bge-small-zh-v1.5），之后走本地缓存。
"""
from __future__ import annotations

import argparse
import json

from erpflow.config import (
    DATA_EMBEDDING_BACKEND,
    DATA_EMBEDDING_MODEL,
    DATA_QDRANT_COLLECTION_PREFIX,
    DATA_QDRANT_URL,
)
from erpflow.data.ingest import ingest_catalog
from erpflow.data.retrieval import QdrantRetriever
from erpflow.data.semantic import SemanticCatalog


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest ERP semantic layer into Qdrant")
    parser.add_argument("--url", default=DATA_QDRANT_URL, help="Qdrant URL")
    parser.add_argument(
        "--prefix",
        default=DATA_QDRANT_COLLECTION_PREFIX,
        help="Collection 前缀",
    )
    parser.add_argument(
        "--model",
        default=DATA_EMBEDDING_MODEL,
        help="fastembed 模型名或本地 sentence-transformers 目录",
    )
    parser.add_argument(
        "--backend",
        default=DATA_EMBEDDING_BACKEND,
        choices=["auto", "fastembed", "sentence_transformers"],
        help="embedding 后端",
    )
    parser.add_argument(
        "--recreate",
        action="store_true",
        help="先删除已有 collection 再重建",
    )
    args = parser.parse_args()

    if not (args.url or "").strip():
        raise SystemExit("QDRANT_URL 为空；先在 .env 里配置 Qdrant 地址")

    retriever = QdrantRetriever(
        args.url,
        collection_prefix=args.prefix,
        embedding_model=args.model,
        embedding_backend=args.backend,
    )
    try:
        catalog = SemanticCatalog.load()
        result = ingest_catalog(retriever, catalog, recreate=args.recreate)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        raise SystemExit(
            "Qdrant ingest 失败："
            f"{exc}\n"
            "首次运行需要下载 fastembed 模型；离线环境可先把 QDRANT_URL 设为空，"
            "DataAgent 会回退到本地语义层检索。"
        ) from exc
    finally:
        retriever.close()


if __name__ == "__main__":
    main()