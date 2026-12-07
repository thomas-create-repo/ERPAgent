# 记忆系统设计 V2（参考 waku-agent 后修订）

> 本文替换上一版 `MEMORY_DESIGN` 草案。上一版的主要问题不是“功能不够多”，而是
> 少了记忆系统里最关键的三个东西：**写入门控、读取门控、可恢复的写入日志**。
> 参考项目：`/mnt/d/Desktop/WorkSpace/github_repo/waku-agent`（本地优先个人 Agent，
> 记忆是它的核心卖点）。
>
> 具体技术实现（Postgres 表结构、jieba 分词、FTS、触发器、worker、迁移）见
> [`MEMORY_TECH_STACK.md`](./MEMORY_TECH_STACK.md)。
>
> 实现状态（2026-11-27）：M0–M4 已落地——Postgres schema / jieba / journal /
> worker / consolidation / filters / retrieval gate / 预算注入 / manage_memory /
> `/api/memory` / 前端记忆面板 / `evals/memory` 离线回归 / 整合事件面板 /
> 真实模型质量评估（36 用例，3 轮 36/36）与 worker 端到端。待做：更大真实语料集、多 worker
> 压测、生产认证（当前 user_id 仍由调用方传入）。

---

## 1. 上一版方案的问题

| 问题 | 上一版做法 | 后果 |
|---|---|---|
| 写入调度不可靠 | 进程内 debounce 队列 | 进程重启/崩溃，队列里的会话直接丢失 |
| 触发时机不对 | 按时间（30s） | 3 轮就抽一次，上下文太少；抽出来的事实噪声大 |
| 没有“值不值得记”的判断 | LLM 抽什么就存什么 | 助手自己的报错、余额、token 数、“记忆里没有 X”都会进库 |
| 没有“值不值得注入”的判断 | 固定注入画像 + top-k | 简单问题也塞一堆历史，偏置回答 |
| 没有“刚读过别再存”的回路 | 靠 key/hash 去重 | LLM 换个说法就重复入库 |
| 情节摘要会漂移 | 每线程滚动覆盖 | 长会话只剩最后一版摘要，历史丢了 |
| 程序记忆藏起来 | 只在 COLD，靠模型主动调工具 | 用户教过的经验永远不会自动生效 |
| 工具输出进摘要 | 原始消息直接喂给抽取 | 几 KB 的 JSON 污染记忆和 token |
| 失败等于没找到 | Store 异常 → `[]` → “没有相关记忆” | 静默说谎，用户以为系统没记过 |

---

## 2. 从 waku-agent 拿过来的六个核心想法

1. **持久化 journal（未整合日志）**：每一轮先写一条 `consolidated=false` 的记录；
   抽取成功后才标记。失败就留在那里，下一轮继续处理。不是内存队列。
2. **攒够 N 轮再整合**：`consolidate_every=6` 个 exchange，批量给 LLM 足够上下文；
   显式 `remember` 仍然立即写入，不受批量影响。
3. **写入门控（deterministic filters）**：LLM 提案之后，还要过一遍规则：
   - `is_ops_state`：助手/工具的运行状态（报错、超时、HTTP 码、token、沙箱路径）
   - `is_memory_state`：“记忆里没有 / 没查到 / 未记录”
   - `restates(recalled)`：本轮刚读出来的内容，不再存一遍
   - `is_artifact_duplicate`：报告/图表里已有的结论，不在 facts 里重复
   - 只记用户说的，或工具确认过的；助手自己给的建议不算用户事实
4. **读取门控（retrieval gate）**：先用小模型判断“这条消息需不需要查记忆”，
   顺便给出检索 query；失败 fail-open。寒暄、通用知识、纯实时 ERP 查询不查。
5. **注入前再选一次（slot gate）**：检索到的候选，按“少了这条，回答会差多少”
   再筛一遍；默认先用确定性分数（BM25 + 置信度 + 新鲜度），LLM 版本可选。
6. **记忆可治理**：`manage_memory` 工具支持 search/update/delete；每条记忆带
   `subject / source / confidence / used_count`；前端/API 能看、能改、能删。

