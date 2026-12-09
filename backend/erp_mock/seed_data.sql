SELECT setseed(0.42);

INSERT INTO warehouses (warehouse_code, name, location, warehouse_type, is_active) VALUES
    ('WH-01', '上海总仓', '上海市浦东新区', 'central', true),
    ('WH-02', '重庆分仓', '重庆市渝北区', 'regional', true),
    ('WH-03', '广州分仓', '广州市黄埔区', 'regional', true);

INSERT INTO suppliers
    (supplier_code, name, contact_person, phone, email, address, credit_rating,
     status, tax_id, region, payment_terms, tags)
VALUES
    ('SUP-001', '博世（中国）汽车部件', '张伟', '021-88880001', 'sales@bosch.cn',
     '上海市浦东新区金桥路1号', 'A', 1, '91310115MA1K0001X', '华东', '月结60天', ARRAY['seed']),
    ('SUP-002', '电装（中国）投资', '李娜', '021-88880002', 'sales@denso.cn',
     '上海市闵行区申北路2号', 'A', 1, '91310112MA1K0002X', '华东', '月结60天', ARRAY['seed']),
    ('SUP-003', '杭州万向传动', '王强', '0571-88880003', 'sales@wanxiang.cn',
     '浙江省杭州市萧山区3号', 'B', 1, '91330109MA2H0003X', '华东', '月结45天', ARRAY['seed']),
    ('SUP-004', '宁波拓普减震', '赵敏', '0574-88880004', 'sales@tuopu.cn',
     '浙江省宁波市北仑区4号', 'B', 1, '91330206MA2H0004X', '华东', '月结45天', ARRAY['seed']),
    ('SUP-005', '潍坊盛瑞动力', '陈杰', '0536-88880005', 'sales@shengrui.cn',
     '山东省潍坊市高新区5号', 'C', 0, '91370700MA3C0005X', '华北', '预付30%', ARRAY['seed','stopped']),
    ('SUP-006', '上海天合制动', '刘洋', '021-88880006', 'sales@trw.cn',
     '上海市嘉定区6号', 'A', 1, '91310114MA1K0006X', '华东', '月结60天', ARRAY['seed']),
    ('SUP-007', '华胜机械制造', '周明', '0571-88880007', 'sales@huasheng.cn',
     '杭州市余杭区7号', 'B', 1, '91330110MA2H0007X', '华东', '月结30天', ARRAY['seed']),
    ('SUP-008', '恒达配件', '孙丽', '0755-88880008', 'sales@hengda.cn',
     '深圳市宝安区8号', 'A', 1, '91440300MA5F0008X', '华南', '月结60天', ARRAY['seed']),
    ('SUP-009', '金轮零部件', '吴军', '0531-88880009', 'sales@jinlun.cn',
     '济南市历城区9号', 'A', 1, '91370112MA3D0009X', '华北', '月结45天', ARRAY['seed']),
    ('SUP-010', '远航橡塑', '郑涛', '0371-88880010', 'sales@yuanhang.cn',
     '郑州市中原区10号', 'B', 1, '91410102MA3X0010X', '华中', '月结30天', ARRAY['seed']),
    ('SUP-011', '中信摩配', '冯艳', '010-88880011', 'sales@zhongxin.cn',
     '北京市大兴区11号', 'A', 1, '91110115MA0K0011X', '华北', '月结60天', ARRAY['seed']),
    ('SUP-012', '川渝减震', '何伟', '028-88880012', 'sales@chuanyu.cn',
     '成都市双流区12号', 'B', 1, '91510122MA6C0012X', '西南', '月结45天', ARRAY['seed']),
    ('SUP-013', '雷石制动', '唐敏', '023-88880013', 'sales@leishi.cn',
     '重庆市渝北区13号', 'A', 1, '91500112MA5U0013X', '西南', '月结60天', ARRAY['seed']),
    ('SUP-014', '安特传动', '蒋波', '020-88880014', 'sales@ante.cn',
     '广州市黄埔区14号', 'A', 1, '91440112MA5C0014X', '华南', '月结60天', ARRAY['seed']),
    ('SUP-021', '宁波华翔摩配', '徐磊', '0574-8888021', 'sales@huaxiang.cn',
     '宁波市鄞州区21号', 'B', 1, '91330200MA2H001X', '华东', '月结30天', ARRAY['seed','duplicate']),
    ('SUP-221', '宁波华翔摩托车配件有限公司', '徐磊', '0574-8888021', 'sales@huaxiang.cn',
     '宁波市鄞州区21号', 'B', 1, '91330200MA2H001X', '华东', '月结30天', ARRAY['seed','duplicate']),
    ('SUP-118', '台州信质电机', '林峰', '0576-8888118', NULL,
     '台州市椒江区118号', 'A', 1, '91331002MA2D0018X', '华东', '月结60天', ARRAY['seed','scenario:quality']),
    ('SUP-207', '重庆秋田齿轮', '黄勇', '023-8888207', 'sales@qiutian.cn',
     '重庆市巴南区207号', 'A', 1, '91500113MA5U0207X', '西南', '月结45天', ARRAY['seed','scenario:quote']);

INSERT INTO parts
    (part_code, name, model, specification, unit, purchase_price,
     suggested_retail_price, stock_warning_value, supplier_id, category,
     description, part_type, is_critical, tags)
SELECT
    v.part_code, v.name, v.model, v.specification, v.unit, v.purchase_price,
    v.suggested_retail_price, v.stock_warning_value, s.id, v.category,
    v.description, v.part_type, v.is_critical, v.tags
