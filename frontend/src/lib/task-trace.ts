/**
 * 任务轨迹：把一轮对话里的工具调用、步骤、产物整理成右栏可长期停留的数据。
 *
 * 只做展示层的归并，不改后端契约：
 * - 工具来自 assistant 消息的 parts（没有 parts 时回退 toolCalls）；
 * - 步骤按「相邻且同类型」的工具合并，保留真实时间；
 * - 产物复用 artifacts.ts 的链接提取，补上来源工具和展示类型。
 */

import type { ChatMessage, ToolCallInfo } from "./types";
import { extractArtifactsFromText, type ChatArtifact } from "./artifacts";

export type ToolKind = "inspect" | "query" | "transform" | "visualize";

/** Trace 列表的筛选维度 */
export type TraceFilter = "all" | "failed" | "query" | "visualize";
export type ArtifactType = "dataset" | "sql" | "report" | "chart";

const INTERNAL_TOOL_RE = /order_?intent/i;

export interface TraceTool {
  id: string;
  name: string;
  args: string;
  result?: string;
  summary: string;
  status: ToolCallInfo["status"];
  startedAt?: number;
  endedAt?: number;
  kind: ToolKind;
  messageId: string;
  stepId: string;
}

export interface TraceStep {
  id: string;
  title: string;
  description: string;
  kind: ToolKind;
  status: "running" | "done" | "error";
  startedAt?: number;
  endedAt?: number;
  tools: TraceTool[];
}

export interface TraceArtifact extends ChatArtifact {
  type: ArtifactType;
  sourceLabel: string;
  sourceTool?: string;
  sourceToolId?: string;
  stepId?: string;
}

export interface TaskTrace {
  question: string;
  tools: TraceTool[];
  steps: TraceStep[];
  artifacts: TraceArtifact[];
  startedAt?: number;
  endedAt?: number;
  successRate: number;
  failedCount: number;
  runningCount: number;
}

/** 工具名 → 面向用户的中文短语；未知工具保留原名，避免误导 */
const TOOL_LABELS: Record<string, string> = {
  supplier_page: "分页查询供应商",
  supplier_query: "搜索供应商",
  supplier_get: "供应商详情",
  supplier_create: "新建供应商",
  supplier_update_status: "更新供应商状态",
  inventory_page: "分页查询库存",
  inventory_warning: "库存预警",
  inventory_get: "库存详情",
  inventory_update: "调整库存",
  order_page: "分页查询订单",
  order_get: "订单详情",
  order_create: "新建采购订单",
  order_update_status: "更新订单状态",
  part_page: "分页查询零部件",
  part_query: "搜索零部件",
  part_get: "零部件详情",
  generate_document: "生成文档",
  generate_chart: "生成图表",
  generate_table_report: "生成表格",
  download_sandbox_file: "下载文件",
  web_fetch: "抓取网页",
  memory_search: "检索记忆",
  memory_add: "写入记忆",
};

export function toolLabel(name: string): string {
  if (TOOL_LABELS[name]) return TOOL_LABELS[name];
  if (name.endsWith("_page")) return "分页查询";
  if (name.endsWith("_query") || name.endsWith("_search")) return "查询数据";
  if (name.endsWith("_get")) return "查看详情";
  if (name.endsWith("_create")) return "新建记录";
  if (name.endsWith("_update") || name.endsWith("_update_status")) return "更新记录";
  return name;
}

export const KIND_META: Record<
  ToolKind,
  { label: string; color: string; title: string }
> = {
  inspect: { label: "检视", color: "var(--inspect)", title: "检视数据" },
  query: { label: "查询", color: "var(--query)", title: "查询数据" },
  transform: { label: "处理", color: "var(--transform)", title: "执行操作" },
  visualize: { label: "生成", color: "var(--visualize)", title: "生成产物" },
};

export function toolKindStyle(kind: ToolKind) {
  const color = KIND_META[kind].color;
  return {
    color,
    borderColor: `color-mix(in srgb, ${color} 30%, transparent)`,
    backgroundColor: `color-mix(in srgb, ${color} 10%, transparent)`,
  } as const;
}

