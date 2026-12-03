# 记忆系统技术栈：PostgreSQL + jieba

> 配套 `docs/MEMORY_DESIGN_V2.md`。这里只回答“具体怎么实现”：
> 表结构、索引、触发器、中文分词、检索 SQL、事务、worker、迁移、测试。
>
> 目标栈：**PostgreSQL 15 + SQLAlchemy/psycopg2 + jieba + LangGraph Server**。
> 不安装 `zhparser` / `pg_jieba` / `pg_bigm` 等中文扩展。
>
> **2026-12 更新**：MongoDB 已从运行栈移除；下文的 `MEMORY_BACKEND=mongo`
> 回滚路径和 old-store 迁移段落属于历史设计，当前只保留 PostgreSQL。

---

## 0. 选型结论

| 能力 | waku-agent（SQLite） | 本项目（Postgres） |
|---|---|---|
| 全文索引 | FTS5 virtual table | `tsvector` + GIN |
| 中文分词 | FTS5 默认 unicode61（其实不好） | **Python jieba 预分词**，写入 `search_terms` |
| 排序 | FTS5 `rank` (BM25) | `ts_rank_cd` 预筛 + Python BM25 重排 |
| 检索语法 | `MATCH` | `search_vector @@ to_tsquery('simple', ...)` |
| 触发器 | `facts_au/ad` 维护 FTS | 维护 `updated_at` / `revision` / `NOTIFY` / 历史 |
| 未整合日志 | `chat_log.consolidated` | `memory_journal.consolidated` |
| 多 worker 抢占 | 单进程 | `FOR UPDATE SKIP LOCKED` + advisory lock |
| 事务 | SQLite 单写 | 完整事务 + 部分唯一索引 |
| 向量检索 | 可选 Supabase | 暂不做；需要时加 pgvector |

**一句话：分词在 Python（jieba），索引在 Postgres（tsvector/GIN），排序在 Postgres 预筛 + Python BM25 精排。**

---

## 1. 为什么不能在触发器里做中文分词

Postgres 的 `to_tsvector` 只认它自己的 parser。默认 `simple` 配置按空格/标点切词：

```sql
select to_tsvector('simple', '华胜机械的交期太长了');
-- '华胜机械的交期太长了':1   ← 整句一个 lexeme，搜“华胜”永远搜不到
```

`zhparser` / `pg_jieba` 能解决，但要求装扩展，你明确排除。PL/Python 触发器也要求
`plpython3u` 扩展，而且每次写入都跨语言调用，慢且难维护，**不采用**。

所以采用“**应用侧分词 + 数据库侧生成 tsvector**”：

1. Python 写入前用 jieba 切好，存到 `search_terms`（空格分隔的 token 串）；
2. Postgres 用 generated column 从 `search_terms` 生成 `search_vector`；
3. 触发器只做 `updated_at`、`revision`、`NOTIFY`、历史归档这类**不需要分词**的事。

这样：

- 不需要任何中文扩展；
- 分词规则、停用词、领域词典都在 Python 里可测试、可热更新；
- 索引仍然由 Postgres 维护，查询走 GIN，性能没问题。

---

## 2. 表结构（完整 DDL）

放在独立 schema，避免和 mock ERP 表混在一起：

