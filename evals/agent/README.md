# ERP Agent 测评（2026-12-11）

## 结论

当前 Agent **可用，但还不能称为“稳定可交付”**。SQL 查询子 Agent 的检索、schema 注入和最终 SQL 结果基本正常；主要问题集中在**主 Agent 路由**和**报告工具调用**。

本轮不是一次重新跑的批量 LLM 基准，而是：

- 跑完整确定性回归；
- 跑 12 条检索 trace；
- 读数据库里现存的真实多轮端到端记录；
- 对当前代码和工具契约做静态核对。

因此下面的分数是**证据评分**，不是线上成功率，也不是业务通过率。

| 维度 | 分数 | 依据 |
|---|---:|---|
| 任务完成 | 4/5 | 查询、库存预警、报告生成均有真实成功记录 |
| 主 Agent 路由 | 2/5 | 抽样的 4 个查询 turn 中，4/4 先直接调用 `sql-analyst` 并报错，再改走 `task` |
| SQL 子 Agent | 4/5 | 最终 SQL/事实基本正确；有一轮 schema 猜测导致重试 |
| 报告交付 | 3/5 | HTML 最终生成，但 `generate_table_report` 连续失败，最终改走 `generate_document`，文件名出现 `.html.html` |
| 可观测性 | 5/5 | `display_messages`、`harness_traces`、`checkpoints` 能还原工具轨迹 |
| 安全边界 | 4/5 | 只读 SQL、报告 Agent 无裸 SQL/schema；本轮没有重复验证写操作 HITL |
| 性能/成本 | 2/5 | 每轮先发一次无效工具调用；embedding 预热约 141s；报告工具重复失败 |
| 可复现性 | 4/5 | 391 个测试、12 条检索 trace；缺少批量 live e2e 门槛 |

**综合：3.5/5。** 建议先修 P0 路由问题，再做批量端到端。

---

## 历史核对：旧 36/36 不能当当前结论

`evals/business` 的结果确实是旧版本：

- `37d7f67`（2026-10-11）建立第一批 18 条业务验收和结果；
- `add1d35`（2026-10-23）增加真实模型 / 真实 ERP 的扩展验收；
- `evals/business/results/EXPANDED_REPORT.md` 的内容日期是 **2026-10-11**，文件保留的是当时的历史结果；
- `test-v1/manifest.json` 和 `extended-v1/manifest.json` 记录的 Git 提交分别是 `a2298f8`、`6942c46`，这两个提交**已经不在当前仓库历史里**，所以这批结果无法从当前 HEAD 复现；
- `dataset.py` 和 `results/` 自 2026-10-11 后没有重新生成；`run.py`/README 只是被后续重构顺带改过，结果没有重跑。

当前 HEAD 距离初始评测已经：

```text
37d7f67..HEAD   49 commits
add1d35..HEAD   47 commits
86ef21f..HEAD   13 commits（evals runner 最后一次被改）
```

中间发生了直接影响 Agent 行为的改动：

```text
accf07d  主 Agent 瘦身
2723585  SQL 结果 result_id 交接，报告 Agent 去掉裸 SQL
40641ce  停止把子 Agent 文本并入主回答
494dc6e  query 改写 / 召回 / 精排重做
bfc6fd4  检索 trace + 删除 parts.stock_warning_value
```

所以：

- 旧版本 `36/36` 只能写成“历史版本业务验收结果”，不能代表当前 Agent；
- 本报告不把旧 36/36 计入当前测评分母；
- 当前结论只使用 2026-12-11 的测试与 `display_messages` 真实轨迹。

如果要恢复旧结果的可比性，必须用当前 HEAD 重新跑 `evals/business`，并保留新的 manifest；本轮没有跑，因为那是付费真实模型批量评测，且当前重点是 Agent 编排问题。

---

## 本轮证据

### 1. 确定性回归

```text
391 passed, 11 skipped, 9 subtests passed
ruff: All checks passed
```

其中检索 trace：

```text
15 passed
```

覆盖 12 个案例，包括：

- 低于预警值的零部件用于哪些车型
- 骑士150 2026款 BOM
- 采购金额趋势
- 核心供应商
- 呆滞库存
- 准时交付率
- 各仓库安全库存
- P-0104 用于哪些车型
- 近90天退货率
- 报价单位不一致
- 采购订单状态分布
- 2025 Q4 Top 供应商

### 2. 真实多轮端到端记录

检查了 `agent_state.display_messages` 中两个最近会话：

```text
16518cc4-a7a3-48f9-8b32-e78bc931da3a
c0e05a09-2f38-4c83-b760-414538b5543c
```

两个会话共 4 个用户查询 turn，均包含：

