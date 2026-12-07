"""
图表生成工具（Harness — 沙箱内安全执行）
26种图表类型合并为单一工具，在 Docker 沙箱内执行 matplotlib 生成 PNG。

核心设计（Harness 思想）：
- 所有图表必须在 Docker 沙箱内生成（/mnt/user-data/outputs/charts/）
- 用户需要下载时，通过 download_sandbox_file 工具从沙箱提取到本地
- 沙箱不可用时返回错误，不降级到宿主机执行
"""
import json
import uuid
from datetime import datetime

from langchain_core.tools import tool

from ..backends.sandbox_holder import get_sandbox
from ..config import SANDBOX_OUTPUTS_DIR, SANDBOX_WORK_DIR
from ..log_utils import agent_logger


def _try_export(sandbox_path: str) -> str | None:
    """把 outputs 里刚生成的图表直接导出为可访问地址。

    延迟导入避免不同模块间的循环依赖；失败时只记日志，调用方回退到
    “让模型再调一次 download_sandbox_file”的两步流程。
    """
    try:
        from .download_sandbox_file import _try_user_data_artifact

        return _try_user_data_artifact(sandbox_path)
    except Exception as exc:  # pragma: no cover - 依赖运行环境
        agent_logger.warning(f"Chart self-export failed: {exc}")
        return None

CHART_TYPES = [
    "bar", "horizontal_bar", "stacked_bar", "grouped_bar",
    "line", "multi_line", "area", "stacked_area",
    "pie", "donut",
    "scatter", "bubble",
    "histogram", "box_plot", "violin",
    "heatmap", "treemap",
    "radar", "polar",
    "waterfall", "funnel",
    "gauge", "kpi_card",
    "candlestick", "ohlc",
    "sankey",
]

