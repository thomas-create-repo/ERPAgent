---
name: supplier-analysis
description: 供应商分析 - 报价、信用、供货能力多维对比（默认输出表格与结论）
scope: procurement
version: 2.0.0
---

# 供应商分析技能

## 概述

对供应商的供货能力、信用评级、价格水平进行多维度分析和对比。

## 分析维度

1. **价格对比**：`supplier_quotes` 同零件报价差异，排除过期、非 active、单位不一致
2. **信用评级**：`suppliers.credit_rating` 与状态
3. **供货能力**：`supplier_performance` 的订单量、准时交付率、平均交期
4. **质量表现**：`supplier_performance.quality_pass_rate`、`quality_inspections.result`
5. **综合评分**：多维度加权评分，并标出重复供应商（同 `tax_id`）

## 使用方式

1. 把统计问题委派给 `sql-analyst`（不要自己写 SQL）。
2. 单点比较可调用 `supplier_quote_compare` / `supplier_performance`。
3. 默认输出：对比表 + 结论；图表或报告只在用户本轮明确要求时追加。
