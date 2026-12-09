# ERP Mock 数据模型

这是 `erp_mock` 的数据库设计说明。DDL 在 `schema.sql`，模拟数据在 `seed_data.sql`；SQL 文件本身不写设计说明。

## 启动与初始化

空库首次启动会自动建表并插入数据：

```bash
cd backend
uv run python -m erp_mock.main
```

手动初始化空库：

```bash
docker compose exec -T postgres psql -U postgres -d erp_agent < backend/erp_mock/schema.sql
docker compose exec -T postgres psql -U postgres -d erp_agent < backend/erp_mock/seed_data.sql
```

## 表分组

### 主数据

| 表 | 作用 | 关键字段 |
|---|---|---|
| `suppliers` | 供应商 | `supplier_code`、`name`、`tax_id`、`credit_rating`、`status` |
| `parts` | 零部件 | `part_code`、`name`、`unit`、`purchase_price`、`category`、`supplier_id` |
| `warehouses` | 仓库 | `warehouse_code`、`name`、`location`、`is_active` |
| `vehicles` | 车型 | `model_code`、`model_year`、`variant`、`engine_cc` |
| `bom` | 车型 BOM | `vehicle_id`、`part_id`、`qty_per_unit`、`effective_from`、`effective_to` |

`bom` 按 `(vehicle_id, part_id, effective_from)` 唯一，支持按日期取有效版本。

### 库存

| 表 | 作用 | 关键字段 |
|---|---|---|
| `inventory` | 零件 × 仓库库存 | `part_id`、`warehouse_id`、`on_hand`、`reserved`、`in_transit`、`safety_stock`、`reorder_point`、`bin_location` |
| `stock_movements` | 库存流水 | `part_id`、`warehouse_id`、`movement_type`、`quantity`、`ref_type`、`ref_id`、`occurred_at` |

`inventory` 按 `(part_id, warehouse_id)` 唯一。所有入库、出库、收货、退货、质检调整都写一条 `stock_movements`。

### 供应商价格与绩效

| 表 | 作用 | 关键字段 |
|---|---|---|
| `supplier_quotes` | 协议价和 RFQ 报价 | `quote_no`、`supplier_id`、`part_id`、`unit_price`、`unit`、`moq`、`lead_time_days`、`valid_from`、`valid_to`、`is_active` |
| `supplier_performance` | 供应商月度绩效 | `supplier_id`、`period`、`on_time_delivery_rate`、`quality_pass_rate`、`score` |

`supplier_quotes` 不设供应商 + 零件的唯一约束，允许同一零件存在多条报价、重叠有效期和过期但 `is_active=true` 的记录；比较价格时需要同时判断有效期和单位。

### 采购流程

| 表 | 作用 | 关键字段 |
|---|---|---|
| `purchase_requisitions` | 请购单 | `pr_number`、`requester`、`department`、`status`、`needed_by` |
| `purchase_requisition_lines` | 请购明细 | `pr_id`、`part_id`、`quantity`、`target_price` |
| `rfqs` | 询价单 | `rfq_number`、`pr_id`、`status`、`issue_date`、`due_date` |
| `rfq_lines` | 询价明细 | `rfq_id`、`part_id`、`quantity`、`awarded_quote_id` |
| `purchase_orders` | 采购订单 | `po_number`、`supplier_id`、`pr_id`、`rfq_id`、`status`、`total_amount`、`order_time` |
| `purchase_order_lines` | 采购订单明细 | `po_id`、`line_no`、`part_id`、`quantity`、`unit_price`、`received_qty` |
| `goods_receipts` | 收货单 | `receipt_number`、`po_id`、`warehouse_id`、`status`、`received_at` |
| `goods_receipt_lines` | 收货明细 | `receipt_id`、`po_line_id`、`part_id`、`received_qty`、`accepted_qty`、`rejected_qty` |
| `quality_inspections` | 质检单 | `inspection_number`、`receipt_line_id`、`inspected_qty`、`passed_qty`、`defect_qty`、`result` |
| `purchase_returns` | 退货单 | `return_number`、`po_id`、`receipt_id`、`supplier_id`、`status` |
| `purchase_return_lines` | 退货明细 | `return_id`、`part_id`、`quantity`、`inspection_id` |