waku 还有几个细节值得直接抄：

- 工具输出压缩成 `[tools used: name(args) -> output[:300]]`，不进摘要；
- 情节是“一句话 + 日期”，不是 goal/outcome 拼接；
- 检索空结果必须区分“没有匹配”和“后端失败”；
- 所有门控、整合、发送失败都 fail-open，绝不影响主对话；
- 会话结束/空闲要 flush，不能等用户攒够 6 轮才记。

不照抄的：单用户 SQLite、同步 gate 卡在响应路径、外部 Jev 评分服务、
全局 `SOUL.md` 人格文件、每事实一个 md 文件当事实源。

---

## 3. 端到端流水线

```
                         ┌─────────────────────────── 读路径（每轮） ───────────────────────────┐
user message ──────────► │ pinned block（画像 + 稳定偏好，永远注入，~250 token）                 │
                         │        │                                                             │
                         │        ├─► retrieval gate（小模型）──skip──► 不检索                   │
                         │        │        │retrieve + query                                    │
                         │        │        ▼                                                     │
                         │        │  BM25: facts / episodes / rules                              │
                         │        │        │                                                     │
                         │        │        ▼                                                     │
                         │        │  slot gate（可选）→ 预算打包 → 注入                          │
                         │        └──────────────────────────────► used_ids ─────────┐           │
                         └───────────────────────────────────────────────────────────┼───────────┘
                                                                                     │
                         ┌─────────────────────────── 写路径（轮末） ────────────────┼───────────┐
agent turn done ───────► │ journal.append(turn, tool_notes, used_ids, consolidated=false)        │
                         │        │                                                             │
                         │        ├─ pending < N 且未空闲 ──► 等下一轮                            │
                         │        │                                                             │
                         │        └─ pending >= N 或空闲 ──► consolidation worker（后台线程）      │
                         │                    │                                                  │
                         │                    ▼                                                  │
                         │          LLM distill: profile / facts / episode / remove              │
                         │                    │                                                  │
                         │                    ▼                                                  │
                         │          deterministic filters（ops/memory-state/restates/artifact）  │
                         │                    │                                                  │
                         │                    ▼                                                  │
                         │          dedupe（key/hash/Jaccard） → MemoryKeeper 双时态落库         │
                         │                    │                                                  │
                         │                    └─ 成功才 mark consolidated；失败留待下次           │
                         └───────────────────────────────────────────────────────────────────────┘
```

---

## 4. 数据结构

### 4.1 Journal（新增，持久化 outbox）

命名空间：`("memories", user_id, "journal")`

```jsonc
{
  "id": "turn_<thread_id>_<turn_index>",
  "user_id": "u1",
  "thread_id": "t1",
  "turn_index": 7,
  "user_text": "以后报价统一含税，图表都用柱状图",
  "assistant_text": "好的，已记录。",
  "tool_notes": "[tools used: supplier_query({'name':'华胜'}) -> ...]",
  "used_ids": ["sem_abc", "ep_t1_3"],   // 本轮注入了哪些记忆
  "consolidated": false,
  "claimed_by": null,                    // 多 worker 尽力避免重复
  "claimed_at": null,
  "created_at": "2026-11-26T21:00:00"
}
```

- 只存 human + final assistant + 压缩后的工具 note；不存原始 tool JSON。
- `consolidated=true` 的行保留 `MEMORY_JOURNAL_TTL_DAYS`（默认 14 天）后清理，
  避免原始对话长期滞留。

### 4.2 Semantic fact（沿用 MemoryItem，补字段）

```jsonc
{
  "type": "semantic",
  "key": "fact:8f3a...",              // 归一化内容 hash，或业务冲突键
  "subject": "华胜机械",               // 新增：谁/什么
  "category": "supplier",             // 新增：preference|knowledge|context|behavior|goal|supplier|part|price|policy
  "content": "华胜机械近两次交期都超过 20 天。",
  "confidence": 0.8,
  "pinned": false,
  "source": {"thread_id": "t1", "turn_id": "..."},
  "evidence": "华胜那边太慢了",
  "valid_from": "...", "invalidated_at": null, "supersedes": null
}
```

