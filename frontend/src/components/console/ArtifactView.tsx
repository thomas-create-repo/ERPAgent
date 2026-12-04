"use client";

import { useEffect, useMemo, useState } from "react";
import { Download, Link2, Maximize2, X } from "lucide-react";
import Markdown from "@/components/chat/Markdown";
import {
  parseTabular,
  prettyJSON,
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
  artifact: TraceArtifact;
  previewOpen: boolean;
  onPreviewOpenChange: (open: boolean) => void;
}

function isTextual(kind: TraceArtifact["kind"]) {
  return kind === "csv" || kind === "json" || kind === "markdown" || kind === "text";
}

function useArtifactText(artifact: TraceArtifact) {
  const [text, setText] = useState("");
  const [loading, setLoading] = useState(isTextual(artifact.kind));
  const [error, setError] = useState("");
  const enabled = isTextual(artifact.kind);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setLoading(true);
    setError("");
    setText("");
    fetch(artifact.href, { cache: "no-store", signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.text();
      })
      .then((content) => {
        setText(content);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "未知错误");
        setLoading(false);
      });
    return () => controller.abort();
  }, [artifact.href, enabled]);

  return { text, loading, error, enabled };
}

function ArtifactBody({
  artifact,
  text,
  loading,
  error,
  full = false,
}: {
  artifact: TraceArtifact;
  text: string;
  loading: boolean;
  error: string;
  full?: boolean;
}) {
  if (artifact.kind === "html") {
    // 只给 allow-scripts，不给 allow-same-origin：沙箱文档拿不到本站 cookie/storage
    return (
      <iframe
        src={artifact.href}
        title={artifact.filename}
        sandbox="allow-scripts"
        referrerPolicy="no-referrer"
        className={`w-full border-0 bg-surface ${
          full ? "h-[74vh]" : "h-full min-h-[320px]"
        }`}
      />
    );
  }

  if (artifact.kind === "pdf") {
    return (
      <iframe
        src={artifact.href}
        title={artifact.filename}
        className={`w-full border-0 bg-surface ${
          full ? "h-[74vh]" : "h-full min-h-[320px]"
        }`}
      />
    );
  }

  if (artifact.kind === "image") {
    return (
      <div className="flex items-center justify-center p-4">
        {/* 同源下载链接，不是任意外链 */}
        <img
          src={artifact.href}
          alt={artifact.filename}
          className={`max-w-full rounded-[8px] border border-hairline ${
            full ? "max-h-[72vh]" : "max-h-[60vh]"
          }`}
        />
      </div>
    );
  }

  if (!isTextual(artifact.kind)) {
    return (
      <p className="p-4 text-[11px] text-ink-3">
        这个文件不支持内嵌预览，请下载后查看。
      </p>
    );
  }

  if (loading) {
    return <p className="p-4 text-[11px] text-ink-3">正在读取文件内容…</p>;
  }

  if (error) {
    return (
      <p className="p-4 text-[11px] text-negative">
        {error.startsWith("HTTP ")
          ? `无法加载文件内容（${error}）`
          : `无法加载文件内容：${error}`}
      </p>
    );
  }

  if (artifact.kind === "markdown") {
    return (
      <div
        className={`markdown-body ${full ? "p-5" : "artifact-markdown p-4"}`}
      >
        <Markdown>{text}</Markdown>
      </div>
    );
  }

  if (artifact.kind === "json") {
    const table = parseTabular(text);
    if (table) {
      return (
        <div className="p-3">
          <div className="overflow-hidden rounded-[8px] border border-hairline">
            <MiniTable table={table} maxRows={full ? 30 : 10} />
          </div>
          <details className="mt-2">
            <summary className="cursor-pointer text-[10px] text-ink-3">
              原文
            </summary>
            <div className="mt-1.5">
              <CodeBlock text={prettyJSON(text)} maxHeight={full ? 420 : 200} />
            </div>
          </details>
        </div>
      );
    }
  }

  const table = parseTabular(text);
  if (table && (artifact.kind === "csv" || artifact.type === "dataset")) {
    return (
      <div className="p-3">
        <div className="overflow-hidden rounded-[8px] border border-hairline">
          <MiniTable table={table} maxRows={full ? 40 : 12} />
        </div>
        <details className="mt-2">
          <summary className="cursor-pointer text-[10px] text-ink-3">
            原文
          </summary>
          <div className="mt-1.5">
            <CodeBlock text={text} maxHeight={full ? 360 : 180} />
          </div>
        </details>
      </div>
    );
  }

  return (
    <div className={full ? "p-4" : "p-3"}>
      <CodeBlock text={text} maxHeight={full ? 560 : 320} />
    </div>
  );
}

export default function ArtifactView({
  artifact,
  previewOpen,
  onPreviewOpenChange,
}: Props) {
  const { text, loading, error } = useArtifactText(artifact);
  const { copied, copy } = useCopyFlag();
  const canExpand =
    artifact.kind !== "html" && artifact.kind !== "pdf";

  const body = useMemo(
    () => (
      <ArtifactBody
        artifact={artifact}
        text={text}
        loading={loading}
        error={error}
      />
    ),
    [artifact, text, loading, error]
  );

  useEffect(() => {
    if (!previewOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onPreviewOpenChange(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [previewOpen, onPreviewOpenChange]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-hairline px-3.5">
        <ArtifactTypeBadge type={artifact.type} />
        <span className="min-w-0 flex-1" />
        <button
          type="button"
          onClick={() => void copy(`[${artifact.filename}](${artifact.href})`)}
          title="复制 Markdown 引用链接"
          className="inline-flex h-7 shrink-0 items-center gap-1 rounded-[7px] px-2 text-[11px] text-ink-2 transition-colors hover:bg-surface-subtle"
        >
          <Link2 size={11} strokeWidth={1.6} />
          {copied ? "已复制" : "复制引用"}
        </button>
        <a
          href={withDownloadFlag(artifact.href)}
          download={artifact.filename}
          className="inline-flex h-7 shrink-0 items-center gap-1 rounded-[7px] px-2 text-[11px] text-ink-2 transition-colors hover:bg-surface-subtle"
        >
          <Download size={11} strokeWidth={1.6} />
          下载
        </a>
        {canExpand && (
          <button
            type="button"
            onClick={() => onPreviewOpenChange(true)}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-[7px] bg-primary px-2.5 text-[11px] font-medium text-white transition-colors hover:bg-primary-light"
          >
            <Maximize2 size={11} strokeWidth={1.6} />
            全屏预览
          </button>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">{body}</div>

      {previewOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`预览 ${artifact.filename}`}
          className="fixed inset-0 z-[60] flex items-center justify-center overlay-soft p-6"
          onClick={() => onPreviewOpenChange(false)}
        >
          <div
            className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-[12px] border border-hairline bg-surface"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex h-12 shrink-0 items-center gap-2 border-b border-hairline px-3.5">
              <span className="min-w-0 flex-1 truncate font-mono text-[12px] text-ink-2">
                {artifact.filename}
              </span>
              <ArtifactTypeBadge type={artifact.type} />
              <button
                type="button"
                onClick={() => onPreviewOpenChange(false)}
                aria-label="关闭预览"
                className="flex h-7 w-7 items-center justify-center rounded-[5px] text-ink-3 hover:bg-surface-subtle"
              >
                <X size={14} strokeWidth={1.5} />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              <ArtifactBody
                artifact={artifact}
                text={text}
                loading={loading}
                error={error}
                full
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