FROM (VALUES
    ('P-001', '铱金火花塞', 'IX-24', 'M10x1.0', '个', 12.50, 25.00, 100, 'SUP-002', '发动机系统', '高原点火稳定，耐久 3 万公里', '标准件', false, ARRAY['seed']),
    ('P-002', '空气滤芯', 'AF-110', '通用型', '个', 8.00, 18.00, 80, 'SUP-002', '发动机系统', '高密度滤纸，过滤效率高', '易耗件', false, ARRAY['seed']),
    ('P-003', '机油滤芯', 'OF-200', '旋装式', '个', 6.50, 15.00, 120, 'SUP-002', '发动机系统', '适配 125cc-250cc 车型', '易耗件', false, ARRAY['seed']),
    ('P-004', '前制动片', 'BP-F01', '烧结金属', '套', 22.00, 45.00, 60, 'SUP-001', '制动系统', '高温抗衰减，湿态制动稳定', '易耗件', false, ARRAY['seed']),
    ('P-005', '后制动片', 'BP-R01', '烧结金属', '套', 20.00, 40.00, 60, 'SUP-001', '制动系统', '低噪音配方', '易耗件', false, ARRAY['seed']),
    ('P-006', '制动油管', 'BH-300', '不锈钢编织', '根', 35.00, 68.00, 30, 'SUP-006', '制动系统', '耐高压，抗老化', '标准件', false, ARRAY['seed']),
    ('P-007', '活塞环', 'PR-150', '150cc', '组', 18.00, 36.00, 50, 'SUP-005', '发动机系统', '耐磨合金铸铁', '标准件', true, ARRAY['seed']),
    ('P-008', '气缸垫', 'CG-150', '150cc', '片', 9.00, 20.00, 70, 'SUP-005', '发动机系统', '耐高温密封', '易耗件', false, ARRAY['seed']),
    ('P-009', '驱动链条', 'CH-428', '428H-120L', '条', 28.00, 55.00, 40, 'SUP-003', '传动系统', '高强度合金钢', '标准件', false, ARRAY['seed']),
    ('P-010', '链轮', 'SP-428', '14T/38T', '套', 32.00, 60.00, 35, 'SUP-003', '传动系统', '齿面淬火处理', '标准件', false, ARRAY['seed']),
    ('P-011', '前减震器', 'SH-F01', '倒置式', '对', 210.00, 380.00, 15, 'SUP-004', '悬挂系统', '可调阻尼', '大件', true, ARRAY['seed']),
    ('P-012', '后减震器', 'SH-R01', '双弹簧', '对', 180.00, 320.00, 15, 'SUP-004', '悬挂系统', '氮气减震', '大件', true, ARRAY['seed']),
    ('P-013', 'LED 前照灯', 'HL-500', '12V 35W', '个', 45.00, 90.00, 25, 'SUP-002', '电气系统', '高亮聚光', '标准件', false, ARRAY['seed']),
    ('P-014', '蓄电池', 'BT-7A', '12V 7Ah', '个', 65.00, 120.00, 20, 'SUP-002', '电气系统', '免维护胶体', '标准件', true, ARRAY['seed']),
    ('P-015', '离合器片', 'CP-200', '湿式多片', '套', 40.00, 78.00, 25, 'SUP-005', '传动系统', '耐高温摩擦材料', '易耗件', false, ARRAY['seed']),
    ('P-016', '点火线圈', 'DG-200', '高能型', '个', 55.00, 110.00, 30, 'SUP-011', '发动机系统', '高能点火，油耗更低', '标准件', false, ARRAY['seed']),
    ('P-017', '节气门', 'TB-125', '电子式', '个', 95.00, 190.00, 15, 'SUP-011', '发动机系统', '电子节气门，响应灵敏', '标准件', true, ARRAY['seed']),
    ('P-018', '氧传感器', 'OS-01', '前氧', '个', 88.00, 176.00, 20, 'SUP-008', '发动机系统', '闭环控制，空燃比精确', '标准件', false, ARRAY['seed']),
    ('P-019', '起动机', 'ST-7', '12V', '台', 160.00, 320.00, 10, 'SUP-008', '发动机系统', '大扭矩启动马达', '大件', true, ARRAY['seed']),
    ('P-020', '曲轴', 'CR-150', '150cc', '根', 240.00, 480.00, 8, 'SUP-009', '发动机系统', '锻钢材质，动平衡精密', '大件', true, ARRAY['seed']),
    ('P-021', '鼓式制动鼓', 'DR-01', '后轮', '个', 120.00, 240.00, 12, 'SUP-013', '制动系统', '高强度铸铁', '标准件', false, ARRAY['seed']),
    ('P-022', '制动主缸', 'MC-250', '通用', '个', 75.00, 150.00, 15, 'SUP-013', '制动系统', '铝合金缸体，耐磨损', '标准件', true, ARRAY['seed']),
    ('P-023', '刹车盘', 'RD-200', '前轮通风盘', '片', 68.00, 136.00, 20, 'SUP-013', '制动系统', '通风散热，抗热衰减', '标准件', false, ARRAY['seed']),
    ('P-024', '传动轴', 'AX-01', '后轮', '根', 140.00, 280.00, 8, 'SUP-014', '传动系统', '高强度合金轴', '大件', true, ARRAY['seed']),
    ('P-025', '万向节', 'UV-01', '十字轴', '个', 45.00, 90.00, 25, 'SUP-014', '传动系统', '耐磨十字轴承', '标准件', false, ARRAY['seed']),
    ('P-026', '后桥齿轮', 'GR-01', '40:8', '套', 130.00, 260.00, 10, 'SUP-009', '传动系统', '渗碳淬火齿轮组', '标准件', true, ARRAY['seed']),
    ('P-027', '前叉油封', 'OS-33', '33mm', '个', 22.00, 44.00, 40, 'SUP-012', '悬挂系统', '耐油耐压密封圈', '易耗件', false, ARRAY['seed']),
    ('P-028', '减震弹簧', 'SP-44', '渐进式', '根', 35.00, 70.00, 30, 'SUP-012', '悬挂系统', '渐进式刚度，舒适耐用', '标准件', false, ARRAY['seed']),
    ('P-029', '转向灯', 'TL-12', '12V', '个', 15.00, 30.00, 50, 'SUP-007', '电气系统', '高亮 LED 灯珠', '易耗件', false, ARRAY['seed']),
    ('P-030', '启动继电器', 'RL-01', '12V 30A', '个', 18.00, 36.00, 60, 'SUP-007', '电气系统', '大电流继电器', '标准件', false, ARRAY['seed']),
    ('P-0101', '发动机活塞', 'PS-150', '150cc', '件', 42.00, 84.00, 30, 'SUP-009', '发动机系统', '锻造铝活塞', '标准件', true, ARRAY['seed']),
    ('P-0102', '进气门', 'IV-150', '150cc', '件', 18.00, 36.00, 40, 'SUP-009', '发动机系统', '耐高温合金钢', '标准件', true, ARRAY['seed']),
    ('P-0103', '排气门', 'EV-150', '150cc', '件', 20.00, 40.00, 40, 'SUP-009', '发动机系统', '耐高温合金钢', '标准件', true, ARRAY['seed']),
    ('P-0104', '前制动盘', 'RD-250', NULL, '件', 38.00, 76.00, 50, 'SUP-013', '制动系统', '场景：缺失规格、过时标准成本、冲突报价', '标准件', true, ARRAY['seed','scenario:quote','scenario:missing']),
    ('P-0105', '后制动盘', 'RD-251', '240mm', '件', 32.00, 64.00, 40, 'SUP-013', '制动系统', '后轮通风盘', '标准件', false, ARRAY['seed']),
    ('P-0106', '制动卡钳', 'BC-250', '双活塞', '件', 96.00, 192.00, 20, 'SUP-013', '制动系统', '铝合金卡钳', '标准件', true, ARRAY['seed']),
    ('P-0107', '车身主线束', 'WH-250', '250cc 全车线', '米', 12.00, 24.00, 100, 'SUP-118', '电气系统', '场景：BOM 用米、零件用米、报价用卷', '标准件', true, ARRAY['seed','scenario:uom','scenario:shortage']),
    ('P-0108', '高压点火线', 'HL-250', '7mm', '米', 9.00, 18.00, 80, 'SUP-118', '电气系统', '耐高温硅胶线', '标准件', false, ARRAY['seed']),
    ('P-0109', '后轮轴承', 'BR-6204', '6204-2RS', '个', 24.00, 48.00, 60, 'SUP-207', '传动系统', '双面密封轴承', '标准件', false, ARRAY['seed']),
    ('P-0110', '前轮轴承', 'BR-6203', '6203-2RS', '个', 22.00, 44.00, 60, 'SUP-207', '传动系统', '双面密封轴承', '标准件', false, ARRAY['seed']),
    ('P-0111', '车架衬套', 'BS-250', '橡胶', '个', 8.00, 16.00, 100, 'SUP-010', '悬挂系统', '减震橡胶衬套', '易耗件', false, ARRAY['seed']),
    ('P-0112', '后轮轴承（加强）', 'BR-6205', '6205-2RS', '个', 26.00, 52.00, 40, 'SUP-207', '传动系统', '场景：单仓低于安全库存', '标准件', true, ARRAY['seed','scenario:warehouse'])
) AS v(part_code, name, model, specification, unit, purchase_price,
       suggested_retail_price, stock_warning_value, supplier_code, category,
       description, part_type, is_critical, tags)
JOIN suppliers s ON s.supplier_code = v.supplier_code
ON CONFLICT (part_code) DO NOTHING;

