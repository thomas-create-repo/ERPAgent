---
name: bom-shortage-analysis
description: BOM 缺料分析 - 按车型产量算缺料与成本影响
scope: procurement
version: 1.0.0
---

# BOM 缺料分析

## 何时使用

用户问“某车型生产 N 台缺什么料”“单车成本多少”“某个零件缺货影响哪些车型”
“关键件单源风险”时使用。

## 输入

- 车型：`model_code`、`model_year`、`variant`
- 计划产量 `build_qty`
- 查询时点 `as_of`（默认今天）

## 流程

1. **定位车型**：`vehicle_page(query=...)` 或 `sql-analyst` 查 `vehicles`。
2. **展开 BOM**：`model_bom_get(vehicle_id, as_of)`，或 SQL 查 `bom`：
   - `effective_from <= as_of`
   - `effective_to is null or effective_to >= as_of`
3. **计算需求**：`required_qty = qty_per_unit * build_qty`，按零件汇总。
4. **计算可用**：`available = sum(inventory.on_hand + inventory.in_transit)`，跨仓汇总；需要分仓时用 `inventory_by_warehouse`。
5. **计算缺口**：`shortage = greatest(0, required_qty - available)`。
6. **成本影响**：`shortage * 有效最低报价`；没有有效报价时退回 `parts.purchase_price`。
7. **单源识别**：有效报价供应商数 = 1 的零件单独列出。
8. **反查影响**：用 `/api/parts/{id}/where-used` 或 `bom` 查该零件还用于哪些车型。

## 口径与陷阱

- 报价必须 `is_active=true`、`valid_to >= as_of`、`unit = parts.unit`；过期仍 active、单位不一致不能直接乘。
- BOM 有版本：不要漏掉 `effective_from/effective_to`，否则会把旧版本和新版本叠加。
- 选装件 `is_optional=true` 默认不计入，除非用户明确要求。
- 库存有预留和在途：缺口口径要说清是“在库”还是“在库+在途”。
- 重复供应商（同 `tax_id`）不能算成两个供应来源。
- 需求低于安全库存时，补货建议还要考虑 `reorder_point` 和供应商 `lead_time_days`。

## 输出

1. 单车 BOM 成本 + 关键件清单
2. 缺料表：零件、单车用量、需求、可用、缺口、缺口成本
3. 单源/过期报价/单位不一致风险
4. 2–3 条可执行建议（补货、替代件、拆单采购）

默认输出表格 + 结论；用户明确要图时再让主 Agent 画图。
