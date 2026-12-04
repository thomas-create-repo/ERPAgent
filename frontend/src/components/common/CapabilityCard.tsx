"use client";

import { ArrowRight, ChartColumn, ShoppingCart, PackageSearch, Search } from "lucide-react";
import { CapabilityCard as CardType } from "@/lib/types";

const ICONS = {
  chart: ChartColumn,
  cart: ShoppingCart,
  box: PackageSearch,
  search: Search,
} as const;

const TONES: Record<keyof typeof ICONS, string> = {
  chart: "var(--visualize)",
  cart: "var(--transform)",
  box: "var(--inspect)",
  search: "var(--query)",
};

interface Props {
  card: CardType;
  onClick: (prompt: string) => void;
}

/**
 * 能力入口：横向一行，图标装在一个 32×32 的方框里，右侧标题 + 说明，
 * 悬停时箭头出现。比四个大方块更像工具面板，扫描成本也更低。
 */
export default function CapabilityCard({ card, onClick }: Props) {
  const Icon = ICONS[card.icon];
  const tone = TONES[card.icon];

  return (
    <button
      onClick={() => onClick(card.prompt)}
      className="group flex items-center gap-3 w-full px-4 py-3 text-left bg-surface border border-hairline rounded-card shadow-lift hover:border-accent/35 transition-[border-color] duration-150 ease-quiet"
    >
      <span
        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] border transition-colors duration-150 ease-quiet"
        style={{
          color: tone,
          borderColor: `color-mix(in srgb, ${tone} 28%, transparent)`,
          backgroundColor: `color-mix(in srgb, ${tone} 12%, var(--surface))`,
        }}
      >
        <Icon size={16} strokeWidth={1.6} />
      </span>

      <span className="min-w-0 flex-1">
        <span className="block text-[14px] font-medium leading-[1.4] text-ink">
          {card.title}
        </span>
        <span className="mt-0.5 block truncate text-[12px] leading-[1.5] text-ink-3">
          {card.description}
        </span>
      </span>

      <ArrowRight
        size={14}
        strokeWidth={1.5}
        className="shrink-0 text-ink-3 opacity-0 -translate-x-1 group-hover:opacity-100 group-hover:translate-x-0 transition-[opacity,transform] duration-150 ease-quiet"
      />
    </button>
  );
}