INSERT INTO vehicles (model_code, model_name, model_year, variant, category, engine_cc, launch_date, status) VALUES
    ('M-125A', '骑士 125', 2024, 'standard', 'street', 125, '2024-01-15', 1),
    ('M-125A', '骑士 125', 2025, 'standard', 'street', 125, '2025-01-10', 1),
    ('M-150A', '骑士 150', 2025, 'standard', 'street', 150, '2025-02-20', 1),
    ('M-250A', '巡航 250', 2025, 'standard', 'cruiser', 250, '2025-03-01', 1),
    ('S-400', '街霸 400', 2025, 'standard', 'street', 400, '2025-04-12', 1),
    ('C-800', '远征 800', 2025, 'standard', 'cruiser', 800, '2025-05-06', 1)
ON CONFLICT (model_code, model_year, variant) DO NOTHING;

INSERT INTO bom (vehicle_id, part_id, qty_per_unit, position, is_optional, effective_from, effective_to)
SELECT v.id, p.id, x.qty_per_unit, x.position, x.is_optional, x.effective_from, NULL
FROM (VALUES
    ('M-250A', 2025, 'P-001', 1.000, '点火', false, DATE '2025-03-01'),
    ('M-250A', 2025, 'P-004', 2.000, '前制动', false, DATE '2025-03-01'),
    ('M-250A', 2025, 'P-007', 1.000, '发动机', false, DATE '2025-03-01'),
    ('M-250A', 2025, 'P-009', 1.000, '传动', false, DATE '2025-03-01'),
    ('M-250A', 2025, 'P-0104', 1.000, '前制动盘', false, DATE '2025-03-01'),
    ('M-250A', 2025, 'P-0107', 2.000, '全车线束', false, DATE '2025-03-01'),
    ('M-250A', 2025, 'P-0112', 2.000, '后轮', false, DATE '2025-03-01'),
    ('M-250A', 2025, 'P-014', 1.000, '电气', false, DATE '2025-03-01'),
    ('M-125A', 2025, 'P-001', 1.000, '点火', false, DATE '2025-01-10'),
    ('M-125A', 2025, 'P-002', 1.000, '进气', false, DATE '2025-01-10'),
    ('M-125A', 2025, 'P-004', 1.000, '前制动', false, DATE '2025-01-10'),
    ('M-125A', 2025, 'P-009', 1.000, '传动', false, DATE '2025-01-10'),
    ('M-125A', 2025, 'P-0107', 1.200, '全车线束', false, DATE '2025-01-10')
) AS x(model_code, model_year, part_code, qty_per_unit, position, is_optional, effective_from)
JOIN vehicles v ON v.model_code = x.model_code AND v.model_year = x.model_year AND v.variant = 'standard'
JOIN parts p ON p.part_code = x.part_code
ON CONFLICT (vehicle_id, part_id, effective_from) DO NOTHING;

INSERT INTO inventory
    (part_id, warehouse_id, on_hand, reserved, in_transit,
     safety_stock, reorder_point, bin_location)
SELECT p.id, w.id, x.on_hand, x.reserved, x.in_transit,
       x.safety_stock, x.safety_stock + 10, x.bin_location
FROM (VALUES
    ('P-0104', 'WH-01', 120, 10, 0, 50, 'B-01-01'),
    ('P-0104', 'WH-02', 20, 0, 0, 30, 'B-01-02'),
    ('P-0104', 'WH-03', 10, 0, 0, 20, 'B-01-03'),
    ('P-0107', 'WH-01', 500, 30, 80, 0, 'C-01-01'),
    ('P-0107', 'WH-02', 100, 0, 0, 0, 'C-01-02'),
    ('P-0107', 'WH-03', 20, 0, 0, 0, 'C-01-03'),
    ('P-0112', 'WH-01', 80, 5, 0, 10, 'D-01-01'),
    ('P-0112', 'WH-02', 10, 0, 0, 50, 'D-01-02'),
    ('P-0112', 'WH-03', 0, 0, 0, 10, 'D-01-03')
) AS x(part_code, warehouse_code, on_hand, reserved, in_transit, safety_stock, bin_location)
JOIN parts p ON p.part_code = x.part_code
JOIN warehouses w ON w.warehouse_code = x.warehouse_code
ON CONFLICT (part_id, warehouse_id) DO NOTHING;

INSERT INTO supplier_quotes
    (quote_no, rfq_id, supplier_id, part_id, unit_price, currency, unit, moq,
     lead_time_days, valid_from, valid_to, is_active, quote_type, received_at, note, tags)
SELECT v.quote_no, NULL, s.id, p.id, v.unit_price, 'CNY', v.unit, v.moq,
       v.lead_time_days, v.valid_from, v.valid_to, v.is_active, 'agreement',
       v.received_at, v.note, v.tags
FROM (VALUES
    ('Q2025-0001', 'SUP-005', 'P-0104', 41.00, '件', 100, NULL, DATE '2024-01-01', DATE '2025-12-31', true,  TIMESTAMP '2024-01-05 09:00:00', '已过期但 is_active 仍为 true', ARRAY['scenario:quote','stale']),
    ('Q2025-0002', 'SUP-118', 'P-0104', 44.50, '件', 200, 12, DATE '2025-01-01', DATE '2027-12-31', true,  TIMESTAMP '2025-01-08 10:00:00', '当前最低有效报价之一', ARRAY['scenario:quote']),
    ('Q2025-0003', 'SUP-207', 'P-0104', 43.00, '件', 300, 20, DATE '2025-01-01', DATE '2027-12-31', true,  TIMESTAMP '2025-01-09 11:00:00', '交期较长', ARRAY['scenario:quote']),
    ('Q2025-0005', 'SUP-118', 'P-0107', 12.50, '卷', 50, 15, DATE '2025-01-01', DATE '2027-12-31', true,  TIMESTAMP '2025-01-11 09:00:00', '报价单位卷，零件单位米', ARRAY['scenario:uom']),
    ('Q2025-0006', 'SUP-207', 'P-0107', 13.20, '米', 100, 18, DATE '2025-01-01', DATE '2027-12-31', true,  TIMESTAMP '2025-01-12 09:00:00', '按米报价', ARRAY['scenario:uom']),
    ('Q2025-0007', 'SUP-207', 'P-0112', 27.50, '个', 100, 14, DATE '2025-01-01', DATE '2027-12-31', true,  TIMESTAMP '2025-01-13 09:00:00', '加强型轴承', ARRAY['scenario:warehouse'])
) AS v(quote_no, supplier_code, part_code, unit_price, unit, moq, lead_time_days,
       valid_from, valid_to, is_active, received_at, note, tags)
JOIN suppliers s ON s.supplier_code = v.supplier_code
JOIN parts p ON p.part_code = v.part_code
ON CONFLICT (quote_no) DO NOTHING;

INSERT INTO supplier_performance
    (supplier_id, period, orders_count, on_time_delivery_rate,
     quality_pass_rate, avg_lead_time_days, price_variance_pct, score)
SELECT s.id, to_char(make_date(2025, m, 1), 'YYYY-MM'), 8 + (m % 5),
       88.00, 62.00, 16.50, 4.20, 65.00
FROM suppliers s
CROSS JOIN generate_series(1, 12) AS m
WHERE s.supplier_code = 'SUP-118'
ON CONFLICT (supplier_id, period) DO NOTHING;

INSERT INTO purchase_requisitions
    (pr_number, requester, department, status, needed_by, created_at, remark)
VALUES
    ('PR-2025-0001', '王工', '采购部', 'approved', DATE '2026-01-15', TIMESTAMP '2025-12-20 09:00:00', 'M-250A 2025 备料'),
    ('PR-2025-0002', '李工', '生产部', 'submitted', DATE '2026-02-01', TIMESTAMP '2025-12-22 10:00:00', '后轮轴承补货'),
    ('PR-2025-0003', '赵工', '研发部', 'draft', DATE '2026-03-01', TIMESTAMP '2025-12-28 14:00:00', '样车试制')
