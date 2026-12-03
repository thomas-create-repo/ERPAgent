"use client";

import { useEffect, useState } from "react";
import { Download } from "lucide-react";
import {
  parseTabular,
  type TaskTrace,
  type TraceArtifact,
} from "@/lib/task-trace";
import { withDownloadFlag } from "@/lib/artifact-links";
import {
  ArtifactTypeBadge,
  CodeBlock,
  MiniTable,
  useCopyFlag,
} from "./primitives";

interface Props {
  trace: TaskTrace;
  onOpenArtifact: (artifact: TraceArtifact) => void;
}

const TEXTUAL = new Set(["csv", "json", "markdown", "text"]);

function useTextPreview(artifact: TraceArtifact) {
  const [text, setText] = useState("");
  const [error, setError] = useState(false);
  const enabled = TEXTUAL.has(artifact.kind);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setText("");
    setError(false);
    fetch(artifact.href, { cache: "no-store", signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.text();
      })
      .then((content) => setText(content))
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      });
    return () => controller.abort();
  }, [artifact.href, enabled]);

  return { text, error, enabled };
}

function ArtifactPreview({ artifact }: { artifact: TraceArtifact }) {
  const { text, error, enabled } = useTextPreview(artifact);

  if (artifact.kind === "image") {
    return (
      <div className="flex h-28 items-center justify-center overflow-hidden rounded-lg border border-hairline bg-surface bg-surface-subtle">
        {/* 同源下载链接，不是任意外链 */}
        <img
          src={artifact.href}
          alt={artifact.filename}
          className="max-h-full max-w-full object-contain"
        />
      </div>
    );
  }

  if (artifact.kind === "html" || artifact.kind === "pdf") {
    return (
      <div className="flex h-20 items-center justify-center rounded-[8px] border border-hairline bg-surface-subtle">
        <span className="text-[11px] text-ink-3">
          文档 · 点 Preview 在右栏打开
        </span>
      </div>
    );
  }

  if (!enabled) {
    return (
      <div className="flex h-20 items-center justify-center rounded-[8px] border border-hairline bg-surface-subtle">
        <span className="text-[11px] text-ink-3">暂不支持内嵌预览</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex h-20 items-center justify-center rounded-[8px] border border-hairline bg-surface-subtle">
        <span className="text-[11px] text-negative">无法读取预览</span>
      </div>
    );
  }

  if (!text) {
    return (
      <div className="flex h-20 items-center justify-center rounded-[8px] border border-hairline bg-surface-subtle">
        <span className="text-[11px] text-ink-3">读取预览…</span>
      </div>
    );
  }

  if (artifact.kind === "markdown") {
    return (
      <div className="rounded-lg border border-hairline bg-surface px-2.5 py-2">
        <p className="line-clamp-4 whitespace-pre-wrap text-[11px] leading-4 text-ink-2">
          {text.slice(0, 420)}
        </p>
      </div>
    );
  }

  const table = parseTabular(text);
  if (table) {
    return (
      <div className="overflow-hidden rounded-lg border border-hairline bg-surface">
        <MiniTable table={table} maxRows={4} maxColumns={4} />
      </div>
    );
  }

  return <CodeBlock text={text.slice(0, 320)} maxHeight={72} />;
}

function ArtifactCard({
  artifact,
  onOpen,
}: {
  artifact: TraceArtifact;
  onOpen: () => void;
}) {
  const { copied, copy } = useCopyFlag();

  return (
    <article className="overflow-hidden rounded-xl border border-hairline bg-surface-subtle">
      <button
        type="button"
        onClick={onOpen}
        className="block w-full px-3.5 pt-3 text-left"
      >
        <div className="flex items-center gap-2">
          <span
            className="min-w-0 flex-1 truncate text-[13px] font-semibold text-ink"
            title={artifact.filename}
          >
            {artifact.filename}
          </span>
          <ArtifactTypeBadge type={artifact.type} />
        </div>
        <p className="mt-0.5 truncate text-[11px] text-ink-3">
          {artifact.sourceLabel}
          {artifact.sizeLabel ? ` · ${artifact.sizeLabel}` : ""}
        </p>
        <div className="mt-2.5">
          <ArtifactPreview artifact={artifact} />
        </div>
      </button>

      <div className="flex items-center gap-1.5 border-t border-hairline px-2.5 py-2">
        <button
          type="button"
          onClick={onOpen}
          className="h-7 rounded-[7px] bg-primary px-2.5 text-[11px] font-medium text-white hover:bg-primary-light"
        >
          Preview
        </button>
        <button
          type="button"
          onClick={() => void copy(`[${artifact.filename}](${artifact.href})`)}
          className="h-7 rounded-[7px] px-2 text-[11px] text-ink-2 hover:bg-surface"
        >
          {copied ? "已引用" : "Cite"}
        </button>
        <a
          href={withDownloadFlag(artifact.href)}
          download={artifact.filename}
          className="ml-auto inline-flex h-7 items-center gap-1 rounded-[7px] px-2 text-[11px] text-ink-2 hover:bg-surface"
        >
          <Download size={11} strokeWidth={1.5} />
          Download
        </a>
      </div>
    </article>
  );
}

export default function OutputsTab({ trace, onOpenArtifact }: Props) {
  if (trace.artifacts.length === 0) {
    return (
      <div className="p-4">
        <p className="rounded-xl border border-dashed border-hairline px-3 py-10 text-center text-[11px] text-ink-3">
          本轮还没有生成文件
          <br />
          图表、表格和文档会出现在这里
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3 p-4">
      {trace.artifacts.map((artifact) => (
        <ArtifactCard
          key={artifact.href}
          artifact={artifact}
          onOpen={() => onOpenArtifact(artifact)}
        />
      ))}
    </div>
  );
}
