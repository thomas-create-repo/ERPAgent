"use client";

import { useState } from "react";
import { Check, ChevronDown, ChevronRight } from "lucide-react";
import {
  KIND_META,
  errorSummary,
  formatClock,
  formatMs,
  parseTabular,
  summarizeArgs,
  toolDuration,
  toolLabel,
  type TaskTrace,
  type TraceFilter,
  type TraceTool,
} from "@/lib/task-trace";
import { CodeBlock, MiniTable, ToolStatus } from "./primitives";

interface Props {
  trace: TaskTrace;
  now: number;
  selectedId: string | null;
  filter: TraceFilter;
  onFilterChange: (filter: TraceFilter) => void;
  onSelect: (id: string) => void;
  onOpenDetails: (id: string) => void;
}

const FILTERS: { key: TraceFilter; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "failed", label: "失败" },
  { key: "query", label: "查询" },
  { key: "visualize", label: "生成" },
];

/** 结果里可以当标题读的字段 */
const TITLE_KEYS = ["message", "msg", "detail", "summary", "text", "content"];

function scalar(value: unknown): string {
  if (Array.isArray(value)) return `${value.length} 项`;
  if (value && typeof value === "object") return "{…}";
  return String(value);
}

/** JSON 对象压成「标题 + 少量字段」，避免在 400px 里铺一段 JSON 碎片 */
function jsonResult(result: string) {
  try {
    const value = JSON.parse(result);
    if (!value || typeof value !== "object" || Array.isArray(value)) return null;
    const record = value as Record<string, unknown>;
    let title: string | null = null;
    const rows: [string, string][] = [];
    for (const [key, item] of Object.entries(record)) {
      if (item == null || item === "") continue;
      if (!title && TITLE_KEYS.includes(key) && typeof item === "string") {
        title = item;
        continue;
      }
      rows.push([key, scalar(item)]);
    }
    if (!title && rows.length === 0) return null;
    return { title, rows: rows.slice(0, 4), more: Math.max(0, rows.length - 4) };
  } catch {
    return null;
  }
}

/** 纯文本结果：首行当标题，后面形如 `键: 值` 的行排成字段 */
function textResult(result: string) {
  const lines = result.trim().split("\n").filter((line) => line.trim());
  if (lines.length < 2) return null;
  const rows: [string, string][] = [];
  for (const line of lines.slice(1)) {
    const match = line.match(/^([^：:]{1,16})[：:]\s*(.+)$/);
    if (!match) return null;
    rows.push([match[1].trim(), match[2].trim()]);
  }
  return {
    title: lines[0].trim(),
    rows: rows.slice(0, 4),
    more: Math.max(0, rows.length - 4),
  };
}

