"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Brain,
  Check,
  Pencil,
  RefreshCw,
  Search,
  Trash2,
  X,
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

const TYPE_LABEL: Record<string, string> = {
  semantic: "事实",
  episodic: "情节",
  procedural: "经验",
};

function formatDate(value: string | null | undefined): string {
  if (!value) return "";
  return value.slice(0, 10);
}

function Badge({ children }: { children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center h-5 px-1.5 rounded-[4px] bg-raised text-[10px] text-ink-3">
      {children}
    </span>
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
  const [draft, setDraft] = useState(item.content);
  const [busy, setBusy] = useState(false);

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
    if (!window.confirm("确定删除这条记忆？删除后无法恢复。")) return;
    setBusy(true);
    try {
      await deleteMemoryItem(item.id);
      onChanged();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="py-2.5 border-b border-hairline last:border-b-0">
      <div className="flex items-center gap-2 flex-wrap">
        <Badge>{TYPE_LABEL[item.type] ?? item.type}</Badge>
        {item.category ? <Badge>{item.category}</Badge> : null}
        {item.pinned ? <Badge>常驻</Badge> : null}
        <span className="text-[12px] text-ink-2 min-w-0 truncate">
          {item.subject || item.key || "未命名"}
        </span>
        <span className="ml-auto font-mono text-[10px] text-ink-3 tnum">
          {formatDate(item.updated_at)}
        </span>
        <span className="font-mono text-[10px] text-ink-3 tnum">
          {Math.round(item.confidence * 100)}%
        </span>
      </div>

      {editing ? (
        <div className="mt-1.5">
          <textarea
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            rows={3}
            className="w-full resize-y rounded-[5px] border border-hairline bg-surface px-2 py-1.5 text-[12px] text-ink outline-none focus:border-accent"
          />
          <div className="mt-1 flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void save()}
              className="h-6 px-2 rounded-[4px] bg-accent text-white text-[11px] disabled:opacity-50"
            >
              保存
            </button>
            <button
              type="button"
              onClick={() => {
                setEditing(false);
                setDraft(item.content);
              }}
              className="h-6 px-2 rounded-[4px] text-ink-3 text-[11px] hover:bg-raised"
            >
              取消
            </button>
          </div>
        </div>
      ) : (
        <p className="mt-1 text-[12px] leading-5 text-ink-2 whitespace-pre-wrap break-words">
          {item.content}
        </p>
      )}

      <div className="mt-1 flex items-center gap-1">
        <button
          type="button"
          onClick={() => setEditing((v) => !v)}
          className="h-6 px-1.5 rounded-[4px] text-ink-3 hover:bg-raised hover:text-ink-2 inline-flex items-center gap-1"
          aria-label="编辑"
        >
          <Pencil size={11} strokeWidth={1.5} />
          <span className="text-[10px]">编辑</span>
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => void remove()}
          className="h-6 px-1.5 rounded-[4px] text-ink-3 hover:bg-negative-soft hover:text-negative inline-flex items-center gap-1 disabled:opacity-50"
          aria-label="删除"
        >
          <Trash2 size={11} strokeWidth={1.5} />
          <span className="text-[10px]">删除</span>
        </button>
        {item.invalidated_at ? (
          <span className="ml-auto text-[10px] text-ink-3">已失效</span>
        ) : null}
      </div>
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
    <div className="py-2.5 border-b border-hairline last:border-b-0">
      <div className="flex items-center gap-2">
        <Badge>待确认</Badge>
        {category ? <Badge>{category}</Badge> : null}
        <span className="text-[12px] text-ink-2 truncate">{subject || "未命名"}</span>
        <span className="ml-auto font-mono text-[10px] text-ink-3 tnum">
          {formatDate(review.created_at)}
        </span>
      </div>
      <p className="mt-1 text-[12px] leading-5 text-ink-2 whitespace-pre-wrap break-words">
        {content}
      </p>
      <div className="mt-1 flex items-center gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => void decide("approve")}
          className="h-6 px-2 rounded-[4px] bg-accent text-white text-[11px] inline-flex items-center gap-1 disabled:opacity-50"
        >
          <Check size={11} strokeWidth={1.5} />
          确认写入
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => void decide("reject")}
          className="h-6 px-2 rounded-[4px] border border-hairline text-ink-3 text-[11px] inline-flex items-center gap-1 disabled:opacity-50"
        >
          <X size={11} strokeWidth={1.5} />
          忽略
        </button>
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
    <div className="py-2.5 border-b border-hairline last:border-b-0">
      <div className="flex items-center gap-2">
        <Badge>{event.kind}</Badge>
        <span className="text-[11px] text-ink-3">
          {bits.length > 0 ? bits.join(" · ") : "无新增"}
        </span>
        <span className="ml-auto font-mono text-[10px] text-ink-3 tnum">
          {formatDate(event.created_at)}
        </span>
      </div>
      {dropText ? (
        <p className="mt-1 text-[11px] text-ink-3">过滤：{dropText}</p>
      ) : null}
    </div>
  );
}