```sql
CREATE SCHEMA IF NOT EXISTS agent_memory;

CREATE TABLE IF NOT EXISTS agent_memory.memory_items (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL,
    type             TEXT NOT NULL
                     CHECK (type IN ('semantic', 'episodic', 'procedural')),
    key              TEXT NOT NULL DEFAULT '',
    subject          TEXT NOT NULL DEFAULT '',
    category         TEXT NOT NULL DEFAULT '',
    content          TEXT NOT NULL,
    summary          TEXT NOT NULL DEFAULT '',
    tags             TEXT[] NOT NULL DEFAULT '{}',
    source           JSONB NOT NULL DEFAULT '{}'::jsonb,
    confidence       REAL NOT NULL DEFAULT 0.6,
    pinned           BOOLEAN NOT NULL DEFAULT FALSE,
    evidence         TEXT NOT NULL DEFAULT '',
    valid_from       TIMESTAMPTZ NOT NULL DEFAULT now(),
    invalidated_at   TIMESTAMPTZ,
    supersedes       TEXT,
    ttl_days         INTEGER,
    access_count     INTEGER NOT NULL DEFAULT 0,
    last_accessed_at TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),

    -- jieba 切好的 token 串；应用侧维护
    search_terms     TEXT NOT NULL DEFAULT '',

    -- Postgres 侧生成，不需要应用管
    search_vector    TSVECTOR GENERATED ALWAYS AS (
                         to_tsvector('simple'::regconfig, search_terms)
                     ) STORED,

    -- 防呆：内容非空时 search_terms 不允许为空，避免“写进去了但搜不到”
    CONSTRAINT mem_items_search_terms_required
        CHECK (content = '' OR search_terms <> '')
);

-- 全文索引
CREATE INDEX IF NOT EXISTS idx_mem_items_fts
    ON agent_memory.memory_items USING GIN (search_vector);

-- 常用过滤
CREATE INDEX IF NOT EXISTS idx_mem_items_user_type
    ON agent_memory.memory_items (user_id, type, invalidated_at);
CREATE INDEX IF NOT EXISTS idx_mem_items_user_updated
    ON agent_memory.memory_items (user_id, updated_at DESC);

-- 同一个 user 的同一个语义 key，同时只能有一条有效版本
CREATE UNIQUE INDEX IF NOT EXISTS uniq_mem_active_semantic_key
    ON agent_memory.memory_items (user_id, key)
    WHERE type = 'semantic'
      AND invalidated_at IS NULL
      AND key <> '';

-- 检索/调试用：按 subject 找
CREATE INDEX IF NOT EXISTS idx_mem_items_user_subject
    ON agent_memory.memory_items (user_id, subject);
```

可选（如果 `pg_trgm` 能 `CREATE EXTENSION`，失败就跳过）：

```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX IF NOT EXISTS idx_mem_items_trgm
    ON agent_memory.memory_items
    USING GIN ((content || ' ' || subject || ' ' || summary) gin_trgm_ops);
```

用于拼写错误、简称、子串匹配；不是主路径。

### Journal（未整合日志）

```sql
CREATE TABLE IF NOT EXISTS agent_memory.memory_journal (
    id               TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL,
    thread_id        TEXT NOT NULL,
    turn_index       INTEGER NOT NULL,
    user_text        TEXT NOT NULL,
    assistant_text   TEXT NOT NULL,
    tool_notes       TEXT NOT NULL DEFAULT '',
    used_ids         TEXT[] NOT NULL DEFAULT '{}',
    recalled_text    TEXT NOT NULL DEFAULT '',   -- 本轮注入内容快照，给 restates 用
    consolidated     BOOLEAN NOT NULL DEFAULT FALSE,
    claimed_by       TEXT,
    claimed_at       TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    consolidated_at  TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_mem_journal_pending
    ON agent_memory.memory_journal (user_id, created_at)
    WHERE consolidated = FALSE;

CREATE INDEX IF NOT EXISTS idx_mem_journal_retention
    ON agent_memory.memory_journal (consolidated, consolidated_at);
```

### Meta（缓存版本 + 待整合数量）