### 4.3 Profile（画像，pinned）

| key | 内容 |
|---|---|
| `profile.role` | 角色、公司、采购权限/审批额度 |
| `profile.business_context` | 主营品类、常用供应商、计量单位、币种、税价口径 |
| `profile.working_style` | 输出格式、图表、语言、汇报习惯 |
| `profile.top_of_mind` | 当前重点（进行中的采购计划、关注品类） |

每段一条 semantic，`pinned=true`，双时态保留历史。

### 4.4 Episode（每批一条，不滚动）

```jsonc
{
  "type": "episodic",
  "id": "ep_<thread_id>_<batch_no>",
  "content": "2026-11-26：对比了三家供应商报价，华胜单价最低但交期最长。",
  "source": {"thread_id": "t1", "task_type": "analysis", "tools": ["supplier_query"]},
  "ttl_days": 90
}
```

一句话 + 日期；不再把 goal/outcome 拼成一段，也不再覆盖旧摘要。

### 4.5 Procedural rule

```jsonc
{
  "type": "procedural",
  "key": "rule:compare-units",
  "content": "比价前先统一计量单位，再比较单价。",
  "tags": ["比价", "单位"],
  "confidence": 0.9
}
```

按消息 token 重叠匹配，命中 top 2 注入“相关经验”；
用户教的完整流程仍然走现有 Skills 系统，不塞进 procedural。

---

## 5. 写路径

### 5.1 轮末：只写 journal（O(1)，无 LLM）

`MemoryJournalMiddleware.after_agent`：

1. 过滤消息：只留 human + 无 `tool_calls` 的最终 AI；剥掉 `<uploaded_files>`。
2. 工具调用压成 `tool_note`（name + args[:120] + output[:300]）。
3. `journal.append(...)`，`consolidated=false`。
4. `maybe_consolidate(user_id)`：
   - `pending >= MEMORY_CONSOLIDATE_EVERY` → 提交后台任务；
   - 或 `pending > 0 且 idle > MEMORY_CONSOLIDATE_IDLE_SECONDS` → 提交；
   - 任务已在跑则跳过（按 user 的锁）。

**为什么不是内存队列**：journal 落在 Store 里，进程崩了下一轮还能捡起来；
`consolidated` 标记就是“至少一次”语义。

### 5.2 后台 consolidation

输入：

```
N 条未整合 journal
+ 当前 profile（4 段）
+ 当前有效 facts（最多 20 条，按 confidence）
+ 本轮 used_ids 对应的记忆正文（用于 restates）
```

LLM prompt 要点（改编自 waku `SUMMARIZER_PROMPT`）：

- 只抽“一个月后还有用”的事实：用户/公司/供应商/零部件/决策/偏好；
- 只以用户说的话为准；工具结果只能作为“已确认”的证据；
- 不抽助手运行状态、工具报错、余额/额度、token 数、沙箱路径、上传事件；
- 不抽“记忆里没有/没查到”；
- 不重复本轮已经读出来的内容；
- 报告/图表里的结论只留一句结论，不复制明细；
- 输出 profile / facts / episode / factsToRemove / noUpdate。

输出 schema：

```json
{
  "profile": {
    "role": {"summary": "...", "shouldUpdate": true},
    "business_context": {"summary": "...", "shouldUpdate": false},
    "working_style": {"summary": "...", "shouldUpdate": true},
    "top_of_mind": {"summary": "...", "shouldUpdate": true}
  },
  "facts": [
    {"subject": "华胜机械", "content": "...", "category": "supplier", "confidence": 0.8, "ttl_days": 180}
  ],
  "episode": "2026-11-26：对比三家供应商报价，华胜单价最低但交期最长。",
  "factsToRemove": ["sem_abc123"],
  "noUpdate": false
}
```

### 5.3 确定性过滤（LLM 之后再砍一遍）

