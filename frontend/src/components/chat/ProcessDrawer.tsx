"use client";

import { useEffect } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { ToolCallInfo } from "@/lib/types";
import ToolCallDisplay from "./ToolCallDisplay";

interface Props {
  open: boolean;
  onClose: () => void;
  statusLabel: string;
  startedAt?: number;
  endedAt?: number;
  stepCount: number;
  phase: string;
  phaseLabel: string;
  toolCalls: ToolCallInfo[];
  showToolCalls: boolean;
}

// 与后端 HarnessPhase 对齐；阶段只在这个抽屉里出现，不常驻
const PHASES = [
  { key: "thinking", label: "思考" },
  { key: "planning", label: "规划" },
  { key: "executing", label: "执行" },
  { key: "done", label: "完成" },
] as const;

const PHASE_ORDER: readonly string[] = PHASES.map((p) => p.key);

/** 耗时：10 秒内保留一位小数，1 分钟内取整，超过按分秒 */
function formatDuration(ms: number): string {
  const seconds = ms / 1000;
  if (seconds < 10) return `${seconds.toFixed(1)}s`;
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}m ${String(total % 60).padStart(2, "0")}s`;
}

function SectionTitle({ children }: { children: string }) {
  return (
    <div className="font-mono text-[11px] text-ink-3 tracking-wide">{children}</div>
  );
}

/**
 * 右侧"执行详情"抽屉：状态摘要 / 阶段 / 工具时间线。
 * 只展示执行信息，不展示任何草稿或过程正文。
 */
export default function ProcessDrawer({
  open,
  onClose,
  statusLabel,
  startedAt,
  endedAt,
  stepCount,
  phase,
  phaseLabel,
  toolCalls,
  showToolCalls,
}: Props) {
  // Escape 关闭：与预览弹窗保持一致的手感
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  // 服务端渲染没有 document；未打开时也直接不渲染，避免多挂一层遮罩
  if (!open || typeof document === "undefined") return null;

  const duration =
    typeof startedAt === "number" &&
    typeof endedAt === "number" &&
    endedAt >= startedAt
      ? endedAt - startedAt
      : null;

  // 历史消息没有实时 phase（idle）：已完成的按"完成"收尾，其余停在第一步
  const phaseIdx = PHASE_ORDER.indexOf(phase);
  const currentIdx =
    phaseIdx >= 0
      ? phaseIdx
      : statusLabel === "思考完成"
        ? PHASES.length - 1
        : 0;

  return createPortal(
    <>
      <div
        className="fixed inset-0 z-40 bg-ink/25"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="执行详情"
        className="fixed inset-y-0 right-0 z-50 flex w-[min(560px,92vw)] flex-col border-l border-hairline bg-surface shadow-modal animate-rise"
      >
        <div className="flex h-12 shrink-0 items-center justify-between border-b border-hairline px-4">
          <span className="text-[13px] font-medium text-ink">执行详情</span>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭执行详情"
            className="w-6 h-6 flex items-center justify-center rounded-[4px] text-ink-3 hover:bg-raised hover:text-ink-2 transition-colors ease-quiet"
          >
            <X size={14} strokeWidth={1.5} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-4 py-3 flex flex-col gap-4">
          {/* 第一层：状态摘要 */}
          <section className="flex flex-col gap-1.5">
            <SectionTitle>状态</SectionTitle>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-ink-2">
              <span>{statusLabel}</span>
              {duration !== null && (
                <span className="font-mono tnum">用时 {formatDuration(duration)}</span>
              )}
              <span className="font-mono tnum">{stepCount} 个步骤</span>
            </div>
          </section>

          {/* 第二层：五个阶段的小时间线 */}
          <section className="flex flex-col gap-2">
            <SectionTitle>阶段</SectionTitle>
            <div className="flex items-center gap-1.5">
              {PHASES.map((p, idx) => {
                const isCurrent = idx === currentIdx;
                const isPast = idx < currentIdx;
                return (
                  <div key={p.key} className="flex items-center gap-1.5">
                    {idx > 0 && (
                      <span
                        aria-hidden="true"
                        className={`w-3 h-px ${isPast || isCurrent ? "bg-accent/40" : "bg-hairline-strong"}`}
                      />
                    )}
                    <span
                      aria-hidden="true"
                      className={`w-1.5 h-1.5 rounded-full ${
                        isCurrent
                          ? "bg-accent"
                          : isPast
                            ? "bg-accent/40"
                            : "bg-hairline-strong"
                      }`}
                    />
                    <span
                      className={`text-[12px] ${
                        isCurrent ? "text-ink" : isPast ? "text-ink-3" : "text-ink-3/60"
                      }`}
                    >
                      {p.label}
                    </span>
                  </div>
                );
              })}
              {phaseLabel && (
                <span className="ml-auto min-w-0 truncate text-[11px] text-ink-3">
                  {phaseLabel}
                </span>
              )}
            </div>
          </section>

          {/* 第三层：工具时间线 */}
          <section className="flex flex-col gap-1.5">
            <SectionTitle>工具调用</SectionTitle>
            {!showToolCalls ? (
              <div className="text-[12px] text-ink-3">工具明细已隐藏</div>
            ) : toolCalls.length === 0 ? (
              <div className="text-[12px] text-ink-3">本轮没有工具调用</div>
            ) : (
              <div className="flex flex-col gap-0.5">
                {toolCalls.map((tc, idx) => (
                  // 旧历史数据可能没有 tool id，补 index 避免 key 重复
                  <ToolCallDisplay key={`${tc.id || "tool"}-${idx}`} toolCall={tc} />
                ))}
              </div>
            )}
          </section>

        </div>
      </div>
    </>,
    document.body
  );
}
