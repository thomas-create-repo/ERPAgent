CREATE TABLE IF NOT EXISTS suppliers (
    id                 SERIAL PRIMARY KEY,
    supplier_code      VARCHAR(64) UNIQUE NOT NULL,
    name               VARCHAR(128) NOT NULL,
    contact_person     VARCHAR(64),
    phone              VARCHAR(32),
    email              VARCHAR(128),
    address            VARCHAR(255),
    credit_rating      VARCHAR(8) DEFAULT 'B',
    status             SMALLINT DEFAULT 1,
    tax_id             VARCHAR(32),
    parent_supplier_id INTEGER REFERENCES suppliers(id),
    region             VARCHAR(32),
    payment_terms      VARCHAR(32),
    tags               TEXT[],
    created_at         TIMESTAMP DEFAULT now()
);

CREATE TABLE IF NOT EXISTS parts (
    id                     SERIAL PRIMARY KEY,
    part_code              VARCHAR(64) UNIQUE NOT NULL,
    name                   VARCHAR(128) NOT NULL,
    model                  VARCHAR(64),
    specification          VARCHAR(128),
    unit                   VARCHAR(16) DEFAULT '件',
    purchase_price         NUMERIC(12,2) DEFAULT 0,
    suggested_retail_price NUMERIC(12,2) DEFAULT 0,
    stock_warning_value    INTEGER DEFAULT 0,
    supplier_id            INTEGER REFERENCES suppliers(id),
    category               VARCHAR(64),
    description            TEXT,
    part_type              VARCHAR(32),
    is_critical            BOOLEAN DEFAULT false,
    tags                   TEXT[]
);

CREATE TABLE IF NOT EXISTS warehouses (
    id             SERIAL PRIMARY KEY,
    warehouse_code VARCHAR(16) UNIQUE NOT NULL,
    name           VARCHAR(64) NOT NULL,
    location       VARCHAR(128),
    warehouse_type VARCHAR(16) DEFAULT 'central',
    is_active      BOOLEAN DEFAULT true
);

CREATE TABLE IF NOT EXISTS inventory (
    id            SERIAL PRIMARY KEY,
    part_id       INTEGER NOT NULL REFERENCES parts(id),
    warehouse_id  INTEGER NOT NULL REFERENCES warehouses(id),
    on_hand       INTEGER NOT NULL DEFAULT 0,
    reserved      INTEGER NOT NULL DEFAULT 0,
    in_transit    INTEGER NOT NULL DEFAULT 0,
    safety_stock  INTEGER NOT NULL DEFAULT 0,
    reorder_point INTEGER NOT NULL DEFAULT 0,
    bin_location  VARCHAR(32),
    updated_at    TIMESTAMP DEFAULT now(),
    UNIQUE (part_id, warehouse_id)
);

CREATE TABLE IF NOT EXISTS vehicles (
    id          SERIAL PRIMARY KEY,
    model_code  VARCHAR(32) NOT NULL,
    model_name  VARCHAR(64),
    model_year  SMALLINT NOT NULL,
    variant     VARCHAR(32) NOT NULL DEFAULT 'standard',
    category    VARCHAR(32),
    engine_cc   INTEGER,
    launch_date DATE,
    status      SMALLINT DEFAULT 1,
    UNIQUE (model_code, model_year, variant)
);

CREATE TABLE IF NOT EXISTS bom (
    id             SERIAL PRIMARY KEY,
    vehicle_id     INTEGER NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    part_id        INTEGER NOT NULL REFERENCES parts(id),
    qty_per_unit   NUMERIC(10,3) NOT NULL,
    position       VARCHAR(32),
    is_optional    BOOLEAN DEFAULT false,
    effective_from DATE NOT NULL,
    effective_to   DATE,
    UNIQUE (vehicle_id, part_id, effective_from)
);

CREATE TABLE IF NOT EXISTS supplier_performance (
    id                    SERIAL PRIMARY KEY,
    supplier_id           INTEGER NOT NULL REFERENCES suppliers(id),
    period                CHAR(7) NOT NULL,
    orders_count          INTEGER DEFAULT 0,
    on_time_delivery_rate NUMERIC(5,2),
    quality_pass_rate     NUMERIC(5,2),
    avg_lead_time_days    NUMERIC(6,2),
    price_variance_pct    NUMERIC(6,2),
    score                 NUMERIC(5,2),
    UNIQUE (supplier_id, period)
);

CREATE TABLE IF NOT EXISTS purchase_requisitions (
    id          SERIAL PRIMARY KEY,
    pr_number   VARCHAR(64) UNIQUE NOT NULL,
    requester   VARCHAR(64),
    department  VARCHAR(64),
    status      VARCHAR(16) NOT NULL DEFAULT 'draft',
    needed_by   DATE,
    created_at  TIMESTAMP DEFAULT now(),
    remark      VARCHAR(255)
);