| 过滤器 | 命中示例 | 动作 |
|---|---|---|
| `is_ops_state` | “沙箱启动失败”“MCP timeout”“HTTP 500”“用了 1234 tokens”“/mnt/user-data” | 丢弃 |
| `is_memory_state` | “记忆中没有华胜的地址”“未查到相关记录” | 丢弃 |
| `restates(recalled)` | 本轮刚注入“华胜交期 20 天”，又抽一条同样的 | 丢弃 |
| `is_artifact_duplicate` | 本轮生成的《华胜分析报告》里已有该结论 | 丢弃 |
| `is_transient` | “当前库存 120 件”“这次先查一下” | 丢弃（实时数据进 artifact，不进记忆） |
| `source != user/tool-confirmed` | “我建议以后用饼图”（助手说的） | 丢弃 |
| `near_duplicate` | 与现有 fact 的 token Jaccard ≥ 0.85 | 合并/touch，不新增 |
| `confidence < 0.6` | 模型自己都不确定 | 丢弃 |

可选 `keep gate`：小模型回答“未来回答会不会用到这条？”，默认 **off**，
先跑确定性规则；等有数据再开。

### 5.4 落库

统一走新增的 `MemoryKeeper.apply_consolidation(payload, recalled_text, source)`：

- profile 段 → `upsert_semantic("profile.*", ..., pinned=True)`
- facts → `upsert_semantic("fact:<hash>", subject=..., category=...)`
- `factsToRemove` → `invalidate_by_id(id)`（不硬删，保留审计）
- episode → `archive_episode(batch_id, content, ...)`（每批一条）
- 超过 `max_facts` → 非 pinned 按 `confidence*0.5 + recency*0.3 + access*0.2` 淘汰

成功后再 `journal.mark_consolidated(ids)`；任一步失败都不标记，下一轮重试。

### 5.5 显式写入

- `remember` 工具：立即写入，`pinned=true`，`confidence=0.9`，并写一条 journal
  （`consolidated=true`，只作审计）。
- 新增 `manage_memory` 工具：search（带 id）/ update / delete；
  模型在用户说“记错了/忘掉这个”时使用。
- `read_memory` 保留，作为深度检索逃生通道。

---

## 6. 读路径

### 6.1 永远注入：pinned block（~250 token）

```
## 用户画像
- 角色：码士集团采购负责人，审批额度 10 万
- 业务：摩托车零部件，常用供应商 12 家，报价默认含税
## Prompt / 规则配置

所有模型提示词、子 Agent 提示词和确定性规则集中放在独立目录，按领域拆分：

```
backend/packages/harness/erpflow/prompts/
├── agent/
│   ├── main.toml              # 主 Agent system prompt
│   ├── tooling.toml           # 工具/委派手册（原 AGENTS.md，不再走 deepagents memory）
│   └── memory_usage.toml      # 记忆使用规范
├── memory/
│   ├── gate.toml              # 检索门控
│   ├── consolidation.toml     # 批量整合 + artifact 正则
│   ├── llm_extract.toml       # 可选 LLM 偏好抽取
│   ├── filters.toml           # 写入门控正则 + profile noise words
│   └── extractor.toml         # 关键词表、偏好触发词、供应商解析
├── middleware/
│   └── order_intake.toml      # 订单意图分类
└── subagents/
    ├── sql-analyst.toml
    ├── procurement-order.toml
    ├── output_contract.toml
    └── delegation.toml
```

Python 侧通过 `prompts/loader.py` 读取，只负责编译和应用，不再内嵌提示词/
规则。需要本地覆盖时设置 `ERPFLOW_PROMPTS_DIR=/path/to/prompts/`，在进程启动
前生效；修改默认文件后重启进程即可。每个 TOML 文件只承载一个领域，避免把
所有提示词耦合在一个大文件里。

## 偏好与常驻规则
- 图表：柱状图；输出：Markdown；币种：CNY；语言：中文
- 比价前先统一计量单位
```

