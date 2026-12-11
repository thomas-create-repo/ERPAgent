"""Qdrant 检索层（可选）。

Qdrant 只负责“根据问题找出相关 schema 卡片 / 参考 SQL”，不参与 SQL 执行。
没有 Qdrant 时，DataAgent 会退化为 :class:`SemanticCatalog` 的本地关键词检索。
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Protocol

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchAny,
    PointStruct,
    VectorParams,
)

from ..config.paths import BACKEND_ROOT

_SAFE_NAME = re.compile(r"[^a-zA-Z0-9_-]+")
_BGE_ZH_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："


class _SentenceTransformerEmbedder:
    """Load a local PyTorch embedding model via sentence-transformers.

    Only imported when a local model directory is configured, so the default
    fastembed path stays lightweight.
    """

    def __init__(self, model_path: str) -> None:
        from sentence_transformers import SentenceTransformer

        self._model = SentenceTransformer(model_path, device="cpu")

    def embed(self, texts: list[str]):
        return self._model.encode(
            list(texts),
            batch_size=32,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )


class Retriever(Protocol):
    """检索层协议，方便以后换其他向量库。"""

    def search_schema(self, query: str, top_k: int = 5) -> list[dict[str, Any]]: ...

    def search_examples(self, query: str, top_k: int = 3) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...


class QdrantRetriever:
    """基于 Qdrant + fastembed 的语义检索。"""

    def __init__(
        self,
        url: str,
        *,
        collection_prefix: str = "erp_agent",
        embedding_model: str = "BAAI/bge-small-zh-v1.5",
        embedding_backend: str = "auto",
        client=None,
    ) -> None:
        if client is None and not (url or "").strip():
            raise ValueError("QDRANT_URL is empty")
        self._client = client or QdrantClient(
            url=url, timeout=2, check_compatibility=False
        )
        prefix = _SAFE_NAME.sub("_", collection_prefix.strip()) or "erp_agent"
        self._schema_collection = f"{prefix}_schema_cards"
        self._examples_collection = f"{prefix}_sql_examples"
        self._embedding_model = embedding_model
        self._embedding_backend = (embedding_backend or "auto").strip().lower()
        self._embedder = None
        self._embed_lock = threading.RLock()
        # idle: 尚未预热；loading: 正在加载/探针；ready: 可检索；failed: 预热失败。
        self._warm_state = "idle"
        self._warm_lock = threading.Lock()

    # ------------------------------------------------------------------
    # embedding / collections
    # ------------------------------------------------------------------
    def _model_path(self) -> Path:
        path = Path(self._embedding_model).expanduser()
        if path.is_absolute():
            return path
        # 兼容从仓库根/backend 两种 cwd 启动。
        for candidate in (path, BACKEND_ROOT / path, BACKEND_ROOT.parent / path):
            if candidate.is_dir():
                return candidate
        return path

    def _get_embedder(self):
        with self._embed_lock:
            if self._embedder is not None:
                return self._embedder

            model_path = self._model_path()
            use_local = self._embedding_backend == "sentence_transformers" or (
                self._embedding_backend == "auto" and model_path.is_dir()
            )
            if use_local:
                if not model_path.is_dir():
                    raise ValueError(f"Embedding model path not found: {model_path}")
                try:
                    self._embedder = _SentenceTransformerEmbedder(str(model_path))
                except ImportError as exc:
                    raise RuntimeError(
                        "Local embedding model requires sentence-transformers; "
                        "run `uv sync --extra local-embeddings`"
                    ) from exc
            else:
                from fastembed import TextEmbedding

                self._embedder = TextEmbedding(model_name=self._embedding_model)
            return self._embedder

    def _embed_documents(self, texts: list[str]) -> list[list[float]]:
        # torch / onnxruntime 推理串行化，避免并发查询同时进入模型。
        with self._embed_lock:
            return [list(vector) for vector in self._get_embedder().embed(texts)]

    def _embed_query(self, query: str) -> list[float]:
        text = query
        if "bge" in self._embedding_model.lower() and (
            "zh" in self._embedding_model.lower() or self._model_path().is_dir()
        ):
            text = _BGE_ZH_QUERY_INSTRUCTION + query
        return self._embed_documents([text])[0]

    def _ensure_collection(self, name: str) -> None:
        if self._client.collection_exists(name):
            return
        dimension = len(self._embed_documents(["dimension probe"])[0])
        self._client.create_collection(
            collection_name=name,
            vectors_config=VectorParams(size=dimension, distance=Distance.COSINE),
        )

    def _upsert(
        self, collection: str, items: list[dict[str, Any]], id_prefix: str
    ) -> int:
        if not items:
            return 0
        self._ensure_collection(collection)
        texts = [str(item.get("text", "")) for item in items]
        vectors = self._embed_documents(texts)
        points = [
            PointStruct(
                id=str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"{id_prefix}:{item.get('text', '')}:{index}",
                    )
                ),
                vector=vector,
                payload=item,
            )
            for index, (item, vector) in enumerate(zip(items, vectors, strict=True))
        ]
        self._client.upsert(collection_name=collection, points=points)
        return len(points)

    # ------------------------------------------------------------------
    # ingest
    # ------------------------------------------------------------------
    def upsert_schema(self, cards: list[dict[str, Any]]) -> int:
        return self._upsert(self._schema_collection, cards, "schema")

    def upsert_examples(self, examples: list[dict[str, Any]]) -> int:
        items = []
        for example in examples:
            question = str(example.get("question", ""))
            sql = str(example.get("sql", ""))
            items.append(
                {
                    **example,
                    "kind": "example",
                    "text": f"问题: {question}\nSQL: {sql}",
                }
            )
        return self._upsert(self._examples_collection, items, "example")

    def recreate(self) -> None:
        for collection in (self._schema_collection, self._examples_collection):
            if self._client.collection_exists(collection):
                self._client.delete_collection(collection)

    # ------------------------------------------------------------------
    # search
    # ------------------------------------------------------------------
    def _search(
        self,
        collection: str,
        query: str,
        top_k: int,
        *,
        kinds: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        if not (query or "").strip():
            return []
        # 预热期间不要让首个用户请求卡在 1.3GB 模型加载上；返回空后
        # SqlContextMiddleware / data_tools 会立即回退到本地关键词检索。
        if self._warm_state in ("loading", "failed"):
            return []
        if self._warm_state == "idle" and self._embedder is None:
            # 直接使用 retriever（脚本/测试）时仍保持同步可用；应用侧
            # get_data_retriever() 会先 start_warmup()，不会走到这里。
            self.warmup()
        if not self._client.collection_exists(collection):
            return []
        vector = self._embed_query(query)
        query_filter = None
        if kinds:
            query_filter = Filter(
                must=[
                    FieldCondition(
                        key="kind",
                        match=MatchAny(any=list(kinds)),
                    )
                ]
            )
        response = self._client.query_points(
            collection_name=collection,
            query=vector,
            query_filter=query_filter,
            limit=max(1, int(top_k)),
            with_payload=True,
        )
        return [
            {**dict(point.payload), "_vector_score": float(point.score or 0.0)}
            for point in response.points
            if getattr(point, "payload", None)
        ]

    def start_warmup(self) -> None:
        """Mark loading synchronously, then load + probe in a background thread.

        应用启动时调用；检索请求在 ``loading`` 期间直接回退关键词，不阻塞。
        """
        with self._warm_lock:
            if self._warm_state in ("loading", "ready"):
                return
            self._warm_state = "loading"
        threading.Thread(
            target=self._run_warmup,
            name="qdrant-embedding-warmup",
            daemon=True,
        ).start()

    def warmup(self) -> None:
        """Synchronous load + probe (scripts/tests and direct callers)."""
        with self._warm_lock:
            if self._warm_state == "ready":
                return
            self._warm_state = "loading"
        self._run_warmup()

    def _run_warmup(self) -> None:
        from ..log_utils import agent_logger

        load_started = time.perf_counter()
        try:
            self._get_embedder()
            loaded_at = time.perf_counter()
            # 只加载权重不够：第一次 encode 还会初始化 tokenizer/kernel。
            # probe 一次，把首条真实 query 的这部分开销也提前付掉。
            self._embed_documents(["warmup"])
            probed_at = time.perf_counter()
            with self._warm_lock:
                self._warm_state = "ready"
            agent_logger.info(
                "Qdrant embedding ready: "
                f"load={loaded_at - load_started:.2f}s "
                f"probe={probed_at - loaded_at:.2f}s"
            )
        except Exception as exc:
            with self._warm_lock:
                self._warm_state = "failed"
            agent_logger.warning(f"Embedding warmup failed: {exc}")

    def search_schema(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        return self._search(self._schema_collection, query, top_k)

    def search_cards(
        self,
        query: str,
        *,
        kinds: tuple[str, ...] = ("table", "column", "metric", "join", "glossary", "enum"),
        top_k: int = 20,
    ) -> list[dict[str, Any]]:
        """Retrieve schema/glossary cards filtered by payload ``kind``."""
        return self._search(
            self._schema_collection, query, top_k, kinds=tuple(kinds) or None
        )

    def search_examples(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        return self._search(self._examples_collection, query, top_k)

    def close(self) -> None:
        close = getattr(self._client, "close", None)
        if callable(close):
            close()


__all__ = ["Retriever", "QdrantRetriever"]