CHART_SCRIPT = '''
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import json
import sys
import os

from matplotlib import font_manager

# 注意：给 rcParams['font.sans-serif'] 赋任何字符串都不会抛异常，
# 所以不能用 try/except 判断字体是否存在，否则会永远选中第一个（通常是
# 不存在的 SimHei），matplotlib 静默回退到 DejaVu Sans，中文全变方块。
_available = {f.name for f in font_manager.fontManager.ttflist}
_cjk_fonts = [
    'WenQuanYi Micro Hei',   # 沙箱镜像 Debian 环境
    'Noto Sans CJK SC',
    'Microsoft YaHei',       # Windows 本机
    'PingFang SC',           # macOS 本机
    'SimHei',
]
_selected = next((f for f in _cjk_fonts if f in _available), None)
if _selected:
    plt.rcParams['font.sans-serif'] = [_selected, 'DejaVu Sans']
else:
    print('WARNING: 未找到中文字体，图表中的中文将显示为方块', file=sys.stderr)
plt.rcParams['axes.unicode_minus'] = False

params_path = sys.argv[1]
with open(params_path, 'r', encoding='utf-8') as f:
    params = json.load(f)

chart_type = params["chart_type"]
data = params["data"]
title = params["title"]
output_path = params["output_path"]
x_field = params.get("x_field", "label")
y_field = params.get("y_field", "value")
series_field = params.get("series_field", "")

fig, ax = plt.subplots(figsize=(12, 8))

try:
    if chart_type == "bar":
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        bars = ax.bar(labels, values, color='#2563EB', edgecolor='white')
        ax.bar_label(bars, fmt='%.1f', fontsize=9)

    elif chart_type == "horizontal_bar":
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        ax.barh(labels, values, color='#2563EB')

    elif chart_type == "grouped_bar" and series_field:
        series_names = list(set(item.get(series_field, "") for item in data))
        x_labels = list(set(item.get(x_field, "") for item in data))
        x_pos = np.arange(len(x_labels))
        width = 0.8 / max(len(series_names), 1)
        colors = plt.cm.Set2(np.linspace(0, 1, len(series_names)))
        for idx, series in enumerate(series_names):
            vals = [float(next((item.get(y_field, 0) for item in data
                     if item.get(x_field) == xl and item.get(series_field) == series), 0))
                    for xl in x_labels]
            ax.bar(x_pos + idx * width, vals, width, label=series, color=colors[idx])
        ax.set_xticks(x_pos + width * (len(series_names) - 1) / 2)
        ax.set_xticklabels(x_labels)
        ax.legend()

    elif chart_type == "stacked_bar" and series_field:
        series_names = list(set(item.get(series_field, "") for item in data))
        x_labels = list(set(item.get(x_field, "") for item in data))
        x_pos = np.arange(len(x_labels))
        bottom = np.zeros(len(x_labels))
        colors = plt.cm.Set2(np.linspace(0, 1, len(series_names)))
        for idx, series in enumerate(series_names):
            vals = [float(next((item.get(y_field, 0) for item in data
                     if item.get(x_field) == xl and item.get(series_field) == series), 0))
                    for xl in x_labels]
            ax.bar(x_pos, vals, bottom=bottom, label=series, color=colors[idx])
            bottom += np.array(vals)
        ax.set_xticks(x_pos)
        ax.set_xticklabels(x_labels)
        ax.legend()

    elif chart_type in ("line", "multi_line"):
        if series_field:
            series_names = list(set(item.get(series_field, "") for item in data))
            for series in series_names:
                series_data = [item for item in data if item.get(series_field) == series]
                labels = [item.get(x_field, str(i)) for i, item in enumerate(series_data)]
                values = [float(item.get(y_field, 0)) for item in series_data]
                ax.plot(labels, values, marker='o', label=series)
            ax.legend()
        else:
            labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
            values = [float(item.get(y_field, 0)) for item in data]
            ax.plot(labels, values, marker='o', color='#2563EB', linewidth=2)

    elif chart_type in ("area", "stacked_area"):
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        ax.fill_between(range(len(labels)), values, alpha=0.3, color='#2563EB')
        ax.plot(range(len(labels)), values, color='#2563EB', linewidth=2)
        ax.set_xticks(range(len(labels)))
        ax.set_xticklabels(labels, rotation=45, ha='right')

    elif chart_type == "pie":
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        ax.pie(values, labels=labels, autopct='%1.1f%%', startangle=90,
               colors=plt.cm.Set3(np.linspace(0, 1, len(labels))))

    elif chart_type == "donut":
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        ax.pie(values, labels=labels, autopct='%1.1f%%', startangle=90,
               pctdistance=0.85, colors=plt.cm.Set3(np.linspace(0, 1, len(labels))))
        centre = plt.Circle((0, 0), 0.70, fc='white')
        ax.add_artist(centre)

    elif chart_type == "scatter":
        x = [float(item.get("x", item.get(x_field, 0))) for item in data]
        y = [float(item.get("y", item.get(y_field, 0))) for item in data]
        ax.scatter(x, y, color='#2563EB', alpha=0.7, s=60)

    elif chart_type == "bubble":
        x = [float(item.get("x", item.get(x_field, 0))) for item in data]
        y = [float(item.get("y", item.get(y_field, 0))) for item in data]
        s = [float(item.get("size", 100)) for item in data]
        ax.scatter(x, y, s=s, color='#2563EB', alpha=0.5)

    elif chart_type == "histogram":
        values = [float(item.get(y_field, item.get("value", 0))) for item in data]
        ax.hist(values, bins=min(15, max(5, len(values)//3)), color='#2563EB', alpha=0.7, edgecolor='white')

    elif chart_type == "heatmap":
        values = [float(item.get(y_field, 0)) for item in data]
        n = int(len(values) ** 0.5) or 1
        matrix = np.array(values[:n*n]).reshape(n, n)
        im = ax.imshow(matrix, cmap='YlOrRd', aspect='auto')
        plt.colorbar(im, ax=ax)

    elif chart_type == "radar":
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        angles = np.linspace(0, 2 * np.pi, len(labels), endpoint=False).tolist()
        values_plot = values + values[:1]
        angles += angles[:1]
        ax = plt.subplot(111, polar=True)
        ax.plot(angles, values_plot, 'o-', color='#2563EB', linewidth=2)
        ax.fill(angles, values_plot, alpha=0.25, color='#2563EB')
        ax.set_xticks(angles[:-1])
        ax.set_xticklabels(labels)

    elif chart_type == "waterfall":
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        cumulative = 0
        colors_list = []
        bottoms = []
        for v in values:
            bottoms.append(cumulative if v >= 0 else cumulative + v)
            colors_list.append('#22C55E' if v >= 0 else '#EF4444')
            cumulative += v
        ax.bar(labels, [abs(v) for v in values], bottom=bottoms, color=colors_list, edgecolor='white')

    else:
        labels = [item.get(x_field, str(i)) for i, item in enumerate(data)]
        values = [float(item.get(y_field, 0)) for item in data]
        ax.bar(labels, values, color='#2563EB')

    ax.set_title(title, fontsize=14, fontweight='bold', pad=15)
    plt.xticks(rotation=45, ha='right')
    plt.tight_layout()

except Exception as e:
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.text(0.5, 0.5, f'Chart Error: {str(e)[:100]}', ha='center', va='center', fontsize=12, color='red')
    ax.set_title(title)

plt.savefig(output_path, dpi=150, bbox_inches='tight', facecolor='white')
plt.close()
print(f"OK:{output_path}")
'''