订单明细按 `(po_id, line_no)` 唯一。收货明细按 `(receipt_id, po_line_id)` 唯一，支持一张订单分批收货。

## 关键关系

```
suppliers ──< parts ──< bom >── vehicles
    │              │
    │              ├──< inventory >── warehouses
    │              ├──< supplier_quotes
    │              └──< purchase_order_lines >── purchase_orders
    │                                                   │
    └──< purchase_orders                               ├──< goods_receipts
                                                        │        │
purchase_requisitions ──< purchase_order_lines          │        └──< goods_receipt_lines
        │                                               │                 │
        └──< rfqs ──< rfq_lines                         │                 └──< quality_inspections
                                                        └──< purchase_returns ──< purchase_return_lines
```

## 状态枚举

`purchase_orders.status`：

`draft`、`pending`、`approved`、`sent`、`partially_received`、`received`、`inspected`、`returned`、`closed`、`cancelled`

其他状态：

| 表 | 状态 |
|---|---|
| `purchase_requisitions.status` | draft / submitted / approved / rejected / converted |
| `rfqs.status` | draft / sent / closed / awarded / cancelled |
| `goods_receipts.status` | draft / posted / cancelled |
| `quality_inspections.result` | pass / partial / fail |
| `purchase_returns.status` | draft / shipped / closed / cancelled |

## 模拟数据规模

| 数据 | 数量 |
|---|---|
| 供应商 | 300 |
| 零部件 | 612 |
| 车型 | 30 |
| 仓库 | 3 |
| BOM 行 | 约 1400 |
| 库存行 | 1836 |
| 供应商报价 | 约 1200 |
| 请购单 / RFQ | 500 / 200 |
| 采购订单 / 明细 | 3000 / 约 10500 |
| 收货单 / 收货明细 | 约 1800 / 5400 |
| 质检单 | 约 3600 |
| 退货单 | 约 300 |
| 库存流水 | 20000 |

批量订单时间分布在 2024–2026；2025 Q2 有采购峰值。供应商名称、联系人、请购人、收货人和质检员使用中文姓名组合生成。

## 示例查询

BOM 成本：

```sql
select p.part_code, p.name, b.qty_per_unit,
       coalesce((
           select q.unit_price
           from supplier_quotes q
           where q.part_id = p.id
             and q.is_active
             and (q.unit is null or q.unit = p.unit)
             and q.valid_from <= current_date
             and (q.valid_to is null or q.valid_to >= current_date)
           order by q.unit_price
           limit 1
       ), p.purchase_price) as unit_price
from bom b
join vehicles v on v.id = b.vehicle_id
join parts p on p.id = b.part_id
where v.model_code = 'M-250A' and v.model_year = 2025
order by p.part_code;
```

报价比较：

```sql
select s.name, q.unit_price, q.unit, q.lead_time_days, q.valid_to,
       (q.valid_to < current_date) as expired,
       (q.unit is not null and q.unit <> p.unit) as unit_mismatch
from supplier_quotes q
join suppliers s on s.id = q.supplier_id
join parts p on p.id = q.part_id
where p.part_code = 'P-0104'
order by q.unit_price;
```

部分收货：

```sql
select o.po_number, p.part_code, l.quantity,
       coalesce(sum(rl.received_qty), 0) as received_qty,
       coalesce(sum(rl.accepted_qty), 0) as accepted_qty
from purchase_orders o
join purchase_order_lines l on l.po_id = o.id
join parts p on p.id = l.part_id
left join goods_receipt_lines rl on rl.po_line_id = l.id
left join goods_receipts r on r.id = rl.receipt_id and r.status = 'posted'
where o.po_number = 'PO2026-0003'
group by o.po_number, p.part_code, l.quantity;
```

多仓库存：

```sql
select w.warehouse_code, i.on_hand, i.reserved, i.in_transit, i.safety_stock
from inventory i
join warehouses w on w.id = i.warehouse_id
join parts p on p.id = i.part_id
where p.part_code = 'P-0112'
order by w.id;
```

## 接口

- `main.py`：供应商、零部件、订单、库存的基础接口，以及订单 HITL 写流程
- `api_lifecycle.py`：车型/BOM、报价、请购、RFQ、收货、质检、退货、多仓库存、库存流水

HTTP 响应保留 camelCase 字段，数据库表名和列名使用下划线命名；两者在 SQL 投影里转换。