ON CONFLICT (pr_number) DO NOTHING;

INSERT INTO purchase_requisition_lines (pr_id, part_id, quantity, target_price, needed_by, status)
SELECT pr.id, p.id, x.quantity, x.target_price, x.needed_by, 'open'
FROM (VALUES
    ('PR-2025-0001', 'P-0104', 1000, 43.00, DATE '2026-01-15'),
    ('PR-2025-0001', 'P-0107', 2000, 12.80, DATE '2026-01-15'),
    ('PR-2025-0002', 'P-0112', 500, 27.00, DATE '2026-02-01'),
    ('PR-2025-0003', 'P-001', 300, 12.00, DATE '2026-03-01')
) AS x(pr_number, part_code, quantity, target_price, needed_by)
JOIN purchase_requisitions pr ON pr.pr_number = x.pr_number
JOIN parts p ON p.part_code = x.part_code
ON CONFLICT (pr_id, part_id) DO NOTHING;

INSERT INTO rfqs (rfq_number, pr_id, title, status, issue_date, due_date, currency, remark)
SELECT x.rfq_number, pr.id, x.title, x.status, x.issue_date, x.due_date, 'CNY', x.remark
FROM (VALUES
    ('RFQ-2025-0001', 'PR-2025-0001', 'M-250A 制动/线束询价', 'sent', DATE '2025-12-21', DATE '2025-12-31', '已向 3 家供应商发出'),
    ('RFQ-2025-0002', 'PR-2025-0002', '后轮轴承询价', 'awarded', DATE '2025-12-23', DATE '2025-12-30', '已授标')
) AS x(rfq_number, pr_number, title, status, issue_date, due_date, remark)
JOIN purchase_requisitions pr ON pr.pr_number = x.pr_number
ON CONFLICT (rfq_number) DO NOTHING;

INSERT INTO rfq_lines (rfq_id, part_id, quantity, target_price, awarded_quote_id)
SELECT r.id, p.id, x.quantity, x.target_price, NULL
FROM (VALUES
    ('RFQ-2025-0001', 'P-0104', 1000, 43.00),
    ('RFQ-2025-0001', 'P-0107', 2000, 12.80),
    ('RFQ-2025-0002', 'P-0112', 500, 27.00)
) AS x(rfq_number, part_code, quantity, target_price)
JOIN rfqs r ON r.rfq_number = x.rfq_number
JOIN parts p ON p.part_code = x.part_code
ON CONFLICT (rfq_id, part_id) DO NOTHING;

UPDATE supplier_quotes q
SET rfq_id = r.id, quote_type = 'rfq'
FROM rfqs r
WHERE r.rfq_number = 'RFQ-2025-0001'
  AND q.quote_no IN ('Q2025-0002', 'Q2025-0003', 'Q2025-0005', 'Q2025-0006');

INSERT INTO purchase_orders
    (po_number, total_amount, status, remark, order_time, supplier_id,
     pr_id, rfq_id, expected_date, tags)
SELECT x.po_number, 0, x.status, x.remark, x.order_time, s.id,
       pr.id, r.id, x.expected_date, x.tags
FROM (VALUES
    ('PO2026-0001', 'sent', '正常在途', TIMESTAMP '2026-01-05 09:00:00', 'SUP-118', 'PR-2025-0001', 'RFQ-2025-0001', DATE '2026-01-20', ARRAY['seed']),
    ('PO2026-0002', 'closed', '已完成', TIMESTAMP '2025-11-01 10:00:00', 'SUP-207', NULL, NULL, DATE '2025-11-15', ARRAY['seed']),
    ('PO2026-0003', 'partially_received', '部分收货，等待二批', TIMESTAMP '2026-01-15 09:30:00', 'SUP-118', 'PR-2025-0001', 'RFQ-2025-0001', DATE '2026-02-01', ARRAY['seed']),
    ('PO2026-0004', 'closed', '迟到交付', TIMESTAMP '2025-05-01 08:30:00', 'SUP-118', 'PR-2025-0001', 'RFQ-2025-0001', DATE '2025-06-01', ARRAY['seed']),
    ('PO2026-0005', 'cancelled', '已取消', TIMESTAMP '2026-02-01 11:00:00', 'SUP-005', NULL, NULL, DATE '2026-02-15', ARRAY['seed']),
    ('PO2026-0006', 'pending', '待审批：重复供应商报价', TIMESTAMP '2026-02-10 15:00:00', 'SUP-021', NULL, NULL, DATE '2026-02-25', ARRAY['seed'])
) AS x(po_number, status, remark, order_time, supplier_code, pr_number, rfq_number,
       expected_date, tags)
JOIN suppliers s ON s.supplier_code = x.supplier_code
LEFT JOIN purchase_requisitions pr ON pr.pr_number = x.pr_number
LEFT JOIN rfqs r ON r.rfq_number = x.rfq_number
ON CONFLICT (po_number) DO NOTHING;

INSERT INTO purchase_order_lines (po_id, part_id, quantity, unit_price, remark, line_no, received_qty)
SELECT o.id, p.id, x.quantity, x.unit_price, x.remark, x.line_no, 0
FROM (VALUES
    ('PO2026-0001', 'P-0104', 100, 44.50, '前制动盘', 1),
    ('PO2026-0001', 'P-0107', 200, 12.50, '主线束', 2),
    ('PO2026-0002', 'P-0112', 50, 27.50, '后轮轴承', 1),
    ('PO2026-0003', 'P-0104', 1000, 44.50, '分两批收货', 1),
    ('PO2026-0003', 'P-0107', 100, 12.50, '随单线束', 2),
    ('PO2026-0004', 'P-0104', 200, 44.50, '迟到交付', 1),
    ('PO2026-0005', 'P-0112', 30, 27.50, '已取消', 1),
    ('PO2026-0006', 'P-0104', 10, 42.00, '重复供应商', 1)
) AS x(po_number, part_code, quantity, unit_price, remark, line_no)
JOIN purchase_orders o ON o.po_number = x.po_number
JOIN parts p ON p.part_code = x.part_code
ON CONFLICT DO NOTHING;

INSERT INTO goods_receipts
    (receipt_number, po_id, warehouse_id, status, received_at, received_by, note)
SELECT x.receipt_number, o.id, w.id, 'posted', x.received_at, x.received_by, x.note
FROM (VALUES
    ('GR-2026-0003A', 'PO2026-0003', 'WH-01', TIMESTAMP '2026-02-05 10:00:00', '张仓管', '场景3：第一批 600'),
    ('GR-2026-0003B', 'PO2026-0003', 'WH-01', TIMESTAMP '2026-02-20 10:00:00', '张仓管', '场景3：第二批 400'),
    ('GR-2026-0004', 'PO2026-0004', 'WH-02', TIMESTAMP '2025-06-18 09:00:00', '李仓管', '场景7：迟到 17 天')
) AS x(receipt_number, po_number, warehouse_code, received_at, received_by, note)
JOIN purchase_orders o ON o.po_number = x.po_number
JOIN warehouses w ON w.warehouse_code = x.warehouse_code
ON CONFLICT (receipt_number) DO NOTHING;

INSERT INTO goods_receipt_lines
    (receipt_id, po_line_id, part_id, received_qty, accepted_qty, rejected_qty)
