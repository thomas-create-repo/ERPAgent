"use client";

import { useEffect, useState } from "react";
import { X } from "lucide-react";
import {
  formatRunDuration,
  type TaskTrace,
  type TraceArtifact,
  type TraceFilter,
} from "@/lib/task-trace";
import OverviewTab from "./OverviewTab";
import TraceTab from "./TraceTab";
import OutputsTab from "./OutputsTab";
import DetailsTab from "./DetailsTab";
import ArtifactView from "./ArtifactView";

export type ConsoleTab = "overview" | "trace" | "outputs" | "details";

interface Props {
  trace: TaskTrace;
  streaming: boolean;
  interrupted: boolean;
  tab: ConsoleTab;
  onTabChange: (tab: ConsoleTab) => void;
  traceFilter: TraceFilter;
  onTraceFilterChange: (filter: TraceFilter) => void;
  onShowFailures: () => void;
  width: number;
  onWidthChange: (width: number) => void;
  sidebarWidth: number;
  narrow: boolean;
  open: boolean;
  onClose: () => void;
  activeArtifact: TraceArtifact | null;
  artifactTabs: TraceArtifact[];
  onSelectArtifactTab: (href: string) => void;
  onCloseArtifactTab: (href: string) => void;
  onBackToConsole: () => void;
  selectedId: string | null;
  onSelectTool: (id: string) => void;
  onOpenTool: (id: string) => void;
  onOpenArtifact: (artifact: TraceArtifact) => void;
  previewOpen: boolean;
  onPreviewOpenChange: (open: boolean) => void;
}

const TAB_LABEL: Record<ConsoleTab, string> = {
  overview: "Overview",
  trace: "Trace",
  outputs: "Outputs",
  details: "Details",
};

function StatusPill({
  streaming,
  interrupted,
  idle,
  failedCount,
  duration,
  onShowFailures,
}: {
  streaming: boolean;
  interrupted: boolean;
  idle: boolean;
  failedCount: number;
  duration: number | null;
  onShowFailures?: () => void;
}) {
  const state = streaming
    ? "running"
    : interrupted
      ? "waiting"
      : idle
        ? "idle"
        : "done";
  const label =
    state === "running"
      ? "Running"
      : state === "waiting"
        ? "Waiting"
        : state === "idle"
          ? "Idle"
          : "Completed";
  const color =
    state === "waiting"
      ? "var(--warning)"
      : state === "idle"
        ? "var(--text-tertiary)"
        : "var(--success)";

  return (
    <span className="flex shrink-0 items-center gap-1.5 text-[11px]">
      <span
        aria-hidden="true"
        className={`h-1.5 w-1.5 rounded-full ${
          state === "running" ? "pulse-dot" : ""
        }`}
        style={{ background: color }}
      />
      <span className="text-ink-2">{label}</span>
      {duration != null && state !== "idle" && (
        <>
          <span className="text-border">/</span>
          <span className="font-mono text-ink-3 tnum">
            {formatRunDuration(duration)}
          </span>
        </>
      )}
      {!streaming && failedCount > 0 && (
        <button
          type="button"
          onClick={onShowFailures}
          className="rounded-[4px] font-mono text-[10px] text-negative tnum transition-colors hover:bg-negative-soft"
          title="只看失败记录"
        >
          {failedCount} failed
        </button>
      )}
    </span>
  );
}