/** 工具名 → 四类步骤。未知工具落到检视，至少不会显示成高饱和的告警色。 */
export function classifyTool(name: string): ToolKind {
  const n = name.toLowerCase();
  if (
    /generate_(chart|document|table_report)|chart|report|visuali[sz]e|download_sandbox_file/.test(
      n
    )
  ) {
    return "visualize";
  }
  if (
    /(^|_)(create|update|delete|insert|upsert|write|remember|manage_memory|install|execute|exec|run_code|run_python|shell|bash|transform|aggregate|compute)(_|$)/.test(
      n
    )
  ) {
    return "transform";
  }
  if (
    /(^|_)(search|page|list|statistics|stats|fetch|query|sql|scan|lookup)(_|$)/.test(
      n
    )
  ) {
    return "query";
  }
  return "inspect";
}

export function formatMs(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return "—";
  const value = Math.max(0, Math.round(ms));
  if (value < 1000) return `${value}ms`;
  if (value < 60_000) return `${(value / 1000).toFixed(1)}s`;
  const minutes = Math.floor(value / 60_000);
  const seconds = Math.round((value % 60_000) / 1000);
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

/** 一轮任务的累计耗时：保留一位小数，和截图里的 108.6s 一致。 */
export function formatRunDuration(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms)) return "—";
  const value = Math.max(0, ms);
  if (value < 60_000) return `${(value / 1000).toFixed(1)}s`;
  const minutes = Math.floor(value / 60_000);
  const seconds = Math.round((value % 60_000) / 1000);
  return `${minutes}m ${String(seconds).padStart(2, "0")}s`;
}