SELECT r.id, d.id, d.part_id, x.received_qty, x.accepted_qty, x.rejected_qty
FROM (VALUES
    ('GR-2026-0003A', 'PO2026-0003', 'P-0104', 600, 560, 40),
    ('GR-2026-0003A', 'PO2026-0003', 'P-0107', 100, 100, 0),
    ('GR-2026-0003B', 'PO2026-0003', 'P-0104', 400, 400, 0),
    ('GR-2026-0004', 'PO2026-0004', 'P-0104', 200, 200, 0)
) AS x(receipt_number, po_number, part_code, received_qty, accepted_qty, rejected_qty)
JOIN goods_receipts r ON r.receipt_number = x.receipt_number
JOIN purchase_orders o ON o.po_number = x.po_number
JOIN purchase_order_lines d ON d.po_id = o.id
JOIN parts p ON p.id = d.part_id AND p.part_code = x.part_code
ON CONFLICT (receipt_id, po_line_id) DO NOTHING;

INSERT INTO quality_inspections
    (inspection_number, receipt_line_id, inspected_qty, passed_qty, defect_qty,
     defect_reason, result, inspected_at, inspector)
SELECT x.inspection_number, rl.id, x.inspected_qty, x.passed_qty, x.defect_qty,
       x.defect_reason, x.result, x.inspected_at, x.inspector
FROM (VALUES
    ('QI-2026-0003', 'GR-2026-0003A', 'P-0104', 600, 560, 40, '制动盘表面划伤', 'partial', TIMESTAMP '2026-02-05 14:00:00', '质检-刘'),
    ('QI-2026-0004', 'GR-2026-0003A', 'P-0107', 100, 100, 0, NULL, 'pass', TIMESTAMP '2026-02-05 14:30:00', '质检-刘'),
    ('QI-2026-0005', 'GR-2026-0004', 'P-0104', 200, 200, 0, NULL, 'pass', TIMESTAMP '2025-06-18 15:00:00', '质检-王')
) AS x(inspection_number, receipt_number, part_code, inspected_qty, passed_qty,
       defect_qty, defect_reason, result, inspected_at, inspector)
JOIN goods_receipts r ON r.receipt_number = x.receipt_number
JOIN goods_receipt_lines rl ON rl.receipt_id = r.id
JOIN parts p ON p.id = rl.part_id AND p.part_code = x.part_code
ON CONFLICT (inspection_number) DO NOTHING;

INSERT INTO purchase_returns
    (return_number, po_id, receipt_id, supplier_id, status, return_date, reason)
SELECT 'RET-2026-0003', o.id, r.id, s.id, 'shipped', DATE '2026-02-10', '质检不合格'
FROM purchase_orders o
JOIN goods_receipts r ON r.receipt_number = 'GR-2026-0003A'
JOIN suppliers s ON s.supplier_code = 'SUP-118'
WHERE o.po_number = 'PO2026-0003'
ON CONFLICT (return_number) DO NOTHING;

INSERT INTO purchase_return_lines
    (return_id, part_id, quantity, unit_price, inspection_id, reason)
SELECT pr.id, p.id, 40, 44.50, qi.id, '制动盘表面划伤'
FROM purchase_returns pr
JOIN parts p ON p.part_code = 'P-0104'
JOIN quality_inspections qi ON qi.inspection_number = 'QI-2026-0003'
WHERE pr.return_number = 'RET-2026-0003'
ON CONFLICT DO NOTHING;

INSERT INTO stock_movements
    (part_id, warehouse_id, movement_type, quantity, unit_cost,
     ref_type, ref_id, occurred_at, operator, note)
SELECT p.id, w.id, x.movement_type, x.quantity, x.unit_cost,
       x.ref_type, x.ref_id, x.occurred_at, 'system', x.note
FROM (VALUES
    ('P-0104', 'WH-01', 'receipt', 560, 44.50, 'receipt', NULL::integer, TIMESTAMP '2026-02-05 10:00:00', '场景3 第一批合格入库'),
    ('P-0107', 'WH-01', 'receipt', 100, 12.50, 'receipt', NULL::integer, TIMESTAMP '2026-02-05 10:00:00', '场景3 线束入库'),
    ('P-0104', 'WH-01', 'return', -40, 44.50, 'return', NULL::integer, TIMESTAMP '2026-02-10 10:00:00', '场景3 不合格退回'),
    ('P-0104', 'WH-01', 'receipt', 400, 44.50, 'receipt', NULL::integer, TIMESTAMP '2026-02-20 10:00:00', '场景3 第二批入库'),
    ('P-0104', 'WH-02', 'receipt', 200, 44.50, 'receipt', NULL::integer, TIMESTAMP '2025-06-18 09:00:00', '场景7 迟到入库')
) AS x(part_code, warehouse_code, movement_type, quantity, unit_cost,
       ref_type, ref_id, occurred_at, note)
JOIN parts p ON p.part_code = x.part_code
JOIN warehouses w ON w.warehouse_code = x.warehouse_code;

INSERT INTO suppliers
    (supplier_code, name, contact_person, phone, email, address, credit_rating,
     status, tax_id, region, payment_terms, tags)
SELECT
    'SUP-' || lpad(n::text, 3, '0'),
    (ARRAY['上海', '广州', '重庆', '济南', '郑州'])[1 + (n % 5)]
        || (ARRAY['赵', '钱', '孙', '李', '周', '吴', '郑', '王', '冯', '陈',
                  '褚', '卫', '蒋', '沈', '韩', '杨', '朱', '秦', '尤', '许'])[1 + ((((n - 13) % 20) + ((n - 13) / 20)) % 20)]
        || (ARRAY['伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋',
                  '勇', '艳', '杰', '娟', '涛', '明', '超', '秀', '霞', '平'])[1 + ((((n - 13) % 20) + 2 * ((n - 13) / 20)) % 20)]
        || (ARRAY['摩配', '精工', '传动', '橡塑', '电装'])[1 + (n % 5)],
    (ARRAY['赵', '钱', '孙', '李', '周', '吴', '郑', '王', '冯', '陈',
           '褚', '卫', '蒋', '沈', '韩', '杨', '朱', '秦', '尤', '许'])[1 + ((((n - 13) % 20) + 2 * ((n - 13) / 20) + 5) % 20)]
        || (ARRAY['伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋',
                  '勇', '艳', '杰', '娟', '涛', '明', '超', '秀', '霞', '平'])[1 + ((((n - 13) % 20) + 3 * ((n - 13) / 20) + 7) % 20)],
    '0' || (10 + n % 80) || '-8888' || lpad(((n * 37) % 10000)::text, 4, '0'),
    'sales' || n || '@example.cn',
    (ARRAY['上海', '广州', '重庆', '济南', '郑州'])[1 + (n % 5)] || '市'
        || (ARRAY['兴业', '建设', '人民', '高新', '工业'])[1 + (n % 5)]
        || '路' || n || '号',
    CASE (n % 3) WHEN 0 THEN 'A' WHEN 1 THEN 'B' ELSE 'C' END,
    CASE WHEN n % 13 = 0 THEN 0 ELSE 1 END,
    '9133' || lpad((n * 7919 % 100000000)::text, 8, '0'),
    (ARRAY['华东', '华南', '西南', '华北', '华中'])[1 + (n % 5)],
    (ARRAY['月结30天', '月结45天', '月结60天', '预付30%'])[1 + (n % 4)],
    ARRAY['bulk']
FROM generate_series(13, 300) AS n
ON CONFLICT (supplier_code) DO NOTHING;

UPDATE suppliers s
SET tax_id = (SELECT tax_id FROM suppliers WHERE supplier_code = 'SUP-021'),
    phone  = (SELECT phone  FROM suppliers WHERE supplier_code = 'SUP-021')
WHERE s.supplier_code = 'SUP-221';

INSERT INTO parts
    (part_code, name, model, specification, unit, purchase_price,
     suggested_retail_price, stock_warning_value, supplier_id, category,
     description, part_type, is_critical, tags)