CREATE TABLE IF NOT EXISTS purchase_requisition_lines (
    id           SERIAL PRIMARY KEY,
    pr_id        INTEGER NOT NULL REFERENCES purchase_requisitions(id) ON DELETE CASCADE,
    part_id      INTEGER NOT NULL REFERENCES parts(id),
    quantity     INTEGER NOT NULL,
    target_price NUMERIC(12,2),
    needed_by    DATE,
    status       VARCHAR(16) DEFAULT 'open',
    UNIQUE (pr_id, part_id)
);

CREATE TABLE IF NOT EXISTS rfqs (
    id          SERIAL PRIMARY KEY,
    rfq_number  VARCHAR(64) UNIQUE NOT NULL,
    pr_id       INTEGER REFERENCES purchase_requisitions(id),
    title       VARCHAR(128),
    status      VARCHAR(16) DEFAULT 'draft',
    issue_date  DATE,
    due_date    DATE,
    currency    CHAR(3) DEFAULT 'CNY',
    remark      VARCHAR(255)
);

CREATE TABLE IF NOT EXISTS supplier_quotes (
    id             SERIAL PRIMARY KEY,
    quote_no       VARCHAR(64) UNIQUE NOT NULL,
    rfq_id         INTEGER REFERENCES rfqs(id),
    supplier_id    INTEGER NOT NULL REFERENCES suppliers(id),
    part_id        INTEGER NOT NULL REFERENCES parts(id),
    unit_price     NUMERIC(12,2) NOT NULL,
    currency       CHAR(3) DEFAULT 'CNY',
    unit           VARCHAR(16),
    moq            INTEGER DEFAULT 1,
    lead_time_days INTEGER,
    valid_from     DATE NOT NULL,
    valid_to       DATE,
    is_active      BOOLEAN DEFAULT true,
    quote_type     VARCHAR(16) DEFAULT 'agreement',
    received_at    TIMESTAMP DEFAULT now(),
    note           TEXT,
    tags           TEXT[]
);

CREATE TABLE IF NOT EXISTS rfq_lines (
    id               SERIAL PRIMARY KEY,
    rfq_id           INTEGER NOT NULL REFERENCES rfqs(id) ON DELETE CASCADE,
    part_id          INTEGER NOT NULL REFERENCES parts(id),
    quantity         INTEGER NOT NULL,
    target_price     NUMERIC(12,2),
    awarded_quote_id INTEGER REFERENCES supplier_quotes(id),
    UNIQUE (rfq_id, part_id)
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    id            SERIAL PRIMARY KEY,
    po_number     VARCHAR(64) UNIQUE NOT NULL,
    supplier_id   INTEGER REFERENCES suppliers(id),
    pr_id         INTEGER REFERENCES purchase_requisitions(id),
    rfq_id        INTEGER REFERENCES rfqs(id),
    status        VARCHAR(24) NOT NULL DEFAULT 'draft',
    currency      CHAR(3) DEFAULT 'CNY',
    total_amount  NUMERIC(14,2) DEFAULT 0,
    order_time    TIMESTAMP DEFAULT now(),
    expected_date DATE,
    remark        VARCHAR(255),
    tags          TEXT[]
);

CREATE TABLE IF NOT EXISTS purchase_order_lines (
    id           SERIAL PRIMARY KEY,
    po_id        INTEGER NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    line_no      INTEGER NOT NULL DEFAULT 1,
    part_id      INTEGER NOT NULL REFERENCES parts(id),
    quantity     INTEGER NOT NULL,
    unit_price   NUMERIC(12,2) NOT NULL,
    received_qty INTEGER NOT NULL DEFAULT 0,
    remark       VARCHAR(255),
    UNIQUE (po_id, line_no)
);

CREATE TABLE IF NOT EXISTS goods_receipts (
    id             SERIAL PRIMARY KEY,
    receipt_number VARCHAR(64) UNIQUE NOT NULL,
    po_id          INTEGER NOT NULL REFERENCES purchase_orders(id),
    warehouse_id   INTEGER NOT NULL REFERENCES warehouses(id),
    status         VARCHAR(16) DEFAULT 'draft',
    received_at    TIMESTAMP,
    received_by    VARCHAR(64),
    note           VARCHAR(255)
);

CREATE TABLE IF NOT EXISTS goods_receipt_lines (
    id           SERIAL PRIMARY KEY,
    receipt_id   INTEGER NOT NULL REFERENCES goods_receipts(id) ON DELETE CASCADE,
    po_line_id   INTEGER NOT NULL REFERENCES purchase_order_lines(id),
    part_id      INTEGER NOT NULL REFERENCES parts(id),
    received_qty INTEGER NOT NULL,
    accepted_qty INTEGER NOT NULL DEFAULT 0,
    rejected_qty INTEGER NOT NULL DEFAULT 0,
    UNIQUE (receipt_id, po_line_id)
);

