"use client";

import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";
import type { ChatArtifact } from "@/lib/artifacts";
import type { ChatMessage, MessagePart } from "@/lib/types";
import { formatRunDuration, toolsOfMessage } from "@/lib/task-trace";
import StreamingMarkdown from "./StreamingMarkdown";
import BubblingDots from "./BubblingDots";
import StepBar from "./StepBar";

interface Props {
  message: ChatMessage;
  isStreaming?: boolean;
  /** 当前轮停在审批中断：还不算完成，不显示"用时"页脚 */
  isInterrupted?: boolean;
  onSelectTool: (id: string) => void;
  onOpenArtifact: (artifact: ChatArtifact) => void;
}

function MessageBubble({
  message,
  isStreaming,
  isInterrupted,
  onSelectTool,
  onOpenArtifact,
}: Props) {
  const isUser = message.role === "user";
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
    };
  }, []);

  // 正文按真实 part 顺序取文本；工具交给上方的步骤条，不再内联成卡片。
  const answerTexts = useMemo(() => {
    if (message.parts && message.parts.length > 0) {
      const finalStart = message.finalStartIndex ?? 0;
      return message.parts
        .map((part: MessagePart, index) => ({ part, index }))
        .filter(
          (item) =>
            item.part.type === "text" &&
            item.index >= finalStart &&
            item.part.text.trim().length > 0
        )
        .map((item) => (item.part as { type: "text"; text: string }).text);
    }
    return message.content.trim() ? [message.content] : [];
  }, [message.parts, message.finalStartIndex, message.content]);

  const tools = useMemo(() => toolsOfMessage(message), [message]);
  const hasAnswerText = answerTexts.length > 0;
  const copyText = answerTexts.join("\n\n");

  const duration =
    message.startedAt &&
    message.endedAt &&
    message.endedAt >= message.startedAt
      ? message.endedAt - message.startedAt
      : null;

  const showFooter =
    !isUser &&
    !isStreaming &&
    !isInterrupted &&
    (duration !== null || copyText.length > 0);

  const sourceLabel =
    message.source === "analyst"
      ? "数据分析专家"
      : message.source === "order"
        ? "采购订单专家"
        : null;

  const handleCopy = useCallback(async () => {
    if (!copyText) return;
    try {
      if (!navigator.clipboard) return;
      await navigator.clipboard.writeText(copyText);
      setCopied(true);
      if (copyTimerRef.current) clearTimeout(copyTimerRef.current);
      copyTimerRef.current = setTimeout(() => setCopied(false), 1500);
    } catch {
      // 剪贴板不可用时静默失败，不打断阅读
    }
  }, [copyText]);

  if (isUser) {
    return (
      <div className="flex justify-end">
        <div className="max-w-[82%] whitespace-pre-wrap break-words rounded-[14px] bg-surface-subtle px-4 py-3 text-[15px] leading-[1.75] text-ink">
          {message.content}
        </div>
      </div>
    );
  }

  return (
    <div className="min-w-0">
      <StepBar
        message={message}
        streaming={isStreaming}
        onSelectTool={onSelectTool}
        onOpenArtifact={onOpenArtifact}
      />

      {answerTexts.map((text, index) => (
        <div
          key={`answer-${index}`}
          className={`markdown-body ${tools.length > 0 ? "mt-1.5" : ""}`}
        >
          <StreamingMarkdown text={text} />
          {index === answerTexts.length - 1 && isStreaming && (
            <BubblingDots className="ml-1 align-middle text-ink-3" />
          )}
        </div>
      ))}

      {!hasAnswerText && isStreaming && (
        <div className="mt-1.5 flex items-center gap-2 text-[11px] text-ink-3">
          <BubblingDots className="text-ink-3" />
          <span>正在整理</span>
        </div>
      )}

      {sourceLabel && message.source !== "main" && hasAnswerText && (
        <span className="mt-1.5 block font-mono text-[10px] text-ink-3">
          来源 {sourceLabel}
        </span>
      )}

      {showFooter && (
        <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-ink-3">
          {duration !== null && (
            <span className="font-mono tnum">
              用时 {formatRunDuration(duration)}
            </span>
          )}
          {copyText && (
            <button
              type="button"
              onClick={handleCopy}
              className="ml-auto inline-flex h-6 items-center gap-1 rounded-[4px] px-1.5 text-[10px] hover:bg-surface-subtle"
            >
              {copied ? <Check size={10} /> : <Copy size={10} />}
              {copied ? "已复制" : "复制"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

// 流式 token 只改变最后一条消息；memo 后历史气泡不再跟着重渲染
export default memo(MessageBubble);