function ResultCard({
  title,
  rows,
  more,
}: {
  title: string | null;
  rows: [string, string][];
  more: number;
}) {
  const success = title ? /✅|成功|完成|已生成/.test(title) : false;
  const message = title?.replace(/^[✅☑️✔️\s]+/, "") ?? "";

  return (
    <div className="rounded-lg border border-hairline bg-surface-subtle px-2.5 py-2">
      {title && (
        <p className="flex items-start gap-1.5 text-[12px] leading-[1.55] text-ink-2">
          {success && (
            <Check
              size={11}
              strokeWidth={2.4}
              className="mt-[3px] shrink-0 text-success"
              aria-hidden="true"
            />
          )}
          <span className="line-clamp-2 min-w-0 break-words">{message}</span>
        </p>
      )}
      {rows.length > 0 && (
        <dl
          className={`grid grid-cols-[auto_minmax(0,1fr)] gap-x-2.5 gap-y-0.5 ${
            title ? "mt-1.5" : ""
          }`}
        >
          {rows.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="truncate font-mono text-[10px] leading-4 text-ink-3">
                {key}
              </dt>
              <dd
                className="truncate font-mono text-[10px] leading-4 text-ink-2"
                title={value}
              >
                {value}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {more > 0 && (
        <p className="mt-1 font-mono text-[10px] text-ink-3">还有 {more} 个字段</p>
      )}
    </div>
  );
}

function ResultPreview({
  tool,
  expanded,
}: {
  tool: TraceTool;
  expanded: boolean;
}) {
  if (tool.status === "error") {
    return (
      <div className="rounded-lg border border-negative/30 bg-negative-soft px-2.5 py-2">
        <p className="line-clamp-2 text-[11px] leading-[1.55] text-negative">
          {tool.result
            ? errorSummary(tool.result)
            : "没有返回内容，任务可能已中断"}
        </p>
      </div>
    );
  }

  if (!tool.result) {
    return (
      <p className="rounded-lg border border-dashed border-hairline px-2.5 py-2 text-[11px] text-ink-3">
        {tool.status === "running" ? "等待结果…" : "没有返回内容"}
      </p>
    );
  }

  if (expanded) {
    return <CodeBlock text={tool.result} maxHeight={260} />;
  }

  const table = parseTabular(tool.result);
  if (table) {
    return (
      <div>
        <p className="mb-1 font-mono text-[10px] text-ink-3">
          {table.truncated ? "结果预览" : "返回记录"}
          <span className="mx-1 text-ink-2 tnum">
            {Math.min(3, table.rows.length)}
          </span>
          条
        </p>
        <div className="overflow-hidden rounded-lg border border-hairline bg-surface">
          <MiniTable table={table} maxRows={3} maxColumns={4} />
        </div>
      </div>
    );
  }

  const structured = jsonResult(tool.result) ?? textResult(tool.result);
  if (structured) {
    return (
      <ResultCard
        title={structured.title}
        rows={structured.rows}
        more={structured.more}
      />
    );
  }

  // 普通长文本：折叠态给浅色预览，展开后再看原始代码块
  return (
    <div className="rounded-lg border border-hairline bg-surface-subtle px-2.5 py-2">
      <p className="line-clamp-3 whitespace-pre-line break-words font-mono text-[10px] leading-[1.6] text-ink-2">
        {tool.result}
      </p>
    </div>
  );
}

function TraceRecord({
  tool,
  index,
  now,
  selected,
  onSelect,
  onOpenDetails,
}: {
  tool: TraceTool;
  index: number;
  now: number;
  selected: boolean;
  onSelect: () => void;
  onOpenDetails: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const failed = tool.status === "error";
  const hasResult = (tool.result?.length ?? 0) > 0;
  const args = summarizeArgs(tool.args);
  const hasArgs = Boolean(tool.args) && args !== "无参数";

  return (
    <li
      className={`relative overflow-hidden rounded-xl border bg-surface transition-colors ${
        failed
          ? "border-negative/40"
          : selected
            ? "border-primary/25"
            : "border-hairline"
      }`}
    >
      {selected && (
        <span
          aria-hidden="true"
          className="absolute bottom-2 left-0 top-2 w-[3px] rounded-r-full bg-primary"
        />
      )}

      <div className="flex items-center gap-2 px-3 pb-1 pt-2.5">
        <button
          type="button"
          onClick={onSelect}
          className="flex min-w-0 flex-1 items-center gap-2 text-left"
        >
          <span className="w-4 shrink-0 font-mono text-[10px] text-ink-3 tnum">
            {String(index).padStart(2, "0")}
          </span>
          <span
            className="h-1.5 w-1.5 shrink-0 rounded-full"
            style={{ backgroundColor: KIND_META[tool.kind].color }}
          />
          <span
            className="min-w-0 flex-1 truncate text-[12px] font-medium text-ink"
            title={tool.name}
          >
            {toolLabel(tool.name)}
          </span>
        </button>
        <span className="shrink-0 font-mono text-[10px] text-ink-3 tnum">
          {formatMs(toolDuration(tool, now))}
        </span>
        <ToolStatus status={tool.status} />
        <button
          type="button"
          onClick={() => setCollapsed((value) => !value)}
          aria-label={collapsed ? "展开结果" : "收起结果"}
          aria-expanded={!collapsed}
          className="-mr-1 flex h-5 w-5 shrink-0 items-center justify-center rounded-[4px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
        >
          <ChevronDown
            size={12}
            strokeWidth={1.6}
            className={`transition-transform ${collapsed ? "-rotate-90" : ""}`}
          />
        </button>
      </div>

      <div className="px-3 pb-2.5 pl-[34px]">
        {hasArgs && (
          <p className="truncate font-mono text-[10px] text-ink-3">
            入参 {args}
          </p>
        )}

        {!collapsed && (
          <>
            <div className="mt-1.5">
              <ResultPreview tool={tool} expanded={expanded} />
            </div>

            <div className="mt-1.5 flex items-center">
          {hasResult && (
            <button
              type="button"
              onClick={() => setExpanded((value) => !value)}
              className="inline-flex h-6 items-center gap-0.5 rounded-[6px] px-1 text-[11px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
            >
              {expanded ? (
                <ChevronDown size={10} strokeWidth={1.6} />
              ) : (
                <ChevronRight size={10} strokeWidth={1.6} />
              )}
              {expanded ? "收起原文" : "查看原文"}
            </button>
          )}
          <button
            type="button"
            onClick={onOpenDetails}
            className="ml-auto inline-flex h-6 items-center gap-0.5 rounded-[6px] px-1.5 text-[11px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
          >
            详情
            <ChevronRight size={10} strokeWidth={1.6} />
          </button>
            </div>
          </>
        )}
      </div>
    </li>
  );
}

export default function TraceTab({
  trace,
  now,
  selectedId,
  filter,
  onFilterChange,
  onSelect,
  onOpenDetails,
}: Props) {
  const counts: Record<TraceFilter, number> = {
    all: trace.tools.length,
    failed: trace.tools.filter((tool) => tool.status === "error").length,
    query: trace.tools.filter((tool) => tool.kind === "query").length,
    visualize: trace.tools.filter((tool) => tool.kind === "visualize").length,
  };
  const visible = trace.tools.filter((tool) => {
    if (filter === "all") return true;
    if (filter === "failed") return tool.status === "error";
    return tool.kind === filter;
  });

  return (
    <div className="flex flex-col gap-2.5 p-4">
      <div className="rounded-xl border border-hairline bg-surface-subtle px-3.5 py-3">
        <div className="flex items-center gap-2">
          <span className="font-mono text-[10px] text-ink-3 tnum">01</span>
          <span className="text-[12px] font-medium text-ink">开始运行</span>
          <span className="ml-auto font-mono text-[10px] text-ink-3 tnum">
            {formatClock(trace.startedAt)}
          </span>
        </div>
        <p className="mt-1 line-clamp-2 pl-[24px] text-[11px] leading-[1.6] text-ink-3">
          {trace.question || "Agent 开始处理请求。"}
        </p>
      </div>

      {trace.tools.length > 0 && (
        <div className="flex items-center gap-1 overflow-x-auto">
          {FILTERS.map(({ key, label }) => {
            const active = filter === key;
            const count = counts[key];
            const disabled = key !== "all" && count === 0;
            return (
              <button
                key={key}
                type="button"
                disabled={disabled}
                onClick={() => onFilterChange(key)}
                aria-pressed={active}
                className={`inline-flex h-7 shrink-0 items-center gap-1 rounded-full px-2.5 text-[11px] transition-colors ${
                  active
                    ? "bg-primary font-medium text-white"
                    : disabled
                      ? "cursor-default text-ink-3/50"
                      : "border border-hairline bg-surface text-ink-2 hover:bg-surface-subtle"
                }`}
              >
                {label}
                {count > 0 && (
                  <span
                    className={`font-mono text-[10px] tnum ${
                      active ? "text-white/60" : "text-ink-3"
                    }`}
                  >
                    {count}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}

      <ol className="flex flex-col gap-2 pb-4">
        {visible.map((tool) => (
          <TraceRecord
            key={tool.id}
            tool={tool}
            index={trace.tools.indexOf(tool) + 2}
            now={now}
            selected={tool.id === selectedId}
            onSelect={() => onSelect(tool.id)}
            onOpenDetails={() => onOpenDetails(tool.id)}
          />
        ))}
      </ol>

      {trace.tools.length > 0 && visible.length === 0 && (
        <p className="rounded-xl border border-dashed border-hairline px-3 py-8 text-center text-[11px] text-ink-3">
          当前筛选下没有记录
        </p>
      )}

      {trace.tools.length === 0 && (
        <p className="rounded-xl border border-dashed border-hairline px-3 py-8 text-center text-[11px] text-ink-3">
          还没有工具调用记录
        </p>
      )}

      <p className="border-t border-hairline pt-2 font-mono text-[10px] text-ink-3 tnum">
        {filter === "all"
          ? `${trace.tools.length} 条记录`
          : `${visible.length} / ${trace.tools.length} 条记录`}{" "}
        · {trace.artifacts.length} 个产物
      </p>
    </div>
  );
}
