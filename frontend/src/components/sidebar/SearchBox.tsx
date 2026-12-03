"use client";

import { Search } from "lucide-react";

interface Props {
  value: string;
  onChange: (v: string) => void;
}

export default function SearchBox({ value, onChange }: Props) {
  return (
    <div className="relative">
      <Search
        size={13}
        strokeWidth={1.5}
        className="absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-3 pointer-events-none"
      />
      <input
        type="search"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="搜索会话"
        className="h-10 w-full rounded-[8px] border border-hairline bg-surface pl-8 pr-2.5 text-[12px] text-ink outline-none transition-colors placeholder:text-ink-3 focus:border-primary-light/40"
      />
    </div>
  );
}
