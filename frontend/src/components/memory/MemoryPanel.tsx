"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Brain,
  Clock3,
  Pencil,
  RefreshCw,
  Search,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import {
  MemoryEntry,
  MemoryEpisode,
  MemoryFact,
  MemoryPreference,
  deleteMemoryEpisode,
  deleteMemoryFact,
  deletePreference,
  getMemory,
  getMemoryStats,
  getPreferences,
  searchMemory,
  setPreference,
  updateMemoryFact,
  updatePreference,
} from "@/lib/api";
import ConfirmDialog from "@/components/common/ConfirmDialog";

interface MemoryPanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCountsChange?: (counts: { total: number }) => void;
}

function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  return value.slice(0, 10);
}

function FactRow({
  item,
  onChanged,
}: {
  item: MemoryFact;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [draft, setDraft] = useState(item.content);
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!draft.trim()) return;
    setBusy(true);
    try {
      await updateMemoryFact(item.id, { content: draft.trim() });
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
      await deleteMemoryFact(item.id);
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
            color: "var(--inspect)",
            borderColor: "color-mix(in srgb, var(--inspect) 24%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--inspect) 10%, var(--surface))",
          }}
        >
          <Brain size={14} strokeWidth={1.7} aria-hidden="true" />
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="min-w-0 truncate text-[13px] font-medium text-ink">
              {item.subject || "未命名"}
            </span>
            <span className="ml-auto shrink-0 font-mono text-[10px] text-ink-3 tnum">
              {formatDate(item.created_at)}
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
            <p className="mt-1.5 break-words text-[13px] leading-[1.7] text-ink-2 whitespace-pre-wrap">
              {item.content}
            </p>
          )}

          <div className="mt-1 flex items-center justify-end gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
            <button
              type="button"
              onClick={() => setEditing((value) => !value)}
              aria-label="编辑"
              title="编辑"
              className="flex h-6 w-6 items-center justify-center rounded-[5px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
            >
              <Pencil size={12} strokeWidth={1.6} />
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmOpen(true)}
              aria-label="删除"
              title="删除"
              className="flex h-6 w-6 items-center justify-center rounded-[5px] text-ink-3 transition-colors hover:bg-negative-soft hover:text-negative disabled:opacity-40"
            >
              <Trash2 size={12} strokeWidth={1.6} />
            </button>
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="删除这条事实"
        description="删除后无法恢复，后续对话也不会再引用它。"
        confirmLabel="删除"
        tone="danger"
        onCancel={() => setConfirmOpen(false)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}