export default function MemoryPanel() {
  const [open, setOpen] = useState(false);
  const [modal, setModal] = useState(false);
  const [tab, setTab] = useState<"items" | "reviews" | "events">("items");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [data, setData] = useState<MemoryListResponse | null>(null);
  const [reviews, setReviews] = useState<MemoryReview[]>([]);
  const [events, setEvents] = useState<MemoryEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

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
    if (modal) void load();
  }, [modal, load]);

  useEffect(() => {
    if (open && !data) void load();
  }, [open, data, load]);

  const refresh = () => void load();
  const pending = reviews.length;
  const total = data?.stats?.total ?? data?.items.length ?? 0;

  return (
    <>
      <div className="border-t border-hairline">
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="flex items-center justify-between w-full px-4 py-3 hover:bg-surface transition-colors duration-100 ease-quiet"
        >
          <span className="flex items-center gap-2">
            <Brain size={13} strokeWidth={1.5} className="text-ink-3" />
            <span className="text-[11px] text-ink-3">长期记忆</span>
            <span className="font-mono text-[10px] text-ink-3 tnum">{total}</span>
            {pending > 0 ? (
              <span className="inline-flex items-center h-4 px-1 rounded-[3px] bg-accent-soft text-accent font-mono text-[9px] tnum">
                {pending}
              </span>
            ) : null}
          </span>
          <svg
            className={`w-3 h-3 text-ink-3 transition-transform duration-150 ease-quiet ${
              open ? "rotate-180" : ""
            }`}
            viewBox="0 0 12 12"
            fill="none"
          >
            <path
              d="M3 4.5L6 7.5L9 4.5"
              stroke="currentColor"
              strokeWidth="1.2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>

        {open ? (
          <div className="px-4 pb-3">
            <button
              type="button"
              onClick={() => setModal(true)}
              className="w-full h-7 rounded-[5px] border border-hairline text-[11px] text-ink-2 hover:bg-surface transition-colors duration-100 ease-quiet"
            >
              查看 / 管理记忆
            </button>
            <p className="mt-1.5 text-[10px] text-ink-3 leading-4">
              偏好和画像会常驻，事实与近期任务按当前问题检索。
            </p>
          </div>
        ) : null}
      </div>

      {modal ? (
        <div className="fixed inset-0 z-[70] flex items-center justify-center p-4">
          <div
            className="absolute inset-0 bg-ink/30"
            onClick={() => setModal(false)}
            aria-hidden="true"
          />
          <div className="relative w-[min(780px,calc(100vw-2rem))] max-h-[82vh] flex flex-col rounded-[10px] border border-hairline bg-surface shadow-xl">
            <div className="flex items-center gap-2 px-4 h-11 border-b border-hairline shrink-0">
              <Brain size={14} strokeWidth={1.5} className="text-ink-3" />
              <span className="text-[13px] text-ink">长期记忆</span>
              <span className="font-mono text-[10px] text-ink-3 tnum">
                {total} 条 · {pending} 待确认
              </span>
              <button
                type="button"
                onClick={() => void load()}
                className="ml-auto w-7 h-7 inline-flex items-center justify-center rounded-[4px] text-ink-3 hover:bg-raised"
                aria-label="刷新"
              >
                <RefreshCw size={13} strokeWidth={1.5} />
              </button>
              <button
                type="button"
                onClick={() => setModal(false)}
                className="w-7 h-7 inline-flex items-center justify-center rounded-[4px] text-ink-3 hover:bg-raised"
                aria-label="关闭"
              >
                <X size={14} strokeWidth={1.5} />
              </button>
            </div>

            <div className="flex items-center gap-1 px-4 h-9 border-b border-hairline shrink-0">
              {(
                [
                  ["items", "记忆"],
                  ["reviews", `待确认${pending ? ` (${pending})` : ""}`],
                  ["events", "整合记录"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setTab(key)}
                  className={`h-6 px-2 rounded-[4px] text-[11px] ${
                    tab === key
                      ? "bg-accent-soft text-accent"
                      : "text-ink-3 hover:bg-raised"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            {tab === "items" ? (
              <div className="px-4 pt-2 shrink-0">
                <div className="relative">
                  <Search
                    size={12}
                    strokeWidth={1.5}
                    className="absolute left-2 top-1/2 -translate-y-1/2 text-ink-3"
                  />
                  <input
                    value={search}
                    onChange={(event) => setSearch(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") setQuery(search);
                    }}
                    placeholder="搜索记忆，回车检索"
                    className="w-full h-7 pl-7 pr-2 rounded-[5px] border border-hairline bg-surface text-[12px] text-ink outline-none focus:border-accent"
                  />
                </div>
                {query ? (
                  <button
                    type="button"
                    onClick={() => {
                      setQuery("");
                      setSearch("");
                    }}
                    className="mt-1 text-[10px] text-ink-3 hover:text-ink-2"
                  >
                    清除搜索
                  </button>
                ) : null}
              </div>
            ) : null}

            <div className="flex-1 min-h-0 overflow-y-auto px-4 py-2">
              {loading ? (
                <p className="text-[12px] text-ink-3 py-4">加载中…</p>
              ) : error ? (
                <p className="text-[12px] text-negative py-4">{error}</p>
              ) : tab === "items" ? (
                data && data.items.length > 0 ? (
                  data.items.map((item) => (
                    <MemoryRow key={item.id} item={item} onChanged={refresh} />
                  ))
                ) : (
                  <p className="text-[12px] text-ink-3 py-4">
                    还没有记忆。对话几轮后，或直接说“记住……”，这里就会出现。
                  </p>
                )
              ) : tab === "reviews" ? (
                reviews.length > 0 ? (
                  reviews.map((review) => (
                    <ReviewRow key={review.id} review={review} onChanged={refresh} />
                  ))
                ) : (
                  <p className="text-[12px] text-ink-3 py-4">
                    没有待确认的记忆。价格、审批、结算类事实会先出现在这里。
                  </p>
                )
              ) : events.length > 0 ? (
                events.map((event) => (
                  <EventRow key={event.id} event={event} />
                ))
              ) : (
                <p className="text-[12px] text-ink-3 py-4">
                  还没有整合记录。每 6 轮对话或空闲后会出现。
                </p>
              )}
            </div>

            <div className="flex items-center justify-between gap-2 px-4 h-10 border-t border-hairline shrink-0">
              <span className="text-[10px] text-ink-3">
                删除是硬删除；系统冲突只会标记失效。
              </span>
              <button
                type="button"
                onClick={() => {
                  if (
                    !window.confirm(
                      "确定清空当前用户的全部长期记忆？此操作不可恢复。"
                    )
                  ) {
                    return;
                  }
                  void clearMemory("all")
                    .then(refresh)
                    .catch((exc) =>
                      setError(exc instanceof Error ? exc.message : "清空失败")
                    );
                }}
                className="h-6 px-2 rounded-[4px] text-[10px] text-ink-3 hover:bg-negative-soft hover:text-negative"
              >
                清空全部
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}