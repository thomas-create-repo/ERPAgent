"""采购生命周期接口：车型/BOM、报价、请购、RFQ、收货、质检、退货、多仓库存。"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException
from sqlalchemy import text

from .db import get_engine, one, page_result, rows

router = APIRouter()

ORDER_STATUSES = {
    "draft",
    "pending",
    "approved",
    "sent",
    "partially_received",
    "received",
    "inspected",
    "returned",
    "closed",
    "cancelled",
}


def _page(count_sql: str, data_sql: str, params: dict, current: int, size: int) -> dict:
    engine = get_engine()
    with engine.connect() as conn:
        total = conn.execute(text(count_sql), params).scalar_one()
        records = rows(
            conn.execute(
                text(data_sql + " LIMIT :limit OFFSET :offset"),
                {**params, "limit": size, "offset": (current - 1) * size},
            )
        )
    return page_result(records, int(total), current, size)


# ================= 仓库 =================
@router.get("/api/warehouses")
def warehouse_list():
    with get_engine().connect() as conn:
        return rows(
            conn.execute(
                text(
                    'SELECT id, warehouse_code AS "warehouseCode", name, location,'
                    ' warehouse_type AS "warehouseType", is_active AS "isActive"'
                    " FROM warehouses ORDER BY id"
                )
            )
        )


# ================= 车型 / BOM =================
VEHICLE_SELECT = """
SELECT id, model_code AS "modelCode", model_name AS "modelName",
       model_year AS "modelYear", variant, category, engine_cc AS "engineCc",
       launch_date AS "launchDate", status
FROM vehicles
"""


@router.get("/api/vehicles/page")
def vehicle_page(current: int = 1, size: int = 10, status: int | None = None,
                 query: str | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if status is not None:
        where += " AND status = :st"
        params["st"] = status
    if query:
        where += ' AND (model_code ILIKE :kw OR model_name ILIKE :kw)'
        params["kw"] = f"%{query}%"
    return _page(
        "SELECT COUNT(*) FROM vehicles" + where,
        VEHICLE_SELECT + where + " ORDER BY id",
        params, current, size,
    )


@router.get("/api/vehicles/search")
def vehicle_search(query: str | None = None):
    with get_engine().connect() as conn:
        return rows(
            conn.execute(
                text(
                    VEHICLE_SELECT
                    + " WHERE (:kw IS NULL OR model_code ILIKE :kw OR model_name ILIKE :kw)"
                    + " ORDER BY id"
                ),
                {"kw": f"%{query}%" if query else None},
            )
        )


@router.get("/api/vehicles/get/{vehicle_id}")
def vehicle_get(vehicle_id: int):
    with get_engine().connect() as conn:
        data = one(
            conn.execute(text(VEHICLE_SELECT + " WHERE id=:id"), {"id": vehicle_id})
        )
    if not data:
        raise HTTPException(status_code=404, detail=f"车型不存在: {vehicle_id}")
    return data


@router.get("/api/vehicles/{vehicle_id}/bom")
def vehicle_bom(vehicle_id: int, asOf: str | None = None):
    as_of = asOf or "2026-12-31"
    engine = get_engine()
    with engine.connect() as conn:
        vehicle = one(
            conn.execute(text(VEHICLE_SELECT + " WHERE id=:id"), {"id": vehicle_id})
        )
        if not vehicle:
            raise HTTPException(status_code=404, detail=f"车型不存在: {vehicle_id}")
        lines = rows(
            conn.execute(
                text(
                    """
                    SELECT b.part_id AS "partId", p.part_code AS "partCode",
                           p.name AS "partName", p.category, p.unit,
                           b.qty_per_unit AS "qtyPerUnit", b.position,
                           b.is_optional AS "isOptional",
                           COALESCE(q.unit_price, p.purchase_price) AS "unitPrice",
                           ROUND(b.qty_per_unit * COALESCE(q.unit_price, p.purchase_price), 2)
                               AS "lineCost",
                           COALESCE((SELECT SUM(i.on_hand) FROM inventory i
                                     WHERE i.part_id = p.id), 0) AS "onHand",
                           COALESCE((SELECT SUM(i.in_transit) FROM inventory i
                                     WHERE i.part_id = p.id), 0) AS "inTransit"
                    FROM bom b
                    JOIN parts p ON p.id = b.part_id
                    LEFT JOIN LATERAL (
                        SELECT sq.unit_price
                        FROM supplier_quotes sq
                        WHERE sq.part_id = p.id AND sq.is_active
                          AND (sq.unit IS NULL OR sq.unit = p.unit)
                          AND sq.valid_from <= CAST(:asof AS date)
                          AND (sq.valid_to IS NULL OR sq.valid_to >= CAST(:asof AS date))
                        ORDER BY sq.unit_price, sq.id
                        LIMIT 1
                    ) q ON true
                    WHERE b.vehicle_id = :vid
                      AND b.effective_from <= CAST(:asof AS date)
                      AND (b.effective_to IS NULL OR b.effective_to >= CAST(:asof AS date))
                    ORDER BY b.id
                    """
                ),
                {"vid": vehicle_id, "asof": as_of},
            )
        )
    total = round(sum(line["lineCost"] for line in lines), 2)
    return {"vehicle": vehicle, "asOf": as_of, "lines": lines, "totalUnitCost": total}


@router.get("/api/parts/{part_id}/where-used")
def part_where_used(part_id: int):
    with get_engine().connect() as conn:
        return rows(
            conn.execute(
                text(
                    """
                    SELECT v.id AS "vehicleId", v.model_code AS "modelCode",
                           v.model_name AS "modelName", v.model_year AS "modelYear",
                           v.variant, b.qty_per_unit AS "qtyPerUnit",
                           b.position, b.effective_from AS "effectiveFrom",
                           b.effective_to AS "effectiveTo"
                    FROM bom b
                    JOIN vehicles v ON v.id = b.vehicle_id
                    WHERE b.part_id = :pid
                    ORDER BY v.model_code, v.model_year
                    """
                ),
                {"pid": part_id},
            )
        )


# ================= 报价 =================
QUOTE_SELECT = """
SELECT q.id, q.quote_no AS "quoteNo", q.rfq_id AS "rfqId",
       q.supplier_id AS "supplierId", s.name AS "supplierName",
       q.part_id AS "partId", p.part_code AS "partCode", p.name AS "partName",
       q.unit_price AS "unitPrice", q.currency, q.unit, q.moq,
       q.lead_time_days AS "leadTimeDays", q.valid_from AS "validFrom",
       q.valid_to AS "validTo", q.is_active AS "isActive",
       q.quote_type AS "quoteType", q.received_at AS "receivedAt", q.note,
       (q.valid_to IS NOT NULL AND q.valid_to < CAST(:asof AS date)) AS "isExpired"
