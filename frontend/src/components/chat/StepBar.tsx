"use client";

import { useDeferredValue, useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { ChatArtifact } from "@/lib/artifacts";
import { extractChatArtifacts } from "@/lib/artifacts";
import type { ChatMessage } from "@/lib/types";
import {
  KIND_META,
  classifyTool,
  formatMs,
  toolDuration,
  toolLabel,
  toolsOfMessage,
} from "@/lib/task-trace";

interface Props {
  message: ChatMessage;
  streaming?: boolean;
  onSelectTool: (id: string) => void;
  onOpenArtifact: (artifact: ChatArtifact) => void;
}

const ARTIFACT_TONE: Record<string, string> = {
  dataset: "var(--query)",
  sql: "var(--inspect)",
  chart: "var(--visualize)",
  report: "var(--transform)",
};

function artifactMeta(artifact: ChatArtifact): { label: string; color: string } {
  const ext = artifact.filename.split(".").pop()?.toLowerCase() ?? "";
  if (ext === "sql") return { label: "SQL", color: ARTIFACT_TONE.sql };
  if (artifact.kind === "image") {
    return { label: "图表", color: ARTIFACT_TONE.chart };
  }
  if (artifact.kind === "csv" || artifact.kind === "json") {
    return { label: "数据集", color: ARTIFACT_TONE.dataset };
  }
  return { label: "报告", color: ARTIFACT_TONE.report };
}

/**
 * 对话里的执行过程：折叠成一行「N tools · 总耗时」，
 * 展开后每个工具是一枚按类型取色的 chip。chip 点击进入右栏 Details。
 */
export default function StepBar({
  message,
  streaming,
  onSelectTool,
  onOpenArtifact,
}: Props) {
  const [expanded, setExpanded] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!streaming) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [streaming]);

  const tools = useMemo(() => toolsOfMessage(message), [message]);
  // 流式期间每帧对全文跑产物正则太贵，延后到空闲时再提取
  const deferredContent = useDeferredValue(message.content);
  const artifacts = useMemo(
    () =>
      extractChatArtifacts({
        content: deferredContent,
        toolCalls: message.toolCalls,
      }),
    [deferredContent, message.toolCalls]
  );

  if (tools.length === 0 && artifacts.length === 0) return null;

  const durations = tools.map((tool) => toolDuration(tool, now) ?? 0);
  const total = durations.reduce((sum, value) => sum + value, 0);
  const fallbackTotal =
    message.startedAt && message.endedAt
      ? message.endedAt - message.startedAt
      : 0;
  const runTotal = total > 0 ? total : fallbackTotal;
  const running = tools.some((tool) => tool.status === "running");
  const failed = tools.filter((tool) => tool.status === "error").length;

  return (
    <div className="min-w-0">
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        aria-expanded={expanded}
        className="flex h-8 max-w-full items-center gap-2 rounded-[6px] pr-1.5 text-left text-[12px] text-ink-3 transition-colors hover:text-ink"
      >
        <span
          aria-hidden="true"
          className={`h-1.5 w-1.5 shrink-0 rounded-full ${
            running ? "pulse-dot" : ""
          }`}
          style={{
            background:
              failed > 0
                ? "var(--error)"
                : running
                  ? "var(--success)"
                  : "var(--text-tertiary)",
          }}
        />
        <span className="font-mono tnum">
          {tools.length} 个工具 · {formatMs(runTotal)}
        </span>
        {failed > 0 && (
          <span className="font-mono text-[10px] text-negative tnum">
            {failed} 失败
          </span>
        )}
        {expanded ? (
          <ChevronDown size={13} strokeWidth={1.5} className="text-ink-3" />
        ) : (
          <ChevronRight size={13} strokeWidth={1.5} className="text-ink-3" />
        )}
      </button>

      {expanded && (
        <div className="mt-1 flex flex-wrap gap-1.5">
          {tools.map((tool) => {
            const failedTool = tool.status === "error";
            const kind = classifyTool(tool.name);
            return (
              <button
                key={tool.id}
                type="button"
                onClick={() => onSelectTool(tool.id)}
                className="inline-flex h-7 max-w-full items-center gap-1.5 rounded-full border border-hairline bg-surface px-2.5 text-[11px] text-ink-2 transition-colors hover:border-hairline-strong hover:bg-surface-subtle"
                style={
                  failedTool
                    ? {
                        color: "var(--error)",
                        borderColor:
                          "color-mix(in srgb, var(--error) 35%, transparent)",
                        backgroundColor: "var(--negative-soft)",
                      }
                    : undefined
                }
                title={`${tool.name} · ${tool.summary}`}
              >
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{
                    background: failedTool
                      ? "var(--error)"
                      : KIND_META[kind].color,
                  }}
                />
                <span className="truncate">{toolLabel(tool.name)}</span>
                <span className="shrink-0 font-mono text-[10px] text-ink-3 tnum">
                  {formatMs(toolDuration(tool, now))}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {artifacts.length > 0 && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] text-ink-3">产物</span>
          {artifacts.slice(0, 4).map((artifact) => {
            const meta = artifactMeta(artifact);
            return (
              <button
                key={artifact.href}
                type="button"
                onClick={() => onOpenArtifact(artifact)}
                className="inline-flex h-7 max-w-[200px] items-center gap-1.5 rounded-full border border-hairline bg-surface px-2.5 text-[11px] text-ink-2 transition-colors hover:border-hairline-strong hover:bg-surface-subtle"
                title={artifact.filename}
              >
                <span
                  aria-hidden="true"
                  className="h-1 w-1 shrink-0 rounded-full"
                  style={{ backgroundColor: meta.color }}
                />
                <span className="truncate">{artifact.filename}</span>
                <span
                  className="shrink-0 font-mono text-[10px]"
                  style={{ color: meta.color }}
                >
                  {meta.label}
                </span>
              </button>
            );
          })}
          {artifacts.length > 4 && (
            <span className="font-mono text-[10px] text-ink-3 tnum">
              +{artifacts.length - 4}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
