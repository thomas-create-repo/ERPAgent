"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Brain,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Server,
} from "lucide-react";
import { Conversation } from "@/lib/types";
import { getMemory, getMemoryReviews } from "@/lib/api";
import { useMcp } from "@/hooks/useMcp";
import SearchBox from "./SearchBox";
import HistoryList from "./HistoryList";
import McpPanel from "@/components/mcp/McpPanel";
import MemoryPanel from "@/components/memory/MemoryPanel";

interface Props {
  conversations: Conversation[];
  activeThreadId: string;
  searchQuery: string;
  onSearchChange: (v: string) => void;
  onNewChat: () => void;
  onSelectThread: (id: string) => void;
  onPrefetchThread: (id: string) => void;
  onDeleteThread: (id: string) => void;
  collapsed: boolean;
  onToggleCollapsed: () => void;
  mobileOpen: boolean;
  onClose: () => void;
}

function NavItem({
  label,
  count,
  active,
  icon,
  tone = "var(--text-tertiary)",
  indicator = false,
  onClick,
}: {
  label: string;
  count: React.ReactNode;
  active: boolean;
  icon: React.ReactNode;
  tone?: string;
  indicator?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={`flex h-10 w-full items-center gap-2.5 rounded-[7px] px-2.5 text-left transition-colors ${
        active
          ? "border border-hairline bg-surface text-ink shadow-lift"
          : "border border-transparent text-ink-2 hover:bg-surface/70"
      }`}
    >
      <span
        className="relative flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border"
        style={{
          color: tone,
          borderColor: `color-mix(in srgb, ${tone} 24%, transparent)`,
          backgroundColor: `color-mix(in srgb, ${tone} 10%, var(--surface))`,
        }}
      >
        {icon}
        {indicator && (
          <span
            aria-label="有记忆待确认"
            className="absolute -right-1 -top-1 h-1.5 w-1.5 rounded-full bg-warning ring-2 ring-surface-subtle"
          />
        )}
      </span>
      <span className="min-w-0 flex-1 truncate text-[13px]">{label}</span>
      <span
        className={`shrink-0 font-mono text-[11px] leading-4 tnum ${
          active ? "text-ink-2" : "text-ink-3"
        }`}
      >
        {count}
      </span>
    </button>
  );
}

