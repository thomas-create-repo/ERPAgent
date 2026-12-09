---
name: inventory-optimizer
description: 库存优化 - 安全库存计算和补货建议
scope: procurement
version: 1.0.0
---

# 库存优化技能

## 概述
基于历史消耗数据和供应商交货周期，计算最优安全库存和补货点。

## 核心功能
1. **安全库存计算**: 基于需求波动和补货周期
2. **补货点预警**: 当库存低于再订购点时触发建议
3. **ABC分类**: 按价值/消耗量对零部件分类管理
4. **呆滞料识别**: 识别长期未消耗的库存项

## 使用方式

库存是「零件 × 仓库」粒度，分析时先明确口径：

- 单仓预警：`inventory.on_hand < inventory.safety_stock`，按 `warehouse_id` 分组
- 零件总库存：按 `part_id` 汇总 `on_hand`、`reserved`、`in_transit`
- 补货建议：`reorder_point`、`safety_stock`、供应商 `lead_time_days` 和未结采购单
- 消耗趋势：`stock_movements` 的 `outbound/receipt/return`，或 `purchase_order_lines` 的历史采购
- 呆滞料：长期无 `outbound` 流水且有在库的零件

数据查询委派给 `sql-analyst`；单点预警可调用 `inventory_warning` / `inventory_by_warehouse`。
