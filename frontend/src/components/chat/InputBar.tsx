"use client";

import { useState, useRef, useCallback } from "react";
import { ArrowUp, Paperclip, X, Loader2 } from "lucide-react";
import { uploadFiles, deleteUpload, UploadResult } from "@/lib/api";

interface Props {
  onSend: (message: string) => void;
  disabled?: boolean;
  queued?: number;
  threadId?: string;
}

export default function InputBar({
  onSend,
  disabled,
  queued = 0,
  threadId,
}: Props) {
  const [input, setInput] = useState("");
  const [uploaded, setUploaded] = useState<UploadResult[]>([]);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleSend = useCallback(() => {
    const text = input.trim();
    // 上传未完成时不发送，避免消息里缺少正在上传的文件。
    if (uploading) return;
    // 注意：streaming 时不能拦截——此时发送的消息要进入排队队列
    if (!text && uploaded.length === 0) return;

    const parts: string[] = [];
    if (text) parts.push(text);
    if (uploaded.length > 0) {
      parts.push(
        [
          "已上传文件（沙箱路径）：",
          ...uploaded.map((f) => `- /mnt/user-data/uploads/${f.filename}`),
        ].join("\n")
      );
    }

    onSend(parts.join("\n\n"));
    setInput("");
    setUploaded([]);
    setError(null);
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
    }
  }, [input, uploaded, uploading, onSend]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // isComposing：中文输入法组词时不提交，避免 Enter 选词误发送
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setInput(e.target.value);
    // 自动调整高度
    const el = e.target;
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 160) + "px";
  };

  const handleFiles = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    // 清空以便重复选择同一个文件
    e.target.value = "";
    if (files.length === 0) return;

    setError(null);
    setUploading(true);
    try {
      const results = await uploadFiles(files, threadId);
      setUploaded((prev) => {
        const names = new Set(prev.map((f) => f.filename));
        return [...prev, ...results.filter((r) => !names.has(r.filename))];
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
    }
  };

  const handleRemove = async (filename: string) => {
    setError(null);
    try {
      await deleteUpload(filename);
      setUploaded((prev) => prev.filter((f) => f.filename !== filename));
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  const canSend = uploading === false && (input.trim() !== "" || uploaded.length > 0);

  return (
    <div className="shrink-0 bg-surface px-5 pb-4 pt-2">
      <div className="mx-auto w-full max-w-[880px]">
        {(uploaded.length > 0 || uploading) && (
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            {uploaded.map((file) => (
              <span
                key={file.filename}
                className="inline-flex h-6 items-center gap-1 rounded-[6px] border border-hairline bg-surface-subtle pl-2 pr-1 text-[11px] text-ink-2"
              >
                <Paperclip size={11} strokeWidth={1.5} className="shrink-0" />
                <span className="max-w-[180px] truncate">{file.filename}</span>
                <button
                  type="button"
                  onClick={() => handleRemove(file.filename)}
                  aria-label={`移除文件 ${file.filename}`}
                  className="flex h-4 w-4 items-center justify-center rounded-[4px] text-ink-3 hover:bg-raised hover:text-negative"
                >
                  <X size={11} strokeWidth={1.5} />
                </button>
              </span>
            ))}
            {uploading && (
              <span className="inline-flex items-center gap-1 text-[11px] text-ink-3">
                <Loader2 size={12} strokeWidth={1.5} className="animate-spin" />
                <span>上传中…</span>
              </span>
            )}
          </div>
        )}

        <div className="flex items-end gap-2 rounded-[14px] border border-hairline bg-surface px-3.5 py-3 shadow-lift transition-[border-color] duration-150 focus-within:border-ink/25">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            onChange={handleFiles}
            className="hidden"
            aria-label="选择要上传的文件"
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={uploading}
            aria-label={uploading ? "文件上传中" : "添加附件"}
            className="flex h-9 w-8 shrink-0 items-center justify-center rounded-[7px] text-ink-3 transition-colors hover:bg-surface-subtle hover:text-ink-2 disabled:opacity-50"
          >
            {uploading ? (
              <Loader2 size={18} strokeWidth={1.5} className="animate-spin" />
            ) : (
              <Paperclip size={18} strokeWidth={1.5} />
            )}
          </button>
          <textarea
            ref={textareaRef}
            value={input}
            onChange={handleInput}
            onKeyDown={handleKeyDown}
            placeholder={disabled ? "回答中，发送后自动排队" : "输入消息"}
            rows={1}
            className="max-h-[160px] flex-1 resize-none bg-transparent py-1.5 text-[15px] leading-[1.7] text-ink outline-none placeholder:text-ink-3"
          />
          {queued > 0 && (
            <span className="shrink-0 whitespace-nowrap pb-2 font-mono text-[10px] text-ink-3 tnum">
              {queued} 条排队
            </span>
          )}
          <button
            onClick={handleSend}
            disabled={!canSend}
            aria-label="发送"
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-primary text-white transition-[background-color,transform] hover:bg-accent-hover active:scale-[0.97] disabled:bg-raised disabled:text-ink-3"
          >
            <ArrowUp size={17} strokeWidth={1.5} />
          </button>
        </div>

        {error && (
          <p role="alert" className="mt-1.5 px-1 text-[11px] text-negative">
            {error}
          </p>
        )}

        <p className="mt-2 flex items-center justify-end gap-1 px-1 text-[10px] text-ink-3">
          <kbd className="keycap">Enter</kbd>
          <span>发送</span>
          <kbd className="keycap ml-1.5">Shift</kbd>
          <span>+</span>
          <kbd className="keycap">Enter</kbd>
          <span>换行</span>
        </p>
      </div>
    </div>
  );
}
