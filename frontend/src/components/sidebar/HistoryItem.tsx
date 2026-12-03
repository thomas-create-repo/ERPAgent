"use client";

import { useState } from "react";
import {
  Database,
  FileText,
  MessageSquare,
  Package,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import { Conversation } from "@/lib/types";
import ConfirmDialog from "@/components/common/ConfirmDialog";

interface Props {
  conversation: Conversation;
  active: boolean;
  onSelect: (id: string) => void;
  onPrefetch?: (id: string) => void;
  onDelete: (id: string) => void;
}

const SESSION_TONES: { icon: LucideIcon; color: string }[] = [
  { icon: MessageSquare, color: "var(--inspect)" },
  { icon: Package, color: "var(--transform)" },
  { icon: FileText, color: "var(--query)" },
  { icon: Database, color: "var(--visualize)" },
];

function sessionTone(conversation: Conversation) {
  const title = conversation.title;
  if (/总额|统计|报表|查询|数据|比价/.test(title)) return SESSION_TONES[3];
  if (/订单|采购|库存|补货|入库|出库/.test(title)) return SESSION_TONES[1];
  if (/供应商|评级|合同|分析|建议|预警/.test(title)) return SESSION_TONES[2];
  return SESSION_TONES[0];
}

/** 相对时间：今天显示时刻，昨天/几天前，更早显示日期。历史列表有了时间才像台账。 */
function relativeTime(iso?: string): string {
  if (!iso) return "";
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return "";

  const diff = Date.now() - t;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;

  const days = Math.floor(diff / 86_400_000);
  if (days === 0) {
    return new Date(t).toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
    });
  }
  if (days === 1) return "昨天";
  if (days < 7) return `${days} 天前`;
  return new Date(t).toLocaleDateString("zh-CN", {
    month: "numeric",
    day: "numeric",
  });
}

export default function HistoryItem({
  conversation,
  active,
  onSelect,
  onPrefetch,
  onDelete,
}: Props) {
  const [confirmOpen, setConfirmOpen] = useState(false);
  const time = relativeTime(conversation.updated_at || conversation.created_at);
  const { icon: SessionIcon, color } = sessionTone(conversation);

  return (
    <div
      // 悬停 / 键盘聚焦时预取，点击瞬间大概率已命中缓存
      onMouseEnter={() => onPrefetch?.(conversation.thread_id)}
      onFocus={() => onPrefetch?.(conversation.thread_id)}
      className={`group relative h-10 rounded-[8px] transition-colors duration-150 ${
        active
          ? "border border-hairline bg-surface shadow-lift"
          : "border border-transparent hover:bg-surface/70"
      }`}
    >
      {/* 整行就是一个按钮；删除键是并列的第二个按钮，不做嵌套 */}
      <button
        onClick={() => onSelect(conversation.thread_id)}
        aria-current={active ? "true" : undefined}
        className="absolute inset-0 flex items-center gap-2.5 rounded-[8px] pl-2 pr-14 text-left"
      >
        <span
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[7px] border"
          style={{
            color,
            backgroundColor: `color-mix(in srgb, ${color} 10%, var(--surface))`,
            borderColor: `color-mix(in srgb, ${color} 24%, transparent)`,
          }}
        >
          <SessionIcon size={14} strokeWidth={1.7} />
        </span>
        <span
          className={`min-w-0 flex-1 truncate text-[13px] ${
            active ? "font-semibold text-ink" : "text-ink-2"
          }`}
        >
          {conversation.title}
        </span>
      </button>

      {/* 时间常态可见，悬停时让位给删除键 */}
      {time && (
        <span className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 font-mono text-[10px] text-ink-3 tnum transition-opacity duration-150 group-hover:opacity-0">
          {time}
        </span>
      )}

      <button
        onClick={(e) => {
          e.stopPropagation();
          setConfirmOpen(true);
        }}
        aria-label={`删除会话 ${conversation.title}`}
        className="absolute right-1 top-1/2 flex h-5 w-5 -translate-y-1/2 items-center justify-center rounded-[4px] text-ink-3 opacity-0 transition-[color,opacity,background-color] duration-150 hover:bg-raised hover:text-negative focus-visible:opacity-100 group-hover:opacity-100"
      >
        <Trash2 size={13} strokeWidth={1.5} />
      </button>

      <ConfirmDialog
        open={confirmOpen}
        title="删除会话"
        description={`「${conversation.title}」的对话记录会被删除，无法恢复。`}
        confirmLabel="删除"
        tone="danger"
        onCancel={() => setConfirmOpen(false)}
        onConfirm={() => {
          setConfirmOpen(false);
          onDelete(conversation.thread_id);
        }}
      />
    </div>
  );
}
