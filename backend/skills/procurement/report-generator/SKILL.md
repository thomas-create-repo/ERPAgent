---
name: report-generator
description: 长报告生成 - 收集数据、组织章节、导出 Markdown/HTML/PDF（仅在用户明确要求报告时使用）
scope: procurement
version: 2.0.0
---

# 报告生成技能

## 何时使用

只有当用户本轮明确要求「报告 / 汇报材料 / 分析文档 / 导出 PDF 或 Word」时才使用。
普通问答、数据查询不要自动产出报告。

判断标准：用户消息里出现明确的文档诉求词，例如
“出一份…报告”“写成文档”“导出成 PDF”“整理成汇报材料”。

## 流程

1. **定范围**：主题、时间区间、读者（管理层 / 采购员）、篇幅。
2. **取数**：委派 `sql-analyst` 拿指标与明细；需要外部行情时用 `bing_search` / `web_fetch`。
3. **组织章节**：概述 → 关键指标 → 分维度分析 → 结论 → 建议。
4. **正文写作**：交给 `report-writer` 子 Agent（多步调研 + 长文写作）；
   简单的单页汇总也可以直接调用 `generate_document`。
5. **导出**：`generate_document` 返回下载链接后，单独成行写出。

图表是可选章节：只有用户明确要图时才加，不要默认插入。

## 常见报告结构

| 报告 | 主表 | 关键指标 |
|---|---|---|
| 供应商季度评估 | suppliers / supplier_performance / supplier_quotes | 采购额、SKU 数、信用评级、准时率、质量合格率、报价价差 |
| 库存周转分析 | inventory / warehouses / parts | 分仓在库金额、预警 SKU、预留/在途、周转天数 |
| 采购成本分析 | purchase_orders / purchase_order_lines / supplier_quotes | 月度金额、均价、同比/环比、有效报价偏差 |
| 订单执行情况 | purchase_orders / goods_receipts / quality_inspections | 生命周期分布、部分收货、超期、质检不合格 |
| 车型 BOM 成本 | vehicles / bom / parts / supplier_quotes | 单车成本、关键件、缺料影响 |

## 写作要求

- 每个结论都要有数据出处（表名 + 口径）
- 金额保留 2 位小数，日期 `yyyy-MM-dd`
- 不要在正文粘贴原始 SQL 或工具日志
- 结尾给 3 条以内可执行建议