SELECT
    'P-' || lpad(n::text, 3, '0'),
    CASE (n % 5)
        WHEN 0 THEN (ARRAY['高碳钢', '铝合金', '精锻', '耐高温', '强化', '不锈钢'])[1 + ((n / 5) % 6)]
            || (ARRAY['活塞', '气门', '曲轴', '缸垫', '火花塞'])[1 + ((n / 30) % 5)]
        WHEN 1 THEN (ARRAY['高碳钢', '铝合金', '精锻', '耐高温', '强化', '不锈钢'])[1 + ((n / 5) % 6)]
            || (ARRAY['制动片', '制动盘', '卡钳', '主缸', '油管'])[1 + ((n / 30) % 5)]
        WHEN 2 THEN (ARRAY['高碳钢', '铝合金', '精锻', '耐高温', '强化', '不锈钢'])[1 + ((n / 5) % 6)]
            || (ARRAY['链条', '链轮', '传动轴', '齿轮', '离合器片'])[1 + ((n / 30) % 5)]
        WHEN 3 THEN (ARRAY['高碳钢', '铝合金', '精锻', '耐高温', '强化', '不锈钢'])[1 + ((n / 5) % 6)]
            || (ARRAY['减震器', '前叉', '弹簧', '衬套', '油封'])[1 + ((n / 30) % 5)]
        ELSE (ARRAY['高碳钢', '铝合金', '精锻', '耐高温', '强化', '不锈钢'])[1 + ((n / 5) % 6)]
            || (ARRAY['线束', '点火线圈', '蓄电池', '继电器', '灯具'])[1 + ((n / 30) % 5)]
    END,
    (ARRAY['GX', 'ZS', 'TR', 'LT', 'EV'])[1 + (n % 5)] || lpad((n % 1000)::text, 3, '0'),
    CASE (n % 5)
        WHEN 0 THEN (ARRAY['150cc', '250cc', '12V', 'M10', '通用'])[1 + ((n / 7) % 5)]
        WHEN 1 THEN (ARRAY['240mm', '260mm', '液压', '机械', '通用'])[1 + ((n / 7) % 5)]
        WHEN 2 THEN (ARRAY['428H', '520-120L', '14T/38T', '40:8', '通用'])[1 + ((n / 7) % 5)]
        WHEN 3 THEN (ARRAY['33mm', '37mm', '渐进式', '氮气', '通用'])[1 + ((n / 7) % 5)]
        ELSE (ARRAY['12V 35W', '12V 7Ah', '7mm', '12V 30A', '通用'])[1 + ((n / 7) % 5)]
    END,
    (ARRAY['件', '件', '套', '个', '件'])[1 + (n % 5)],
    round((10 + (n % 90))::numeric + ((n * 13) % 100)::numeric / 100, 2),
    round(((10 + (n % 90))::numeric + ((n * 13) % 100)::numeric / 100) * 1.9, 2),
    10 + (n % 50),
    s.id,
    (ARRAY['发动机系统', '制动系统', '传动系统', '悬挂系统', '电气系统'])[1 + (n % 5)],
    '适配 ' || (ARRAY['125cc', '150cc', '250cc', '400cc', '800cc'])[1 + (n % 5)]
        || ' 车型，' || (ARRAY['高耐磨', '耐高温', '轻量化', '抗腐蚀', '长寿命'])[1 + (n % 5)],
    CASE WHEN n % 11 = 0 THEN '大件' ELSE '标准件' END,
    n % 17 = 0,
    ARRAY['bulk']
FROM generate_series(31, 600) AS n
JOIN suppliers s ON s.supplier_code = 'SUP-' || lpad(((13 + (n * 7) % 288))::text, 3, '0')
ON CONFLICT (part_code) DO NOTHING;

INSERT INTO vehicles
    (model_code, model_name, model_year, variant, category, engine_cc, launch_date, status)
SELECT
    (ARRAY['M-125A', 'M-150A', 'M-250A', 'M-300A', 'S-400',
           'S-500', 'C-650', 'C-800', 'T-200', 'E-1000'])[1 + (n % 10)],
    (ARRAY['骑士 125', '骑士 150', '巡航 250', '巡航 300', '街霸 400',
           '街霸 500', '巡航 650', '远征 800', '越野 200', '电摩 1000'])[1 + (n % 10)],
    2024 + (n % 3),
    'standard',
    (ARRAY['street', 'street', 'cruiser', 'cruiser', 'street',
           'street', 'cruiser', 'cruiser', 'offroad', 'electric'])[1 + (n % 10)],
    (ARRAY[125, 150, 250, 300, 400, 500, 650, 800, 200, 1000])[1 + (n % 10)],
    DATE '2024-01-01' + (n * 17),
    CASE WHEN n % 23 = 0 THEN 0 ELSE 1 END
FROM generate_series(1, 30) AS n
ON CONFLICT (model_code, model_year, variant) DO NOTHING;

INSERT INTO bom
    (vehicle_id, part_id, qty_per_unit, position, is_optional, effective_from, effective_to)
SELECT
    v.id,
    p.id,
    1 + ((k % 4) * 0.5),
    (ARRAY['发动机', '制动', '传动', '悬挂', '电气'])[1 + (k % 5)],
    k % 13 = 0,
    make_date(v.model_year, 1, 1),
    NULL
FROM vehicles v
CROSS JOIN generate_series(1, 50) AS k
JOIN parts p ON p.part_code = 'P-' || lpad(((v.id * 13 + k * 7) % 600 + 1)::text, 3, '0')
WHERE NOT EXISTS (SELECT 1 FROM bom b WHERE b.vehicle_id = v.id)
ON CONFLICT (vehicle_id, part_id, effective_from) DO NOTHING;

INSERT INTO inventory
    (part_id, warehouse_id, on_hand, reserved, in_transit,
     safety_stock, reorder_point, bin_location)
SELECT
    p.id,
    w.id,
    20 + ((p.id * 37 + w.id * 13) % 200),
    (p.id * 3) % 15,
    (p.id * 7 + w.id) % 12,
    15 + ((p.id * 11 + w.id * 7) % 80),
    25 + ((p.id * 11 + w.id * 7) % 80),
    w.warehouse_code || '-' || lpad((((p.id + w.id) * 9) % 60 + 1)::text, 2, '0')
FROM parts p
CROSS JOIN warehouses w
ON CONFLICT (part_id, warehouse_id) DO NOTHING;

INSERT INTO supplier_quotes
    (quote_no, rfq_id, supplier_id, part_id, unit_price, currency, unit, moq,
     lead_time_days, valid_from, valid_to, is_active, quote_type, received_at, note, tags)
SELECT
    'QB-' || lpad(p.id::text, 4, '0') || '-' || q.slot,
    NULL,
    s.id,
    p.id,
    round(p.purchase_price * (0.92 + q.slot * 0.09 + (p.id % 7) * 0.004), 2),
    'CNY',
    p.unit,
    10 + ((p.id + q.slot) % 90),
    5 + ((p.id * q.slot) % 30),
    DATE '2025-01-01',
    DATE '2027-12-31',
    true,
    'agreement',
    TIMESTAMP '2025-01-05 08:00:00' + (p.id % 200) * interval '1 day',
    '批量报价',
    ARRAY['bulk']
FROM parts p
CROSS JOIN generate_series(1, 2) AS q(slot)
JOIN suppliers s ON s.supplier_code = 'SUP-' || lpad(((13 + (p.id * 11 + q.slot * 29) % 288))::text, 3, '0')
WHERE NOT EXISTS (SELECT 1 FROM supplier_quotes qq WHERE qq.part_id = p.id)
ON CONFLICT (quote_no) DO NOTHING;

