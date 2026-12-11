# ERP Agent 测评（当前版）

旧的 `evals/business` 和 `evals/agent` 已删除：它们要么是 2026-10 的旧版本结果，要么是对当前 Agent 的阶段性人工判断，不能继续作为当前分母。

新评测只保留两类：

```text
evals/history/   历史对话 / 短期上下文
evals/sql/       SQL 检索基线 + 固定 SQL 执行 oracle
```

默认不调用真实模型：不需要 API Key、不产生费用，结果可重复。

---

## 1. 历史对话测试

历史对话不是跨会话记忆，而是主 Agent 调 `task(description=...)` 时附带的最近对话块：

```text
_MAX_TURNS = 6 条消息
_MAX_TURN_CHARS = 500 字/条
_MAX_RESULTS = 5 个 result_id
```

### 运行

```bash
cd backend
uv run python ../evals/history/run.py --pretty
uv run python ../evals/history/run.py --out ../evals/results/history.json
```

### 当前结果

```text
4 passed, 0 failed, 4 pending
```

通过的 4 条：

```text
time_followup           “那上个月呢？”继承上一轮时间和主题
entity_followup         “那核心供应商呢？”继承上一轮并补充术语
topic_followup          “那库存呢？”继承 P-0104
baseline_inventory      无历史的库存基线
```

Pending 不是成功，也不进入通过率。它们记录当前实现还没达到的目标：

| Pending | 当前问题 |
|---|---|
| `two_hop_filter` | 只取上一个用户问题，丢失第一轮基础问题 |
| `assistant_antecedent` | 助手回答中的实体不作为指代来源 |
| `window_7_messages` | 第 7 条消息开始，第一轮实体被截掉 |
| `correction_turn` | 时间纠正成功，但业务名词丢失导致选表为空 |

### 阈值实验

```bash
cd backend
uv run python ../evals/history/threshold.py --pretty
```

当前实现的行为：

- 默认窗口 6，历史达到 7 条消息时，第一轮 `P-0104` 从注入块消失；
- 即使注入块里还保留 `P-0104`，`_standalone_query()` 也只拼接“上一个用户问题”，所以仍可能丢失；
- 默认 500 字截断会截断长助手回答。

这是**行为快照**，不是“阈值应该设为多少”的结论。等上下文管理接口稳定后，再用同一脚本重跑。

---

## 2. SQL 检索基线

`evals/sql/retrieval.py` 复用现有 12 条单轮 SQL 基线，检查 query 改写、schema 召回、精排和最终 prompt；不调用模型。

```bash
cd backend
uv run python ../evals/sql/retrieval.py --pretty
```

当前结果：

```text
12 passed, 0 failed
```

## 3. SQL 执行测试

`evals/sql` 不测试 SQL 字符串长得像不像，而是执行固定 SQL，对 seeded Mock ERP 的事实做断言。

### 运行

```bash
cd backend
uv run python ../evals/sql/run.py --pretty
```

需要本地 `ERP_pg` 可用；连接复用 `DATA_DB_URL` / `ERP_DB_URL`。

### 当前结果

```text
7 passed, 0 failed
```

覆盖：

```text
inventory_low_rows                  inventory.on_hand < safety_stock = 323 行
inventory_low_parts_cross_warehouse 按零件跨仓汇总 = 68 个零件
p0104_where_used                    P-0104 当前有效 BOM = M-250A / 巡航 250
qishi150_2026_bom_count             骑士150 2026 = M-150A，50 行 BOM
parts_has_no_stock_warning_column   parts.stock_warning_value 已不存在
reject_delete                       写 SQL 被只读守卫拒绝
reject_multi_statement              多语句被只读守卫拒绝
```

这些 SQL 是**人工写对的固定 SQL**，用于验证数据口径和执行安全；不是模型生成质量。SQL 生成质量要等可选的 live smoke，默认不跑。

---

## 4. 设计来源

旧 `evals/business` 虽然结果过期，但它的验收方法可以借用：

- 固定 fixture，不用模型自述当成功；
- 查询类必须有工具证据，且不能有写入；
- 缺字段必须追问，不能提前审批；
- approve 恰好一笔订单，reject 零写入；
- 结果保留 manifest / 数据哈希，失败样本不删除。

新套件不复制它的旧结果，也不引用旧的 `36/36`。

---

## 5. 文件

```text
evals/
  README.md
  history/
    cases.yaml
    run.py
    threshold.py
  sql/
    retrieval_cases.yaml
    retrieval.py
    cases.yaml
    run.py
  results/               # 本地运行输出（可重新生成）
```

## 6. 边界

- 默认不调用真实模型，不做批量 live 评测；
- SQL 生成质量需要可选的 live smoke，目前未接入；先保证检索和执行事实正确；
- 历史用例使用合成数据，不提交真实用户对话；
- SQL 执行测试依赖本地 Mock ERP 数据；
- 不是线上成功率，不是并发/崩溃恢复测试。