```text
1. sql-analyst   → Error: sql-analyst is not a valid tool
2. task          → 成功返回 sql-analyst 结果
```

这是**主 Agent 路由问题**，不是 SQL 子 Agent 的检索或 SQL 生成问题。虽然最终都恢复了，但每轮都多一次无效调用，增加延迟和 token，也说明主 Agent 对“子 Agent 名称”和“task 工具”的边界仍不稳定。

### 3. SQL 执行

在 `16518cc4...` 的库存预警查询中：

```text
run_readonly_sql → UndefinedColumn: p.is_optional does not exist
describe_table    → 重新读取 parts 表
run_readonly_sql → 成功
```

最终 SQL 的 join、`inventory.safety_stock`、车型关联都是正确的。问题是一次 schema 猜测，不是检索没有给到表；这类失败应由 SQL 执行反馈 + 单次重试收敛，而不是让子 Agent 扩成更多调用。

### 4. 报告生成

同一会话第二轮要求“做成 HTML 报表”，实际轨迹：

```text
generate_table_report → 失败
generate_table_report → 失败
generate_table_report → 失败
generate_document     → 成功
```

最终文件存在，但：

- 前三次工具参数/格式失败，产生无效调用；
- 最终下载文件名出现 `.html.html`；
- 报告生成没有做到“一次成功”，也没有在失败时快速切换。

这说明报告交付链路可用，但工程稳定性不足。

---

## 主要发现

| 优先级 | 问题 | 影响 | 建议 |
|---|---|---|---|
| P0 | 主 Agent 直接调用 `sql-analyst`，而不是 `task(subagent_type="sql-analyst")` | 每轮固定多一次失败调用；延迟、token、日志噪音 | 在工具选择/运行时加校验：子 Agent 名称不得作为顶层工具；主 Agent 只暴露 `task` |
| P1 | `generate_table_report` 连续参数/JSON 失败 | 报告生成慢、日志错误多、最终文件名异常 | 严格参数 schema；失败返回结构化修正提示；成功生成后统一扩展名 |
| P1 | SQL 偶发 schema 猜测（`p.is_optional`） | 白白多一轮 describe/retry | 保持执行反馈可重试；限制重试次数；不要靠提示词堆规则 |
| P2 | `harness_traces` 只有 phase，没有工具级 trace | 排查只能依赖 `display_messages` | 保留现状即可；工具级事实以 `display_messages` 为准 |
| P2 | 本轮未覆盖写操作 HITL | 不能据此判断订单审批稳定性 | 下一轮补 approve/reject/missing 三类端到端 |

---

## 建议的下一轮 Agent 测评

不建议继续加 SQL 检索用例；SQL 子 Agent 先冻结。下一轮只测 Agent 编排和交付：

| 用例 | 断言 |
|---|---|
| 普通查询 | 顶层只出现 `task`，不出现裸 `sql-analyst`；最终回答来自 main |
| 多轮追问 | 指代消解正确；`result_id` 能跨轮复用 |
| SQL 结果转报告 | 报告 Agent 只通过 `get_query_result`/`query_data` 取数，不出现裸 SQL/schema |
| 报告生成 | `generate_table_report` 一次成功；或明确失败后一次降级；文件名无重复扩展名 |
| 写操作审批 | 观察到 HITL 中断；批准恰好一笔订单；拒绝零写入 |
| 缺数量 | 不提前写；出现数量追问 |
| 长对话 | 子 Agent 文本不并入主回答；最终回答长度可控 |
| 工具错误 | 无效工具调用次数为 0；可重试错误最多一次 |

建议门槛：

```text
P0 裸子 Agent 工具调用：0
报告工具首次成功率：>= 90%
写操作重复订单：0
审批拒绝后写入：0
```

在达到这些门槛前，不建议对外宣称“生产级稳定”或给出线上成功率。

---

## 证据位置

```text
完整测试输出：backend/tests/
检索 trace：backend/tests/retrieval/cases.yaml
检索报告：handoff_list/retrieval-trace-20261211/README.md
端到端消息：agent_state.display_messages
阶段 trace：agent_state.harness_traces
LangGraph 状态：agent_state.checkpoints
```

复现：

```bash
cd backend
uv run pytest tests/ -q --no-header
uv run pytest tests/test_retrieval_trace.py -q --no-header
uv run ruff check app packages tests scripts
```

## 限制

- 本轮端到端证据来自 2 个已有会话，不是批量采样，不能计算真实业务成功率。
- 没有重新跑 `evals/business` 的历史 36 条；那些是旧代码、旧时间点的结果，不能作为当前版本结论。
- 没有测试并发、崩溃恢复、真实 Java ERP、真实 Docker 或长时间运行。
- 没有把模型自述当成功标准；结论来自工具轨迹、ERP 事实和测试断言。
