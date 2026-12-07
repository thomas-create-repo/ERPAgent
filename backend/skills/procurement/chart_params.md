# 图表参数速查表

> 仅当用户本轮**明确要求图表**（画图 / 图表 / 可视化 / 柱状图 / 折线图 / 饼图…）时才使用本文件。
> “趋势 / 分析 / 统计 / 占比 / 对比”只表示要数据，不要主动画图。

## generate_chart 工具参数

```
generate_chart(
  chart_type: str,    # 图表类型（见下表）
  data: str,          # JSON 字符串，列表格式，例如 [{"label":"A","value":1}]
  title: str,         # 图表标题
  x_field: str,       # X 轴 / 分类字段名（默认 "label"）
  y_field: str,       # Y 轴 / 数值字段名（默认 "value"）
  series_field: str,  # 系列 / 分组字段名（分组图、多线图使用）
)
```

输出文件名由工具自动生成（含 uuid），无需传 filename。

## 支持的图表类型

| 类型标识 | 中文名 | 适用场景 |
|---|---|---|
| `bar` | 柱状图 | 单维度对比 |
| `horizontal_bar` | 横向柱状图 | 排名展示 |
| `grouped_bar` | 分组柱状图 | 多维度对比（需 series_field） |
| `stacked_bar` | 堆叠柱状图 | 组成分析（需 series_field） |
| `line` | 折线图 | 趋势变化 |
| `multi_line` | 多折线 | 多指标趋势（需 series_field） |
| `area` | 面积图 | 累积趋势 |
| `stacked_area` | 堆叠面积图 | 组成趋势 |
| `pie` | 饼图 | 占比分布 |
| `donut` | 环形图 | 占比（更美观） |
| `scatter` | 散点图 | 相关性分析 |
| `bubble` | 气泡图 | 三维相关 |
| `histogram` | 直方图 | 频率分布 |
| `box_plot` | 箱线图 | 分布分析 |
| `violin` | 小提琴图 | 分布对比 |
| `heatmap` | 热力图 | 矩阵数据 |
| `treemap` | 矩形树图 | 层级占比 |
| `radar` | 雷达图 | 多维评估 |
| `polar` | 极坐标图 | 周期数据 |
| `waterfall` | 瀑布图 | 增减分析 |
| `funnel` | 漏斗图 | 转化分析 |
| `gauge` | 仪表盘 | 达标率 |
| `kpi_card` | KPI 卡片 | 单指标 |
| `candlestick` | K 线图 | 价格波动 |
| `ohlc` | OHLC 图 | 价格波动 |
| `sankey` | 桑基图 | 流向分析 |

## 常用场景映射

| 采购分析场景 | 推荐图表 | 参数示例 |
|---|---|---|
| 供应商价格对比 | grouped_bar | x_field="supplier", y_field="price", series_field="part" |
| 月度采购趋势 | line | x_field="month", y_field="amount" |
| 库存预警排名 | horizontal_bar | x_field="part_name", y_field="stock" |
| 供应商信用分布 | pie | x_field="rating", y_field="count" |
| 零部件类别占比 | donut | x_field="category", y_field="count" |
| 供应商综合评估 | radar | x_field="dimension", y_field="score" |
| 采购金额组成 | treemap | x_field="category", y_field="amount" |

## 数据格式示例

```json
[
  {"supplier": "华胜机械", "price": 25.5, "part": "火花塞"},
  {"supplier": "恒达配件", "price": 28.0, "part": "火花塞"}
]
```

## 注意事项

- 字段名必须与 x_field / y_field / series_field 一致
- 图表在 Docker 沙箱内渲染，中文字体已配置
- 工具成功后会**直接返回可内嵌的 http 地址**，把它原样放进回复即可，
  不要再调用 `download_sandbox_file`
