"""采购生命周期 MCP 工具：请购、RFQ、报价、收货、质检、退货、多仓库存。

这些工具只给 procurement-lifecycle 子 Agent 使用，不注册到主 Agent。
基础 ERP 工具仍在 suppliers/parts/order/inventory_tools.py。
"""
from __future__ import annotations

import json

from fastmcp import FastMCP

from ..client import erp_client


def _dump(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False, indent=2)


def _parse_lines(lines: str) -> tuple[list | None, str | None]:
    try:
        data = json.loads(lines) if isinstance(lines, str) else lines
    except json.JSONDecodeError as e:
        return None, f"JSON解析失败: {e}"
    if not isinstance(data, list) or not data:
        return None, "lines 必须是非空 JSON 数组"
    return data, None


def register_lifecycle_tools(mcp: FastMCP):
    """注册采购生命周期工具。"""

    # ================= 车型 / BOM =================
    @mcp.tool()
    async def vehicle_page(
        current: int = 1, size: int = 10, query: str = None, status: int = None
    ) -> str:
        """分页查询摩托车车型。query 可按车型编码或名称模糊匹配。"""
        result = await erp_client.get(
            "/api/vehicles/page",
            params={"current": current, "size": size, "query": query, "status": status},
        )
        return _dump(result)

    @mcp.tool()
    async def model_bom_get(vehicle_id: int, as_of: str = None) -> str:
        """获取车型 BOM：零件、单车用量、有效最低报价、跨仓在库/在途和单车成本。

        Args:
            vehicle_id: 车型 ID（先用 vehicle_page 按车型编码查）
            as_of: 查询时点 yyyy-MM-dd，默认 2026-12-31
        """
        result = await erp_client.get(
            f"/api/vehicles/{vehicle_id}/bom", params={"asOf": as_of}
        )
        return _dump(result)

    # ================= 报价 / 绩效 =================
    @mcp.tool()
    async def supplier_quote_compare(part_id: int, as_of: str = None) -> str:
        """比较某零件的供应商报价：最低/最高价、价差、过期仍 active、单位不一致。"""
        result = await erp_client.get(
            "/api/supplier-quotes/compare",
            params={"partId": part_id, "asOf": as_of},
        )
        return _dump(result)

    @mcp.tool()
    async def supplier_quote_page(
        part_id: int = None,
        supplier_id: int = None,
        active_only: bool = False,
        current: int = 1,
        size: int = 10,
    ) -> str:
        """分页查询供应商报价。"""
        result = await erp_client.get(
            "/api/supplier-quotes/page",
            params={
                "partId": part_id,
                "supplierId": supplier_id,
                "activeOnly": active_only,
                "current": current,
                "size": size,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def supplier_performance(supplier_id: int, months: int = 12) -> str:
        """查询供应商月度绩效：准时率、质量合格率、平均交期、价差、评分。"""
        result = await erp_client.get(
            f"/api/suppliers/{supplier_id}/performance", params={"months": months}
        )
        return _dump(result)

    # ================= 请购 =================
    @mcp.tool()
    async def requisition_page(
        current: int = 1, size: int = 10, status: str = None, department: str = None
    ) -> str:
        """分页查询采购请购单。"""
        result = await erp_client.get(
            "/api/requisitions/page",
            params={
                "current": current,
                "size": size,
                "status": status,
                "department": department,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def requisition_get(pr_id: int) -> str:
        """获取请购单详情（含明细）。"""
        result = await erp_client.get(f"/api/requisitions/get/{pr_id}")
        return _dump(result)

    @mcp.tool()
    async def requisition_create(
        pr_number: str,
        lines: str,
        requester: str = None,
        department: str = None,
        needed_by: str = None,
        remark: str = None,
    ) -> str:
        """创建采购请购单。

        Args:
            pr_number: 请购单号，例如 PR-2026-0001
            lines: 明细 JSON 数组字符串，元素含 partId、quantity、targetPrice、neededBy
            requester: 请购人
            department: 部门
            needed_by: 需求日期 yyyy-MM-dd
            remark: 备注
        """
        parsed, error = _parse_lines(lines)
        if error:
            return _dump({"code": 400, "message": error, "data": None})
        result = await erp_client.post(
            "/api/requisitions/create",
            json_data={
                "prNumber": pr_number,
                "lines": parsed,
                "requester": requester,
                "department": department,
                "neededBy": needed_by,
                "remark": remark,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def requisition_update_status(pr_id: int, status: str) -> str:
        """推进请购单状态：submitted / approved / rejected / converted。"""
        result = await erp_client.patch(
            f"/api/requisitions/{pr_id}/status", params={"status": status}
        )
        return _dump(result)

    # ================= RFQ =================
    @mcp.tool()
    async def rfq_page(current: int = 1, size: int = 10, status: str = None) -> str:
        """分页查询 RFQ。"""
        result = await erp_client.get(
            "/api/rfqs/page",
            params={"current": current, "size": size, "status": status},
        )
        return _dump(result)

    @mcp.tool()
    async def rfq_get(rfq_id: int) -> str:
        """获取 RFQ 详情（含明细和授标报价）。"""
        result = await erp_client.get(f"/api/rfqs/get/{rfq_id}")
        return _dump(result)

    @mcp.tool()
    async def rfq_create(
        rfq_number: str,
        lines: str,
        pr_id: int = None,
        title: str = None,
        issue_date: str = None,
        due_date: str = None,
        remark: str = None,
    ) -> str:
        """创建 RFQ。

        Args:
            rfq_number: RFQ 编号，例如 RFQ-2026-0001
            lines: 明细 JSON 数组字符串，元素含 partId、quantity、targetPrice
            pr_id: 关联请购单 ID
            title: 标题
            issue_date / due_date: 发出/截止日期 yyyy-MM-dd
            remark: 备注
        """
        parsed, error = _parse_lines(lines)
        if error:
            return _dump({"code": 400, "message": error, "data": None})
        result = await erp_client.post(
            "/api/rfqs/create",
            json_data={
                "rfqNumber": rfq_number,
                "lines": parsed,
                "prId": pr_id,
                "title": title,
                "issueDate": issue_date,
                "dueDate": due_date,
                "remark": remark,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def rfq_record_quote(
        rfq_id: int,
        supplier_id: int,
        part_id: int,
        unit_price: float,
        lead_time_days: int = None,
        valid_to: str = None,
        quote_no: str = None,
    ) -> str:
        """把供应商报价登记到 RFQ。"""
        result = await erp_client.post(
            f"/api/rfqs/{rfq_id}/quotes",
            json_data={
                "supplierId": supplier_id,
                "partId": part_id,
                "unitPrice": unit_price,
                "leadTimeDays": lead_time_days,
                "validTo": valid_to,
                "quoteNo": quote_no,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def rfq_award(rfq_id: int, part_id: int, quote_id: int) -> str:
        """给 RFQ 的某个零件授标。"""
        result = await erp_client.post(
            f"/api/rfqs/{rfq_id}/award",
            json_data={"partId": part_id, "quoteId": quote_id},
        )
        return _dump(result)

    # ================= 收货 =================
    @mcp.tool()
    async def receipt_page(
        current: int = 1, size: int = 10, po_id: int = None, status: str = None
    ) -> str:
        """分页查询收货单。"""
        result = await erp_client.get(
            "/api/receipts/page",
            params={"current": current, "size": size, "poId": po_id, "status": status},
        )
        return _dump(result)

    @mcp.tool()
    async def receipt_get(receipt_id: int) -> str:
        """获取收货单详情（含收货明细）。"""
        result = await erp_client.get(f"/api/receipts/get/{receipt_id}")
        return _dump(result)

    @mcp.tool()
    async def receipt_create(
        receipt_number: str,
        po_id: int,
        warehouse_id: int,
        lines: str,
        received_by: str = None,
        note: str = None,
    ) -> str:
        """创建收货单（草稿）。创建后还需 receipt_post 才会入库存。

        Args:
            receipt_number: 收货单号
            po_id: 采购订单 ID
            warehouse_id: 仓库 ID（可用 inventory_by_warehouse 或 warehouse 列表查）
            lines: 明细 JSON 数组字符串，元素含 orderDetailId、partId、receivedQty、acceptedQty、rejectedQty
            received_by: 收货人
            note: 备注
        """
        parsed, error = _parse_lines(lines)
        if error:
            return _dump({"code": 400, "message": error, "data": None})
        result = await erp_client.post(
            "/api/receipts/create",
            json_data={
                "receiptNumber": receipt_number,
                "poId": po_id,
                "warehouseId": warehouse_id,
                "lines": parsed,
                "receivedBy": received_by,
                "note": note,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def receipt_post(receipt_id: int) -> str:
        """收货单过账：写库存、库存流水，并推进订单收货状态。"""
        result = await erp_client.post(f"/api/receipts/{receipt_id}/post")
        return _dump(result)

    # ================= 质检 =================
    @mcp.tool()
    async def inspection_page(
        current: int = 1, size: int = 10, receipt_id: int = None, result: str = None
    ) -> str:
        """分页查询质检单；result 可选 pass / partial / fail。"""
        result_data = await erp_client.get(
            "/api/inspections/page",
            params={
                "current": current,
                "size": size,
                "receiptId": receipt_id,
                "result": result,
            },
        )
        return _dump(result_data)

    @mcp.tool()
    async def inspection_create(
        inspection_number: str,
        receipt_line_id: int,
        inspected_qty: int,
        passed_qty: int,
        result: str,
        defect_qty: int = None,
        defect_reason: str = None,
        inspector: str = None,
    ) -> str:
        """登记质检结果，并同步收货明细的合格/不合格数量与库存调整。

        Args:
            inspection_number: 质检单号
            receipt_line_id: 收货明细 ID（receipt_get 返回的 lines[].id）
            inspected_qty: 检验数量
            passed_qty: 合格数量
            result: pass / partial / fail
            defect_qty: 不合格数量，缺省按 inspected - passed 计算
            defect_reason: 不良原因
            inspector: 检验员
        """
        response = await erp_client.post(
            "/api/inspections/create",
            json_data={
                "inspectionNumber": inspection_number,
                "receiptLineId": receipt_line_id,
                "inspectedQty": inspected_qty,
                "passedQty": passed_qty,
                "defectQty": defect_qty,
                "defectReason": defect_reason,
                "result": result,
                "inspector": inspector,
            },
        )
        return _dump(response)

    # ================= 退货 =================
    @mcp.tool()
    async def return_page(
        current: int = 1,
        size: int = 10,
        po_id: int = None,
        supplier_id: int = None,
        status: str = None,
    ) -> str:
        """分页查询采购退货单。"""
        result = await erp_client.get(
            "/api/returns/page",
            params={
                "current": current,
                "size": size,
                "poId": po_id,
                "supplierId": supplier_id,
                "status": status,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def return_get(return_id: int) -> str:
        """获取退货单详情（含明细）。"""
        result = await erp_client.get(f"/api/returns/get/{return_id}")
        return _dump(result)

    @mcp.tool()
    async def return_create(
        return_number: str,
        po_id: int,
        supplier_id: int,
        lines: str,
        receipt_id: int = None,
        reason: str = None,
    ) -> str:
        """创建采购退货单（草稿）。

        Args:
            return_number: 退货单号
            po_id: 采购订单 ID
            supplier_id: 供应商 ID
            lines: 明细 JSON 数组字符串，元素含 partId、quantity、unitPrice、inspectionId、reason
            receipt_id: 关联收货单 ID
            reason: 退货原因
        """
        parsed, error = _parse_lines(lines)
        if error:
            return _dump({"code": 400, "message": error, "data": None})
        result = await erp_client.post(
            "/api/returns/create",
            json_data={
                "returnNumber": return_number,
                "poId": po_id,
                "supplierId": supplier_id,
                "lines": parsed,
                "receiptId": receipt_id,
                "reason": reason,
            },
        )
        return _dump(result)

    @mcp.tool()
    async def return_update_status(return_id: int, status: str) -> str:
        """推进退货单状态：shipped / closed / cancelled。shipped 会扣减库存并写流水。"""
        result = await erp_client.patch(
            f"/api/returns/{return_id}/status", params={"status": status}
        )
        return _dump(result)

    # ================= 多仓库存 / 流水 =================
    @mcp.tool()
    async def inventory_by_warehouse(part_id: int = None, warehouse_id: int = None) -> str:
        """查询零件在各仓的在库、预留、在途、安全库存和库位。"""
        result = await erp_client.get(
            "/api/inventory/by-warehouse",
            params={"partId": part_id, "warehouseId": warehouse_id},
        )
        return _dump(result)

    @mcp.tool()
    async def stock_movement_page(
        part_id: int = None,
        warehouse_id: int = None,
        movement_type: str = None,
        start_date: str = None,
        end_date: str = None,
        current: int = 1,
        size: int = 10,
    ) -> str:
        """分页查询库存流水。"""
        result = await erp_client.get(
            "/api/stock-movements/page",
            params={
                "partId": part_id,
                "warehouseId": warehouse_id,
                "movementType": movement_type,
                "startDate": start_date,
                "endDate": end_date,
                "current": current,
                "size": size,
            },
        )
        return _dump(result)
