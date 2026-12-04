"use client";

import { useEffect } from "react";
import { Server, X } from "lucide-react";
import { McpServer } from "@/lib/api";

interface Props {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  servers: McpServer[];
  loading: boolean;
  error: string | null;
  message: string | null;
  onRefresh: () => void;
  onToggle: (name: string, enabled: boolean) => void;
}

function ServerSwitch({
  server,
  onToggle,
}: {
  server: McpServer;
  onToggle: (enabled: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={server.enabled}
      disabled={server.locked}
      onClick={() => onToggle(!server.enabled)}
      className="flex w-full items-center justify-between gap-3 rounded-lg px-2 py-2.5 text-left transition-colors hover:bg-surface-subtle disabled:cursor-not-allowed"
      title={server.locked ? "内置服务，不可禁用" : ""}
    >
      <span className="flex min-w-0 flex-1 items-center gap-2.5">
        <span
          className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border ${
            server.enabled ? "" : "border-hairline text-ink-3"
          }`}
          style={
            server.enabled
              ? {
                  color: "var(--transform)",
                  borderColor:
                    "color-mix(in srgb, var(--transform) 24%, transparent)",
                  backgroundColor:
                    "color-mix(in srgb, var(--transform) 10%, var(--surface))",
                }
              : undefined
          }
        >
          <Server size={14} strokeWidth={1.7} />
        </span>
        <span className="flex min-w-0 flex-col items-start">
          <span
            className={`truncate text-[13px] ${
              server.enabled ? "text-ink" : "text-ink-3"
            }`}
          >
            {server.name}
          </span>
          <span
            className="text-[11px] text-ink-3 tnum"
            title={
              server.tool_count === 0 && server.enabled
                ? "工具会在首次调用时按需加载"
                : undefined
            }
          >
            {server.tool_count > 0
              ? `${server.tool_count} 个工具`
              : server.enabled
                ? "工具按需加载"
                : "已停用"}
          </span>
        </span>
      </span>
      <span
        className={`relative h-4 w-7 shrink-0 rounded-full transition-colors duration-150 ${
          server.enabled ? "bg-primary" : "bg-raised"
        }`}
      >
        <span
          className={`absolute left-0.5 top-0.5 h-3 w-3 rounded-full bg-surface shadow-knob transition-transform duration-150 ${
            server.enabled ? "translate-x-3" : "translate-x-0"
          }`}
        />
      </span>
    </button>
  );
}

export default function McpPanel({
  open,
  onOpenChange,
  servers,
  loading,
  error,
  message,
  onRefresh,
  onToggle,
}: Props) {
  const enabledCount = servers.filter((server) => server.enabled).length;

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopImmediatePropagation();
      onOpenChange(false);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, onOpenChange]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4">
      <div
        className="absolute inset-0 overlay-soft"
        onClick={() => onOpenChange(false)}
        aria-hidden="true"
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-label="MCP 服务"
        className="relative flex max-h-[70vh] w-[min(440px,calc(100vw-2rem))] flex-col rounded-xl border border-hairline bg-surface shadow-lift"
      >
        <header className="flex h-12 shrink-0 items-center gap-2 border-b border-hairline px-4">
          <Server size={15} strokeWidth={1.7} style={{ color: "var(--transform)" }} />
          <span className="text-[14px] font-semibold text-ink">MCP 服务</span>
          <span className="font-mono text-[11px] text-ink-3 tnum">
            {enabledCount}/{servers.length}
          </span>
          <button
            type="button"
            onClick={() => onOpenChange(false)}
            aria-label="关闭"
            className="ml-auto flex h-8 w-8 items-center justify-center rounded-[6px] text-ink-3 hover:bg-surface-subtle hover:text-ink"
          >
            <X size={15} strokeWidth={1.5} />
          </button>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
          {loading && servers.length === 0 && (
            <p className="px-2 py-3 text-[11px] text-ink-3">加载中…</p>
          )}
          {error && (
            <p className="px-2 py-1 text-[11px] text-negative">{error}</p>
          )}
          {message && (
            <p className="px-2 py-1 text-[11px] text-success">{message}</p>
          )}
          {servers.map((server) => (
            <ServerSwitch
              key={server.name}
              server={server}
              onToggle={(enabled) => onToggle(server.name, enabled)}
            />
          ))}
          {!loading && !error && servers.length === 0 && (
            <p className="px-2 py-3 text-[11px] text-ink-3">
              还没有配置 MCP 服务
            </p>
          )}
        </div>

        <footer className="flex h-11 shrink-0 items-center justify-between border-t border-hairline px-4">
          <span className="text-[11px] text-ink-3">内置服务不可禁用</span>
          <button
            type="button"
            onClick={onRefresh}
            className="h-7 rounded-[7px] px-2 text-[11px] text-ink-2 hover:bg-surface-subtle"
          >
            刷新列表
          </button>
        </footer>
      </div>
    </div>
  );
}