只放 `profile.*` + 稳定偏好 + 用户显式“以后都…”的规则。无门控、无检索。

### 6.2 门控检索：facts / episodes / rules

`RetrievalGate`（小模型，1.5s 超时，失败 fail-open）：

```
判断回答这条消息是否需要跨会话记忆。
需要：提到“上次/之前/那家/沿用/还是按…/之前那单/我说过”，
     或问题依赖用户画像、历史决策、老供应商/老零件。
不需要：寒暄、通用知识、当前会话已足够、只查实时 ERP 数据且不涉及历史。
输出 {"retrieve": bool, "query": "...", "reason": "..."}
```

- `retrieve=false` → 只注入 pinned block。
- `retrieve=true` → BM25 检索 semantic（非 pinned）/ episodic / procedural，各 top-k。
- `slot gate` 默认用确定性分数（BM25 ≥ 阈值 + confidence + recency），
  LLM 版本作为可选开关；失败保留全部（fail-open）。
- 预算打包：profile 40% / rules 15% / retrieved 45%；
  单条截断 160 字；总预算 `MEMORY_INJECTION_TOKENS=600`。

### 6.3 注入格式（带日期和 id）

```
## 相关记忆（可能过时；与用户当前说法冲突时以当前说法为准）
- [2026-10-12][supplier] 华胜机械近两次交期都超过 20 天。（id: sem_abc）
- [2026-11-20][episode] 对比三家供应商报价，华胜单价最低但交期最长。（id: ep_t1_3）
## 相关经验
- 比价前先统一计量单位。（id: rule_compare_units）
```

- 带 id：模型可以引用，也可以调 `manage_memory` 修正。
- 带日期：模型知道信息新鲜度，不会把 3 个月前的报价当现在。
- 记录 `used_ids` 到本轮 journal，供 restates 和 UI 的“本轮读取了哪些记忆”。

### 6.4 缓存

`MemoryRetrievalMiddleware` 现在每个 model call 都扫 Store；V2 在同一次 run 内按
`(thread_id, last_human_hash, keeper.revision)` 缓存注入结果；keeper 每次写入
`revision += 1`，TTL 30s 兜底多进程。

---

## 7. 失败与一致性

| 场景 | 行为 |
|---|---|
| Store 读失败 | 注入空 block，日志 warning；**不要**告诉模型“没有记忆”，而是“记忆暂不可用” |
| Store 写失败 | journal 保留 pending，下一次重试 |
| LLM 抽取失败/超时 | 不标记 consolidated，下一轮重试；本轮对话不受影响 |
| gate 失败 | fail-open：需要检索的照常检索 |
| slot gate 失败 | fail-open：候选全部保留 |
| journal 行积压 | `max_pending` 上限，超出丢最旧并打点 |
| 多 worker | journal 的 `claimed_by` 尽力去重；重复抽取由 key/hash/Jaccard 吸收；文档标注 limitation |

---

## 8. 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `MEMORY_V2` | `off` | 总开关（灰度） |
| `MEMORY_CONSOLIDATE_EVERY` | `6` | 每 N 个 exchange 整合一次 |
| `MEMORY_CONSOLIDATE_IDLE_SECONDS` | `600` | 空闲多久后 flush 未整合日志 |
| `MEMORY_JOURNAL_TTL_DAYS` | `14` | 已整合 journal 的保留天数 |
| `MEMORY_SMALL_MODEL` | 空=非思考模型 | gate/consolidation 用的快模型 |
| `MEMORY_RETRIEVAL_GATE` | `on` | 读取门控；`off` 则每轮都检索 |
| `MEMORY_SLOT_GATE` | `heuristic` | `off / heuristic / llm` |
| `MEMORY_KEEP_GATE` | `off` | 写入门控；开启后多一次小模型调用 |
| `MEMORY_INJECTION_TOKENS` | `600` | 注入硬预算 |
| `MEMORY_MAX_FACTS` | `60` | 非 pinned 事实上限 |
| `MEMORY_FACT_MIN_CONFIDENCE` | `0.6` | 低于此值不落库 |
| `MEMORY_TOOL_NOTE_CHARS` | `600` | 工具 note 总长度 |