export default function TaskConsole({
  trace,
  streaming,
  interrupted,
  tab,
  onTabChange,
  traceFilter,
  onTraceFilterChange,
  onShowFailures,
  width,
  onWidthChange,
  sidebarWidth,
  narrow,
  open,
  onClose,
  activeArtifact,
  artifactTabs,
  onSelectArtifactTab,
  onCloseArtifactTab,
  onBackToConsole,
  selectedId,
  onSelectTool,
  onOpenTool,
  onOpenArtifact,
  previewOpen,
  onPreviewOpenChange,
}: Props) {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!streaming || !open) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [streaming, open]);

  if (!narrow && !open) return null;

  const runEnd = trace.endedAt ?? (streaming ? now : trace.startedAt);
  const duration =
    trace.startedAt && runEnd ? Math.max(0, runEnd - trace.startedAt) : null;

  const startDrag = (event: React.PointerEvent) => {
    if (narrow) return;
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = width;
    const maxWidth = Math.max(
      400,
      Math.min(760, window.innerWidth - sidebarWidth - 420)
    );

    const onMove = (moveEvent: PointerEvent) => {
      const next = Math.min(
        maxWidth,
        Math.max(400, startWidth + (startX - moveEvent.clientX))
      );
      onWidthChange(next);
    };
    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      document.body.classList.remove("resizing-console");
    };

    document.body.classList.add("resizing-console");
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  return (
    <>
      {narrow && (
        <div
          aria-hidden="true"
          onClick={onClose}
          className={`fixed inset-0 z-40 overlay-soft transition-opacity duration-200 ${
            open ? "opacity-100" : "pointer-events-none opacity-0"
          }`}
        />
      )}

      <aside
        aria-label="任务控制台"
        className={`${
          narrow
            ? `fixed inset-y-0 right-0 z-50 w-[min(440px,94vw)] border-l border-hairline bg-surface transition-transform duration-200 ease-quiet ${
                open ? "translate-x-0" : "translate-x-full"
              }`
            : "relative flex h-full shrink-0 border-l border-hairline bg-surface"
        } flex min-h-0 flex-col`}
        style={narrow ? undefined : { width }}
      >
        {!narrow && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="调整任务控制台宽度"
            aria-valuemin={400}
            aria-valuemax={760}
            aria-valuenow={width}
            onPointerDown={startDrag}
            className="group absolute inset-y-0 -left-1 z-10 w-2 cursor-col-resize"
          >
            <span className="absolute inset-y-0 left-1/2 w-px -translate-x-1/2 bg-transparent transition-colors group-hover:bg-primary/25" />
          </div>
        )}

        <header className="shrink-0 px-4 pb-1 pt-3">
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              {activeArtifact ? (
                <div className="min-w-0">
                  <span
                    className="block truncate font-mono text-[12px] leading-5 text-ink"
                    title={activeArtifact.filename}
                  >
                    {activeArtifact.filename}
                  </span>
                  <p className="truncate text-[11px] leading-4 text-ink-3">
                    {activeArtifact.sourceLabel}
                  </p>
                </div>
              ) : (
                <>
                  <h2 className="truncate text-[14px] font-semibold leading-5 text-ink">
                    任务控制台
                  </h2>
                  <div className="mt-1">
                    <StatusPill
                      streaming={streaming}
                      interrupted={interrupted}
                      idle={!trace.question && trace.tools.length === 0}
                      failedCount={trace.failedCount}
                      duration={duration}
                      onShowFailures={onShowFailures}
                    />
                  </div>
                </>
              )}
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭任务控制台"
              className="-mr-1 -mt-1 flex h-8 w-8 shrink-0 items-center justify-center rounded-[6px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
            >
              <X size={15} strokeWidth={1.5} />
            </button>
          </div>
        </header>

        {artifactTabs.length > 0 && (
          <div className="flex h-10 shrink-0 items-center gap-1 overflow-x-auto border-y border-hairline bg-surface px-2 py-1.5">
            <button
              type="button"
              onClick={onBackToConsole}
              className={`h-7 shrink-0 rounded-[7px] px-2.5 text-[11px] font-semibold transition-colors ${
                activeArtifact
                  ? "text-ink-2 hover:bg-surface-subtle"
                  : "bg-primary text-white"
              }`}
            >
              控制台
            </button>
            {artifactTabs.map((artifact) => {
              const active = activeArtifact?.href === artifact.href;
              return (
                <span
                  key={artifact.href}
                  className={`flex h-7 shrink-0 items-center rounded-[7px] transition-colors ${
                    active ? "bg-primary text-white" : "hover:bg-surface-subtle"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => onSelectArtifactTab(artifact.href)}
                    className={`h-7 max-w-[150px] truncate px-2 font-mono text-[11px] ${
                      active ? "text-white" : "text-ink-2"
                    }`}
                    title={artifact.filename}
                  >
                    {artifact.filename}
                  </button>
                  <button
                    type="button"
                    onClick={() => onCloseArtifactTab(artifact.href)}
                    aria-label={`关闭 ${artifact.filename}`}
                    className={`mr-0.5 flex h-4 w-4 items-center justify-center rounded-[3px] ${
                      active
                        ? "text-white/60 hover:bg-white/15 hover:text-white"
                        : "text-ink-3 hover:bg-raised hover:text-ink"
                    }`}
                  >
                    <X size={9} strokeWidth={1.6} />
                  </button>
                </span>
              );
            })}
          </div>
        )}

        {activeArtifact ? (
          <ArtifactView
            artifact={activeArtifact}
            previewOpen={previewOpen}
            onPreviewOpenChange={onPreviewOpenChange}
          />
        ) : (
          <>
            <div
              role="tablist"
              aria-label="任务控制台视图"
              className="flex shrink-0 items-center gap-0.5 overflow-x-auto border-b border-hairline px-3 py-2"
            >
              {(Object.keys(TAB_LABEL) as ConsoleTab[]).map((key) => {
                const active = tab === key;
                const count =
                  key === "trace"
                    ? trace.tools.length
                    : key === "outputs"
                      ? trace.artifacts.length
                      : null;
                return (
                  <button
                    key={key}
                    role="tab"
                    aria-selected={active}
                    type="button"
                    onClick={() => onTabChange(key)}
                    className={`inline-flex h-8 items-center gap-1.5 rounded-[7px] px-2.5 text-[12px] font-semibold transition-colors ${
                      active
                        ? "bg-primary text-white"
                        : "text-ink-2 hover:bg-surface-subtle"
                    }`}
                  >
                    {TAB_LABEL[key]}
                    {count != null && count > 0 && (
                      <span
                        className={
                          active
                            ? "inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-white/20 px-1 font-mono text-[10px] font-bold tnum text-white"
                            : "font-mono text-[10px] font-bold tnum text-ink-3"
                        }
                      >
                        {count}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {tab === "overview" && (
                <OverviewTab
                  trace={trace}
                  now={now}
                  selectedId={selectedId}
                  onSelectTool={onOpenTool}
                />
              )}
              {tab === "trace" && (
                <TraceTab
                  trace={trace}
                  now={now}
                  selectedId={selectedId}
                  filter={traceFilter}
                  onFilterChange={onTraceFilterChange}
                  onSelect={onSelectTool}
                  onOpenDetails={onOpenTool}
                />
              )}
              {tab === "outputs" && (
                <OutputsTab trace={trace} onOpenArtifact={onOpenArtifact} />
              )}
              {tab === "details" && (
                <DetailsTab
                  trace={trace}
                  now={now}
                  selectedId={selectedId}
                  onSelectTool={onOpenTool}
                />
              )}
            </div>
          </>
        )}
      </aside>
    </>
  );
}
