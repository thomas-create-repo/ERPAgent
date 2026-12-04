"use client";

import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import {
  extractScannedRows,
  extractSql,
  formatClock,
  formatMs,
  parseTabular,
  prettyJSON,
  toolDuration,
  toolLabel,
  type TaskTrace,
  type TraceTool,
} from "@/lib/task-trace";
import {
  CodeBlock,
  KindBadge,
  MiniTable,
  SectionLabel,
  ToolStatus,
} from "./primitives";

interface Props {
  trace: TaskTrace;
  now: number;
  selectedId: string | null;
  onSelectTool: (id: string) => void;
}

function InfoRow({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: string;
}) {
  return (
    <div className="flex items-center justify-between gap-3 py-1.5">
      <span className="shrink-0 text-[11px] text-ink-3">{label}</span>
      <span
        className={`min-w-0 truncate text-right font-mono text-[11px] tnum ${
          tone ?? "text-ink-2"
        }`}
      >
        {value}
      </span>
    </div>
  );
}

function SelectedTool({
  tool,
  trace,
  now,
}: {
  tool: TraceTool;
  trace: TaskTrace;
  now: number;
}) {
  const [rawOpen, setRawOpen] = useState(false);
  const sql = extractSql(tool.args);
  const rows = extractScannedRows(tool.result);
  const table = parseTabular(tool.result);
  const hasArgs = Boolean(
    tool.args && tool.args !== "{}" && tool.args !== "null"
  );
  const hasResult = Boolean(tool.result);
  const step = trace.steps.find((item) =>
    item.tools.some((child) => child.id === tool.id)
  );

  return (
    <div className="flex flex-col gap-4 p-4">
      <section
        className="relative rounded-[12px] border border-hairline bg-surface-subtle px-3 py-2.5"
        aria-label="当前记录"
      >
        <span
          aria-hidden="true"
          className="absolute bottom-2 left-0 top-2 w-1 rounded-full bg-primary"
        />
        <div className="flex items-center gap-1.5">
          <span
            className="min-w-0 flex-1 truncate text-[13px] font-medium text-ink"
            title={tool.name}
          >
            {toolLabel(tool.name)}
          </span>
          <KindBadge kind={tool.kind} />
          <ToolStatus status={tool.status} />
        </div>
        <p className="mt-1 truncate text-[11px] text-ink-3">
          {step ? `${step.title} · ` : ""}
          {formatMs(toolDuration(tool, now))}
        </p>
      </section>

      {!hasArgs && !sql && !hasResult ? (
        <p className="rounded-lg border border-dashed border-hairline bg-surface-subtle px-2.5 py-2 text-[11px] leading-5 text-ink-3">
          {tool.status === "error"
            ? "本次调用没有入参，也没有返回内容，任务可能已中断。"
            : "本次调用没有入参、SQL 和返回内容。"}
        </p>
      ) : (
        <>
          {hasArgs && (
            <section>
              <SectionLabel>入参</SectionLabel>
              <CodeBlock text={prettyJSON(tool.args)} maxHeight={180} />
            </section>
          )}

          {sql && (
            <section>
              <SectionLabel>SQL</SectionLabel>
              <CodeBlock text={sql} maxHeight={160} wrap={false} />
            </section>
          )}

          {!hasResult && (
            <p className="text-[11px] text-ink-3">
              {tool.status === "error"
                ? "没有返回内容，任务可能已中断。"
                : "没有返回内容。"}
            </p>
          )}

          {hasResult && (
            <section>
              <SectionLabel
                right={
                  table ? (
                    <button
                      type="button"
                      onClick={() => setRawOpen((open) => !open)}
                      className="inline-flex h-6 items-center gap-0.5 rounded-[6px] px-1 text-[11px] text-ink-3 transition-colors hover:bg-surface hover:text-ink"
                    >
                      {rawOpen ? (
                        <ChevronDown size={10} strokeWidth={1.5} />
                      ) : (
                        <ChevronRight size={10} strokeWidth={1.5} />
                      )}
                      {rawOpen ? "看表格" : "看原文"}
                    </button>
                  ) : null
                }
              >
                出参
              </SectionLabel>
              {rawOpen || !table ? (
                <CodeBlock text={prettyJSON(tool.result)} maxHeight={260} />
              ) : (
                <div className="overflow-hidden rounded-[8px] border border-hairline">
                  <MiniTable table={table} maxRows={8} />
                </div>
              )}
            </section>
          )}
        </>
      )}

      <section>
        <SectionLabel>运行信息</SectionLabel>
        <div className="divide-y divide-hairline rounded-[8px] border border-hairline px-2.5">
          <InfoRow
            label="状态"
            value={
              tool.status === "done"
                ? "完成"
                : tool.status === "running"
                  ? "运行中"
                  : "失败"
            }
            tone={
              tool.status === "error"
                ? "text-negative"
                : tool.status === "running"
                  ? "text-success"
                  : "text-ink-2"
            }
          />
          <InfoRow label="耗时" value={formatMs(toolDuration(tool, now))} />
          <InfoRow label="开始" value={formatClock(tool.startedAt)} />
          <InfoRow label="结束" value={formatClock(tool.endedAt)} />
          <InfoRow
            label="扫描行数"
            value={rows == null ? "—" : String(rows)}
          />
          <InfoRow label="调用 ID" value={tool.id} />
        </div>
      </section>
    </div>
  );
}

export default function DetailsTab({
  trace,
  now,
  selectedId,
  onSelectTool,
}: Props) {
  const selected = useMemo(
    () => trace.tools.find((tool) => tool.id === selectedId) ?? null,
    [trace.tools, selectedId]
  );

  if (selected) {
    return <SelectedTool tool={selected} trace={trace} now={now} />;
  }

  return (
    <div className="p-4">
      <p className="rounded-xl border border-dashed border-hairline bg-surface-subtle px-3 py-6 text-center text-[11px] leading-5 text-ink-3">
        在对话里点工具 chip、在 Overview 点步骤，
        <br />
        或在 Trace 里选一条记录，这里会显示入参和出参。
      </p>

      {trace.tools.length > 0 && (
        <div className="mt-3">
          <SectionLabel>最近调用</SectionLabel>
          <ul className="flex flex-col gap-1">
            {trace.tools.slice(-4).reverse().map((tool) => (
              <li key={tool.id}>
                <button
                  type="button"
                  onClick={() => onSelectTool(tool.id)}
                  className="flex w-full items-center gap-2 rounded-[6px] px-2 py-1.5 text-left hover:bg-surface-subtle"
                >
                  <KindBadge kind={tool.kind} />
                  <span
                    className="min-w-0 flex-1 truncate text-[11.5px] text-ink-2"
                    title={tool.name}
                  >
                    {toolLabel(tool.name)}
                  </span>
                  <span className="shrink-0 font-mono text-[10px] text-ink-3 tnum">
                    {formatMs(toolDuration(tool, now))}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