---

## 9. 文件改动

**新增**

```
memory/journal.py          journal 读写、pending、claim、mark、TTL 清理
memory/gates.py            retrieval / slot / keep 三类门控（fail-open）
memory/consolidation.py    LLM prompt + JSON 解析 + 确定性过滤 + 落库
memory/filters.py          ops/memory state、restates、artifact、Jaccard
memory/injection.py        pinned block、token 估算、预算打包
middlewares/memory_journal.py      after_agent: 过滤 + 压缩 + journal.append
middlewares/memory_retrieval.py    wrap_model_call: pinned + gate + retrieve + 注入
tools/manage_memory.py     search / update / delete（可并入 memory_tools.py）
app/gateway/routers/memory.py      M3：记忆查看/编辑/删除/导出
tests/test_memory_v2.py
```

**修改**

```
memory/types.py            +subject +category +pinned +used_count
memory/keeper.py           +journal? 否；+apply_consolidation +invalidate_by_id
                           +revision +build_pinned_block +retrieve 批量 touch
memory/extractor.py        规则抽取保留为回退；+tool_note；+filter_messages
memory/config.py           上表配置
prompts/agent/*.toml       主 Agent 系统提示 + 记忆使用规范（注入格式、manage_memory）
middlewares/warm_memory.py 改用 injection 模块 + run 级缓存（或由 memory_retrieval 取代）
agent/build.py             中间件替换；删除 ContextInjectionMiddleware
docs/ARCHITECTURE.md       更新时间线和中间件表
```

**删除**

```
middlewares/context_injection.py
middlewares/memory_update.py
middlewares/memory_consolidation.py
agent/build.py::precompute_agent_context（连同 agent/__init__ 导出）
```

**保留但收窄**

```
tools/memory_tools.py::read_memory   → 深度检索
tools/memory_tools.py::remember      → 显式写入（立即、pinned）
```

---

## 10. 里程碑与验收

### M0 — 清理 + journal（无 LLM）

- 删死代码；`MemoryJournalMiddleware` 每轮写一条 journal；工具输出压缩。
- 验收：任意一轮后 journal 有记录；重启进程后 pending 仍在；对话延迟无变化。

### M1 — consolidation v2

- 每 N 轮/空闲触发；LLM 抽取 + 过滤器 + 去重 + 双时态落库；失败可重试。
- 验收：
  - 说“以后报价统一含税”两轮后，profile/偏好里有；
  - 工具报错、token 数、“记忆里没有”不入库；
  - 同一事实换个说法不重复；
  - LLM 失败后 journal 仍 pending，下一轮补上；
  - 现有 40+ 记忆测试全绿。

### M2 — 读路径 v2

- pinned block + retrieval gate + 预算注入 + used_ids。
- 验收：
  - “今天几号”不检索；“上次那家供应商交期怎么样”检索；
  - 注入 token ≤ 600；“没有记忆”和“Store 失败”文案不同；
  - 同一次 run 内多次 model call 不重复扫 Store。

### M3 — 治理

- `manage_memory` 工具 + `/api/memory` + 前端记忆页 + 导出。
- 验收：用户能让 Agent 找到并改/删一条记忆；页面能看到来源、置信度、最后使用时间。

---

## 11. 需要拍板的三个决策

1. **retrieval gate 默认开吗？** 建议开（1.5s 超时，fail-open），
   或与现有 `OrderIntakeMiddleware` 的 router 合并成一次小模型调用。
2. **批量大小**：`every=6` / 空闲 10 分钟 flush，是否合适？
3. **keep gate 默认关吗？** 建议先关，跑确定性过滤；有数据后再开。

---

## 12. 与原 V1 方案的差异（一句话版）

V1 是“把记忆写得更全”；V2 是“**先决定该不该读、该不该写，再决定写什么**”。
新增的 journal、两个 gate 和 deterministic filters，才是让记忆从“残次品”变成
“可信”的部分。