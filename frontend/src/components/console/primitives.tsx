"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Check, X } from "lucide-react";
import type { ArtifactType, TableData, ToolKind } from "@/lib/task-trace";
import { KIND_META, toolKindStyle } from "@/lib/task-trace";

export function KindBadge({ kind }: { kind: ToolKind }) {
  return (
    <span
      className="inline-flex h-5 shrink-0 items-center rounded-full border px-2 text-[10px] leading-none"
      style={toolKindStyle(kind)}
    >
      {KIND_META[kind].label}
    </span>
  );
}

export function StatusDot({
  status,
  pulse = false,
}: {
  status: "running" | "done" | "error";
  pulse?: boolean;
}) {
  if (status === "done") {
    return (
      <span className="flex h-3 w-3 shrink-0 items-center justify-center rounded-full bg-success">
        <Check size={8} strokeWidth={3} className="text-white" />
      </span>
    );
  }
  if (status === "error") {
    return (
      <span className="flex h-3 w-3 shrink-0 items-center justify-center rounded-full bg-error">
        <X size={7} strokeWidth={3} className="text-white" />
      </span>
    );
  }
  return (
    <span className="flex h-3 w-3 shrink-0 items-center justify-center rounded-full border-2 border-success/40 bg-success/10">
      <span
        aria-hidden="true"
        className={`h-1 w-1 rounded-full bg-success ${
          pulse ? "pulse-dot" : ""
        }`}
      />
    </span>
  );
}

export function ToolStatus({
  status,
}: {
  status: "running" | "done" | "error";
}) {
  const text =
    status === "running" ? "运行中" : status === "error" ? "失败" : "完成";
  if (status === "error") {
    return (
      <span className="inline-flex h-5 shrink-0 items-center rounded-full bg-negative-soft px-2 text-[10px] font-medium text-negative">
        {text}
      </span>
    );
  }
  return (
    <span className="inline-flex h-5 shrink-0 items-center gap-1 text-[11px] text-ink-3">
      <span
        aria-hidden="true"
        className={`h-1.5 w-1.5 shrink-0 rounded-full ${
          status === "running" ? "pulse-dot" : ""
        }`}
        style={{
          background:
            status === "running"
              ? "var(--success)"
              : "var(--text-tertiary)",
        }}
      />
      {text}
    </span>
  );
}

const TYPE_TONE: Record<ArtifactType, string> = {
  dataset: "var(--query)",
  sql: "var(--inspect)",
  chart: "var(--visualize)",
  report: "var(--transform)",
};

const TYPE_LABEL: Record<ArtifactType, string> = {
  dataset: "数据集",
  sql: "SQL",
  chart: "图表",
  report: "报告",
};

export function ArtifactTypeBadge({ type }: { type: ArtifactType }) {
  const color = TYPE_TONE[type];
  return (
    <span
      className="inline-flex h-5 shrink-0 items-center rounded-full border px-2 text-[10px]"
      style={{
        color,
        borderColor: `color-mix(in srgb, ${color} 30%, transparent)`,
        backgroundColor: `color-mix(in srgb, ${color} 10%, transparent)`,
      }}
    >
      {TYPE_LABEL[type]}
    </span>
  );
}

const COLUMN_LABELS: Record<string, string> = {
  id: "ID",
  name: "名称",
  supplierName: "供应商",
  supplierCode: "编码",
  partName: "名称",
  part_name: "名称",
  partCode: "编码",
  code: "编码",
  creditRating: "信用评级",
  rating: "评级",
  level: "等级",
  status: "状态",
  contactPerson: "联系人",
  phone: "电话",
  email: "邮箱",
  address: "地址",
  price: "价格",
  stock: "库存",
  safety: "安全库存",
  safety_stock: "安全库存",
  total: "合计",
  totalAmount: "金额",
  qty: "数量",
  quantity: "数量",
  lead_time: "交期",
  orderNo: "单号",
  createTime: "创建时间",
  createdAt: "创建时间",
  updateTime: "更新时间",
  updatedAt: "更新时间",
  current: "页码",
  pages: "页数",
  size: "每页",
};

function columnLabel(key: string): string {
  return COLUMN_LABELS[key] ?? COLUMN_LABELS[key.toLowerCase()] ?? key;
}

export function MiniTable({
  table,
  maxRows = 5,
  maxColumns,
}: {
  table: TableData;
  maxRows?: number;
  maxColumns?: number;
}) {
  const columns = maxColumns
    ? table.columns.slice(0, maxColumns)
    : table.columns;
  const truncated = columns.length < table.columns.length;
  const rows = table.rows
    .slice(0, maxRows)
    .map((row) => row.slice(0, columns.length));
  if (columns.length === 0 || rows.length === 0) {
    return <p className="px-2 py-2 text-[11px] text-ink-3">无数据行</p>;
  }
  return (
    <div className="overflow-x-auto">
      <table className="console-table">
        <thead>
          <tr>
            {columns.map((column, index) => (
              <th key={`${column}-${index}`} title={column}>
                {columnLabel(column)}
              </th>
            ))}
            {truncated && <th className="w-6 text-center text-ink-3">…</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {row.map((value, cellIndex) => (
                <td key={cellIndex} title={value}>
                  {value || "—"}
                </td>
              ))}
              {truncated && (
                <td className="w-6 text-center text-ink-3">…</td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {table.truncated ? (
        <p className="border-t border-hairline px-2 py-1 text-[10px] text-ink-3">
          已截断 · 展示前 {rows.length} 行
        </p>
      ) : (
        (table.total > rows.length || truncated) && (
          <p className="border-t border-hairline px-2 py-1 text-[10px] text-ink-3">
            共 {table.total} 行
            {truncated ? ` · ${table.columns.length} 列` : ""}
          </p>
        )
      )}
    </div>
  );
}

export function CodeBlock({
  text,
  maxHeight = 120,
  wrap = true,
}: {
  text: string;
  maxHeight?: number;
  wrap?: boolean;
}) {
  return (
    <pre
      className={`code-surface m-0 overflow-auto p-2 ${
        wrap ? "whitespace-pre-wrap break-words" : "whitespace-pre"
      }`}
      style={{ maxHeight }}
    >
      {text || "—"}
    </pre>
  );
}

export function SectionLabel({
  children,
  right,
}: {
  children: React.ReactNode;
  right?: React.ReactNode;
}) {
  return (
    <div className="mb-2 flex items-center gap-2">
      <span className="text-[11px] font-medium text-ink-3">{children}</span>
      {right && <span className="ml-auto">{right}</span>}
    </div>
  );
}

/** 复制反馈统一走这里，避免每个按钮各写一份定时器。 */
export function useCopyFlag(timeout = 1400) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, []);

  const copy = useCallback(
    async (text: string) => {
      try {
        if (!navigator.clipboard) return false;
        await navigator.clipboard.writeText(text);
        setCopied(true);
        if (timer.current) clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), timeout);
        return true;
      } catch {
        return false;
      }
    },
    [timeout]
  );

  return { copied, copy };
}