export function formatClock(ts: number | null | undefined): string {
  if (!ts) return "—";
  try {
    return new Date(ts).toLocaleTimeString("zh-CN", {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  } catch {
    return "—";
  }
}

export function toolDuration(
  tool: Pick<TraceTool, "startedAt" | "endedAt" | "status">,
  now: number
): number | null {
  if (!tool.startedAt) return null;
  const end =
    tool.endedAt ??
    (tool.status === "running" ? Math.max(now, tool.startedAt) : tool.startedAt);
  return Math.max(0, end - tool.startedAt);
}

function firstLine(text?: string): string {
  if (!text) return "";
  const line =
    text
      .split("\n")
      .map((item) => item.trim())
      .find(Boolean) ?? "";
  return line.length > 120 ? `${line.slice(0, 120)}…` : line;
}

export function toolsOfMessage(message: ChatMessage): ToolCallInfo[] {
  const calls: ToolCallInfo[] = [];
  if (message.parts && message.parts.length > 0) {
    for (const part of message.parts) {
      if (part.type === "tool") calls.push(part.call);
    }
  } else {
    calls.push(...(message.toolCalls ?? []));
  }
  return calls.filter((call) => !INTERNAL_TOOL_RE.test(call.name));
}

function toTraceTool(
  call: ToolCallInfo,
  messageId: string,
  fallbackId: string
): TraceTool {
  const kind = classifyTool(call.name);
  return {
    id: call.id || fallbackId,
    name: call.name,
    args: call.args ?? "",
    result: call.result,
    summary: call.summary || firstLine(call.result) || call.name,
    status: call.status,
    startedAt: call.startedAt,
    endedAt: call.endedAt,
    kind,
    messageId,
    stepId: "",
  };
}

/** 每步的名称：能对齐到 Agent 自己的 todo 就沿用，否则按类型给一个短标题。 */
function buildSteps(tools: TraceTool[], todoTitles: string[]): TraceStep[] {
  const groups: TraceTool[][] = [];
  for (const tool of tools) {
    const last = groups[groups.length - 1];
    if (!last) {
      groups.push([tool]);
      continue;
    }
    const prev = last[last.length - 1];
    const gap =
      prev.endedAt != null && tool.startedAt != null
        ? tool.startedAt - prev.endedAt
        : null;
    const sameKind = prev.kind === tool.kind;
    const sameMessage = prev.messageId === tool.messageId;
    const joinable =
      sameKind && (gap == null ? sameMessage : gap >= 0 && gap <= 4000);
    if (joinable) last.push(tool);
    else groups.push([tool]);
  }

  const aligned = todoTitles.length === groups.length;

  return groups.map((group, index) => {
    const first = group[0];
    const last = group[group.length - 1];
    const names = [...new Set(group.map((tool) => tool.name))];
    const status: TraceStep["status"] = group.some(
      (tool) => tool.status === "error"
    )
      ? "error"
      : group.some((tool) => tool.status === "running")
        ? "running"
        : "done";
    const id = `step-${first.id}`;
    for (const tool of group) tool.stepId = id;

    const description =
      group.length === 1
        ? group[0].summary
        : `${names.slice(0, 3).join(" · ")}${names.length > 3 ? ` 等 ${names.length} 个` : ""}`;

    return {
      id,
      title: aligned ? todoTitles[index] : KIND_META[first.kind].title,
      description,
      kind: first.kind,
      status,
      startedAt: first.startedAt,
      endedAt: last.endedAt ?? (status === "done" ? last.startedAt : undefined),
      tools: group,
    };
  });
}

function artifactTypeOf(
  artifact: ChatArtifact,
  toolName?: string
): ArtifactType {
  const ext = artifact.filename.split(".").pop()?.toLowerCase() ?? "";
  if (ext === "sql") return "sql";
  if (
    artifact.kind === "image" ||
    toolName === "generate_chart" ||
    /chart|plot|图/.test(artifact.filename.toLowerCase())
  ) {
    return "chart";
  }
  // 表格报告导出成 CSV 时仍然按数据看，类型徽标不能只看生成工具
  if (ext === "csv" || ext === "json") return "dataset";
  if (
    artifact.kind === "html" ||
    artifact.kind === "markdown" ||
    artifact.kind === "pdf" ||
    (toolName ? /generate_(document|table_report)/.test(toolName) : false)
  ) {
    return "report";
  }
  return "dataset";
}

export function buildTaskTrace(
  messages: ChatMessage[],
  todos: string[] = []
): TaskTrace {
  const tools: TraceTool[] = [];
  const artifacts: TraceArtifact[] = [];
  const seenTools = new Set<string>();
  const seenArtifacts = new Set<string>();
  let question = "";
  let startedAt: number | undefined;
  let endedAt: number | undefined;

  // 只看当前这一轮：右栏是「当前任务」的控制台，不是整条会话的历史。
  let startIndex = 0;
  for (let index = messages.length - 1; index >= 0; index--) {
    if (messages[index].role === "user") {
      startIndex = index;
      break;
    }
  }

  const addArtifact = (artifact: ChatArtifact, tool?: TraceTool) => {
    if (seenArtifacts.has(artifact.href)) return;
    seenArtifacts.add(artifact.href);
    artifacts.push({
      ...artifact,
      type: artifactTypeOf(artifact, tool?.name),
      sourceLabel: tool ? `来自 ${toolLabel(tool.name)}` : "正文引用",
      sourceTool: tool?.name,
      sourceToolId: tool?.id,
      stepId: tool?.stepId,
    });
  };

  for (let messageIndex = startIndex; messageIndex < messages.length; messageIndex++) {
    const message = messages[messageIndex];
    if (message.role === "user") {
      question = message.content;
      continue;
    }

    if (message.startedAt) {
      startedAt =
        startedAt == null
          ? message.startedAt
          : Math.min(startedAt, message.startedAt);
    }
    if (message.endedAt) {
      endedAt =
        endedAt == null ? message.endedAt : Math.max(endedAt, message.endedAt);
    }

    const calls = toolsOfMessage(message);
    for (let index = 0; index < calls.length; index++) {
      const call = calls[index];
      const tool = toTraceTool(
        call,
        message.id,
        `${message.id}-tool-${index}`
      );
      if (seenTools.has(tool.id)) continue;
      seenTools.add(tool.id);
      tools.push(tool);
      if (tool.result) {
        for (const artifact of extractArtifactsFromText(tool.result)) {
          addArtifact(artifact, tool);
        }
      }
    }

    if (message.content) {
      for (const artifact of extractArtifactsFromText(message.content)) {
        addArtifact(artifact);
      }
    }
  }

  const steps = buildSteps(tools, todos);
  for (const artifact of artifacts) {
    if (!artifact.stepId && artifact.sourceToolId) {
      artifact.stepId = tools.find(
        (tool) => tool.id === artifact.sourceToolId
      )?.stepId;
    }
  }

  const done = tools.filter((tool) => tool.status === "done").length;
  const failedCount = tools.filter((tool) => tool.status === "error").length;
  const runningCount = tools.filter((tool) => tool.status === "running").length;

  return {
    question,
    tools,
    steps,
    artifacts,
    startedAt,
    endedAt,
    successRate: tools.length > 0 ? done / tools.length : 0,
    failedCount,
    runningCount,
  };
}

/* ===== 工具结果预览 ===== */

export interface TableData {
  columns: string[];
  rows: string[][];
  total: number;
  /** 原文被截断，只解析出前面一段 */
  truncated?: boolean;
}

const MAX_COLUMNS = 6;
const MAX_ROWS = 6;

function cell(value: unknown): string {
  if (value == null) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function tableFromValue(value: unknown): TableData | null {
  let data: unknown = value;

  if (data && typeof data === "object" && !Array.isArray(data)) {
    const record = data as Record<string, unknown>;
    if (Array.isArray(record.columns) && Array.isArray(record.rows)) {
      const columns = record.columns.map(cell).slice(0, MAX_COLUMNS);
      const rows = record.rows
        .filter(Array.isArray)
        .slice(0, MAX_ROWS)
        .map((row) => (row as unknown[]).slice(0, MAX_COLUMNS).map(cell));
      if (columns.length > 0) {
        return { columns, rows, total: record.rows.length };
      }
    }
    const arrayKey = ["data", "items", "rows", "records", "list", "results"].find(
      (key) => Array.isArray(record[key])
    );
    if (!arrayKey) return null;
    data = record[arrayKey];
  }

  if (!Array.isArray(data) || data.length === 0) return null;

  const first = data[0];
  if (Array.isArray(first)) {
    const width = Math.min(first.length, MAX_COLUMNS);
    return {
      columns: Array.from({ length: width }, (_, i) => `列 ${i + 1}`),
      rows: data
        .slice(0, MAX_ROWS)
        .map((row) => (row as unknown[]).slice(0, width).map(cell)),
      total: data.length,
    };
  }

  if (first && typeof first === "object") {
    const columns: string[] = [];
    for (const item of data.slice(0, 20)) {
      if (!item || typeof item !== "object") continue;
      for (const key of Object.keys(item)) {
        if (!columns.includes(key)) columns.push(key);
      }
    }
    // 字段顺序按业务含义排：名称/编码/评级/状态优先，内部 id 和时间靠后。
    // 这样 400px 的预览也能先看到最有信息量的几列。
    const ordered = [...columns].sort(
      (left, right) => columnRank(left) - columnRank(right)
    );
    const limited = ordered.slice(0, MAX_COLUMNS);
    return {
      columns: limited,
      rows: data
        .slice(0, MAX_ROWS)
        .map((item) =>
          limited.map((key) =>
            item && typeof item === "object"
              ? cell((item as Record<string, unknown>)[key])
              : "—"
          )
        ),
      total: data.length,
    };
  }

  return null;
}

function columnRank(key: string): number {
  const value = key.toLowerCase();
  if (/^(id|_id)$/.test(value)) return 90;
  if (/name|名称|供应商|零件|部件/.test(value)) return 0;
  if (/code|编码|sku|number|单号|no$/.test(value)) return 10;
  if (/rating|level|grade|评级|等级/.test(value)) return 20;
  if (/status|状态/.test(value)) return 30;
  if (/price|amount|total|金额|价格|合计/.test(value)) return 40;
  if (/stock|qty|quantity|库存|数量/.test(value)) return 50;
  if (/safety|安全/.test(value)) return 55;
  if (/time|date|日期|时间/.test(value)) return 80;
  return 60;
}

function splitDelimited(line: string, delimiter: string): string[] {
  const out: string[] = [];
  let current = "";
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const char = line[i];
    if (quoted) {
      if (char === '"') {
        if (line[i + 1] === '"') {
          current += '"';
          i++;
        } else {
          quoted = false;
        }
      } else {
        current += char;
      }
      continue;
    }
    if (char === '"') {
      quoted = true;
    } else if (char === delimiter) {
      out.push(current);
      current = "";
    } else {
      current += char;
    }
  }
  out.push(current);
  return out;
}

function tableFromDelimited(text: string): TableData | null {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (lines.length < 2) return null;

  const delimiter = lines[0].includes("\t")
    ? "\t"
    : lines[0].includes(",")
      ? ","
      : null;
  if (!delimiter) return null;

  const head = splitDelimited(lines[0], delimiter);
  if (head.length < 2) return null;
  const consistent = lines
    .slice(0, 4)
    .every((line) => splitDelimited(line, delimiter).length === head.length);
  if (!consistent) return null;

  return {
    columns: head.slice(0, MAX_COLUMNS),
    rows: lines
      .slice(1, MAX_ROWS + 1)
      .map((line) =>
        splitDelimited(line, delimiter).slice(0, MAX_COLUMNS)
      ),
    total: lines.length - 1,
  };
}

function tableFromMarkdown(text: string): TableData | null {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.startsWith("|"));
  if (lines.length < 2) return null;

  const parse = (line: string) =>
    line
      .replace(/^\||\|$/g, "")
      .split("|")
      .map((part) => part.trim());

  const header = parse(lines[0]);
  const body = lines
    .slice(1)
    .filter((line) => !/^\|?[\s:|-]+\|?$/.test(line))
    .map(parse);
  if (header.length < 2 || body.length === 0) return null;

  return {
    columns: header.slice(0, MAX_COLUMNS),
    rows: body
      .slice(0, MAX_ROWS)
      .map((row) => row.slice(0, MAX_COLUMNS)),
    total: body.length,
  };
}

/**
 * 把工具结果尽量渲染成小表格；不是二维数据就返回 null，由调用方退回文本块。
 * 只在数据形态明确时启用，避免把普通段落误判成表格。
 */
export function parseTabular(text?: string): TableData | null {
  if (!text) return null;
  const trimmed = text.trim();
  if (!trimmed) return null;

  // 解析结果按原文缓存：右栏每秒重渲染时不再重复 JSON.parse。
  // 只缓存中等长度的结果，避免把大块输出长期留在内存里。
  const cacheable = trimmed.length <= 20_000;
  if (cacheable) {
    const cached = tabularCache.get(trimmed);
    if (cached !== undefined) return cached;
  }

  const parsed = parseTabularUncached(trimmed);

  if (cacheable) {
    if (tabularCache.size >= TABULAR_CACHE_MAX) {
      const oldest = tabularCache.keys().next().value;
      if (oldest !== undefined) tabularCache.delete(oldest);
    }
    tabularCache.set(trimmed, parsed);
  }
  return parsed;
}

const TABULAR_CACHE_MAX = 60;
const tabularCache = new Map<string, TableData | null>();

function parseTabularUncached(trimmed: string): TableData | null {
  if (/^[[{]/.test(trimmed)) {
    let value: unknown = null;
    let truncated = false;
    try {
      value = JSON.parse(trimmed);
    } catch {
      // 后端会把工具结果截到 2k 字符，JSON 经常停在半条记录上。
      // 回退到最后一个完整结构并补齐括号，至少把前面的记录展示出来。
      value = repairJSONPrefix(trimmed);
      truncated = value !== null;
    }
    if (value !== null) {
      const table = tableFromValue(value);
      if (table) {
        if (truncated) table.truncated = true;
        return table;
      }
    }
  }

  return tableFromMarkdown(trimmed) ?? tableFromDelimited(trimmed);
}

/** 从被截断的 JSON 前缀里退到最后一个完整结构，再补齐未闭合的括号 */
function repairJSONPrefix(text: string): unknown | null {
  let candidate = text.trim();
  for (let attempt = 0; attempt < 80 && candidate.length > 1; attempt++) {
    const closed = closeJSONPrefix(candidate);
    if (closed) {
      try {
        return JSON.parse(closed);
      } catch {
        // 继续向前退
      }
    }
    const cut = lastStructuralIndex(candidate);
    if (cut < 1) break;
    candidate = candidate.slice(0, cut).trimEnd();
  }
  return null;
}

/** 最后一个不在字符串内的 `,` / `{` / `[`，用于丢掉末尾的半条记录 */
function lastStructuralIndex(text: string): number {
  let inString = false;
  let escaped = false;
  let last = -1;
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (inString) {
      if (escaped) escaped = false;
      else if (char === "\\") escaped = true;
      else if (char === '"') inString = false;
      continue;
    }
    if (char === '"') inString = true;
    else if (char === "," || char === "{" || char === "[") last = index;
  }
  return last;
}

function closeJSONPrefix(text: string): string | null {
  let inString = false;
  let escaped = false;
  const closers: string[] = [];
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (inString) {
      if (escaped) escaped = false;
      else if (char === "\\") escaped = true;
      else if (char === '"') inString = false;
      continue;
    }
    if (char === '"') inString = true;
    else if (char === "{") closers.push("}");
    else if (char === "[") closers.push("]");
    else if (char === "}" || char === "]") {
      if (closers[closers.length - 1] !== char) return null;
      closers.pop();
    }
  }

  let result = text;
  if (inString) {
    if (result.endsWith("\\")) result = result.slice(0, -1);
    result += '"';
  }
  result = result.replace(/[,\s]+$/, "");

  // 截断在对象的半截 key 上时，把这段 key 丢掉
  if (closers[closers.length - 1] === "}") {
    result = result.replace(/,\s*"[^"]*"\s*:\s*$/, "");
    result = result.replace(/,\s*"[^"]*"\s*$/, "");
    result = result.replace(/{\s*"[^"]*"\s*:\s*$/, "{");
    result = result.replace(/[:]\s*$/, "");
  }

  result = result.replace(/[,\s]+$/, "");
  for (let index = closers.length - 1; index >= 0; index--) {
    result += closers[index];
  }
  return result;
}

export function prettyJSON(text?: string): string {
  if (!text) return "";
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

export function summarizeArgs(args?: string, max = 96): string {
  if (!args) return "无参数";
  try {
    const value = JSON.parse(args);
    if (value && typeof value === "object" && !Array.isArray(value)) {
      const parts = Object.entries(value as Record<string, unknown>).map(
        ([key, item]) => {
          if (Array.isArray(item)) return `${key}[${item.length}]`;
          if (item && typeof item === "object") return `${key}={…}`;
          return `${key}=${String(item)}`;
        }
      );
      const text = parts.join(", ") || "无参数";
      return text.length > max ? `${text.slice(0, max)}…` : text;
    }
    const text = String(value);
    return text.length > max ? `${text.slice(0, max)}…` : text;
  } catch {
    const line = firstLine(args);
    return line.length > max ? `${line.slice(0, max)}…` : line;
  }
}

export function extractSql(args?: string): string | null {
  if (!args) return null;
  const keys = new Set(["sql", "query", "statement", "sql_query"]);
  const visit = (value: unknown, depth: number): string | null => {
    if (depth > 3 || value == null) return null;
    if (typeof value === "string") {
      return /\b(select|with)\b/i.test(value) && value.includes(" ")
        ? value
        : null;
    }
    if (Array.isArray(value)) {
      for (const item of value) {
        const found = visit(item, depth + 1);
        if (found) return found;
      }
      return null;
    }
    if (typeof value === "object") {
      for (const [key, item] of Object.entries(value)) {
        if (keys.has(key) && typeof item === "string") return item;
        const found = visit(item, depth + 1);
        if (found) return found;
      }
    }
    return null;
  };
  try {
    return visit(JSON.parse(args), 0);
  } catch {
    return null;
  }
}

export function extractScannedRows(result?: string): number | null {
  if (!result) return null;
  const keys = new Set([
    "scanned_rows",
    "rows_scanned",
    "row_count",
    "total_count",
    "total",
    "count",
  ]);
  try {
    const visit = (value: unknown, depth: number): number | null => {
      if (depth > 3 || value == null) return null;
      if (Array.isArray(value)) return value.length;
      if (typeof value !== "object") return null;
      for (const [key, item] of Object.entries(value)) {
        if (keys.has(key)) {
          if (typeof item === "number") return item;
          if (typeof item === "string" && /^\d+$/.test(item)) {
            return Number(item);
          }
          if (Array.isArray(item)) return item.length;
        }
      }
      for (const item of Object.values(value)) {
        const found = visit(item, depth + 1);
        if (found != null) return found;
      }
      return null;
    };
    return visit(JSON.parse(result), 0);
  } catch {
    return null;
  }
}

export function errorSummary(result?: string): string {
  if (!result) return "未返回错误信息";
  try {
    const value = JSON.parse(result);
    if (value && typeof value === "object") {
      const record = value as Record<string, unknown>;
      const message =
        record.error ?? record.message ?? record.detail ?? record.msg;
      if (typeof message === "string" && message.trim()) return firstLine(message);
    }
  } catch {
    // 非 JSON：取首行
  }
  return firstLine(result) || "调用失败";
}
