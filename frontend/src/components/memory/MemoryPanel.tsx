"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen,
  Brain,
  Check,
  ChevronDown,
  ChevronUp,
  Clock3,
  Lightbulb,
  Pencil,
  Pin,
  RefreshCw,
  Search,
  Trash2,
  X,
  type LucideIcon,
} from "lucide-react";
import {
  MemoryItem,
  MemoryListResponse,
  MemoryReview,
  MemoryEvent,
  decideMemoryReview,
  deleteMemoryItem,
  getMemory,
  getMemoryEvents,
  getMemoryReviews,
  searchMemory,
  updateMemoryItem,
  clearMemory,
} from "@/lib/api";
import ConfirmDialog from "@/components/common/ConfirmDialog";
import Markdown from "@/components/chat/Markdown";

const TYPE_META: Record<
  string,
  { label: string; color: string; icon: LucideIcon }
> = {
  semantic: { label: "事实", color: "var(--inspect)", icon: BookOpen },
  episodic: { label: "情节", color: "var(--visualize)", icon: Clock3 },
  procedural: { label: "经验", color: "var(--query)", icon: Lightbulb },
};

function typeMeta(type: string) {
  return (
    TYPE_META[type] ?? {
      label: type,
      color: "var(--text-tertiary)",
      icon: BookOpen,
    }
  );
}

function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  return value.slice(0, 10);
}

function TypeTile({ type }: { type: string }) {
  const { color, icon: Icon } = typeMeta(type);
  return (
    <span
      className="mt-px flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border"
      style={{
        color,
        borderColor: `color-mix(in srgb, ${color} 24%, transparent)`,
        backgroundColor: `color-mix(in srgb, ${color} 10%, var(--surface))`,
      }}
    >
      <Icon size={14} strokeWidth={1.7} aria-hidden="true" />
    </span>
  );
}