function EpisodeRow({
  item,
  onChanged,
}: {
  item: MemoryEpisode;
  onChanged: () => void;
}) {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const remove = async () => {
    setConfirmOpen(false);
    setBusy(true);
    try {
      await deleteMemoryEpisode(item.id);
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="group flex items-start gap-2.5 border-b border-hairline px-1 py-3.5 last:border-b-0">
      <span
        className="mt-px flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border"
        style={{
          color: "var(--visualize)",
          borderColor: "color-mix(in srgb, var(--visualize) 24%, transparent)",
          backgroundColor: "color-mix(in srgb, var(--visualize) 10%, var(--surface))",
        }}
      >
        <Clock3 size={14} strokeWidth={1.7} aria-hidden="true" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-1.5">
          <span className="font-mono text-[11px] text-ink-3 tnum">
            {formatDate(item.happened_at)}
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => setConfirmOpen(true)}
            aria-label="删除"
            title="删除"
            className="ml-auto flex h-6 w-6 items-center justify-center rounded-[5px] text-ink-3 opacity-0 transition-all hover:bg-negative-soft hover:text-negative focus:opacity-100 group-hover:opacity-100 disabled:opacity-40"
          >
            <Trash2 size={12} strokeWidth={1.6} />
          </button>
        </div>
        <p className="mt-1 break-words text-[13px] leading-[1.7] text-ink-2 whitespace-pre-wrap">
          {item.content}
        </p>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="删除这条经历"
        description="删除后无法恢复。"
        confirmLabel="删除"
        tone="danger"
        onCancel={() => setConfirmOpen(false)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}

function PreferenceRow({
  item,
  onChanged,
}: {
  item: MemoryPreference;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [draft, setDraft] = useState(item.value);
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (!draft.trim()) return;
    setBusy(true);
    try {
      await updatePreference(item.id, { value: draft.trim() });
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
      await deletePreference(item.id);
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
            borderColor: "color-mix(in srgb, var(--warning) 24%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--warning) 10%, var(--surface))",
          }}
        >
          <Tag size={14} strokeWidth={1.7} aria-hidden="true" />
        </span>

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5">
            <span className="rounded-full bg-surface-subtle px-1.5 py-0.5 font-mono text-[10px] text-ink-3">
              {item.scope}
            </span>
            <span className="min-w-0 truncate font-mono text-[12px] font-medium text-ink">
              {item.key}
            </span>
            <span className="ml-auto shrink-0 font-mono text-[10px] text-ink-3 tnum">
              {formatDate(item.updated_at)}
            </span>
          </div>

          {editing ? (
            <div className="mt-2">
              <textarea
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                rows={2}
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
                    setDraft(item.value);
                  }}
                  className="h-7 rounded-[7px] px-2 text-[11px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink-2"
                >
                  取消
                </button>
              </div>
            </div>
          ) : (
            <p className="mt-1.5 break-words text-[13px] leading-[1.7] text-ink-2 whitespace-pre-wrap">
              {item.value}
            </p>
          )}

          <div className="mt-1 flex items-center justify-end gap-0.5 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
            <button
              type="button"
              onClick={() => setEditing((value) => !value)}
              aria-label="编辑"
              title="编辑"
              className="flex h-6 w-6 items-center justify-center rounded-[5px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink"
            >
              <Pencil size={12} strokeWidth={1.6} />
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => setConfirmOpen(true)}
              aria-label="删除"
              title="删除"
              className="flex h-6 w-6 items-center justify-center rounded-[5px] text-ink-3 transition-colors hover:bg-negative-soft hover:text-negative disabled:opacity-40"
            >
              <Trash2 size={12} strokeWidth={1.6} />
            </button>
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        title="删除这条偏好"
        description="删除后，后续任务不会再按它执行。"
        confirmLabel="删除"
        tone="danger"
        onCancel={() => setConfirmOpen(false)}
        onConfirm={() => void remove()}
      />
    </div>
  );
}

function NewPreferenceForm({ onChanged }: { onChanged: () => void }) {
  const [scope, setScope] = useState("report");
  const [key, setKey] = useState("output_format");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    if (!key.trim() || !value.trim()) return;
    setBusy(true);
    try {
      await setPreference({ scope, key: key.trim(), value: value.trim() });
      setValue("");
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mb-2 flex flex-wrap items-center gap-1.5 rounded-lg border border-hairline bg-surface-subtle p-2">
      <select
        value={scope}
        onChange={(event) => setScope(event.target.value)}
        className="h-8 rounded-[6px] border border-hairline bg-surface px-1.5 text-[12px] text-ink outline-none"
        aria-label="偏好作用域"
      >
        <option value="report">报告</option>
        <option value="chart">图表</option>
        <option value="quote">报价</option>
        <option value="general">通用</option>
      </select>
      <input
        value={key}
        onChange={(event) => setKey(event.target.value)}
        placeholder="key，如 output_format"
        className="h-8 min-w-[130px] flex-1 rounded-[6px] border border-hairline bg-surface px-2 font-mono text-[12px] text-ink outline-none placeholder:text-ink-3"
        aria-label="偏好 key"
      />
      <input
        value={value}
        onChange={(event) => setValue(event.target.value)}
        placeholder="value，如 html"
        className="h-8 min-w-[110px] flex-1 rounded-[6px] border border-hairline bg-surface px-2 text-[12px] text-ink outline-none placeholder:text-ink-3"
        aria-label="偏好 value"
      />
      <button
        type="button"
        disabled={busy || !key.trim() || !value.trim()}
        onClick={() => void submit()}
        className="h-8 rounded-[7px] bg-primary px-2.5 text-[11px] font-medium text-white transition-colors hover:bg-primary-light disabled:opacity-50"
      >
        添加
      </button>
    </div>
  );
}

