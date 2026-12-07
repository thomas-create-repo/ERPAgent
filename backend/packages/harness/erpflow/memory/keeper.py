"""记忆读写门面（MemoryKeeper）。

所有记忆的**唯一写入口**。中间件、工具、应用代码都只通过它操作记忆，
这样"读改写合并""冲突消解""遗忘"这些规则只有一份实现，不会出现两个
写入方互相覆盖（这正是 P0 要修的那个 Bug 的根因）。

对 Store 的要求只有四个方法：``get/put/search/delete``，
所以既能接 ``PostgresStore``，也能在测试里接一个纯内存的假 Store。
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Iterable, Sequence
from datetime import datetime
from functools import wraps
from typing import TYPE_CHECKING, Any

from . import namespaces as ns
from . import scoring
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .types import (
    COLD,
    EPISODIC,
    PROCEDURAL,
    SEMANTIC,
    WARM,
    MemoryItem,
    new_id,
    now_iso,
    utcnow,
)

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage
    from langgraph.store.base import BaseStore

# 只有这些"稳定偏好"会进语义记忆并做冲突追踪；
# recent_* 属于易变信息，只留在 WARM 投影里，避免每轮都产生一条新版本。
STABLE_PREFERENCE_KEYS = (
    "preferred_chart_type",
    "preferred_output",
    "preferred_currency",
    "preferred_language",
)

_PREFERENCE_LABELS = {
    # 偏好只影响“怎么呈现”，不是“要不要呈现”。标签里写清楚，避免模型
    # 把“喜欢图表”读成“每轮主动画图”。
    "preferred_chart_type": "图表类型偏好（仅样式；不表示本轮要画图）",
    "preferred_output": "输出格式偏好（仅样式；不表示本轮要出文件）",
    "preferred_currency": "计价货币偏好",
    "preferred_language": "回复语言偏好",
}


def _slug(text: str, limit: int = 48) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (text or ""))
    return safe[:limit].strip("_") or "item"


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip().replace("\n", " ")
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _merge_value(old: Any, new: Any, cap: int) -> Any:
    """合并偏好字段：列表取并集（新的在前、去重、限长），标量直接覆盖。"""
    if isinstance(old, list) or isinstance(new, list):
        merged: list[Any] = []
        for value in list(new if isinstance(new, list) else [new]) + list(
            old if isinstance(old, list) else [old]
        ):
            # 首次写入时 old 是 None；不跳过会得到 ["A", None]，后续还会被
            # 注入到偏好字典/提示词里。
            if value is None:
                continue
            if value not in merged:
                merged.append(value)
        return merged[:cap]
    return new


# 遗忘扫描的节流状态：**按 user_id 模块级共享**。
# 之所以不放实例上：中间件/工具每次请求都会 new 一个 MemoryKeeper，
# 实例级的 _last_sweep 每次都归零，节流完全失效，导致每轮对话结束
# 都触发一次全量扫描（3 个 namespace 各 list 一遍）。
_LAST_SWEEP: dict[str, float] = {}


def reset_sweep_state() -> None:
    """清空节流状态（测试用）。"""
    _LAST_SWEEP.clear()


# 同一用户的读改写需要串行化。MemoryKeeper 每轮都会新建实例，所以锁不能
# 放在实例上；跨进程的原子性仍依赖 Store（当前没有跨记录事务）。
_USER_WRITE_LOCKS: dict[str, threading.RLock] = {}
_USER_WRITE_LOCKS_GUARD = threading.Lock()


def _write_lock_for(user_id: str) -> threading.RLock:
    with _USER_WRITE_LOCKS_GUARD:
        return _USER_WRITE_LOCKS.setdefault(user_id, threading.RLock())


def _serialized(method):
    """按用户串行化会修改记忆的方法；RLock 允许 merge 内再调用 upsert。"""
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._write_lock:
            return method(self, *args, **kwargs)

    return wrapper


class MemoryKeeper:
    """一位用户的记忆管家。"""

    def __init__(
        self, store: BaseStore | None, user_id: str, config: MemoryConfig | None = None
    ) -> None:
        self._store = store
        self.user_id = user_id or "default_user"
        self.config = config or DEFAULT_MEMORY_CONFIG
        self._write_lock = _write_lock_for(self.user_id)

    # ============================================================
    # 基础读写
    # ============================================================

    @property
    def available(self) -> bool:
        return self._store is not None

    def namespace(self, memory_type: str) -> tuple[str, str, str]:
        return ns.type_ns(self.user_id, memory_type)

    def put(self, item: MemoryItem) -> MemoryItem | None:
        if not self.available or item is None:
            return None
        item.updated_at = now_iso()
        try:
            self._store.put(self.namespace(item.type), item.store_key, item.to_dict())
        except Exception:
            return None
        return item

    def get(self, memory_type: str, key: str) -> MemoryItem | None:
        if not self.available:
            return None
        try:
            raw = self._store.get(self.namespace(memory_type), key)
        except Exception:
            return None
        value = getattr(raw, "value", None)
        return MemoryItem.from_dict(value) if isinstance(value, dict) else None

    def get_any(self, item_id: str) -> MemoryItem | None:
        """按 id 跨类型取一条（管理/编辑用）。"""
        fn = getattr(self._store, "get_item", None)
        if callable(fn):
            try:
                data = fn(self.user_id, item_id)
            except Exception:
                return None
            return MemoryItem.from_dict(data) if isinstance(data, dict) else None
        for memory_type in (SEMANTIC, EPISODIC, PROCEDURAL):
            item = self.get(memory_type, item_id)
            if item is not None:
                return item
        return None

    def update_item(self, item_id: str, **fields) -> MemoryItem | None:
        """用户/Agent 纠错：只改内容字段，不动双时态历史。"""
        fn = getattr(self._store, "update_item", None)
        if callable(fn):
            try:
                data = fn(self.user_id, item_id, fields)
            except Exception:
                return None
            return MemoryItem.from_dict(data) if isinstance(data, dict) else None
        item = self.get_any(item_id)
        if item is None:
            return None
        for key in ("content", "summary", "subject", "category"):
            if fields.get(key) is not None:
                setattr(item, key, str(fields[key]))
        if fields.get("pinned") is not None:
            item.pinned = bool(fields["pinned"])
        if fields.get("confidence") is not None:
            item.confidence = float(fields["confidence"])
        return self.put(item)

    def delete_item(self, item_id: str) -> bool:
        """用户明确“忘掉”时硬删除；系统冲突仍走 invalidate。"""
        fn = getattr(self._store, "delete_item", None)
        if callable(fn):
            try:
                return bool(fn(self.user_id, item_id))
            except Exception:
                return False
        item = self.get_any(item_id)
        if item is None:
            return False
        self.delete(item)
        return True

    def delete(self, item: MemoryItem) -> None:
        if not self.available or item is None:
            return
        try:
            self._store.delete(self.namespace(item.type), item.store_key)
        except Exception:
            pass

    def list_items(self, memory_type: str, limit: int = 500) -> list[MemoryItem]:
        """列出某个类型下的全部记忆（脏数据自动忽略）。"""
        if not self.available:
            return []
        try:
            raw = self._store.search(self.namespace(memory_type), limit=limit)
        except TypeError:
            try:
                raw = self._store.search(self.namespace(memory_type))
            except Exception:
                return []
        except Exception:
            return []

        items: list[MemoryItem] = []
        for entry in raw or []:
            value = getattr(entry, "value", None)
            item = MemoryItem.from_dict(value)
            if item is not None:
                items.append(item)
        return items

    def all_items(self, limit: int = 500) -> list[MemoryItem]:
        items: list[MemoryItem] = []
        for memory_type in (SEMANTIC, EPISODIC, PROCEDURAL):
            items.extend(self.list_items(memory_type, limit=limit))
        return items

    # ============================================================
    # 语义记忆：写入即冲突消解（双时态）
    # ============================================================

    @_serialized
    def upsert_semantic(
        self,
        key: str,
        content: str,
        *,
        summary: str = "",
        confidence: float = 0.7,
        evidence: str = "",
        source: dict | None = None,
        subject: str = "",
        category: str = "preference",
        pinned: bool = False,
        ttl_days: int | None = None,
    ) -> MemoryItem | None:
        """写入一条语义记忆。

        同 key 的旧值不会被删除，而是被标记 ``invalidated_at`` 沉入 COLD，
        新值成为 WARM 里唯一有效版本——用户"改口"时历史仍可追溯。
        """
        if not self.available or not key:
            return None

        atomic = getattr(self._store, "upsert_semantic_atomic", None)
        if callable(atomic):
            item_id = atomic(
                self.user_id,
                key,
                content,
                new_id=new_id("sem"),
                summary=summary or f"{_PREFERENCE_LABELS.get(key, key)}：{content}",
                confidence=confidence,
                evidence=evidence,
                source=source or {},
                subject=subject,
                category=category or "preference",
                pinned=pinned,
                ttl_days=(
                    ttl_days if ttl_days is not None
                    else self.config.semantic_ttl_days
                ),
            )
            return self.get(SEMANTIC, item_id) if item_id else None

        current = self.active_semantic(key)
        if current is not None and current.content == content:
            current.touch()
            current.ttl_days = self.config.semantic_ttl_days
            current.subject = subject or current.subject
            current.category = category or current.category
            current.pinned = pinned or current.pinned
            return self.put(current)

        replacement = MemoryItem(
            id=new_id("sem"),
            type=SEMANTIC,
            content=content,
            summary=summary or f"{_PREFERENCE_LABELS.get(key, key)}：{content}",
            key=key,
            subject=subject,
            category=category or "preference",
            tags=[category or "preference", key],
            source=source or {},
            confidence=confidence,
            evidence=evidence,
            pinned=pinned,
            ttl_days=(
                ttl_days if ttl_days is not None
                else self.config.semantic_ttl_days
            ),
        )
        if current is not None:
            current.invalidate(by=replacement.id)
            self.put(current)
        return self.put(replacement)

    def active_semantic(self, key: str, now: datetime | None = None) -> MemoryItem | None:
        """取出某个 key 当前有效的那一条（同 key 有多条时取最新的）。"""
        candidates = [
            item for item in self.list_items(SEMANTIC)
            if item.key == key and item.is_valid(now)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda i: i.created_at, reverse=True)
        return candidates[0]

    def semantic_history(self, key: str) -> list[MemoryItem]:
        items = [i for i in self.list_items(SEMANTIC) if i.key == key]
        items.sort(key=lambda i: i.created_at, reverse=True)
        return items

    # ============================================================
    # 情节记忆：一次会话一条，按 thread_id 幂等
    # ============================================================

    @_serialized
    def archive_episode(
        self,
        thread_id: str,
        *,
        goal: str = "",
        summary: str = "",
        task_type: str = "general",
        tags: Sequence[str] | None = None,
        tools: Sequence[str] | None = None,
        source: dict | None = None,
        episode_id: str = "",
    ) -> MemoryItem | None:
        if not self.available or not thread_id:
            return None

        item_id = episode_id or f"ep_{thread_id}"
        existing = self.get(EPISODIC, item_id)
        ttl = self.config.episode_ttl_days

        if existing is not None:
            existing.summary = summary or existing.summary
            existing.content = summary or existing.content
            existing.subject = goal or existing.subject
            existing.tags = sorted(set(list(existing.tags) + list(tags or [])))
            existing.source = source or existing.source
            existing.ttl_days = ttl
            return self.put(existing)

        item = MemoryItem(
            id=item_id,
            type=EPISODIC,
            content=summary or goal or "（无摘要）",
            summary=_clip(summary or goal, self.config.episode_summary_chars),
            key=thread_id,
            subject=_clip(goal, 80),
            category="episode",
            tags=sorted(set(["episode", task_type] + list(tags or []))),
            source=source or {},
            confidence=0.8,
            ttl_days=ttl,
        )
        return self.put(item)

    def recent_episodes(self, days: int | None = None,
                        now: datetime | None = None) -> list[MemoryItem]:
        limit_days = self.config.warm_episode_days if days is None else days
        now_dt = now or utcnow()
        items = [
            i for i in self.list_items(EPISODIC)
            if i.is_valid(now_dt) and i.age_days(now_dt) <= limit_days
        ]
        items.sort(key=lambda i: i.created_at, reverse=True)
        return items

    # ============================================================
    # 程序记忆
    # ============================================================

    @_serialized
    def upsert_procedural(
        self,
        key: str,
        content: str,
        *,
        summary: str = "",
        tags: Sequence[str] | None = None,
        confidence: float = 0.6,
        source: dict | None = None,
        subject: str = "",
        pinned: bool = False,
    ) -> MemoryItem | None:
        if not self.available or not key:
            return None
        item_id = f"rule_{_slug(key)}"
        existing = self.get(PROCEDURAL, item_id)
        if existing is not None:
            if existing.content == content:
                existing.touch()
                existing.subject = subject or existing.subject
                existing.pinned = pinned or existing.pinned
                return self.put(existing)
            existing.content = content
            existing.summary = summary or _clip(content, 120)
            existing.subject = subject or existing.subject
            existing.tags = sorted(set(list(existing.tags) + list(tags or [])))
            existing.confidence = confidence
            existing.source = source or existing.source
            existing.pinned = pinned or existing.pinned
            existing.ttl_days = self.config.procedural_ttl_days
            return self.put(existing)

        item = MemoryItem(
            id=item_id,
            type=PROCEDURAL,
            content=content,
            summary=summary or _clip(content, 120),
            key=key,
            subject=subject,
            category="rule",
            tags=sorted(set(["rule"] + list(tags or []))),
            source=source or {},
            confidence=confidence,
            pinned=pinned,
            ttl_days=self.config.procedural_ttl_days,
        )
        return self.put(item)

    # ============================================================
    # WARM 投影（给 system_prompt 用）
    # ============================================================

    def _stable_semantic_state(
        self, now: datetime | None = None
    ) -> tuple[dict[str, str], set[str]]:
        """返回当前有效的稳定偏好值，以及曾经出现过的稳定 key。

        第二个集合用于区分两种情况：
        - 旧投影里有、但从未迁入 semantic：保留，等待 migrate；
        - semantic 里有过、但已失效/过期：从投影中移除，避免旧偏好复活。
        """
        values: dict[str, str] = {}
        seen: set[str] = set()
        items = self.list_items(SEMANTIC)
        items.sort(key=lambda i: i.created_at, reverse=True)
        for item in items:
            if item.key not in STABLE_PREFERENCE_KEYS:
                continue
            seen.add(item.key)
            if not item.is_valid(now) or item.key in values:
                continue
            values[item.key] = item.content
        return values, seen

    def _load_preferences_raw(self) -> dict[str, Any]:
        """读取旧命名空间里的原始投影，不叠加 semantic。"""
        if not self.available:
            return {}
        try:
            raw = self._store.get(
                ns.legacy_preferences_ns(self.user_id), ns.LEGACY_PREFERENCES_KEY
            )
        except Exception:
            return {}
        value = getattr(raw, "value", None)
        return dict(value) if isinstance(value, dict) else {}

    def load_preferences(self) -> dict[str, Any]:
        """读取 WARM 投影，并用当前有效语义记忆覆盖稳定偏好。

        投影是兼容旧数据的缓存，不是唯一事实源；否则 ``remember`` 直接写入
        semantic、或语义记忆过期后，投影会长期返回旧值。
        """
        prefs = self._load_preferences_raw()
        stable, seen = self._stable_semantic_state()
        prefs.update(stable)
        for key in seen - stable.keys():
            prefs.pop(key, None)
        # 清理旧版本写入过的 None；避免重新合并时继续带进提示词。
        for field in ("recent_suppliers", "recent_queries"):
            value = prefs.get(field)
            if isinstance(value, list):
                prefs[field] = [item for item in value if item is not None]
        return prefs

    def save_preferences(self, preferences: dict[str, Any]) -> None:
        if not self.available:
            return
        try:
            self._store.put(
                ns.legacy_preferences_ns(self.user_id),
                ns.LEGACY_PREFERENCES_KEY,
                dict(preferences or {}),
            )
        except Exception:
            pass

    @_serialized
    def merge_preferences(
        self,
        updates: dict[str, Any],
        *,
        source: dict | None = None,
    ) -> dict[str, Any]:
        """合并偏好增量。

        这里是 P0 里"整键覆盖导致旧字段丢失"那个 Bug 的修复点：
        先读、再合并、最后整体写回，而不是拿增量直接覆盖。
        """
        if not self.available or not updates:
            return self.load_preferences()

        merged = self.load_preferences()
        for field, value in updates.items():
            cap = (
                self.config.max_recent_suppliers
                if field == "recent_suppliers"
                else self.config.max_recent_queries
                if field == "recent_queries"
                else 20
            )
            merged[field] = _merge_value(merged.get(field), value, cap)
        self.save_preferences(merged)

        for field in STABLE_PREFERENCE_KEYS:
            if field in updates:
                self.upsert_semantic(
                    field,
                    str(merged[field]),
                    confidence=0.8,
                    evidence=str(updates[field]),
                    source=source or {},
                    subject="用户",
                    category="preference",
                    pinned=True,
                )
        return merged

    def build_pinned_block(
        self, now: datetime | None = None, budget_chars: int = 1200
    ) -> str:
        """画像 + 稳定偏好 + 用户显式规则。永远注入，不走检索门控。"""
        if not self.available:
            return ""
        items = [
            item for item in self.list_items(SEMANTIC)
            if item.is_valid(now)
            and (
                item.pinned
                or item.key in STABLE_PREFERENCE_KEYS
                or item.key.startswith("profile.")
            )
        ]
        items.sort(key=lambda i: (not i.key.startswith("profile."), i.key))
        lines: list[str] = []
        used = 0
        for item in items:
            label = _PREFERENCE_LABELS.get(item.key, item.key)
            line = f"- {label}：{_clip(item.content, 220)}"
            if used + len(line) > budget_chars:
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines)

    def revision(self) -> int:
        """Database-backed revision for prompt cache invalidation."""
        fn = getattr(self._store, "revision", None)
        if not callable(fn):
            return 0
        try:
            return int(fn(self.user_id))
        except Exception:
            return 0

    def build_warm_brief(self, now: datetime | None = None) -> str:
        """生成注入 system_prompt 的 WARM 摘要（体积小、只放高信号内容）。"""
        if not self.available:
            return ""
        lines: list[str] = []

        semantic = [i for i in self.list_items(SEMANTIC) if i.is_valid(now)]
        seen = set()
        semantic.sort(key=lambda i: i.created_at, reverse=True)
        for item in semantic:
            if item.key in seen:
                continue
            seen.add(item.key)
            label = _PREFERENCE_LABELS.get(item.key, item.key)
            lines.append(f"- {label}：{item.content}")

        for episode in self.recent_episodes(now=now)[: self.config.max_warm_episodes]:
            lines.append(
                f"- 近期任务：{_clip(episode.summary, self.config.warm_brief_chars)}"
            )

        return "\n".join(lines)

    # ============================================================
    # COLD 检索
    # ============================================================

    @_serialized
    def search(
        self,
        query: str,
        *,
        k: int | None = None,
        types: Iterable[str] | None = None,
        now: datetime | None = None,
        touch: bool = True,
    ) -> list[tuple[MemoryItem, float]]:
        """COLD 层按需检索：BM25 + 时间衰减 + 频次 + 置信度。"""
        if not self.available or not query:
            return []
        wanted = set(types) if types else {SEMANTIC, EPISODIC, PROCEDURAL}
        now_dt = now or utcnow()

        if getattr(self._store, "supports_fts", False):
            # PostgreSQL already narrowed the candidate set with GIN/tsquery.
            candidates: list[MemoryItem] = []
            seen: set[str] = set()
            for memory_type in wanted:
                try:
                    raw = self._store.search(
                        self.namespace(memory_type),
                        query=query,
                        limit=self.config.prefilter,
                    )
                except TypeError:  # older BaseStore signature
                    raw = self._store.search(
                        self.namespace(memory_type), limit=self.config.prefilter
                    )
                for entry in raw or []:
                    value = getattr(entry, "value", None)
                    item = MemoryItem.from_dict(value)
                    if item is None or item.id in seen or not item.is_valid(now_dt):
                        continue
                    seen.add(item.id)
                    candidates.append(item)
        else:
            candidates = [
                item for item in self.all_items()
                if item.type in wanted and item.is_valid(now_dt)
            ]
        if not candidates:
            return []

        ranked = scoring.rank(query, candidates, self.config, now_dt)
        floor = self.config.min_retrieval_score
        hits = [(item, score) for item, score in ranked if score >= floor]
        hits = hits[: (k or self.config.retrieval_k)]

        if touch and hits:
            ids = [item.id for item, _ in hits]
            batched_touch = getattr(self._store, "touch", None)
            if callable(batched_touch):
                try:
                    batched_touch(self.user_id, ids)
                except Exception:
                    pass
            else:
                for item, _ in hits:
                    item.touch()
                    self.put(item)
        return hits

    def search_text(
        self,
        query: str,
        *,
        k: int | None = None,
        types: Iterable[str] | None = None,
    ) -> str:
        hits = self.search(query, k=k, types=types)
        if not hits:
            return "没有找到相关的历史记忆。"
        lines = []
        for index, (item, score) in enumerate(hits, 1):
            stamp = item.created_at[:10] or "未知时间"
            lines.append(
                f"{index}. [{item.type}/{stamp}/相关度 {score:.2f}] {_clip(item.summary or item.content, 200)}"
            )
        return "检索到的历史记忆：\n" + "\n".join(lines)

    # ============================================================
    # 整合落库（LLM 抽取的结果走这里）
    # ============================================================

    @_serialized
    def invalidate_by_id(self, item_id: str, by: str | None = None) -> bool:
        fn = getattr(self._store, "invalidate_by_id", None)
        if callable(fn):
            try:
                return bool(fn(self.user_id, item_id, by))
            except Exception:
                return False
        for memory_type in (SEMANTIC, EPISODIC, PROCEDURAL):
            item = self.get(memory_type, item_id)
            if item is not None:
                item.invalidate(by=by)
                self.put(item)
                return True
        return False

    @_serialized
    def enforce_semantic_cap(self, now: datetime | None = None) -> int:
        """Evict low-value facts when a user has more than max_facts."""
        now_dt = now or utcnow()
        protected = set(STABLE_PREFERENCE_KEYS)
        candidates = [
            item for item in self.list_items(SEMANTIC)
            if item.is_valid(now_dt)
            and not item.pinned
            and item.key not in protected
            and not item.key.startswith("profile.")
        ]
        overflow = len(candidates) - self.config.max_facts
        if overflow <= 0:
            return 0

        def value(item: MemoryItem) -> float:
            recency = scoring.recency_score(
                item.age_days(now_dt), self.config.half_life_days
            )
            access = min(1.0, item.access_count / 10.0)
            return 0.5 * item.confidence + 0.3 * recency + 0.2 * access

        candidates.sort(key=value)
        for item in candidates[:overflow]:
            item.invalidate()
            self.put(item)
        return overflow

    @_serialized
    def apply_consolidation(
        self,
        payload: dict,
        *,
        thread_id: str = "",
        batch_no: int = 0,
        source: dict | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Write one LLM consolidation result through the bi-temporal model."""
        result = {
            "profile": 0, "facts": 0, "removed": 0,
            "episode": None, "preferences": 0, "review": 0, "evicted": 0,
        }
        if not self.available or not isinstance(payload, dict):
            return result

        src = dict(source or {})
        src.setdefault("thread_id", thread_id)

        for section in (
            "role", "business_context", "working_style", "top_of_mind"
        ):
            block = (payload.get("profile") or {}).get(section) or {}
            summary = str(block.get("summary") or "").strip()
            if not block.get("shouldUpdate", True) or not summary:
                continue
            if self.upsert_semantic(
                f"profile.{section}", summary,
                subject="用户", category="profile", pinned=True,
                confidence=0.9, source=src,
            ):
                result["profile"] += 1

        for fact in payload.get("facts") or []:
            content = str((fact or {}).get("content") or "").strip()
            if not content:
                continue
            subject = str(fact.get("subject") or "").strip()
            key = str(fact.get("key") or "").strip()
            if not key:
                digest = hashlib.sha1(
                    " ".join(content.lower().split()).encode("utf-8")
                ).hexdigest()[:16]
                key = f"fact:{digest}"
            if self.upsert_semantic(
                key,
                content,
                subject=subject,
                category=str(fact.get("category") or "knowledge"),
                confidence=float(fact.get("confidence") or 0.6),
                ttl_days=fact.get("ttl_days"),
                source=src,
            ):
                result["facts"] += 1

        for item_id in payload.get("factsToRemove") or []:
            if self.invalidate_by_id(str(item_id)):
                result["removed"] += 1

        review_fn = getattr(self._store, "add_review", None)
        if callable(review_fn):
            for fact in payload.get("review_facts") or []:
                content = str((fact or {}).get("content") or "").strip()
                if not content:
                    continue
                digest = hashlib.sha1(
                    " ".join(content.lower().split()).encode("utf-8")
                ).hexdigest()[:16]
                try:
                    review_fn(
                        self.user_id, f"review:{digest}", "fact", fact
                    )
                    result["review"] += 1
                except Exception:
                    pass

        prefs = payload.get("preferences") or {}
        if isinstance(prefs, dict) and prefs:
            self.merge_preferences(prefs, source=src)
            result["preferences"] = len(prefs)

        episode = payload.get("episode")
        if thread_id and isinstance(episode, dict):
            summary = str(episode.get("summary") or "").strip()
            if summary:
                item = self.archive_episode(
                    thread_id,
                    goal=str(episode.get("goal") or ""),
                    summary=summary,
                    task_type=str(episode.get("task_type") or "general"),
                    tags=episode.get("tags"),
                    tools=episode.get("tools"),
                    source=src,
                    episode_id=f"ep_{thread_id}_{batch_no}",
                )
                result["episode"] = item.to_dict() if item else None

        result["evicted"] = self.enforce_semantic_cap(now)
        return result

    # ============================================================
    # 整合与遗忘
    # ============================================================

    @_serialized
    def forget(self, *, force: bool = False, now: datetime | None = None) -> dict[str, int]:
        """遗忘扫描：清理过期、超限、超量的记忆。

        默认按 ``sweep_interval_seconds`` 节流，不会每轮对话都全量扫。
        """
        stats = {"expired": 0, "history": 0, "overflow": 0}
        if not self.available:
            return stats

        if not force:
            if time.time() - _LAST_SWEEP.get(self.user_id, 0.0) < self.config.sweep_interval_seconds:
                return stats
        _LAST_SWEEP[self.user_id] = time.time()

        now_dt = now or utcnow()
        deleted_semantic_keys: set[str] = set()

        for memory_type in (SEMANTIC, EPISODIC, PROCEDURAL):
            for item in self.list_items(memory_type):
                if item.is_expired(now_dt):
                    if item.type == SEMANTIC and item.key:
                        deleted_semantic_keys.add(item.key)
                    self.delete(item)
                    stats["expired"] += 1

        # 语义记忆：同一个 key 只保留最近 N 条历史版本。
        # 关键约束：**当前生效的那条永远不删**，只淘汰已失效的历史版本；
        # 否则时间戳并列时可能把新值当成"最旧"误删，用户偏好直接丢失。
        by_key: dict[str, list[MemoryItem]] = {}
        for item in self.list_items(SEMANTIC):
            if item.key:
                by_key.setdefault(item.key, []).append(item)
        for key, items in by_key.items():
            if len(items) <= self.config.max_semantic_history:
                continue
            active = [i for i in items if not i.is_invalidated()]
            stale_items = [i for i in items if i.is_invalidated()]
            stale_items.sort(key=lambda i: (i.created_at, i.updated_at), reverse=True)
            keep = max(0, self.config.max_semantic_history - len(active))
            for stale in stale_items[keep:]:
                if stale.key:
                    deleted_semantic_keys.add(stale.key)
                self.delete(stale)
                stats["history"] += 1

        # 情节记忆：超过上限时淘汰最旧的
        episodes = self.list_items(EPISODIC)
        if len(episodes) > self.config.max_episodes:
            episodes.sort(key=lambda i: (i.created_at, i.updated_at), reverse=True)
            for stale in episodes[self.config.max_episodes:]:
                self.delete(stale)
                stats["overflow"] += 1

        # 语义记忆被硬删除后同步清掉投影，否则下一次 migrate_legacy_preferences
        # 会把投影里的旧值重新迁回 semantic，TTL 等于没生效。
        if deleted_semantic_keys:
            prefs = self._load_preferences_raw()
            changed = False
            for key in deleted_semantic_keys:
                if key not in STABLE_PREFERENCE_KEYS:
                    continue
                if self.active_semantic(key) is None and key in prefs:
                    prefs.pop(key, None)
                    changed = True
            if changed:
                self.save_preferences(prefs)

        return stats

    def consolidate(
        self,
        messages: Sequence[BaseMessage],
        *,
        thread_id: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """一轮会话结束后的整合：抽取偏好 → 归档情节 → 遗忘扫描。"""
        from .extractor import extract_preferences, summarize_episode

        result: dict[str, Any] = {"preferences": {}, "episode": None, "forgotten": {}}
        if not self.available or not messages:
            return result

        updates = extract_preferences(messages, self.config)
        if updates:
            result["preferences"] = self.merge_preferences(
                updates, source={"thread_id": thread_id}
            )

        digest = summarize_episode(messages, self.config, thread_id=thread_id)
        if thread_id and digest:
            item = self.archive_episode(
                thread_id,
                goal=digest.get("goal", ""),
                summary=digest.get("summary", ""),
                task_type=digest.get("task_type", "general"),
                tags=digest.get("tags"),
                tools=digest.get("tools"),
                source={
                    "thread_id": thread_id,
                    "task_type": digest.get("task_type"),
                    "tools": digest.get("tools", [])[:10],
                },
            )
            result["episode"] = item.to_dict() if item else None

        result["forgotten"] = self.forget(now=now)
        return result

    # ============================================================
    # 迁移
    # ============================================================

    @_serialized
    def migrate_legacy_preferences(self) -> int:
        """把旧命名空间里的偏好补建为语义记忆（幂等，重复调用无副作用）。

        只有当某个**稳定偏好 key** 已经存在时才跳过该 key 的迁移；
        不能因为 semantic 下有别的条目（比如 remember 写的自定义记忆）
        就整体放弃——那会让老用户的存量偏好永远迁不过来。
        """
        if not self.available:
            return 0
        existing_keys = {item.key for item in self.list_items(SEMANTIC)}
        legacy = self.load_preferences()
        created = 0
        for field in STABLE_PREFERENCE_KEYS:
            if field in existing_keys:
                continue
            if field in legacy and legacy[field]:
                if self.upsert_semantic(
                    field, str(legacy[field]), confidence=0.6,
                    evidence="迁移自历史偏好", source={"migrated": True},
                ):
                    created += 1
        return created

    # ============================================================
    # 调试视图
    # ============================================================

    def stats(self, now: datetime | None = None) -> dict[str, Any]:
        now_dt = now or utcnow()
        counts = {WARM: 0, COLD: 0}
        per_type: dict[str, int] = {}
        for item in self.all_items():
            counts[item.tier(self.config.warm_episode_days, now_dt)] += 1
            per_type[item.type] = per_type.get(item.type, 0) + 1
        return {
            "user_id": self.user_id,
            "total": sum(per_type.values()),
            "per_type": per_type,
            "warm": counts[WARM],
            "cold": counts[COLD],
        }

    def to_json(self) -> str:
        return json.dumps(
            [item.to_dict() for item in self.all_items()], ensure_ascii=False, indent=2
        )