/** 记忆正文里出现 Markdown 标记时，折叠态转成纯文本摘要，展开后再渲染表格 */
const RICH_RE = /(^|\n)\s*(#{1,6}\s|[-*+]\s|\|)|\*\*|`[^`]+`/;

function plainPreview(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/^\s*\|.*\|\s*$/gm, "")
    .replace(/^\s*[-:|\s]{3,}$/gm, "")
    .replace(/^\s*#{1,6}\s*/gm, "")
    .replace(/#{1,6}\s+/g, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/\*\*(.+?)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

function MemoryContent({ content }: { content: string }) {
  const [expanded, setExpanded] = useState(false);
  const rich = RICH_RE.test(content);
  const long = content.length > 160 || /(^|\n)\s*\|/.test(content);

  if (!rich) {
    return (
      <p className="mt-1.5 break-words text-[13px] leading-[1.7] text-ink-2 whitespace-pre-wrap">
        {content}
      </p>
    );
  }

  if (!long) {
    return (
      <div className="markdown-body memory-markdown mt-1.5 text-ink-2">
        <Markdown>{content}</Markdown>
      </div>
    );
  }

  return (
    <div className="mt-1.5">
      {expanded ? (
        <div className="markdown-body memory-markdown text-ink-2">
          <Markdown>{content}</Markdown>
        </div>
      ) : (
        <p className="line-clamp-3 break-words text-[13px] leading-[1.7] text-ink-2">
          {plainPreview(content)}
        </p>
      )}
      <button
        type="button"
        onClick={() => setExpanded((value) => !value)}
        aria-expanded={expanded}
        className="mt-1 inline-flex h-6 items-center gap-1 rounded-[6px] pr-1.5 text-[11px] text-ink-3 transition-colors hover:text-ink"
      >
        {expanded ? (
          <ChevronUp size={11} strokeWidth={1.6} />
        ) : (
          <ChevronDown size={11} strokeWidth={1.6} />
        )}
        {expanded ? "收起" : "展开全文"}
      </button>
    </div>
  );
}

function IconAction({
  label,
  onClick,
  disabled,
  danger,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  danger?: boolean;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className={`flex h-6 w-6 items-center justify-center rounded-[5px] text-ink-3 transition-colors disabled:opacity-40 ${
        danger
          ? "hover:bg-negative-soft hover:text-negative"
          : "hover:bg-surface-subtle hover:text-ink"
      }`}
    >
      {children}
    </button>
  );
}

function MemoryRow({
  item,
  onChanged,
}: {
  item: MemoryItem;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [draft, setDraft] = useState(item.content);
  const [busy, setBusy] = useState(false);
  const meta = typeMeta(item.type);

  const save = async () => {
    if (!draft.trim()) return;
    setBusy(true);
    try {
      await updateMemoryItem(item.id, { content: draft.trim() });
      setEditing(false);
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setConfirmOpen(false);
    setBusy(true);
    try {
      await deleteMemoryItem(item.id);
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="group border-b border-hairline px-1 py-3.5 last:border-b-0">
      <div className="flex items-start gap-2.5">
        <TypeTile type={item.type} />

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="min-w-0 truncate text-[13px] font-medium text-ink">
              {item.subject || item.key || "未命名"}
            </span>
            {item.pinned && (
              <Pin
                size={10}
                strokeWidth={1.8}
                className="shrink-0 text-ink-3"
                aria-label="常驻"
              />
            )}
            <span
              className="ml-auto shrink-0 font-mono text-[10px] text-ink-3 tnum"
              title="置信度"
            >
              {Math.round(item.confidence * 100)}%
            </span>
          </div>

          <div className="mt-0.5 flex items-center gap-1.5 text-[11px] leading-4 text-ink-3">
            <span className="shrink-0" style={{ color: meta.color }}>
              {meta.label}
            </span>
            {item.category &&
            item.category !== item.type &&
            item.category !== "episode" &&
            !TYPE_META[item.category] ? (
              <>
                <span aria-hidden="true">·</span>
                <span className="min-w-0 truncate">{item.category}</span>
              </>
            ) : null}
            {item.updated_at ? (
              <>
                <span aria-hidden="true">·</span>
                <span className="shrink-0 tnum">
                  {formatDate(item.updated_at)}
                </span>
              </>
            ) : null}
            {item.invalidated_at ? (
              <span className="shrink-0 text-negative">已失效</span>
            ) : null}

            <span className="ml-auto flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
              <IconAction
                label="编辑"
                onClick={() => setEditing((value) => !value)}
              >
                <Pencil size={12} strokeWidth={1.6} />
              </IconAction>
              <IconAction
                label="删除"
                danger
                disabled={busy}
                onClick={() => setConfirmOpen(true)}
              >
                <Trash2 size={12} strokeWidth={1.6} />
              </IconAction>
            </span>
          </div>

          {editing ? (
            <div className="mt-2">
              <textarea
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                rows={3}
                className="w-full resize-y rounded-lg border border-hairline bg-surface-subtle px-2.5 py-2 text-[13px] leading-[1.65] text-ink outline-none focus:border-hairline-strong focus:bg-surface"
              />
              <div className="mt-1.5 flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void save()}
                  className="h-7 rounded-[7px] bg-primary px-2.5 text-[11px] font-medium text-white transition-colors hover:bg-primary-light disabled:opacity-50"
                >
                  保存
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setEditing(false);
                    setDraft(item.content);
                  }}
                  className="h-7 rounded-[7px] px-2 text-[11px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink-2"
                >
                  取消
                </button>
              </div>
            </div>
          ) : (
            <MemoryContent content={item.content} />
          )}
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="删除这条记忆"
        description="删除后无法恢复，后续对话也不会再引用它。"
        confirmLabel="删除"
        tone="danger"
        onCancel={() => setConfirmOpen(false)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}

function ReviewRow({
  review,
  onChanged,
}: {
  review: MemoryReview;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const payload = review.payload || {};
  const content = String(payload.content || "");
  const subject = String(payload.subject || "");
  const category = String(payload.category || "");

  const decide = async (action: "approve" | "reject") => {
    setBusy(true);
    try {
      await decideMemoryReview(review.id, action);
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="group border-b border-hairline px-1 py-3.5 last:border-b-0">
      <div className="flex items-start gap-2.5">
        <span
          className="mt-px flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border"
          style={{
            color: "var(--warning)",
            borderColor: "color-mix(in srgb, var(--warning) 20%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--warning) 8%, var(--surface))",
          }}
        >
          <Clock3 size={14} strokeWidth={1.7} aria-hidden="true" />
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="text-[12px] font-medium text-warning">待确认</span>
            {category ? (
              <>
                <span className="text-[11px] text-ink-3">·</span>
                <span className="min-w-0 truncate text-[11px] text-ink-3">
                  {category}
                </span>
              </>
            ) : null}
            <span className="ml-auto shrink-0 font-mono text-[10px] text-ink-3 tnum">
              {formatDate(review.created_at)}
            </span>
          </div>

          <p className="mt-0.5 truncate text-[13px] font-medium text-ink">
            {subject || "未命名"}
          </p>
          <p className="mt-1.5 text-[13px] leading-[1.7] text-ink-2 whitespace-pre-wrap break-words">
            {content}
          </p>

          <div className="mt-2 flex items-center gap-1.5">
            <button
              type="button"
              disabled={busy}
              onClick={() => void decide("approve")}
              className="inline-flex h-7 items-center gap-1 rounded-[7px] bg-primary px-2.5 text-[11px] font-medium text-white transition-colors hover:bg-primary-light disabled:opacity-50"
            >
              <Check size={11} strokeWidth={2} />
              写入
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void decide("reject")}
              className="inline-flex h-7 items-center gap-1 rounded-[7px] border border-hairline px-2.5 text-[11px] text-ink-2 transition-colors hover:bg-surface-subtle disabled:opacity-50"
            >
              <X size={11} strokeWidth={2} />
              忽略
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function EventRow({ event }: { event: MemoryEvent }) {
  const payload = event.payload || {};
  const result = (payload.result || {}) as Record<string, unknown>;
  const dropped = (payload.dropped || {}) as Record<string, unknown>;
  const bits: string[] = [];
  if (result.profile) bits.push(`画像 ${result.profile}`);
  if (result.facts) bits.push(`事实 ${result.facts}`);
  if (result.episode) bits.push("情节 1");
  if (result.removed) bits.push(`失效 ${result.removed}`);
  if (result.review) bits.push(`待确认 ${result.review}`);
  const dropText = Object.entries(dropped)
    .filter(([, value]) => Number(value) > 0)
    .map(([key, value]) => `${key} ${value}`)
    .join(" · ");

  return (
    <div className="flex items-start gap-2.5 border-b border-hairline px-1 py-3 last:border-b-0">
      <span
        aria-hidden="true"
        className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-ink-3"
      />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate text-[12px] text-ink-2">{event.kind}</span>
          <span className="ml-auto shrink-0 font-mono text-[10px] text-ink-3 tnum">
            {formatDate(event.created_at)}
          </span>
        </div>
        <p className="mt-0.5 text-[11px] leading-[1.6] text-ink-3">
          {bits.length > 0 ? bits.join(" · ") : "无新增"}
          {dropText ? ` · 过滤 ${dropText}` : ""}
        </p>
      </div>
    </div>
  );
}

interface MemoryPanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCountsChange?: (counts: { total: number; pending: number }) => void;
}

export default function MemoryPanel({
  open,
  onOpenChange,
  onCountsChange,
}: MemoryPanelProps) {
  const [tab, setTab] = useState<"items" | "reviews" | "events">("items");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [data, setData] = useState<MemoryListResponse | null>(null);
  const [reviews, setReviews] = useState<MemoryReview[]>([]);
  const [events, setEvents] = useState<MemoryEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [clearOpen, setClearOpen] = useState(false);
  const [error, setError] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [list, pending, eventRows] = await Promise.all([
        query.trim() ? searchMemory(query.trim()) : getMemory({ limit: 120 }),
        getMemoryReviews().catch(() => []),
        getMemoryEvents().catch(() => []),
      ]);
      setData(list);
      setReviews(pending);
      setEvents(eventRows);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "加载记忆失败");
    } finally {
      setLoading(false);
    }
  }, [query]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  // 输入停顿后自动搜索；回车只是立即触发一次
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);

  // 弹层是最高一层：Esc/Tab 只作用在弹层内，关闭后归还焦点
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    dialogRef.current?.focus();

    const onKey = (event: KeyboardEvent) => {
      // 内部还有确认弹层时，让确认弹层接管键盘
      if (document.querySelector('[role="alertdialog"]')) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        onOpenChange(false);
        return;
      }
      if (event.key !== "Tab") return;

      const nodes = dialogRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), [href], input, select, textarea, [tabindex]:not([tabindex="-1"])'
      );
      if (!nodes || nodes.length === 0) return;
      const first = nodes[0];
      const last = nodes[nodes.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      previous?.focus?.();
    };
  }, [open, onOpenChange]);

  const refresh = () => void load();
  const pending = reviews.length;
  const total = data?.total ?? data?.stats?.total ?? data?.items.length ?? 0;

  useEffect(() => {
    // 只在弹层加载完成后回写；搜索态下的 total 是过滤结果，不能覆盖总数
    if (!open || query.trim()) return;
    onCountsChange?.({ total, pending });
  }, [open, query, total, pending, onCountsChange]);

  if (!open) return null;

  const tabs = [
    ["items", "记忆", 0],
    ["reviews", "待确认", pending],
    ["events", "整合记录", 0],
  ] as const;

  return (
    <div className="fixed inset-0 z-[70] flex items-center justify-center p-4">
      <div
        className="absolute inset-0 overlay-soft"
        onClick={() => onOpenChange(false)}
        aria-hidden="true"
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label="长期记忆"
        tabIndex={-1}
        className="relative flex max-h-[84vh] w-[min(820px,calc(100vw-2rem))] flex-col rounded-xl border border-hairline bg-surface shadow-lift outline-none"
      >
        <header className="flex h-14 shrink-0 items-center gap-2 px-4">
          <Brain size={16} strokeWidth={1.7} style={{ color: "var(--inspect)" }} />
          <h2 className="text-[15px] font-semibold text-ink">长期记忆</h2>
          <span className="ml-0.5 inline-flex h-5 items-center rounded-full bg-surface-subtle px-2 font-mono text-[11px] text-ink-3 tnum">
            {query.trim() ? `搜索到 ${total} 条` : `${total} 条`}
          </span>
          {pending > 0 && (
            <span className="inline-flex h-5 items-center rounded-full bg-warning/10 px-2 font-mono text-[11px] text-warning tnum">
              {pending} 待确认
            </span>
          )}
          <div className="ml-auto flex items-center gap-0.5">
            <button
              type="button"
              onClick={() => void load()}
              className="flex h-8 w-8 items-center justify-center rounded-[6px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
              aria-label="刷新"
              title="刷新"
            >
              <RefreshCw size={14} strokeWidth={1.6} />
            </button>
            <button
              type="button"
              onClick={() => onOpenChange(false)}
              className="flex h-8 w-8 items-center justify-center rounded-[6px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
              aria-label="关闭"
              title="关闭"
            >
              <X size={15} strokeWidth={1.6} />
            </button>
          </div>
        </header>

        <div className="flex h-11 shrink-0 items-center gap-1 border-y border-hairline px-4">
          {tabs.map(([key, label, count]) => {
            const active = tab === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setTab(key)}
                className={`inline-flex h-7 items-center gap-1.5 rounded-[7px] px-2.5 text-[12px] font-medium transition-colors ${
                  active
                    ? "bg-primary text-white"
                    : "text-ink-2 hover:bg-surface-subtle"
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

        {tab === "items" ? (
          <div className="shrink-0 px-4 pb-1 pt-3">
            <div className="relative">
              <Search
                size={13}
                strokeWidth={1.6}
                className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-3"
              />
              <input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") setQuery(search.trim());
                }}
                placeholder="搜索记忆"
                aria-label="搜索记忆"
                className="h-9 w-full rounded-[9px] border border-transparent bg-surface-subtle pl-8 pr-12 text-[13px] text-ink outline-none transition-colors placeholder:text-ink-3 focus:border-hairline-strong focus:bg-surface"
              />
              {search ? (
                <button
                  type="button"
                  onClick={() => {
                    setSearch("");
                    setQuery("");
                  }}
                  className="absolute right-2 top-1/2 h-6 -translate-y-1/2 rounded-[5px] px-1.5 text-[11px] text-ink-3 transition-colors hover:bg-surface hover:text-ink-2"
                >
                  清除
                </button>
              ) : null}
            </div>
          </div>
        ) : null}

        <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 pt-1">
          {loading && !data ? (
            <p className="py-6 text-center text-[12px] text-ink-3">加载中…</p>
          ) : error ? (
            <p className="py-6 text-center text-[12px] text-negative">{error}</p>
          ) : tab === "items" ? (
            data && data.items.length > 0 ? (
              data.items.map((item) => (
                <MemoryRow key={item.id} item={item} onChanged={refresh} />
              ))
            ) : (
              <p className="py-6 text-center text-[12px] leading-5 text-ink-3">
                还没有记忆。对话几轮后，或直接说“记住……”，这里就会出现。
              </p>
            )
          ) : tab === "reviews" ? (
            reviews.length > 0 ? (
              reviews.map((review) => (
                <ReviewRow key={review.id} review={review} onChanged={refresh} />
              ))
            ) : (
              <p className="py-6 text-center text-[12px] leading-5 text-ink-3">
                没有待确认的记忆。价格、审批、结算类事实会先出现在这里。
              </p>
            )
          ) : events.length > 0 ? (
            events.map((event) => <EventRow key={event.id} event={event} />)
          ) : (
            <p className="py-6 text-center text-[12px] leading-5 text-ink-3">
              还没有整合记录。每 6 轮对话或空闲后会出现。
            </p>
          )}
        </div>

        <footer className="flex h-11 shrink-0 items-center justify-between gap-2 border-t border-hairline px-4">
          <span className="text-[11px] text-ink-3">
            删除后无法恢复；新旧事实冲突时，旧记忆只会标记为失效。
          </span>
          <button
            type="button"
            onClick={() => setClearOpen(true)}
            className="h-7 rounded-[7px] px-2 text-[11px] text-ink-3 transition-colors hover:bg-negative-soft hover:text-negative"
          >
            清空全部
          </button>
        </footer>
      </div>

      <ConfirmDialog
        open={clearOpen}
        title="清空全部记忆"
        description="当前用户的长期记忆会被全部删除，此操作不可恢复。"
        confirmLabel="清空"
        tone="danger"
        onCancel={() => setClearOpen(false)}
        onConfirm={() => {
          setClearOpen(false);
          void clearMemory("all")
            .then(refresh)
            .catch((exc) =>
              setError(exc instanceof Error ? exc.message : "清空失败")
            );
        }}
      />
    </div>
  );
}