export default function MemoryPanel({
  open,
  onOpenChange,
  onCountsChange,
}: MemoryPanelProps) {
  const [kind, setKind] = useState<"fact" | "episode" | "preference">("fact");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<MemoryEntry[]>([]);
  const [preferences, setPreferences] = useState<MemoryPreference[]>([]);
  const [stats, setStats] = useState({ facts: 0, episodes: 0, preferences: 0, pending: 0 });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const nextStats = await getMemoryStats().catch(() => null);
      if (kind === "preference") {
        const rows = await getPreferences();
        setPreferences(rows);
        setItems([]);
      } else {
        const rows = query.trim()
          ? await searchMemory(query.trim(), kind)
          : await getMemory(kind, 120);
        setItems(rows);
      }
      if (nextStats) setStats(nextStats);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "加载记忆失败");
    } finally {
      setLoading(false);
    }
  }, [kind, query]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (!open || query.trim()) return;
    onCountsChange?.({ total: stats.facts + stats.episodes + stats.preferences });
  }, [open, query, stats, onCountsChange]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onOpenChange(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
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
        aria-label="跨会话记忆"
        className="relative flex max-h-[84vh] w-[min(760px,calc(100vw-2rem))] flex-col rounded-xl border border-hairline bg-surface shadow-lift"
      >
        <header className="flex h-14 shrink-0 items-center gap-2 px-4">
          <Brain size={16} strokeWidth={1.7} style={{ color: "var(--inspect)" }} />
          <h2 className="text-[15px] font-semibold text-ink">跨会话记忆</h2>
          <span className="ml-0.5 inline-flex h-5 items-center rounded-full bg-surface-subtle px-2 font-mono text-[11px] text-ink-3 tnum">
            {query.trim()
              ? `搜索到 ${kind === "preference" ? preferences.length : items.length} 条`
              : `${stats.facts + stats.episodes + stats.preferences} 条`}
          </span>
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
          {(
            [
              ["fact", "事实", stats.facts],
              ["episode", "近期经历", stats.episodes],
              ["preference", "偏好", stats.preferences],
            ] as const
          ).map(([key, label, count]) => (
            <button
              key={key}
              type="button"
              onClick={() => setKind(key)}
              className={`inline-flex h-7 items-center gap-1.5 rounded-[7px] px-2.5 text-[12px] font-medium transition-colors ${
                kind === key
                  ? "bg-primary text-white"
                  : "text-ink-2 hover:bg-surface-subtle"
              }`}
            >
              {label}
              {count > 0 && (
                <span
                  className={`font-mono text-[10px] tnum ${
                    kind === key ? "text-white/60" : "text-ink-3"
                  }`}
                >
                  {count}
                </span>
              )}
            </button>
          ))}
        </div>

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
              placeholder={
                kind === "fact"
                  ? "搜索事实"
                  : kind === "episode"
                    ? "搜索经历"
                    : "搜索偏好（scope / key / value）"
              }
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

        <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 pt-1">
          {loading ? (
            <p className="py-6 text-center text-[12px] text-ink-3">加载中…</p>
          ) : error ? (
            <p className="py-6 text-center text-[12px] text-negative">{error}</p>
          ) : kind === "preference" ? (
            (() => {
              const needle = query.trim().toLowerCase();
              const rows = needle
                ? preferences.filter((item) =>
                    [item.scope, item.key, item.value].some((value) =>
                      value.toLowerCase().includes(needle)
                    )
                  )
                : preferences;
              return (
                <>
                  <NewPreferenceForm onChanged={() => void load()} />
                  {rows.length === 0 ? (
                    <p className="py-6 text-center text-[12px] leading-5 text-ink-3">
                      {needle
                        ? "没有匹配的偏好。"
                        : "还没有长期偏好。用户说“以后报告都用 HTML”这类规则时，会出现在这里。"}
                    </p>
                  ) : (
                    rows.map((item) => (
                      <PreferenceRow
                        key={item.id}
                        item={item}
                        onChanged={() => void load()}
                      />
                    ))
                  )}
                </>
              );
            })()
          ) : items.length === 0 ? (
            <p className="py-6 text-center text-[12px] leading-5 text-ink-3">
              {query.trim()
                ? "没有匹配的记忆。"
                : kind === "fact"
                  ? "还没有事实。对话几轮后，系统会自动整理；也可以直接说“记住……”。"
                  : "还没有近期经历。每 6 轮对话或空闲后会自动生成。"}
            </p>
          ) : kind === "fact" ? (
            (items as MemoryFact[]).map((item) => (
              <FactRow key={item.id} item={item} onChanged={() => void load()} />
            ))
          ) : (
            (items as MemoryEpisode[]).map((item) => (
              <EpisodeRow key={item.id} item={item} onChanged={() => void load()} />
            ))
          )}
        </div>

        <footer className="flex h-11 shrink-0 items-center border-t border-hairline px-4">
          <span className="text-[11px] text-ink-3">
            记忆由系统自动维护；你只需在记错时修改或删除，不需要逐条确认。
          </span>
        </footer>
      </div>
    </div>
  );
}