CREATE TABLE IF NOT EXISTS quality_inspections (
    id                SERIAL PRIMARY KEY,
    inspection_number VARCHAR(64) UNIQUE NOT NULL,
    receipt_line_id   INTEGER NOT NULL REFERENCES goods_receipt_lines(id),
    inspected_qty     INTEGER NOT NULL,
    passed_qty        INTEGER NOT NULL,
    defect_qty        INTEGER NOT NULL DEFAULT 0,
    defect_reason     VARCHAR(128),
    result            VARCHAR(16) NOT NULL,
    inspected_at      TIMESTAMP,
    inspector         VARCHAR(64)
);

CREATE TABLE IF NOT EXISTS purchase_returns (
    id            SERIAL PRIMARY KEY,
    return_number VARCHAR(64) UNIQUE NOT NULL,
    po_id         INTEGER NOT NULL REFERENCES purchase_orders(id),
    receipt_id    INTEGER REFERENCES goods_receipts(id),
    supplier_id   INTEGER NOT NULL REFERENCES suppliers(id),
    status        VARCHAR(16) DEFAULT 'draft',
    return_date   DATE,
    reason        VARCHAR(128)
);

CREATE TABLE IF NOT EXISTS purchase_return_lines (
    id            SERIAL PRIMARY KEY,
    return_id     INTEGER NOT NULL REFERENCES purchase_returns(id) ON DELETE CASCADE,
    part_id       INTEGER NOT NULL REFERENCES parts(id),
    quantity      INTEGER NOT NULL,
    unit_price    NUMERIC(12,2),
    inspection_id INTEGER REFERENCES quality_inspections(id),
    reason        VARCHAR(128)
);

CREATE TABLE IF NOT EXISTS stock_movements (
    id            BIGSERIAL PRIMARY KEY,
    part_id       INTEGER NOT NULL REFERENCES parts(id),
    warehouse_id  INTEGER NOT NULL REFERENCES warehouses(id),
    movement_type VARCHAR(16) NOT NULL,
    quantity      INTEGER NOT NULL,
    unit_cost     NUMERIC(12,2),
    ref_type      VARCHAR(16),
    ref_id        INTEGER,
    occurred_at   TIMESTAMP NOT NULL DEFAULT now(),
    operator      VARCHAR(64),
    note          VARCHAR(255)
);

CREATE INDEX IF NOT EXISTS idx_suppliers_name ON suppliers (name);
CREATE INDEX IF NOT EXISTS idx_suppliers_tax_id ON suppliers (tax_id);
CREATE INDEX IF NOT EXISTS idx_parts_category ON parts (category);
CREATE INDEX IF NOT EXISTS idx_parts_supplier ON parts (supplier_id);
CREATE INDEX IF NOT EXISTS idx_inventory_warehouse ON inventory (warehouse_id);
CREATE INDEX IF NOT EXISTS idx_inventory_part ON inventory (part_id);
CREATE INDEX IF NOT EXISTS idx_bom_part ON bom (part_id);
CREATE INDEX IF NOT EXISTS idx_quotes_part_active ON supplier_quotes (part_id, is_active);
CREATE INDEX IF NOT EXISTS idx_quotes_supplier ON supplier_quotes (supplier_id);
CREATE INDEX IF NOT EXISTS idx_perf_supplier ON supplier_performance (supplier_id);
CREATE INDEX IF NOT EXISTS idx_pr_lines_pr ON purchase_requisition_lines (pr_id);
CREATE INDEX IF NOT EXISTS idx_rfq_lines_rfq ON rfq_lines (rfq_id);
CREATE INDEX IF NOT EXISTS idx_po_supplier ON purchase_orders (supplier_id);
CREATE INDEX IF NOT EXISTS idx_po_time ON purchase_orders (order_time);
CREATE INDEX IF NOT EXISTS idx_po_status ON purchase_orders (status);
CREATE INDEX IF NOT EXISTS idx_po_lines_po ON purchase_order_lines (po_id);
CREATE INDEX IF NOT EXISTS idx_po_lines_part ON purchase_order_lines (part_id);
CREATE INDEX IF NOT EXISTS idx_receipts_po ON goods_receipts (po_id);
CREATE INDEX IF NOT EXISTS idx_receipt_lines_receipt ON goods_receipt_lines (receipt_id);
CREATE INDEX IF NOT EXISTS idx_receipt_lines_po_line ON goods_receipt_lines (po_line_id);
CREATE INDEX IF NOT EXISTS idx_inspections_line ON quality_inspections (receipt_line_id);
CREATE INDEX IF NOT EXISTS idx_returns_po ON purchase_returns (po_id);
CREATE INDEX IF NOT EXISTS idx_movements_part_time ON stock_movements (part_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_movements_wh_time ON stock_movements (warehouse_id, occurred_at);
