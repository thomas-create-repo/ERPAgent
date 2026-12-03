"use client";

import { useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import {
  KIND_META,
  formatClock,
  formatMs,
  formatRunDuration,
  toolDuration,
  type TaskTrace,
  type ToolKind,
} from "@/lib/task-trace";
import { StatusDot } from "./primitives";

interface Props {
  trace: TaskTrace;
  now: number;
  selectedId: string | null;
  onSelectTool: (id: string) => void;
}

function SectionCard({
  title,
  badge,
  children,
}: {
  title: string;
  badge?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-xl border border-hairline bg-surface p-3.5 shadow-lift">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-[14px] font-semibold text-ink">{title}</h3>
        {badge}
      </div>
      <div className="mt-3">{children}</div>
    </section>
  );
}

function Kpi({
  label,
  value,
  sub,
  tone,
}: {
  label: string;
  value: string;
  sub: string;
  tone: string;
}) {
  return (
    <div className="rounded-xl border border-hairline bg-surface-subtle p-3">
      <p className="truncate text-[11px] font-medium text-ink-3">{label}</p>
      <p
        className={`mt-1 text-[22px] font-semibold leading-7 tracking-tight tnum ${tone}`}
      >
        {value}
      </p>
      <p className="mt-0.5 truncate text-[11px] leading-4 text-ink-3">
        {sub}
      </p>
    </div>
  );
}

export default function OverviewTab({
  trace,
  now,
  selectedId,
  onSelectTool,
}: Props) {
  const [distributionOpen, setDistributionOpen] = useState(true);

  const done = trace.tools.filter((tool) => tool.status === "done").length;
  const runEnd =
    trace.endedAt ?? (trace.runningCount > 0 ? now : trace.startedAt);
  const runDuration =
    trace.startedAt && runEnd ? Math.max(0, runEnd - trace.startedAt) : null;
  const stepsDone = trace.steps.filter((step) => step.status === "done").length;

  const distribution = useMemo(() => {
    const kinds: ToolKind[] = ["inspect", "query", "transform", "visualize"];
    return kinds
      .map((kind) => {
        const tools = trace.tools.filter((tool) => tool.kind === kind);
        const duration = tools.reduce(
          (sum, tool) => sum + (toolDuration(tool, now) ?? 0),
          0
        );
        return { kind, count: tools.length, duration };
      })
      .filter((item) => item.count > 0);
  }, [trace.tools, now]);
  const maxCount = Math.max(1, ...distribution.map((item) => item.count));

  return (
    <div className="flex flex-col gap-4 p-4">
      <SectionCard title="Summary">
        <p className="text-[11px] font-medium text-ink-3">当前任务</p>
        <p className="mt-1 whitespace-pre-wrap text-[14px] leading-6 text-ink">
          {trace.question || "还没有提问"}
        </p>

        <div className="mt-4 grid grid-cols-2 gap-2">
          <Kpi
            label="工具调用"
            value={String(trace.tools.length)}
            sub={`${trace.steps.length} 个阶段`}
            tone="text-ink"
          />
          <Kpi
            label="成功率"
            value={
              trace.tools.length > 0
                ? `${Math.round(trace.successRate * 100)}%`
                : "—"
            }
            sub={
              trace.tools.length > 0
                ? `${done}/${trace.tools.length} 已完成`
                : "暂无调用"
            }
            tone={trace.tools.length > 0 ? "text-success" : "text-ink-3"}
          />
          <Kpi
            label="产物"
            value={String(trace.artifacts.length)}
            sub="个文件"
            tone={trace.artifacts.length > 0 ? "text-query" : "text-ink-3"}
          />
          <Kpi
            label="耗时"
            value={formatRunDuration(runDuration)}
            sub="累计"
            tone={runDuration != null ? "text-visualize" : "text-ink-3"}
          />
        </div>

        <div className="mt-3 flex items-center gap-2 border-t border-hairline pt-2.5 font-mono text-[11px] text-ink-3 tnum">
          <span>
            {trace.startedAt
              ? `${formatClock(trace.startedAt)} → ${formatClock(runEnd)}`
              : "未开始"}
          </span>
          {trace.runningCount > 0 && (
            <span className="ml-auto text-success">
              {trace.runningCount} running
            </span>
          )}
        </div>
      </SectionCard>

      <SectionCard
        title="Progress"
        badge={
          <span className="font-mono text-[11px] text-ink-3 tnum">
            {stepsDone}/{trace.steps.length} 阶段
          </span>
        }
      >
        {trace.steps.length === 0 ? (
          <p className="rounded-lg border border-dashed border-hairline bg-surface-subtle px-3 py-6 text-center text-[11px] text-ink-3">
            执行开始后，步骤会出现在这里
          </p>
        ) : (
          <ol className="flex flex-col gap-0.5">
            {trace.steps.map((step, index) => {
              const active = step.tools.some((tool) => tool.id === selectedId);
              const duration =
                step.startedAt && step.endedAt
                  ? step.endedAt - step.startedAt
                  : step.startedAt
                    ? Math.max(0, now - step.startedAt)
                    : null;
              return (
                <li
                  key={step.id}
                  className={`relative rounded-lg transition-colors ${
                    active ? "bg-surface-subtle" : "hover:bg-surface-subtle"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className="absolute bottom-2 left-0 top-2 w-1 rounded-full"
                    style={{
                      backgroundColor: `color-mix(in srgb, ${KIND_META[step.kind].color} 60%, transparent)`,
                    }}
                  />
                  <button
                    type="button"
                    onClick={() => {
                      if (step.tools[0]) onSelectTool(step.tools[0].id);
                    }}
                    className="flex w-full items-start gap-2 py-2 pl-3 pr-2 text-left"
                  >
                    <span className="w-4 shrink-0 pt-1 font-mono text-[10px] text-ink-3 tnum">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                    <span className="shrink-0 pt-0.5">
                      <StatusDot status={step.status} pulse />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2">
                        <span className="min-w-0 flex-1 truncate text-[13px] text-ink">
                          {step.title}
                        </span>
                        <span className="shrink-0 font-mono text-[11px] text-ink-3 tnum">
                          {formatMs(duration)}
                        </span>
                      </span>
                      <span className="mt-0.5 block truncate text-[11px] leading-4 text-ink-3">
                        {step.description}
                      </span>
                    </span>
                  </button>

                  {step.tools.length > 1 && (
                    <ul className="mb-1 ml-9 mr-2 flex flex-col gap-0.5 border-l border-hairline pl-2.5">
                      {step.tools.map((tool) => (
                        <li key={tool.id}>
                          <button
                            type="button"
                            onClick={() => onSelectTool(tool.id)}
                            className={`flex h-7 w-full items-center gap-2 rounded-md px-2 text-left transition-colors ${
                              tool.id === selectedId
                                ? "bg-surface"
                                : "hover:bg-surface"
                            }`}
                          >
                            <span
                              className="h-1 w-1 shrink-0 rounded-full"
                              style={{
                                backgroundColor:
                                  tool.status === "error"
                                    ? "var(--error)"
                                    : KIND_META[tool.kind].color,
                              }}
                            />
                            <span
                              className={`min-w-0 flex-1 truncate font-mono text-[11px] ${
                                tool.status === "error"
                                  ? "text-negative"
                                  : "text-ink-2"
                              }`}
                            >
                              {tool.name}
                            </span>
                            <span className="shrink-0 font-mono text-[10px] text-ink-3 tnum">
                              {formatMs(toolDuration(tool, now))}
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </li>
              );
            })}
          </ol>
        )}
      </SectionCard>

      {distribution.length > 0 && (
      <section className="rounded-xl border border-hairline bg-surface p-3.5 shadow-lift">
        <button
          type="button"
          onClick={() => setDistributionOpen((open) => !open)}
          aria-expanded={distributionOpen}
          className="flex w-full items-center gap-2 text-left"
        >
          <h3 className="text-[14px] font-semibold text-ink">工具分布</h3>
          <span className="ml-auto font-mono text-[11px] text-ink-3 tnum">
            {distribution.length} 类 · {trace.tools.length} tools
          </span>
          {distributionOpen ? (
            <ChevronDown size={13} strokeWidth={1.5} className="text-ink-3" />
          ) : (
            <ChevronRight size={13} strokeWidth={1.5} className="text-ink-3" />
          )}
        </button>

        {distributionOpen && (
          <div className="mt-3 flex flex-col gap-1.5">
            {distribution.map((item) => (
              <div
                key={item.kind}
                className="rounded-lg border border-hairline bg-surface-subtle px-2.5 py-2"
              >
                <div className="flex items-center gap-2">
                  <span
                    className="h-1.5 w-1.5 shrink-0 rounded-full"
                    style={{ backgroundColor: KIND_META[item.kind].color }}
                  />
                  <span
                    className="text-[11px] font-medium"
                    style={{ color: KIND_META[item.kind].color }}
                  >
                    {KIND_META[item.kind].label}
                  </span>
                  <span className="ml-auto font-mono text-[11px] text-ink-3 tnum">
                    {item.count} calls · {formatMs(item.duration)}
                  </span>
                </div>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface">
                  <div
                    className="h-full rounded-full"
                    style={{
                      width: `${(item.count / maxCount) * 100}%`,
                      backgroundColor: `color-mix(in srgb, ${KIND_META[item.kind].color} 80%, transparent)`,
                    }}
                  />
                </div>
              </div>
            ))}
            {distribution.length === 0 && (
              <p className="text-[11px] text-ink-3">还没有工具调用</p>
            )}
          </div>
        )}
      </section>
      )}
    </div>
  );
}