```sql
CREATE TABLE IF NOT EXISTS agent_memory.memory_meta (
    user_id              TEXT PRIMARY KEY,
    revision             BIGINT NOT NULL DEFAULT 0,
    pending_count        INTEGER NOT NULL DEFAULT 0,
    last_consolidated_at TIMESTAMPTZ,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

`revision` 由触发器在 `memory_items` 变化时 +1，给 WARM 注入缓存做失效判断。
`pending_count` 由 journal 触发器维护，避免每轮 `count(*)`。

### 审计/事件（可选但推荐）

```sql
CREATE TABLE IF NOT EXISTS agent_memory.memory_events (
    id          BIGSERIAL PRIMARY KEY,
    user_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,          -- consolidation / gate / manage / error
    payload     JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_mem_events_user_time
    ON agent_memory.memory_events (user_id, created_at DESC);
```

---

## 3. jieba 分词层

### 3.1 索引 token

```python
# erpflow/memory/tokenize.py
from __future__ import annotations

import re

import jieba

# 领域词：供应商名、零部件名、业务术语
_BUILTIN = (
    "供应商", "零部件", "采购订单", "交期", "账期", "含税", "未税",
    "比价", "询价", "报价", "入库", "出库", "盘点", "库存预警",
)
_STOP = {
    "的", "了", "是", "在", "和", "与", "及", "或", "我", "你", "他", "她",
    "这", "那", "这个", "那个", "一下", "帮", "请", "麻烦", "看看", "查查",
    "吗", "呢", "吧", "啊", "呀", "就", "都", "也", "很", "太", "还",
}
_SAFE = re.compile(r"^[0-9a-zA-Z\u4e00-\u9fff]+$")

_initialized = False


def init_tokenizer(userdict_path: str | None = None) -> None:
    global _initialized
    if _initialized:
        return
    if userdict_path:
        jieba.load_userdict(userdict_path)
    for word in _BUILTIN:
        jieba.add_word(word)
    jieba.initialize()
    _initialized = True


def add_entity(name: str) -> None:
    """把供应商/零件名加进词典；只影响分词，不影响用户隔离。"""
    name = (name or "").strip()
    if 2 <= len(name) <= 20:
        jieba.add_word(name)


def index_terms(text: str) -> str:
    """写入 search_terms：jieba 搜索模式 + 去停用词 + 去重。"""
    text = (text or "").lower()
    tokens: list[str] = []
    for token in jieba.lcut_for_search(text):
        token = token.strip()
        if not token or token in _STOP or not _SAFE.match(token):
            continue
        if len(token) == 1 and not token.isascii():
            # 单个汉字噪声大；除非是数字/字母，否则丢掉
            continue
        tokens.append(token)
    return " ".join(dict.fromkeys(tokens))


def query_terms(text: str) -> list[str]:
    text = (text or "").lower()
    out: list[str] = []
    for token in jieba.lcut(text):
        token = token.strip()
        if not token or token in _STOP or not _SAFE.match(token):
            continue
        if len(token) == 1 and not token.isascii():
            continue
        out.append(token)
    return list(dict.fromkeys(out))


def to_tsquery(text: str) -> str | None:
    """把用户查询变成安全的 tsquery：token 只保留字母/数字/汉字，用 OR 连接。"""
    tokens = query_terms(text)
    return " | ".join(tokens) if tokens else None
```

要点：

- 索引和查询**用同一套 jieba 规则**，否则 BM25 重排会和 FTS 预筛不一致；
- 供应商名/零部件名在写入时 `add_entity(subject)`，避免“华胜机械”被切成“华胜/机械”；
- 只保留 `[0-9A-Za-z\u4e00-\u9fff]+`，彻底避免 tsquery 运算符注入；
- 单汉字默认丢弃（“的/了”已进停用词；单字实体如“泵”可以进用户词典后保留）；
- `jieba.initialize()` 启动时调一次（约 0.3s），之后 `lcut` 线程安全。

### 3.2 为什么用 `lcut_for_search`

```python
jieba.lcut_for_search("华胜机械的交期太长了")
# ['华胜', '机械', '华胜机械', '的', '交期', '太长', '了', ...]
```

搜索模式会额外产出长词“华胜机械”，既保留实体整体，又保留子词召回。
查询侧用 `lcut`，避免把用户输入拆得过碎。

### 3.3 tsquery 示例

```python
to_tsquery("上次华胜那家供应商交期怎么样")
# "华胜 | 供应商 | 交期"
```

`to_tsquery('simple', '华胜 | 供应商 | 交期')` 是 OR 语义；召回后由 BM25 +
时间 + 置信度重排。不要用 `plainto_tsquery`（AND），中文查询词一多就会全空。

---

## 4. 检索：Postgres 预筛 + Python BM25 精排

### 4.1 SQL

```sql
WITH q AS (
    SELECT to_tsquery('simple', :tsquery) AS tsq
)
SELECT
    m.id, m.user_id, m.type, m.key, m.subject, m.category,
    m.content, m.summary, m.tags, m.source, m.confidence, m.pinned,
    m.valid_from, m.invalidated_at, m.supersedes,
    m.created_at, m.updated_at, m.last_accessed_at, m.access_count,
    m.ttl_days, m.search_terms,
    ts_rank_cd(m.search_vector, q.tsq) AS fts_rank
FROM agent_memory.memory_items m, q
WHERE m.user_id = :user_id
  AND m.type = ANY(:types)
  AND m.invalidated_at IS NULL
  AND (m.ttl_days IS NULL
       OR m.created_at + make_interval(days => m.ttl_days) > now())
  AND m.search_vector @@ q.tsq
ORDER BY fts_rank DESC, m.updated_at DESC
LIMIT :prefilter;          -- 默认 50
```

- `ts_rank_cd` 只负责把候选缩小到 50 条；
- 真正的排序在 Python 里用现有 `scoring.py` 的 BM25 + 时间衰减 + 频次 + 置信度；
- `search_terms` 一起取回来，BM25 直接 `search_terms.split()`，和索引完全一致；
- 查询为空（标点/emoji/停用词）→ 直接返回 `[]`，**不要**回落到“最近记忆”。
  这是 waku 踩过的坑：空查询当 recent，会给模型塞不相关的记忆。

### 4.2 Python 重排

```python
# erpflow/memory/scoring.py 增补
def rank_prefiltered(query: str, items: list, config, now):
    query_tokens = query_terms(query)
    if not query_tokens:
        return []
    docs = [item.search_terms.split() for item in items]
    raw = bm25(query_tokens, docs)
    norm = normalize(raw)
    scored = []
    for item, text_score, raw_score in zip(items, norm, raw):
        if raw_score <= 0:
            continue
        score = combined_score(
            text_score,
            item.age_days(now),
            item.access_count,
            item.confidence,
            half_life_days=config.half_life_days,
            weight_text=config.weight_text,
            weight_recency=config.weight_recency,
            weight_access=config.weight_access,
            weight_confidence=config.weight_confidence,
        )
        scored.append((item, score))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored
```

- 语义记忆：`weight_text=0.6, recency=0.2, access=0.1, confidence=0.1`（保持现状）
- 情节记忆：`weight_recency` 可以调到 0.3
- 程序记忆：`weight_text` 调到 0.8

### 4.3 可选：pg_trgm 兜底

如果 `@@ tsquery` 召回不足（比如用户打错字“华胜机戒”），再跑一次：

```sql
SELECT ..., similarity(content, :query) AS sim
FROM agent_memory.memory_items
WHERE user_id = :uid
  AND invalidated_at IS NULL
  AND (content || ' ' || subject) % :query
ORDER BY sim DESC
LIMIT :prefilter;
```

`%` 是 pg_trgm 的相似度操作符，走 GIN trgm 索引。扩展装不上就跳过。

### 4.4 pinned block（永远注入）

```sql
SELECT id, key, subject, content, summary, category, pinned, updated_at
FROM agent_memory.memory_items
WHERE user_id = :uid
  AND invalidated_at IS NULL
  AND (pinned = TRUE OR key LIKE 'profile.%'
       OR key = ANY(:stable_keys))
ORDER BY pinned DESC, category, updated_at DESC
LIMIT 30;
```

`stable_keys = ('preferred_chart_type','preferred_output','preferred_currency','preferred_language')`。
这一段不走 FTS，也不走 retrieval gate。

---

## 5. 触发器：只做数据库擅长的事

### 5.1 `updated_at`

```sql
CREATE OR REPLACE FUNCTION agent_memory.tg_set_updated_at()
RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_mem_items_updated_at
BEFORE UPDATE ON agent_memory.memory_items
FOR EACH ROW EXECUTE FUNCTION agent_memory.tg_set_updated_at();
```

### 5.2 缓存版本号

```sql
CREATE OR REPLACE FUNCTION agent_memory.tg_bump_revision()
RETURNS trigger AS $$
DECLARE
    uid TEXT := COALESCE(NEW.user_id, OLD.user_id);
BEGIN
    INSERT INTO agent_memory.memory_meta (user_id, revision, updated_at)
    VALUES (uid, 1, now())
    ON CONFLICT (user_id) DO UPDATE
       SET revision = agent_memory.memory_meta.revision + 1,
           updated_at = now();
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_mem_items_revision
AFTER INSERT OR UPDATE OR DELETE ON agent_memory.memory_items
FOR EACH ROW EXECUTE FUNCTION agent_memory.tg_bump_revision();
```

`MemoryRetrievalMiddleware` 只需要：

```sql
SELECT revision FROM agent_memory.memory_meta WHERE user_id = :uid;
```

就能判断缓存是否过期，跨进程也生效。

### 5.3 journal 通知 + pending_count

```sql
CREATE OR REPLACE FUNCTION agent_memory.tg_journal_changed()
RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.consolidated = FALSE THEN
        INSERT INTO agent_memory.memory_meta (user_id, pending_count, updated_at)
        VALUES (NEW.user_id, 1, now())
        ON CONFLICT (user_id) DO UPDATE
           SET pending_count = agent_memory.memory_meta.pending_count + 1,
               updated_at = now();
        PERFORM pg_notify('memory_journal', NEW.user_id);

    ELSIF TG_OP = 'UPDATE' AND OLD.consolidated = FALSE
          AND NEW.consolidated = TRUE THEN
        UPDATE agent_memory.memory_meta
           SET pending_count = GREATEST(pending_count - 1, 0),
               last_consolidated_at = now(),
               updated_at = now()
         WHERE user_id = NEW.user_id;

    ELSIF TG_OP = 'DELETE' AND OLD.consolidated = FALSE THEN
        UPDATE agent_memory.memory_meta
           SET pending_count = GREATEST(pending_count - 1, 0),
               updated_at = now()
         WHERE user_id = OLD.user_id;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_mem_journal_changed
AFTER INSERT OR UPDATE OF consolidated OR DELETE ON agent_memory.memory_journal
FOR EACH ROW EXECUTE FUNCTION agent_memory.tg_journal_changed();
```

- `pg_notify` 只是“叫醒”worker；即使通知丢了，worker 每 5s 轮询也能兜底。
- `NOTIFY` payload 只放 `user_id`，不放正文。

### 5.4 历史归档（可选）

```sql
CREATE TABLE IF NOT EXISTS agent_memory.memory_item_history (
    history_id  BIGSERIAL PRIMARY KEY,
    item_id     TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    operation   TEXT NOT NULL,
    snapshot    JSONB NOT NULL,
    changed_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

```sql
CREATE OR REPLACE FUNCTION agent_memory.tg_mem_items_history()
RETURNS trigger AS $$
BEGIN
    INSERT INTO agent_memory.memory_item_history
        (item_id, user_id, operation, snapshot)
    VALUES (
        COALESCE(NEW.id, OLD.id),
        COALESCE(NEW.user_id, OLD.user_id),
        lower(TG_OP),
        to_jsonb(COALESCE(OLD, NEW))
    );
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_mem_items_history_upd
AFTER UPDATE ON agent_memory.memory_items
FOR EACH ROW EXECUTE FUNCTION agent_memory.tg_mem_items_history();

CREATE TRIGGER trg_mem_items_history_del
AFTER DELETE ON agent_memory.memory_items
FOR EACH ROW EXECUTE FUNCTION agent_memory.tg_mem_items_history();
```

注意：semantic 的旧版本本来就会 `invalidated_at` 保留，这个表主要给 procedural /
episodic 和“用户手动改错”做审计。不需要可以不做。

### 5.5 不要在触发器里做的事

- ❌ 调 jieba 生成 `search_terms`（没有扩展，PL/Python 也不采用）
- ❌ 调 LLM 做 consolidation
- ❌ 在触发器里做重试/网络请求
- ❌ 在 `AFTER INSERT` 里改同一行（会递归；`updated_at` 用 `BEFORE`）

---

## 6. Journal worker：Postgres 当队列

### 6.1 追加（轮末，O(1)）

```python
repo.append_journal(
    user_id=user_id,
    thread_id=thread_id,
    turn_index=turn_index,
    user_text=user_text,
    assistant_text=assistant_text,
    tool_notes=tool_notes,
    used_ids=used_ids,
    recalled_text=recalled_text[:6000],
)
```

`id = f"turn_{thread_id}_{turn_index}"`，`ON CONFLICT (id) DO NOTHING`，天然幂等。

### 6.2 抢占（多 worker 安全）

```sql
WITH claimed AS (
    SELECT id
    FROM agent_memory.memory_journal
    WHERE user_id = :user_id
      AND consolidated = FALSE
      AND (claimed_at IS NULL
           OR claimed_at < now() - interval '10 minutes')
    ORDER BY created_at
    FOR UPDATE SKIP LOCKED
    LIMIT :limit
)
UPDATE agent_memory.memory_journal j
SET claimed_by = :worker_id,
    claimed_at = now()
FROM claimed
WHERE j.id = claimed.id
RETURNING j.*;
```

- `SKIP LOCKED`：两个 worker 不会拿到同一行；
- `claimed_at` 超时：worker 崩溃后，10 分钟后其他 worker 可以接手；
- 不依赖进程内队列，重启不丢。

### 6.3 整合事务

```python
rows = repo.claim_journal(user_id, worker_id, limit=consolidate_every)
with repo.transaction(user_id):          # BEGIN + advisory lock
    payload = llm_consolidate(rows)      # LLM 调用放在事务外！
    repo.apply_consolidation(payload)    # 写 profile/facts/episode
    repo.mark_consolidated(user_id, [r.id for r in rows])
    repo.append_event(user_id, "consolidation", {...})
# COMMIT
```

**LLM 调用必须在事务外**，否则连接被长时间占用、锁住用户。

### 6.4 按用户串行化（跨进程）

```sql
SELECT pg_advisory_xact_lock(hashtextextended(:user_id, 0));
```

在 `transaction()` 开头调用。比 Python `RLock` 更强：多个 uvicorn / LangGraph
worker 进程写同一个用户时也串行。`hashtextextended` 返回 64 位，冲突概率可忽略。

### 6.5 worker 启动

```python
class MemoryWorker:
    _instance = None
    _lock = threading.Lock()

    @classmethod
    def ensure_started(cls, repo):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(repo)
                threading.Thread(target=cls._instance.run, daemon=True).start()
        return cls._instance

    def run(self):
        while not self._stop.is_set():
            for user_id in self.repo.users_with_pending(limit=50):
                self._consolidate_due(user_id)
            self._stop.wait(5.0)   # 轮询兜底
```

- 第一次 `MemoryJournalMiddleware.after_agent` 时惰性启动；
- `atexit` / FastAPI shutdown 调 `flush()`；
- 有 `LISTEN memory_journal` 也可以，但轮询 5s 已经够用，且更简单；
- `users_with_pending` 走 `idx_mem_journal_pending`，很便宜。

### 6.6 触发条件

```python
due = (
    pending_count >= config.consolidate_every          # 默认 6
    or (pending_count > 0
        and now - last_consolidated_at > config.idle_seconds)  # 默认 600
)
```

- 显式 `remember` 立即写，不等批量；
- 新会话第一条消息前也检查一次 due，保证“上一段会话”的记忆能先整合再检索；
- 进程收到 SIGTERM 时 flush 一次（最多等 5s）。

### 6.7 保留策略

```sql
DELETE FROM agent_memory.memory_journal
WHERE consolidated = TRUE
  AND consolidated_at < now() - interval '14 days';
```

原始对话不在 Postgres 长期滞留；需要审计的结论在 `memory_events`。

---

## 7. Repository 层：和现有 MemoryKeeper 对接

当前 `MemoryKeeper` 只依赖 `BaseStore` 的 `get/put/search/delete`。V2 引入一个更窄的
`MemoryRepository`，Postgres 和 Mongo 各实现一份：

```python
# erpflow/memory/repository.py
class MemoryRepository(Protocol):
    def get(self, user_id: str, item_id: str) -> MemoryItem | None: ...
    def list(self, user_id: str, *, type: str | None = None,
             category: str | None = None, pinned: bool | None = None,
             include_invalid: bool = False, limit: int = 500) -> list[MemoryItem]: ...
    def search(self, user_id: str, query: str, *, types: list[str],
               k: int, prefilter: int = 50) -> list[tuple[MemoryItem, float]]: ...
    def put(self, item: MemoryItem) -> None: ...
    def invalidate(self, user_id: str, item_id: str, by: str | None = None) -> bool: ...
    def delete(self, user_id: str, item_id: str) -> bool: ...
    def touch(self, user_id: str, ids: list[str]) -> None: ...
    def revision(self, user_id: str) -> int: ...
    def append_journal(self, row: JournalRow) -> None: ...
    def claim_journal(self, user_id: str, worker_id: str, limit: int) -> list[JournalRow]: ...
    def mark_consolidated(self, user_id: str, ids: list[str]) -> None: ...
    def transaction(self, user_id: str): ...   # advisory lock + BEGIN
```

- `PostgresMemoryRepository`：SQLAlchemy `text()` + `engine.begin()`；
- `StoreMemoryRepository`：包装现有 `MongoDBStore`，让旧测试和 `FakeStore` 继续跑；
- `MemoryKeeper` 构造参数从 `store: BaseStore` 改为 `repo: MemoryRepository`，
  内部逻辑（双时态、merge、forget）基本不动；
- `build.py` 里 `MemoryKeeper(self._store, ...)` 改为 `MemoryKeeper(get_memory_repo(), ...)`。

### 7.1 写入时算 `search_terms`

```python
def _to_row(self, item: MemoryItem) -> dict:
    text = " ".join(filter(None, [
        item.subject, item.summary, item.content,
        " ".join(item.tags),
    ]))
    return {
        ...,
        "search_terms": index_terms(text),
    }
```

- 任何写入（consolidation、remember、API update）都必须经过 repository；
- API 改 content 时重新算 `search_terms`；
- 如果漏了，`search_terms` 为空，该条记忆只能靠精确 id 取到——测试里要覆盖。

### 7.2 语义 upsert（事务 + 部分唯一索引）

```sql
BEGIN;
SELECT pg_advisory_xact_lock(hashtextextended(:uid, 0));

UPDATE agent_memory.memory_items
SET invalidated_at = now(),
    supersedes = :new_id,
    updated_at = now()
WHERE user_id = :uid
  AND type = 'semantic'
  AND key = :key
  AND invalidated_at IS NULL;

INSERT INTO agent_memory.memory_items (...) VALUES (...);
COMMIT;
```

- `uniq_mem_active_semantic_key` 保证并发下也不会出现两条有效同 key；
- 冲突时抛 `IntegrityError`，repository 捕获后重试一次（另一个 worker 已处理）。

### 7.3 批量 touch

不要每命中一条就 `UPDATE` 一次：

```sql
UPDATE agent_memory.memory_items
SET access_count = access_count + 1,
    last_accessed_at = now()
WHERE user_id = :uid
  AND id = ANY(:ids);
```

一次检索一条 SQL。

---

## 8. 从 MongoDB 迁移

现有数据在 `("memories", user_id, type)` 和 `("user-preferences", user_id)`。
迁移脚本：

```python
# scripts/migrate_memory_to_pg.py
for user_id, type in mongo_store.list_namespaces(prefix=("memories",)):
    for item in mongo_store.search(("memories", user_id, type)):
        row = MemoryItem.from_dict(item.value)
        row.search_terms = index_terms(...)
        pg.upsert(row, on_conflict="do_nothing")
```

- 保留 `id`、`created_at`、`invalidated_at`、`source`；
- 旧偏好投影通过 `migrate_legacy_preferences()` 生成 semantic（现有逻辑）；
- 迁移后 `MEMORY_BACKEND=postgres`，Mongo 只留 checkpoint / skills；
- 回滚开关 `MEMORY_BACKEND=mongo` 保留一个版本。

---

## 9. 配置与依赖

### 9.1 环境变量

```ini
MEMORY_BACKEND=postgres
MEMORY_DB_URL=postgresql+psycopg2://postgres:postgres123@127.0.0.1:5432/erp_agent
MEMORY_DB_SCHEMA=agent_memory
MEMORY_JIEBA_DICT=            # 可选：供应商/零件领域词典
MEMORY_CONSOLIDATE_EVERY=6
MEMORY_CONSOLIDATE_IDLE_SECONDS=600
MEMORY_JOURNAL_TTL_DAYS=14
MEMORY_INJECTION_TOKENS=600
MEMORY_MAX_FACTS=60
MEMORY_FACT_MIN_CONFIDENCE=0.6
MEMORY_RETRIEVAL_GATE=on
MEMORY_SLOT_GATE=heuristic
MEMORY_KEEP_GATE=off
MEMORY_PREFILTER=50
```

- `MEMORY_DB_URL` 默认复用 `ERP_DB_URL`，但**建议单独库**；
- 表放 `agent_memory` schema，不和 mock ERP 的 `suppliers/orders` 混；
- `MEMORY_BACKEND=mongo` 时走旧 `MongoDBStore`，便于回滚。

### 9.2 依赖

`packages/harness/pyproject.toml` 增加：

```toml
dependencies = [
    # ...
    "jieba>=0.42.1",
    "tiktoken>=0.7.0",
    "sqlalchemy>=2.0",
    "psycopg2-binary>=2.9",
]
```

> 你 venv 里已经装了 jieba/tiktoken，但没写进 pyproject；不声明的话换机器/CI 会挂。

---

## 10. 测试

### 10.1 纯单元（无 Postgres）

- `index_terms("华胜机械交期太长")` 包含 `华胜`/`华胜机械`/`交期`；
- `to_tsquery("华胜 & 交期")` 过滤掉 `&`，只留 `华胜 | 交期`；
- 空查询 → `None`；
- BM25 重排使用 `search_terms.split()`，和索引 token 一致；
- 过滤器：ops state / memory state / restates / artifact / Jaccard；
- 预算打包不超 token。

### 10.2 Postgres 集成（`pytest -m postgres`）

用一个测试 schema（如 `agent_memory_test_<pid>`），启动时跑 DDL，用例间 `TRUNCATE`。
没有 `MEMORY_TEST_DB_URL` 就 `pytest.skip`。

| 用例 | 断言 |
|---|---|
| 中文 FTS | 写“华胜机械交期太长”，搜“华胜 交期”命中 |
| 混合语言 | 写“供应商 Müller 交期 20 天”，搜“Müller”命中 |
| 不被子串误伤 | 写“carpet”，搜“car”不命中 |
| 空查询 | 搜“!!!”返回 `[]`，不返回 recent |
| 失效版本 | 旧版本 `invalidated_at` 后，FTS 查询不再命中 |
| TTL | `ttl_days=1` + `created_at` 改到 2 天前 → 不命中 |
| 部分唯一索引 | 同 key 两条 active → `IntegrityError` |
| 触发器 revision | 插入/更新后 `memory_meta.revision` +1 |
| journal 抢占 | 两连接同时 claim，得到不相交的行 |
| claim 超时 | `claimed_at` 改到 20 分钟前 → 可被重新 claim |
| 通知 | `LISTEN memory_journal` 收到 insert 的通知 |
| 事务回滚 | `apply_consolidation` 抛错 → journal 仍 pending |
| 迁移 | Mongo 里的 item 迁移后 id/timestamps 不变 |

### 10.3 回归

- 现有 `tests/test_memory_layer.py` 40+ 用例继续跑（`FakeStore` 走
  `StoreMemoryRepository` 适配器）；
- `tests/test_memory_integration.py` 改成注入 fake repo；
- 新增“下一会话能读到上一会话偏好”的端到端用例。

---

## 11. 实施顺序

1. **DDL + repository**：`memory/sql/001_init.sql`、`PostgresMemoryRepository`、
   `StoreMemoryRepository` 适配器、`ensure_schema()`。
2. **jieba tokenizer**：`memory/tokenize.py` + 单测；写入时填 `search_terms`。
3. **FTS 检索**：`search()` SQL + `rank_prefiltered()`；和旧 BM25 对比评测。
4. **journal + worker**：append/claim/mark、advisory lock、5s 轮询、SIGTERM flush。
5. **consolidation**：LLM prompt + 确定性过滤 + 事务落库。
6. **gate**：retrieval gate、heuristic slot gate、映射到 `MemoryRetrievalMiddleware`。
7. **迁移脚本 + 灰度**：`MEMORY_BACKEND=postgres|mongo`。
8. **治理**：`manage_memory` 工具 + `/api/memory` + 前端页。

---

## 12. 风险与取舍

| 风险 | 处理 |
|---|---|
| jieba 词典进程内存 | 启动加载一次；约几十 MB；可接受 |
| 供应商名未进词典 | `add_entity(subject)` + 可选 `MEMORY_JIEBA_DICT` |
| `ts_rank_cd` 不如 BM25 | 只做 50 条预筛，最终 Python BM25 重排 |
| `pg_trgm` 装不上 | 可选路径；主路径不依赖 |
| 多 worker 重复抽取 | `SKIP LOCKED` + advisory lock + key/hash/Jaccard 去重 |
| Postgres 不可用 | 记忆工具明确返回“记忆暂不可用”，不返回“没有记忆” |
| `search_terms` 漏填 | 所有写入走 repository；测试断言非空；触发器兜底 `lower(content)` |
| 中文单字查询 | 默认丢弃单汉字；需要时把实体加进 jieba 词典 |
| 迁移遗漏旧数据 | 迁移脚本幂等 + 对比计数；保留 `MEMORY_BACKEND=mongo` 回滚 |

---

## 13. 一句话总结

**SQLite FTS5 的替代不是“在 Postgres 里装一个中文 parser”，而是：
Python 用 jieba 切好词 → 存 `search_terms` → Postgres generated column 生成
`tsvector` → GIN 索引 → `ts_rank_cd` 预筛 → Python BM25 精排。
触发器只负责 `updated_at` / `revision` / `NOTIFY` / 历史，不碰分词。**

## Prompt / rule configuration

All model/subagent prompts and deterministic patterns live in
`backend/packages/harness/erpflow/prompts/` (one TOML domain per file) and are
loaded by `prompts/loader.py`. This keeps model instructions and Chinese
regexes out of Python; local overrides use `ERPFLOW_PROMPTS_DIR`. The wheel
includes the prompt tree (verified with `uv build`).