INSERT INTO supplier_performance
    (supplier_id, period, orders_count, on_time_delivery_rate,
     quality_pass_rate, avg_lead_time_days, price_variance_pct, score)
SELECT
    s.id,
    to_char(make_date(2025, m, 1), 'YYYY-MM'),
    5 + ((s.id * m) % 20),
    round(80 + ((s.id * 3 + m * 7) % 19)::numeric, 2),
    round(85 + ((s.id * 5 + m * 11) % 15)::numeric, 2),
    round(8 + ((s.id + m * 3) % 25)::numeric, 2),
    round(-8 + ((s.id * 2 + m) % 17)::numeric, 2),
    round(60 + ((s.id * 7 + m * 5) % 39)::numeric, 2)
FROM suppliers s
CROSS JOIN generate_series(1, 12) AS m
ON CONFLICT (supplier_id, period) DO NOTHING;

INSERT INTO purchase_requisitions
    (pr_number, requester, department, status, needed_by, created_at, remark)
SELECT
    'PR-2025-' || lpad(n::text, 4, '0'),
    (ARRAY['赵', '钱', '孙', '李', '周', '吴', '郑', '王', '冯', '陈',
           '褚', '卫', '蒋', '沈', '韩', '杨', '朱', '秦', '尤', '许'])[1 + ((((n - 1) % 20) + ((n - 1) / 20)) % 20)]
        || (ARRAY['伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋',
                  '勇', '艳', '杰', '娟', '涛', '明', '超', '秀', '霞', '平'])[1 + ((((n - 1) % 20) + 2 * ((n - 1) / 20)) % 20)],
    (ARRAY['采购部', '生产部', '研发部', '售后部'])[1 + (n % 4)],
    (ARRAY['draft', 'submitted', 'approved', 'converted', 'rejected'])[1 + (n % 5)],
    DATE '2026-01-01' + (n % 180),
    TIMESTAMP '2025-01-01 09:00:00' + (n * 7) * interval '1 day',
    (ARRAY['安全库存补货', '月度常规采购', '生产备料', '紧急补货', '季度备货'])[1 + (n % 5)]
FROM generate_series(1, 500) AS n
ON CONFLICT (pr_number) DO NOTHING;

INSERT INTO purchase_requisition_lines
    (pr_id, part_id, quantity, target_price, needed_by, status)
SELECT
    pr.id,
    p.id,
    (ARRAY[100, 200, 300, 500, 800])[1 + ((pr.id + k) % 5)],
    p.purchase_price,
    pr.needed_by,
    'open'
FROM purchase_requisitions pr
CROSS JOIN generate_series(1, 2) AS k
JOIN parts p ON p.part_code = 'P-' || lpad(((pr.id * 17 + k * 53) % 600 + 1)::text, 3, '0')
WHERE pr.pr_number LIKE 'PR-2025-%'
ON CONFLICT (pr_id, part_id) DO NOTHING;

INSERT INTO rfqs (rfq_number, pr_id, title, status, issue_date, due_date, currency, remark)
SELECT
    'RFQ-2025-' || lpad(n::text, 4, '0'),
    pr.id,
    '批量询价 ' || n,
    (ARRAY['draft', 'sent', 'closed', 'awarded', 'cancelled'])[1 + (n % 5)],
    DATE '2025-02-01' + (n % 200),
    DATE '2025-02-01' + (n % 200) + 10,
    'CNY',
    NULL
FROM generate_series(1, 200) AS n
JOIN purchase_requisitions pr
  ON pr.pr_number = 'PR-2025-' || lpad((1 + (n % 500))::text, 4, '0')
ON CONFLICT (rfq_number) DO NOTHING;

INSERT INTO rfq_lines (rfq_id, part_id, quantity, target_price, awarded_quote_id)
SELECT
    r.id,
    p.id,
    50 + ((r.id + k) % 400),
    p.purchase_price,
    NULL
FROM rfqs r
CROSS JOIN generate_series(1, 2) AS k
JOIN parts p ON p.part_code = 'P-' || lpad(((r.id * 19 + k * 61) % 600 + 1)::text, 3, '0')
ON CONFLICT (rfq_id, part_id) DO NOTHING;

UPDATE rfq_lines rl
SET awarded_quote_id = (
    SELECT q.id
    FROM supplier_quotes q
    WHERE q.part_id = rl.part_id AND q.is_active
    ORDER BY q.unit_price, q.id
    LIMIT 1
)
FROM rfqs r
WHERE r.id = rl.rfq_id AND r.status = 'awarded' AND rl.awarded_quote_id IS NULL;

INSERT INTO purchase_orders
    (po_number, total_amount, status, remark, order_time, supplier_id,
     pr_id, rfq_id, expected_date, tags)
SELECT
    'PO-B-' || lpad(g::text, 6, '0'),
    0,
    CASE (g % 5)
        WHEN 0 THEN 'pending'
        WHEN 1 THEN 'approved'
        WHEN 2 THEN 'sent'
        WHEN 3 THEN 'partially_received'
        ELSE 'closed'
    END,
    (ARRAY['安全库存补货', '月度常规采购', '生产备料', '紧急补货', '季度备货'])[1 + (g % 5)],
    CASE WHEN g % 6 = 0
         THEN (DATE '2025-04-01' + (g % 90))::timestamp + (g % 8) * interval '1 hour'
         ELSE (DATE '2024-01-01' + ((g * 1095) / 3000))::timestamp + (g % 8) * interval '1 hour'
    END,
    s.id,
    NULL,
    NULL,
    CASE WHEN g % 6 = 0
         THEN DATE '2025-04-01' + (g % 90) + (10 + g % 25)
         ELSE DATE '2024-01-01' + ((g * 1095) / 3000) + (10 + g % 25)
    END,
    ARRAY['bulk']
FROM generate_series(1, 3000) AS g
JOIN suppliers s ON s.supplier_code = 'SUP-' || lpad(((13 + (g * 7) % 288))::text, 3, '0')
ON CONFLICT (po_number) DO NOTHING;

INSERT INTO purchase_order_lines (po_id, part_id, quantity, unit_price, remark, line_no, received_qty)
SELECT
    o.id,
    p.id,
    5 + ((o.id * k) % 80),
    round(p.purchase_price * (1 + ((o.id % 17) - 8)::numeric / 100), 2),
    NULL,
    k,
    0
FROM purchase_orders o
CROSS JOIN LATERAL generate_series(1, 3 + (o.id % 2)) AS ks(k)
JOIN parts p ON p.part_code = 'P-' || lpad(((o.id * 17 + k * 7) % 600 + 1)::text, 3, '0')
WHERE o.po_number LIKE 'PO-B-%'
  AND NOT EXISTS (SELECT 1 FROM purchase_order_lines d WHERE d.po_id = o.id)
ON CONFLICT DO NOTHING;

INSERT INTO goods_receipts
    (receipt_number, po_id, warehouse_id, status, received_at, received_by, note)
SELECT
    'GR-B-' || lpad(o.id::text, 6, '0'),
    o.id,
    (SELECT id FROM warehouses WHERE warehouse_code = 'WH-0' || (1 + (o.id % 3))),
    'posted',
    o.order_time + make_interval(days => 10 + (o.id % 20)),
    (ARRAY['赵', '钱', '孙', '李', '周', '吴', '郑', '王', '冯', '陈',
           '褚', '卫', '蒋', '沈', '韩', '杨', '朱', '秦', '尤', '许'])[1 + ((((o.id - 1) % 20) + ((o.id - 1) / 20)) % 20)]
        || (ARRAY['伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋',
                  '勇', '艳', '杰', '娟', '涛', '明', '超', '秀', '霞', '平'])[1 + ((((o.id - 1) % 20) + 2 * ((o.id - 1) / 20)) % 20)],
    '按采购订单收货'