export default function Sidebar({
  conversations,
  activeThreadId,
  searchQuery,
  onSearchChange,
  onNewChat,
  onSelectThread,
  onPrefetchThread,
  onDeleteThread,
  collapsed,
  onToggleCollapsed,
  mobileOpen,
  onClose,
}: Props) {
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [mcpOpen, setMcpOpen] = useState(false);
  const [memoryTotal, setMemoryTotal] = useState(0);
  const [memoryPending, setMemoryPending] = useState(0);
  const {
    servers: mcpServers,
    loading: mcpLoading,
    error: mcpError,
    message: mcpMessage,
    refresh: refreshMcp,
    toggle: toggleMcp,
  } = useMcp();

  // 资源计数在侧栏就要可见，不能等用户点开弹层才知道有多少
  useEffect(() => {
    let cancelled = false;
    Promise.all([
      getMemory({ limit: 1 }).catch(() => null),
      getMemoryReviews().catch(() => []),
    ]).then(([list, reviews]) => {
      if (cancelled) return;
      setMemoryTotal(list?.total ?? list?.stats?.total ?? 0);
      setMemoryPending(reviews.length);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleMemoryCounts = useCallback(
    ({ total, pending }: { total: number; pending: number }) => {
      setMemoryTotal(total);
      setMemoryPending(pending);
    },
    []
  );

  const openMemory = () => {
    setMemoryOpen(true);
    onClose();
  };
  const openMcp = () => {
    setMcpOpen(true);
    onClose();
  };

  const handleNewChat = () => {
    onNewChat();
    onClose();
  };
  const handleSelect = (id: string) => {
    onSelectThread(id);
    onClose();
  };
  return (
    <>
      <div
        onClick={onClose}
        aria-hidden={!mobileOpen}
        className={`fixed inset-0 z-40 overlay-soft transition-opacity duration-200 lg:hidden ${
          mobileOpen ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
      />

      <aside
        className={`fixed inset-y-0 left-0 z-50 flex w-[260px] shrink-0 flex-col overflow-hidden border-r border-hairline bg-surface-subtle transition-[width,transform] duration-200 ease-quiet lg:static lg:z-auto lg:translate-x-0 ${
          collapsed ? "lg:w-[64px]" : "lg:w-[260px]"
        } ${mobileOpen ? "translate-x-0" : "-translate-x-full"}`}
      >
        {/* 折叠态：只保留图标轨道，悬停/点击展开 */}
        <div
          className={`hidden h-full flex-col items-center gap-2 py-3 ${
            collapsed ? "lg:flex animate-rise" : ""
          }`}
        >
          <button
            type="button"
            onClick={onToggleCollapsed}
            aria-label="展开侧栏"
            title="展开侧栏"
            className="flex h-8 w-8 items-center justify-center rounded-[7px] border border-hairline bg-surface text-ink-2 shadow-lift transition-colors hover:bg-surface-subtle hover:text-ink"
          >
            <PanelLeftOpen size={15} strokeWidth={1.5} />
          </button>
          <span className="mt-1 flex h-8 w-8 items-center justify-center rounded-[8px] border border-hairline bg-surface text-[12px] font-semibold text-ink shadow-lift">
            采
          </span>
          <button
            type="button"
            onClick={handleNewChat}
            aria-label="新建对话"
            title="新建对话"
            className="mt-1 flex h-10 w-10 items-center justify-center rounded-[8px] bg-primary text-white transition-colors hover:bg-primary-light"
          >
            <Plus size={18} strokeWidth={1.8} />
          </button>
          <div className="mt-2 flex flex-col gap-1.5">
            <button
              type="button"
              onClick={openMemory}
              aria-label="记忆"
              title={`记忆 ${memoryTotal}`}
              className={`relative flex h-10 w-10 items-center justify-center rounded-[8px] transition-colors ${
                memoryOpen
                  ? "border border-hairline bg-surface text-ink shadow-lift"
                  : "text-ink-3 hover:bg-surface/70 hover:text-ink-2"
              }`}
            >
              <Brain size={18} strokeWidth={1.6} />
              {memoryPending > 0 && (
                <span className="absolute right-2 top-2 h-1.5 w-1.5 rounded-full bg-warning" />
              )}
            </button>
            <button
              type="button"
              onClick={openMcp}
              aria-label="MCP 服务"
              title={`MCP 服务 ${mcpServers.filter((server) => server.enabled).length}/${mcpServers.length}`}
              className={`flex h-10 w-10 items-center justify-center rounded-[8px] transition-colors ${
                mcpOpen
                  ? "border border-hairline bg-surface text-ink shadow-lift"
                  : "text-ink-3 hover:bg-surface/70 hover:text-ink-2"
              }`}
            >
              <Server
                size={18}
                strokeWidth={1.6}
                style={{ color: "var(--transform)" }}
              />
            </button>
          </div>
          <div className="mt-auto flex flex-col items-center gap-2">
            <span
              aria-label="在线"
              className="h-1.5 w-1.5 rounded-full bg-success"
            />
            <span
              title="采购管理员"
              className="flex h-8 w-8 items-center justify-center rounded-full border border-hairline bg-surface text-[11px] font-semibold text-ink-2"
            >
              采
            </span>
          </div>
        </div>

        <div
          className={`flex h-full min-h-0 flex-col ${
            collapsed ? "lg:hidden" : ""
          }`}
        >
        <div className="flex h-16 shrink-0 items-center gap-2.5 px-4">
          <span className="flex h-8 w-8 items-center justify-center rounded-[8px] border border-hairline bg-surface text-[12px] font-semibold text-ink shadow-lift">
            采
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[14px] font-semibold leading-5 text-ink">
              采购工作台
            </p>
            <p className="truncate text-[11px] leading-4 text-ink-3">
              {conversations.length} 个会话 · ERP Agent
            </p>
          </div>
          <button
            type="button"
            onClick={onToggleCollapsed}
            aria-label="收起侧栏"
            title="收起侧栏"
            className="hidden h-7 w-7 shrink-0 items-center justify-center rounded-[6px] text-ink-3 transition-colors hover:bg-surface hover:text-ink lg:flex"
          >
            <PanelLeftClose size={15} strokeWidth={1.5} />
          </button>
        </div>

        <nav className="px-2.5 pb-3" aria-label="资源导航">
          <p className="px-2 pb-1.5 pt-1 text-[11px] font-medium text-ink-3">
            资源
          </p>
          <div className="flex flex-col gap-0.5">
            <NavItem
              label="记忆"
              count={memoryTotal}
              indicator={memoryPending > 0}
              active={memoryOpen}
              icon={<Brain size={16} strokeWidth={1.7} />}
              tone="var(--inspect)"
              onClick={openMemory}
            />
            <NavItem
              label="MCP 服务"
              count={`${mcpServers.filter((server) => server.enabled).length}/${mcpServers.length}`}
              active={mcpOpen}
              icon={<Server size={16} strokeWidth={1.7} />}
              tone="var(--transform)"
              onClick={openMcp}
            />
          </div>
        </nav>

        <div className="px-3 pb-2">
          <button
            type="button"
            onClick={handleNewChat}
            className="flex h-10 w-full items-center justify-center gap-1.5 rounded-[8px] bg-primary text-[13px] font-semibold text-white transition-colors hover:bg-primary-light"
          >
            <Plus size={15} strokeWidth={1.8} />
            新建对话
          </button>
        </div>

        <div className="px-3 pb-2">
          <SearchBox value={searchQuery} onChange={onSearchChange} />
        </div>

        <div className="flex items-center justify-between px-3 pb-1.5 pt-3">
          <span className="text-[11px] font-medium text-ink-3">会话</span>
        </div>

        <HistoryList
          conversations={conversations}
          activeThreadId={activeThreadId}
          onSelect={handleSelect}
          onPrefetch={onPrefetchThread}
          onDelete={onDeleteThread}
        />

        <div className="flex h-16 shrink-0 items-center gap-2.5 border-t border-hairline px-3">
          <span className="flex h-7 w-7 items-center justify-center rounded-[7px] border border-hairline bg-surface text-[11px] font-semibold text-ink-2">
            采
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[12px] font-semibold leading-4 text-ink">
              采购管理员
            </p>
            <p className="truncate font-mono text-[10px] leading-4 text-ink-3">
              user-001
            </p>
          </div>
          <span
            aria-label="在线"
            className="h-1.5 w-1.5 shrink-0 rounded-full bg-success"
          />
        </div>
        </div>
      </aside>

      <MemoryPanel
        open={memoryOpen}
        onOpenChange={setMemoryOpen}
        onCountsChange={handleMemoryCounts}
      />
      <McpPanel
        open={mcpOpen}
        onOpenChange={setMcpOpen}
        servers={mcpServers}
        loading={mcpLoading}
        error={mcpError}
        message={mcpMessage}
        onRefresh={refreshMcp}
        onToggle={toggleMcp}
      />
    </>
  );
}