@tool
def generate_chart(
    chart_type: str,
    data: str,
    title: str = "数据图表",
    x_field: str = "label",
    y_field: str = "value",
    series_field: str = "",
) -> str:
    """在沙箱中渲染图表，成功时直接返回可内嵌的 Markdown 图片地址。

    **仅在用户本轮明确要求图表时调用**（如“画个图 / 生成图表 / 出个柱状图 /
    可视化”）。像“趋势 / 分析 / 统计 / 占比 / 对比”这类词只表示要数据，
    应该只返回表格和结论，不要主动画图。

    Args:
        chart_type: 图表类型。常用：bar, horizontal_bar, grouped_bar,
            stacked_bar, line, multi_line, area, stacked_area, pie, donut,
            scatter, bubble, histogram, box_plot, violin, heatmap, treemap,
            radar, polar, waterfall, funnel, gauge, kpi_card, candlestick,
            ohlc, sankey。完整参数与场景映射见技能资源
            `read_skill_resource(skill_id="builtin/procurement/procurement-analysis/SKILL.md", path="../../chart_params.md")`。
        data: 数据 JSON 字符串，列表格式。例如 [{"label":"1月","value":120}]；
            分组图 [{"supplier":"A","price":25,"part":"火花塞"}]；
            散点图 [{"x":10,"y":20}]。
        title: 图表标题
        x_field: X 轴 / 分类字段名（默认 label）
        y_field: Y 轴 / 数值字段名（默认 value）
        series_field: 系列 / 分组字段名（分组图、多线图使用）

    Returns:
        成功时包含 ![](http地址)，可直接放进回复；失败时返回错误信息。
    """
    if chart_type not in CHART_TYPES:
        return f"不支持的图表类型: {chart_type}。支持: {', '.join(CHART_TYPES[:10])}... 共{len(CHART_TYPES)}种"

    try:
        data_list = json.loads(data) if isinstance(data, str) else data
        if not isinstance(data_list, list) or len(data_list) == 0:
            return "错误: data 必须是非空 JSON 列表"
    except json.JSONDecodeError as e:
        return f"数据格式错误: {e}。data 必须是有效的 JSON 列表。"

    sandbox = get_sandbox()
    if sandbox is None:
        return "错误: 沙箱不可用。请确保 Docker 沙箱容器已启动。"

    # 沙箱内路径
    # ToolNode 会并发执行多个工具：只精确到秒的时间戳会让同秒的多次调用
    # 共用同一份 params/script，互相覆盖后执行时读错参数直接 traceback。
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    unique = uuid.uuid4().hex[:8]
    safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in title[:20])
    output_name = f"chart_{chart_type}_{safe_title}_{timestamp}_{unique}.png"
    charts_dir = f"{SANDBOX_OUTPUTS_DIR}/charts"
    output_path = f"{charts_dir}/{output_name}"
    params_filename = f"_params_{timestamp}_{unique}.json"
    script_filename = f"_chart_script_{timestamp}_{unique}.py"
    params_path = f"{SANDBOX_WORK_DIR}/{params_filename}"
    script_path = f"{SANDBOX_WORK_DIR}/{script_filename}"

    # 构建执行参数
    params = {
        "chart_type": chart_type,
        "data": data_list,
        "title": title,
        "output_path": output_path,
        "x_field": x_field,
        "y_field": y_field,
        "series_field": series_field,
    }

    try:
        # 确保目录存在
        sandbox.execute(f"mkdir -p {charts_dir}")

        # 写入脚本和参数到沙箱
        sandbox.write_file(params_path, json.dumps(params, ensure_ascii=False))
        sandbox.write_file(script_path, CHART_SCRIPT)

        # 镜像已预装则直接跳过；仅在缺失时尝试安装。
        # 注意不要接管道：`| tail` 会把失败 exit code 吞成 0，导致问题被静默掩盖。
        sandbox.execute(
            "python -c 'import matplotlib, numpy' 2>/dev/null || "
            "pip install -q --no-cache-dir matplotlib numpy",
            timeout=180,
        )

        # 在沙箱内执行图表生成
        result = sandbox.execute(f"python {script_path} {params_path}", timeout=30)

        # 清理临时文件
        sandbox.execute(f"rm -f {params_path} {script_path} 2>/dev/null || true")

        # 检查输出是否成功
        if result.exit_code == 0 and "OK:" in result.output:
            # 验证文件存在
            if sandbox.file_exists(output_path):
                file_size = len(sandbox.read_file_bytes(output_path))
                agent_logger.info(
                    f"Chart generated in sandbox: {output_path} ({file_size} bytes)"
                )
                header = (
                    f"✅ 图表已生成\n"
                    f"标题: {title}\n"
                    f"类型: {chart_type}\n"
                    f"数据点: {len(data_list)}\n"
                    f"文件大小: {file_size / 1024:.1f} KB\n"
                )
                # outputs 已 bind mount 时直接上传并返回图片地址，
                # 省掉模型再调一次 download_sandbox_file 的往返。
                exported = _try_export(output_path)
                if exported:
                    return header + "\n" + exported
                return (
                    header
                    + f"沙箱内部路径: {output_path}\n"
                    + "\n"
                    + "下一步：调用 download_sandbox_file 工具，传入上面的沙箱路径把图片导出；"
                    + "导出后会拿到可访问的 http 图片地址，再在面向用户的回复中用 "
                    + f"![{title}](http地址) 直接内嵌显示。\n"
                    + f"注意：沙箱内部路径 {output_path} 用户无法访问，"
                    + "严禁把它直接写进给用户的回复。"
                )
            else:
                return f"图表生成后文件未找到: {output_path}"
        else:
            error_msg = result.output[:500] if result.output else "未知错误"
            return f"图表生成失败: {error_msg}"

    except Exception as e:
        agent_logger.error(f"Chart generation error: {e}")
        return f"图表生成异常: {str(e)}"