FROM (
    SELECT o.id, o.order_time
    FROM purchase_orders o
    WHERE o.po_number LIKE 'PO-B-%'
      AND o.status IN ('sent', 'partially_received', 'received', 'inspected', 'closed', 'returned')
      AND NOT EXISTS (SELECT 1 FROM goods_receipts r WHERE r.po_id = o.id)
    ORDER BY o.id
    LIMIT 1800
) o
ON CONFLICT (receipt_number) DO NOTHING;

INSERT INTO goods_receipt_lines
    (receipt_id, po_line_id, part_id, received_qty, accepted_qty, rejected_qty)
SELECT
    r.id,
    d.id,
    d.part_id,
    LEAST(d.quantity, 20 + (r.id % 50)),
    LEAST(d.quantity, 20 + (r.id % 50)),
    0
FROM goods_receipts r
CROSS JOIN LATERAL (
    SELECT id, part_id, quantity
    FROM purchase_order_lines
    WHERE po_id = r.po_id
    ORDER BY id
    LIMIT 3
) d
WHERE r.receipt_number LIKE 'GR-B-%'
ON CONFLICT (receipt_id, po_line_id) DO NOTHING;

INSERT INTO quality_inspections
    (inspection_number, receipt_line_id, inspected_qty, passed_qty, defect_qty,
     defect_reason, result, inspected_at, inspector)
SELECT
    'QI-B-' || lpad(rl.id::text, 6, '0'),
    rl.id,
    rl.received_qty,
    CASE
        WHEN rl.id % 10 = 9 THEN 0
        WHEN rl.id % 10 IN (7, 8) THEN rl.received_qty - GREATEST(1, rl.received_qty / 10)
        ELSE rl.received_qty
    END,
    CASE
        WHEN rl.id % 10 = 9 THEN rl.received_qty
        WHEN rl.id % 10 IN (7, 8) THEN GREATEST(1, rl.received_qty / 10)
        ELSE 0
    END,
    CASE
        WHEN rl.id % 10 = 9 THEN '整批不合格'
        WHEN rl.id % 10 IN (7, 8) THEN '抽检部分不合格'
        ELSE NULL
    END,
    CASE
        WHEN rl.id % 10 = 9 THEN 'fail'
        WHEN rl.id % 10 IN (7, 8) THEN 'partial'
        ELSE 'pass'
    END,
    r.received_at + interval '2 hours',
    (ARRAY['赵', '钱', '孙', '李', '周', '吴', '郑', '王', '冯', '陈',
           '褚', '卫', '蒋', '沈', '韩', '杨', '朱', '秦', '尤', '许'])[1 + ((((rl.id - 1) % 20) + ((rl.id - 1) / 20)) % 20)]
        || (ARRAY['伟', '芳', '娜', '敏', '静', '丽', '强', '磊', '军', '洋',
                  '勇', '艳', '杰', '娟', '涛', '明', '超', '秀', '霞', '平'])[1 + ((((rl.id - 1) % 20) + 2 * ((rl.id - 1) / 20)) % 20)]
FROM goods_receipt_lines rl
JOIN goods_receipts r ON r.id = rl.receipt_id
WHERE rl.id % 3 <> 0
  AND NOT EXISTS (SELECT 1 FROM quality_inspections qi WHERE qi.receipt_line_id = rl.id)
ON CONFLICT (inspection_number) DO NOTHING;

WITH failed AS (
    SELECT
        qi.id AS inspection_id,
        GREATEST(qi.defect_qty, 1) AS defect_qty,
        rl.part_id,
        rl.receipt_id,
        r.po_id,
        o.supplier_id,
        row_number() OVER (ORDER BY qi.id) AS rn
    FROM quality_inspections qi
    JOIN goods_receipt_lines rl ON rl.id = qi.receipt_line_id
    JOIN goods_receipts r ON r.id = rl.receipt_id
    JOIN purchase_orders o ON o.id = r.po_id
    WHERE qi.result = 'fail'
      AND NOT EXISTS (
          SELECT 1 FROM purchase_return_lines prl WHERE prl.inspection_id = qi.id
      )
    ORDER BY qi.id
    LIMIT 300
)
INSERT INTO purchase_returns
    (return_number, po_id, receipt_id, supplier_id, status, return_date, reason)
SELECT
    'RET-B-' || lpad(rn::text, 4, '0'),
    po_id,
    receipt_id,
    supplier_id,
    'closed',
    DATE '2025-06-01' + (rn % 180)::int,
    '批量质检不合格'
FROM failed
ON CONFLICT (return_number) DO NOTHING;

WITH failed AS (
    SELECT
        qi.id AS inspection_id,
        GREATEST(qi.defect_qty, 1) AS defect_qty,
        rl.part_id,
        row_number() OVER (ORDER BY qi.id) AS rn
    FROM quality_inspections qi
    JOIN goods_receipt_lines rl ON rl.id = qi.receipt_line_id
    WHERE qi.result = 'fail'
      AND NOT EXISTS (
          SELECT 1 FROM purchase_return_lines prl WHERE prl.inspection_id = qi.id
      )
    ORDER BY qi.id
    LIMIT 300
)
INSERT INTO purchase_return_lines
    (return_id, part_id, quantity, unit_price, inspection_id, reason)
SELECT
    pr.id,
    f.part_id,
    f.defect_qty,
    p.purchase_price,
    f.inspection_id,
    '批量质检不合格'
FROM failed f
JOIN purchase_returns pr ON pr.return_number = 'RET-B-' || lpad(f.rn::text, 4, '0')
JOIN parts p ON p.id = f.part_id
ON CONFLICT DO NOTHING;

INSERT INTO stock_movements
    (part_id, warehouse_id, movement_type, quantity, unit_cost,
     ref_type, ref_id, occurred_at, operator, note)
SELECT
    p.id,
    (SELECT id FROM warehouses WHERE warehouse_code = 'WH-0' || (1 + ((g * 7) % 3))),
    (ARRAY['inbound', 'outbound', 'transfer_in', 'transfer_out', 'adjustment'])[1 + (g % 5)],
    CASE
        WHEN (g % 5) IN (1, 3) THEN -(10 + (g % 40))
        ELSE 10 + (g % 40)
    END,
    p.purchase_price,
    'bulk',
    g,
    TIMESTAMP '2024-01-01 00:00:00' + make_interval(days => (g * 1095 / 20000)),
    'system',
    '批量库存流水'
FROM generate_series(1, 20000) AS g
JOIN parts p ON p.part_code = 'P-' || lpad(((g * 11) % 600 + 1)::text, 3, '0');

UPDATE purchase_order_lines d
SET received_qty = COALESCE((
    SELECT SUM(rl.accepted_qty)
    FROM goods_receipt_lines rl
    JOIN goods_receipts r ON r.id = rl.receipt_id
    WHERE rl.po_line_id = d.id AND r.status = 'posted'
), 0);

UPDATE purchase_orders o
SET total_amount = COALESCE((
    SELECT SUM(d.quantity * d.unit_price)
    FROM purchase_order_lines d
    WHERE d.po_id = o.id
), 0);

UPDATE purchase_orders o
SET status = CASE
        WHEN NOT EXISTS (
            SELECT 1 FROM purchase_order_lines d
            WHERE d.po_id = o.id AND d.received_qty < d.quantity
        ) THEN 'received'
        ELSE 'partially_received'
    END
WHERE o.status = 'sent'
  AND EXISTS (
      SELECT 1 FROM goods_receipts r
      WHERE r.po_id = o.id AND r.status = 'posted'
  );