FROM supplier_quotes q
JOIN suppliers s ON s.id = q.supplier_id
JOIN parts p ON p.id = q.part_id
"""


@router.get("/api/supplier-quotes/page")
def supplier_quote_page(current: int = 1, size: int = 10, partId: int | None = None,
                        supplierId: int | None = None, activeOnly: bool = False,
                        rfqId: int | None = None, asOf: str | None = None):
    as_of = asOf or "2026-12-31"
    where = " WHERE 1=1"
    params: dict = {"asof": as_of}
    if partId is not None:
        where += " AND q.part_id = :pid"
        params["pid"] = partId
    if supplierId is not None:
        where += " AND q.supplier_id = :sid"
        params["sid"] = supplierId
    if activeOnly:
        where += " AND q.is_active = true"
    if rfqId is not None:
        where += " AND q.rfq_id = :rid"
        params["rid"] = rfqId
    return _page(
        "SELECT COUNT(*) FROM supplier_quotes q" + where,
        QUOTE_SELECT + where + " ORDER BY q.part_id, q.unit_price",
        params, current, size,
    )


@router.get("/api/supplier-quotes/get/{quote_id}")
def supplier_quote_get(quote_id: int):
    with get_engine().connect() as conn:
        data = one(
            conn.execute(
                text(QUOTE_SELECT + " WHERE q.id=:id"),
                {"id": quote_id, "asof": "2026-12-31"},
            )
        )
    if not data:
        raise HTTPException(status_code=404, detail=f"报价不存在: {quote_id}")
    return data


@router.get("/api/supplier-quotes/compare")
def supplier_quote_compare(partId: int, asOf: str | None = None):
    as_of = asOf or "2026-12-31"
    engine = get_engine()
    with engine.connect() as conn:
        part = one(
            conn.execute(
                text(
                    'SELECT id, part_code AS "partCode", name AS "partName",'
                    ' unit, purchase_price AS "purchasePrice"'
                    " FROM parts WHERE id=:pid"
                ),
                {"pid": partId},
            )
        )
        if not part:
            raise HTTPException(status_code=404, detail=f"零部件不存在: {partId}")
        quotes = rows(
            conn.execute(
                text(QUOTE_SELECT + " WHERE q.part_id=:pid ORDER BY q.unit_price, q.id"),
                {"pid": partId, "asof": as_of},
            )
        )
    for q in quotes:
        q["unitMismatch"] = bool(q.get("unit") and q["unit"] != part["unit"])
    valid = [
        q for q in quotes
        if q["isActive"] and not q["isExpired"] and not q["unitMismatch"]
    ]
    pool = valid or [
        q for q in quotes if q["isActive"] and not q["unitMismatch"]
    ] or [q for q in quotes if q["isActive"]]
    lowest = min((q["unitPrice"] for q in pool), default=None)
    highest = max((q["unitPrice"] for q in pool), default=None)
    for q in quotes:
        q["isLowest"] = lowest is not None and q["unitPrice"] == lowest
        q["priceDeltaPct"] = (
            round((q["unitPrice"] - lowest) / lowest * 100, 2)
            if lowest else None
        )
    variance = round((highest - lowest) / lowest * 100, 2) if lowest else None
    return {
        "part": part,
        "asOf": as_of,
        "quotes": quotes,
        "lowest": lowest,
        "highest": highest,
        "variancePct": variance,
        "validQuoteCount": len(valid),
        "expiredActiveCount": sum(1 for q in quotes if q["isActive"] and q["isExpired"]),
        "unitMismatchCount": sum(1 for q in quotes if q["unitMismatch"]),
    }


@router.post("/api/supplier-quotes/create")
def supplier_quote_create(body: dict = Body(...)):
    required = ["quoteNo", "supplierId", "partId", "unitPrice", "validFrom"]
    missing = [k for k in required if body.get(k) in (None, "")]
    if missing:
        raise HTTPException(status_code=400, detail=f"缺少字段: {', '.join(missing)}")
    engine = get_engine()
    with engine.begin() as conn:
        qid = conn.execute(
            text(
                "INSERT INTO supplier_quotes"
                " (quote_no,rfq_id,supplier_id,part_id,unit_price,currency,unit,moq,"
                " lead_time_days,valid_from,valid_to,is_active,quote_type,received_at,note,tags)"
                " VALUES (:no,:rfq,:sid,:pid,:price,:cur,:unit,:moq,:lead,"
                " :vf,:vt,:active,:qtype,now(),:note,:tags) RETURNING id"
            ),
            {
                "no": body["quoteNo"], "rfq": body.get("rfqId"), "sid": body["supplierId"],
                "pid": body["partId"], "price": body["unitPrice"],
                "cur": body.get("currency", "CNY"), "unit": body.get("unit"),
                "moq": body.get("moq", 1), "lead": body.get("leadTimeDays"),
                "vf": body["validFrom"], "vt": body.get("validTo"),
                "active": body.get("isActive", True),
                "qtype": body.get("quoteType", "agreement"),
                "note": body.get("note"),
                "tags": body.get("tags"),
            },
        ).scalar_one()
    return supplier_quote_get(qid)


@router.get("/api/suppliers/{supplier_id}/performance")
def supplier_performance(supplier_id: int, months: int = 12):
    with get_engine().connect() as conn:
        return rows(
            conn.execute(
                text(
                    'SELECT period, orders_count AS "ordersCount",'
                    ' on_time_delivery_rate AS "onTimeDeliveryRate",'
                    ' quality_pass_rate AS "qualityPassRate",'
                    ' avg_lead_time_days AS "avgLeadTimeDays",'
                    ' price_variance_pct AS "priceVariancePct", score'
                    " FROM supplier_performance WHERE supplier_id=:sid"
                    " ORDER BY period DESC LIMIT :m"
                ),
                {"sid": supplier_id, "m": months},
            )
        )


# ================= 请购 =================
@router.get("/api/requisitions/page")
def requisition_page(current: int = 1, size: int = 10, status: str | None = None,
                     department: str | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if status:
        where += " AND status=:st"
        params["st"] = status
    if department:
        where += " AND department=:dept"
        params["dept"] = department
    return _page(
        "SELECT COUNT(*) FROM purchase_requisitions" + where,
        'SELECT id, pr_number AS "prNumber", requester, department, status,'
        ' needed_by AS "neededBy", created_at AS "createdAt", remark'
        " FROM purchase_requisitions" + where + " ORDER BY id DESC",
        params, current, size,
    )


def _requisition(conn, pr_id: int) -> dict:
    data = one(
        conn.execute(
            text(
                'SELECT id, pr_number AS "prNumber", requester, department, status,'
                ' needed_by AS "neededBy", created_at AS "createdAt", remark'
                " FROM purchase_requisitions WHERE id=:id"
            ),
            {"id": pr_id},
        )
    )
    if not data:
        raise HTTPException(status_code=404, detail=f"请购单不存在: {pr_id}")
    data["lines"] = rows(
        conn.execute(
            text(
                'SELECT l.id, l.part_id AS "partId", p.part_code AS "partCode",'
                ' p.name AS "partName", l.quantity, l.target_price AS "targetPrice",'
                ' l.needed_by AS "neededBy", l.status'
                " FROM purchase_requisition_lines l"
                " JOIN parts p ON p.id = l.part_id"
                " WHERE l.pr_id=:id ORDER BY l.id"
            ),
            {"id": pr_id},
        )
    )
    return data


@router.get("/api/requisitions/get/{pr_id}")
def requisition_get(pr_id: int):
    with get_engine().connect() as conn:
        return _requisition(conn, pr_id)


@router.post("/api/requisitions/create")
def requisition_create(body: dict = Body(...)):
    if not body.get("prNumber"):
        raise HTTPException(status_code=400, detail="prNumber 必填")
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="lines 不能为空")
    engine = get_engine()
    with engine.begin() as conn:
        pr_id = conn.execute(
            text(
                "INSERT INTO purchase_requisitions"
                " (pr_number,requester,department,status,needed_by,remark)"
                " VALUES (:no,:req,:dept,:st,:need,:rm) RETURNING id"
            ),
            {
                "no": body["prNumber"], "req": body.get("requester"),
                "dept": body.get("department"), "st": body.get("status", "draft"),
                "need": body.get("neededBy"), "rm": body.get("remark"),
            },
        ).scalar_one()
        for line in lines:
            conn.execute(
                text(
                    "INSERT INTO purchase_requisition_lines"
                    " (pr_id,part_id,quantity,target_price,needed_by,status)"
                    " VALUES (:pr,:pid,:q,:tp,:need,'open')"
                ),
                {
                    "pr": pr_id, "pid": line.get("partId"), "q": line.get("quantity"),
                    "tp": line.get("targetPrice"), "need": line.get("neededBy"),
                },
            )
    return requisition_get(pr_id)


@router.patch("/api/requisitions/{pr_id}/status")
def requisition_status(pr_id: int, status: str):
    if status not in {"draft", "submitted", "approved", "rejected", "converted"}:
        raise HTTPException(status_code=400, detail=f"非法状态: {status}")
    engine = get_engine()
    with engine.begin() as conn:
        res = conn.execute(
            text("UPDATE purchase_requisitions SET status=:st WHERE id=:id"),
            {"id": pr_id, "st": status},
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"请购单不存在: {pr_id}")
    return requisition_get(pr_id)


# ================= RFQ =================
def _rfq(conn, rfq_id: int) -> dict:
    data = one(
        conn.execute(
            text(
                'SELECT id, rfq_number AS "rfqNumber", pr_id AS "prId", title, status,'
                ' issue_date AS "issueDate", due_date AS "dueDate", currency, remark'
                " FROM rfqs WHERE id=:id"
            ),
            {"id": rfq_id},
        )
    )
    if not data:
        raise HTTPException(status_code=404, detail=f"RFQ 不存在: {rfq_id}")
    data["lines"] = rows(
        conn.execute(
            text(
                'SELECT l.id, l.part_id AS "partId", p.part_code AS "partCode",'
                ' p.name AS "partName", l.quantity, l.target_price AS "targetPrice",'
                ' l.awarded_quote_id AS "awardedQuoteId"'
                " FROM rfq_lines l JOIN parts p ON p.id=l.part_id"
                " WHERE l.rfq_id=:id ORDER BY l.id"
            ),
            {"id": rfq_id},
        )
    )
    return data


@router.get("/api/rfqs/page")
def rfq_page(current: int = 1, size: int = 10, status: str | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if status:
        where += " AND status=:st"
        params["st"] = status
    return _page(
        "SELECT COUNT(*) FROM rfqs" + where,
        'SELECT id, rfq_number AS "rfqNumber", pr_id AS "prId", title, status,'
        ' issue_date AS "issueDate", due_date AS "dueDate", currency, remark'
        " FROM rfqs" + where + " ORDER BY id DESC",
        params, current, size,
    )


@router.get("/api/rfqs/get/{rfq_id}")
def rfq_get(rfq_id: int):
    with get_engine().connect() as conn:
        return _rfq(conn, rfq_id)


@router.post("/api/rfqs/create")
def rfq_create(body: dict = Body(...)):
    if not body.get("rfqNumber"):
        raise HTTPException(status_code=400, detail="rfqNumber 必填")
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="lines 不能为空")
    engine = get_engine()
    with engine.begin() as conn:
        rfq_id = conn.execute(
            text(
                "INSERT INTO rfqs (rfq_number,pr_id,title,status,issue_date,due_date,currency,remark)"
                " VALUES (:no,:pr,:title,:st,:issue,:due,:cur,:rm) RETURNING id"
            ),
            {
                "no": body["rfqNumber"], "pr": body.get("prId"), "title": body.get("title"),
                "st": body.get("status", "draft"), "issue": body.get("issueDate"),
                "due": body.get("dueDate"), "cur": body.get("currency", "CNY"),
                "rm": body.get("remark"),
            },
        ).scalar_one()
        for line in lines:
            conn.execute(
                text(
                    "INSERT INTO rfq_lines (rfq_id,part_id,quantity,target_price)"
                    " VALUES (:rfq,:pid,:q,:tp)"
                ),
                {
                    "rfq": rfq_id, "pid": line.get("partId"),
                    "q": line.get("quantity"), "tp": line.get("targetPrice"),
                },
            )
    return rfq_get(rfq_id)


@router.post("/api/rfqs/{rfq_id}/quotes")
def rfq_record_quote(rfq_id: int, body: dict = Body(...)):
    required = ["supplierId", "partId", "unitPrice"]
    missing = [k for k in required if body.get(k) in (None, "")]
    if missing:
        raise HTTPException(status_code=400, detail=f"缺少字段: {', '.join(missing)}")
    quote_no = body.get("quoteNo") or f"QRFQ-{rfq_id}-{body['supplierId']}-{body['partId']}"
    engine = get_engine()
    with engine.begin() as conn:
        rfq = conn.execute(text("SELECT id FROM rfqs WHERE id=:id"), {"id": rfq_id}).scalar_one_or_none()
        if rfq is None:
            raise HTTPException(status_code=404, detail=f"RFQ 不存在: {rfq_id}")
        qid = conn.execute(
            text(
                "INSERT INTO supplier_quotes"
                " (quote_no,rfq_id,supplier_id,part_id,unit_price,currency,unit,moq,"
                " lead_time_days,valid_from,valid_to,is_active,quote_type,received_at,note)"
                " VALUES (:no,:rfq,:sid,:pid,:price,:cur,:unit,:moq,:lead,"
                " CURRENT_DATE,:vt,true,'rfq',now(),:note) RETURNING id"
            ),
            {
                "no": quote_no, "rfq": rfq_id, "sid": body["supplierId"],
                "pid": body["partId"], "price": body["unitPrice"],
                "cur": body.get("currency", "CNY"), "unit": body.get("unit"),
                "moq": body.get("moq", 1), "lead": body.get("leadTimeDays"),
                "vt": body.get("validTo"), "note": body.get("note"),
            },
        ).scalar_one()
    return supplier_quote_get(qid)


@router.post("/api/rfqs/{rfq_id}/award")
def rfq_award(rfq_id: int, body: dict = Body(...)):
    part_id = body.get("partId")
    quote_id = body.get("quoteId")
    if part_id is None or quote_id is None:
        raise HTTPException(status_code=400, detail="partId 与 quoteId 必填")
    engine = get_engine()
    with engine.begin() as conn:
        quote = one(
            conn.execute(
                text("SELECT id, part_id FROM supplier_quotes WHERE id=:id AND rfq_id=:rfq"),
                {"id": quote_id, "rfq": rfq_id},
            )
        )
        if not quote or quote["part_id"] != part_id:
            raise HTTPException(status_code=400, detail="报价不属于该 RFQ 或零件")
        res = conn.execute(
            text("UPDATE rfq_lines SET awarded_quote_id=:qid WHERE rfq_id=:rfq AND part_id=:pid"),
            {"qid": quote_id, "rfq": rfq_id, "pid": part_id},
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="RFQ 明细不存在")
        conn.execute(text("UPDATE rfqs SET status='awarded' WHERE id=:id"), {"id": rfq_id})
    return rfq_get(rfq_id)


# ================= 收货 =================
def _receipt(conn, receipt_id: int) -> dict:
    data = one(
        conn.execute(
            text(
                'SELECT r.id, r.receipt_number AS "receiptNumber", r.po_id AS "poId",'
                ' o.po_number AS "orderNumber", r.warehouse_id AS "warehouseId",'
                ' w.warehouse_code AS "warehouseCode", r.status,'
                ' r.received_at AS "receivedAt", r.received_by AS "receivedBy", r.note'
                " FROM goods_receipts r"
                " JOIN purchase_orders o ON o.id = r.po_id"
                " JOIN warehouses w ON w.id = r.warehouse_id"
                " WHERE r.id=:id"
            ),
            {"id": receipt_id},
        )
    )
    if not data:
        raise HTTPException(status_code=404, detail=f"收货单不存在: {receipt_id}")
    data["lines"] = rows(
        conn.execute(
            text(
                'SELECT l.id, l.po_line_id AS "orderDetailId",'
                ' l.part_id AS "partId", p.part_code AS "partCode", p.name AS "partName",'
                ' l.received_qty AS "receivedQty", l.accepted_qty AS "acceptedQty",'
                ' l.rejected_qty AS "rejectedQty"'
                " FROM goods_receipt_lines l JOIN parts p ON p.id=l.part_id"
                " WHERE l.receipt_id=:id ORDER BY l.id"
            ),
            {"id": receipt_id},
        )
    )
    return data


@router.get("/api/receipts/page")
def receipt_page(current: int = 1, size: int = 10, poId: int | None = None,
                 status: str | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if poId is not None:
        where += " AND r.po_id=:po"
        params["po"] = poId
    if status:
        where += " AND r.status=:st"
        params["st"] = status
    return _page(
        "SELECT COUNT(*) FROM goods_receipts r" + where,
        'SELECT r.id, r.receipt_number AS "receiptNumber", r.po_id AS "poId",'
        ' o.po_number AS "orderNumber", r.warehouse_id AS "warehouseId",'
        ' w.warehouse_code AS "warehouseCode", r.status,'
        ' r.received_at AS "receivedAt", r.received_by AS "receivedBy", r.note'
        " FROM goods_receipts r"
        " JOIN purchase_orders o ON o.id=r.po_id"
        " JOIN warehouses w ON w.id=r.warehouse_id"
        + where + " ORDER BY r.id DESC",
        params, current, size,
    )


@router.get("/api/receipts/get/{receipt_id}")
def receipt_get(receipt_id: int):
    with get_engine().connect() as conn:
        return _receipt(conn, receipt_id)


@router.post("/api/receipts/create")
def receipt_create(body: dict = Body(...)):
    required = ["receiptNumber", "poId", "warehouseId"]
    missing = [k for k in required if body.get(k) in (None, "")]
    if missing:
        raise HTTPException(status_code=400, detail=f"缺少字段: {', '.join(missing)}")
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="lines 不能为空")
    engine = get_engine()
    with engine.begin() as conn:
        rid = conn.execute(
            text(
                "INSERT INTO goods_receipts"
                " (receipt_number,po_id,warehouse_id,status,received_by,note)"
                " VALUES (:no,:po,:wh,'draft',:by,:note) RETURNING id"
            ),
            {
                "no": body["receiptNumber"], "po": body["poId"], "wh": body["warehouseId"],
                "by": body.get("receivedBy"), "note": body.get("note"),
            },
        ).scalar_one()
        for line in lines:
            received = line.get("receivedQty", 0)
            accepted = line.get("acceptedQty", received)
            conn.execute(
                text(
                    "INSERT INTO goods_receipt_lines"
                    " (receipt_id,po_line_id,part_id,received_qty,accepted_qty,rejected_qty)"
                    " VALUES (:rid,:did,:pid,:rq,:aq,:jq)"
                ),
                {
                    "rid": rid, "did": line.get("orderDetailId"), "pid": line.get("partId"),
                    "rq": received, "aq": accepted,
                    "jq": line.get("rejectedQty", max(received - accepted, 0)),
                },
            )
    return receipt_get(rid)


@router.post("/api/receipts/{receipt_id}/post")
def receipt_post(receipt_id: int):
    engine = get_engine()
    with engine.begin() as conn:
        receipt = one(
            conn.execute(
                text("SELECT id, po_id, warehouse_id, status FROM goods_receipts WHERE id=:id"),
                {"id": receipt_id},
            )
        )
        if not receipt:
            raise HTTPException(status_code=404, detail=f"收货单不存在: {receipt_id}")
        if receipt["status"] == "posted":
            raise HTTPException(status_code=400, detail="收货单已过账")
        lines = rows(
            conn.execute(
                text(
                    "SELECT id, po_line_id, part_id, received_qty, accepted_qty"
                    " FROM goods_receipt_lines WHERE receipt_id=:id"
                ),
                {"id": receipt_id},
            )
        )
        for line in lines:
            conn.execute(
                text(
                    "UPDATE purchase_order_lines SET received_qty = received_qty + :q"
                    " WHERE id=:did"
                ),
                {"q": line["accepted_qty"], "did": line["po_line_id"]},
            )
            conn.execute(
                text(
                    "INSERT INTO inventory"
                    " (part_id,warehouse_id,on_hand,safety_stock)"
                    " VALUES (:pid,:wid,:q,0)"
                    " ON CONFLICT (part_id,warehouse_id) DO UPDATE SET"
                    " on_hand = inventory.on_hand + EXCLUDED.on_hand,"
                    " updated_at = now()"
                ),
                {"pid": line["part_id"], "wid": receipt["warehouse_id"], "q": line["accepted_qty"]},
            )
            conn.execute(
                text(
                    "INSERT INTO stock_movements"
                    " (part_id,warehouse_id,movement_type,quantity,unit_cost,ref_type,ref_id,"
                    " occurred_at,operator,note)"
                    " SELECT :pid,:wid,'receipt',:q,p.purchase_price,'receipt',:rid,now(),'api','收货过账'"
                    " FROM parts p WHERE p.id=:pid"
                ),
                {
                    "pid": line["part_id"], "wid": receipt["warehouse_id"],
                    "q": line["accepted_qty"], "rid": receipt_id,
                },
            )
        conn.execute(
            text("UPDATE goods_receipts SET status='posted', received_at=now() WHERE id=:id"),
            {"id": receipt_id},
        )
        _sync_po_status(conn, receipt["po_id"])
    return receipt_get(receipt_id)


# ================= 质检 =================
@router.get("/api/inspections/page")
def inspection_page(current: int = 1, size: int = 10, receiptId: int | None = None,
                    result: str | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if receiptId is not None:
        where += " AND l.receipt_id=:rid"
        params["rid"] = receiptId
    if result:
        where += " AND i.result=:res"
        params["res"] = result
    return _page(
        "SELECT COUNT(*) FROM quality_inspections i"
        " JOIN goods_receipt_lines l ON l.id=i.receipt_line_id" + where,
        'SELECT i.id, i.inspection_number AS "inspectionNumber",'
        ' i.receipt_line_id AS "receiptLineId", i.inspected_qty AS "inspectedQty",'
        ' i.passed_qty AS "passedQty", i.defect_qty AS "defectQty",'
        ' i.defect_reason AS "defectReason", i.result,'
        ' i.inspected_at AS "inspectedAt", i.inspector'
        " FROM quality_inspections i"
        " JOIN goods_receipt_lines l ON l.id=i.receipt_line_id"
        + where + " ORDER BY i.id DESC",
        params, current, size,
    )


@router.get("/api/inspections/get/{inspection_id}")
def inspection_get(inspection_id: int):
    with get_engine().connect() as conn:
        data = one(
            conn.execute(
                text(
                    'SELECT i.id, i.inspection_number AS "inspectionNumber",'
                    ' i.receipt_line_id AS "receiptLineId", i.inspected_qty AS "inspectedQty",'
                    ' i.passed_qty AS "passedQty", i.defect_qty AS "defectQty",'
                    ' i.defect_reason AS "defectReason", i.result,'
                    ' i.inspected_at AS "inspectedAt", i.inspector'
                    " FROM quality_inspections i WHERE i.id=:id"
                ),
                {"id": inspection_id},
            )
        )
    if not data:
        raise HTTPException(status_code=404, detail=f"质检单不存在: {inspection_id}")
    return data


@router.post("/api/inspections/create")
def inspection_create(body: dict = Body(...)):
    required = ["inspectionNumber", "receiptLineId", "inspectedQty", "passedQty", "result"]
    missing = [k for k in required if body.get(k) in (None, "")]
    if missing:
        raise HTTPException(status_code=400, detail=f"缺少字段: {', '.join(missing)}")
    engine = get_engine()
    with engine.begin() as conn:
        line = one(
            conn.execute(
                text(
                    "SELECT l.id, l.receipt_id, l.part_id, l.accepted_qty,"
                    " r.warehouse_id"
                    " FROM goods_receipt_lines l"
                    " JOIN goods_receipts r ON r.id=l.receipt_id"
                    " WHERE l.id=:id"
                ),
                {"id": body["receiptLineId"]},
            )
        )
        if not line:
            raise HTTPException(status_code=404, detail="收货明细不存在")
        defect = body.get("defectQty")
        if defect is None:
            defect = max(body["inspectedQty"] - body["passedQty"], 0)
        iid = conn.execute(
            text(
                "INSERT INTO quality_inspections"
                " (inspection_number,receipt_line_id,inspected_qty,passed_qty,defect_qty,"
                " defect_reason,result,inspected_at,inspector)"
                " VALUES (:no,:rl,:iq,:pq,:dq,:reason,:res,now(),:insp) RETURNING id"
            ),
            {
                "no": body["inspectionNumber"], "rl": body["receiptLineId"],
                "iq": body["inspectedQty"], "pq": body["passedQty"], "dq": defect,
                "reason": body.get("defectReason"), "res": body["result"],
                "insp": body.get("inspector"),
            },
        ).scalar_one()
        delta = body["passedQty"] - (line["accepted_qty"] or 0)
        conn.execute(
            text(
                "UPDATE goods_receipt_lines"
                " SET accepted_qty=:pq, rejected_qty=:dq WHERE id=:id"
            ),
            {"pq": body["passedQty"], "dq": defect, "id": body["receiptLineId"]},
        )
        if delta:
            conn.execute(
                text(
                    "UPDATE inventory SET on_hand = on_hand + :d,"
                    " updated_at=now() WHERE part_id=:pid AND warehouse_id=:wid"
                ),
                {"d": delta, "pid": line["part_id"], "wid": line["warehouse_id"]},
            )
            conn.execute(
                text(
                    "INSERT INTO stock_movements"
                    " (part_id,warehouse_id,movement_type,quantity,unit_cost,ref_type,ref_id,"
                    " occurred_at,operator,note)"
                    " SELECT :pid,:wid,'adjustment',:d,p.purchase_price,'inspection',:iid,"
                    " now(),'api','质检调整' FROM parts p WHERE p.id=:pid"
                ),
                {
                    "pid": line["part_id"], "wid": line["warehouse_id"],
                    "d": delta, "iid": iid,
                },
            )
        _sync_po_status_by_receipt(conn, line["receipt_id"])
    return inspection_get(iid)


# ================= 退货 =================
def _return(conn, return_id: int) -> dict:
    data = one(
        conn.execute(
            text(
                'SELECT r.id, r.return_number AS "returnNumber", r.po_id AS "poId",'
                ' o.po_number AS "orderNumber", r.receipt_id AS "receiptId",'
                ' r.supplier_id AS "supplierId", s.name AS "supplierName",'
                ' r.status, r.return_date AS "returnDate", r.reason'
                " FROM purchase_returns r"
                " JOIN purchase_orders o ON o.id=r.po_id"
                " JOIN suppliers s ON s.id=r.supplier_id"
                " WHERE r.id=:id"
            ),
            {"id": return_id},
        )
    )
    if not data:
        raise HTTPException(status_code=404, detail=f"退货单不存在: {return_id}")
    data["lines"] = rows(
        conn.execute(
            text(
                'SELECT l.id, l.part_id AS "partId", p.part_code AS "partCode",'
                ' p.name AS "partName", l.quantity, l.unit_price AS "unitPrice",'
                ' l.inspection_id AS "inspectionId", l.reason'
                " FROM purchase_return_lines l JOIN parts p ON p.id=l.part_id"
                " WHERE l.return_id=:id ORDER BY l.id"
            ),
            {"id": return_id},
        )
    )
    return data


@router.get("/api/returns/page")
def return_page(current: int = 1, size: int = 10, poId: int | None = None,
                supplierId: int | None = None, status: str | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if poId is not None:
        where += " AND r.po_id=:po"
        params["po"] = poId
    if supplierId is not None:
        where += " AND r.supplier_id=:sid"
        params["sid"] = supplierId
    if status:
        where += " AND r.status=:st"
        params["st"] = status
    return _page(
        "SELECT COUNT(*) FROM purchase_returns r" + where,
        'SELECT r.id, r.return_number AS "returnNumber", r.po_id AS "poId",'
        ' o.po_number AS "orderNumber", r.receipt_id AS "receiptId",'
        ' r.supplier_id AS "supplierId", s.name AS "supplierName",'
        ' r.status, r.return_date AS "returnDate", r.reason'
        " FROM purchase_returns r"
        " JOIN purchase_orders o ON o.id=r.po_id"
        " JOIN suppliers s ON s.id=r.supplier_id"
        + where + " ORDER BY r.id DESC",
        params, current, size,
    )


@router.get("/api/returns/get/{return_id}")
def return_get(return_id: int):
    with get_engine().connect() as conn:
        return _return(conn, return_id)


@router.post("/api/returns/create")
def return_create(body: dict = Body(...)):
    required = ["returnNumber", "poId", "supplierId"]
    missing = [k for k in required if body.get(k) in (None, "")]
    if missing:
        raise HTTPException(status_code=400, detail=f"缺少字段: {', '.join(missing)}")
    lines = body.get("lines") or []
    if not lines:
        raise HTTPException(status_code=400, detail="lines 不能为空")
    engine = get_engine()
    with engine.begin() as conn:
        rid = conn.execute(
            text(
                "INSERT INTO purchase_returns"
                " (return_number,po_id,receipt_id,supplier_id,status,return_date,reason)"
                " VALUES (:no,:po,:rcpt,:sid,'draft',CURRENT_DATE,:reason) RETURNING id"
            ),
            {
                "no": body["returnNumber"], "po": body["poId"], "rcpt": body.get("receiptId"),
                "sid": body["supplierId"], "reason": body.get("reason"),
            },
        ).scalar_one()
        for line in lines:
            conn.execute(
                text(
                    "INSERT INTO purchase_return_lines"
                    " (return_id,part_id,quantity,unit_price,inspection_id,reason)"
                    " VALUES (:rid,:pid,:q,:price,:insp,:reason)"
                ),
                {
                    "rid": rid, "pid": line.get("partId"), "q": line.get("quantity"),
                    "price": line.get("unitPrice"), "insp": line.get("inspectionId"),
                    "reason": line.get("reason"),
                },
            )
    return return_get(rid)


@router.patch("/api/returns/{return_id}/status")
def return_status(return_id: int, status: str):
    if status not in {"draft", "shipped", "closed", "cancelled"}:
        raise HTTPException(status_code=400, detail=f"非法状态: {status}")
    engine = get_engine()
    with engine.begin() as conn:
        ret = one(
            conn.execute(
                text("SELECT id, po_id, receipt_id, status FROM purchase_returns WHERE id=:id"),
                {"id": return_id},
            )
        )
        if not ret:
            raise HTTPException(status_code=404, detail=f"退货单不存在: {return_id}")
        if status in {"shipped", "closed"} and ret["status"] not in {"shipped", "closed"}:
            lines = rows(
                conn.execute(
                    text(
                        "SELECT part_id, quantity FROM purchase_return_lines WHERE return_id=:id"
                    ),
                    {"id": return_id},
                )
            )
            wh = one(
                conn.execute(
                    text("SELECT warehouse_id FROM goods_receipts WHERE id=:id"),
                    {"id": ret["receipt_id"]},
                )
            )
            wid = wh["warehouse_id"] if wh else 1
            for line in lines:
                conn.execute(
                    text(
                        "UPDATE inventory SET on_hand = GREATEST(0, on_hand - :q),"
                        " updated_at=now() WHERE part_id=:pid AND warehouse_id=:wid"
                    ),
                    {"q": line["quantity"], "pid": line["part_id"], "wid": wid},
                )
                conn.execute(
                    text(
                        "INSERT INTO stock_movements"
                        " (part_id,warehouse_id,movement_type,quantity,unit_cost,ref_type,ref_id,"
                        " occurred_at,operator,note)"
                        " SELECT :pid,:wid,'return',:q,p.purchase_price,'return',:rid,"
                        " now(),'api','退货出库' FROM parts p WHERE p.id=:pid"
                    ),
                    {
                        "pid": line["part_id"], "wid": wid, "q": -line["quantity"],
                        "rid": return_id,
                    },
                )
        conn.execute(
            text("UPDATE purchase_returns SET status=:st WHERE id=:id"),
            {"st": status, "id": return_id},
        )
        if status in {"shipped", "closed"}:
            conn.execute(
                text("UPDATE purchase_orders SET status='returned' WHERE id=:id"),
                {"id": ret["po_id"]},
            )
    return return_get(return_id)


# ================= 多仓库存 / 流水 / 生命周期 =================
@router.get("/api/inventory/by-warehouse")
def inventory_by_warehouse(partId: int | None = None, warehouseId: int | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if partId is not None:
        where += " AND i.part_id=:pid"
        params["pid"] = partId
    if warehouseId is not None:
        where += " AND i.warehouse_id=:wid"
        params["wid"] = warehouseId
    with get_engine().connect() as conn:
        return rows(
            conn.execute(
                text(
                    'SELECT i.id, i.part_id AS "partId", p.part_code AS "partCode",'
                    ' p.name AS "partName", i.warehouse_id AS "warehouseId",'
                    ' w.warehouse_code AS "warehouseCode",'
                    ' i.on_hand AS "currentQuantity", i.reserved,'
                    ' i.in_transit AS "inTransit", i.safety_stock AS "safetyStock",'
                    ' i.reorder_point AS "reorderPoint", i.bin_location AS "binLocation"'
                    " FROM inventory i"
                    " JOIN parts p ON p.id=i.part_id"
                    " JOIN warehouses w ON w.id=i.warehouse_id"
                    + where + " ORDER BY i.part_id, i.warehouse_id"
                ),
                params,
            )
        )


@router.get("/api/inventory/summary")
def inventory_summary(warehouseId: int | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if warehouseId is not None:
        where += " AND w.id=:wid"
        params["wid"] = warehouseId
    with get_engine().connect() as conn:
        return rows(
            conn.execute(
                text(
                    'SELECT w.id AS "warehouseId", w.warehouse_code AS "warehouseCode",'
                    ' w.name, COUNT(i.id) AS "skuCount",'
                    ' COALESCE(SUM(i.on_hand),0) AS "totalQuantity",'
                    ' COALESCE(SUM(i.on_hand * p.purchase_price),0) AS "stockValue",'
                    ' COALESCE(SUM(CASE WHEN i.on_hand < i.safety_stock'
                    " THEN 1 ELSE 0 END),0) AS \"warningCount\""
                    " FROM warehouses w"
                    " LEFT JOIN inventory i ON i.warehouse_id=w.id"
                    " LEFT JOIN parts p ON p.id=i.part_id"
                    + where + " GROUP BY w.id ORDER BY w.id"
                ),
                params,
            )
        )


@router.get("/api/stock-movements/page")
def stock_movement_page(current: int = 1, size: int = 10, partId: int | None = None,
                        warehouseId: int | None = None, movementType: str | None = None,
                        startDate: str | None = None, endDate: str | None = None):
    where = " WHERE 1=1"
    params: dict = {}
    if partId is not None:
        where += " AND m.part_id=:pid"
        params["pid"] = partId
    if warehouseId is not None:
        where += " AND m.warehouse_id=:wid"
        params["wid"] = warehouseId
    if movementType:
        where += " AND m.movement_type=:mt"
        params["mt"] = movementType
    if startDate:
        where += " AND m.occurred_at::date >= :sd"
        params["sd"] = startDate
    if endDate:
        where += " AND m.occurred_at::date <= :ed"
        params["ed"] = endDate
    return _page(
        "SELECT COUNT(*) FROM stock_movements m" + where,
        'SELECT m.id, m.part_id AS "partId", p.part_code AS "partCode",'
        ' p.name AS "partName", m.warehouse_id AS "warehouseId",'
        ' w.warehouse_code AS "warehouseCode", m.movement_type AS "movementType",'
        ' m.quantity, m.unit_cost AS "unitCost", m.ref_type AS "refType",'
        ' m.ref_id AS "refId", m.occurred_at AS "occurredAt",'
        ' m.operator, m.note'
        " FROM stock_movements m"
        " JOIN parts p ON p.id=m.part_id"
        " JOIN warehouses w ON w.id=m.warehouse_id"
        + where + " ORDER BY m.id DESC",
        params, current, size,
    )


@router.patch("/api/purchase-orders/{po_id}/status")
def order_lifecycle(po_id: int, status: str):
    if status not in ORDER_STATUSES:
        raise HTTPException(status_code=400, detail=f"非法订单状态: {status}")
    engine = get_engine()
    with engine.begin() as conn:
        res = conn.execute(
            text("UPDATE purchase_orders SET status=:st WHERE id=:id"),
            {"st": status, "id": po_id},
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"订单不存在: {po_id}")
    with get_engine().connect() as conn:
        return one(
            conn.execute(
                text(
                    'SELECT id, po_number AS "orderNumber", status,'
                    ' total_amount AS "totalAmount"'
                    " FROM purchase_orders WHERE id=:id"
                ),
                {"id": po_id},
            )
        )


# ================= 内部状态同步 =================
def _sync_po_status(conn, po_id: int) -> None:
    rows_ = rows(
        conn.execute(
            text(
                "SELECT quantity, received_qty FROM purchase_order_lines WHERE po_id=:id"
            ),
            {"id": po_id},
        )
    )
    if not rows_:
        return
    complete = all((r["received_qty"] or 0) >= r["quantity"] for r in rows_)
    status = "received" if complete else "partially_received"
    conn.execute(
        text("UPDATE purchase_orders SET status=:st WHERE id=:id"),
        {"st": status, "id": po_id},
    )


def _sync_po_status_by_receipt(conn, receipt_id: int) -> None:
    po = conn.execute(
        text("SELECT po_id FROM goods_receipts WHERE id=:id"), {"id": receipt_id}
    ).scalar_one_or_none()
    if po is not None:
        _sync_po_status(conn, po)
