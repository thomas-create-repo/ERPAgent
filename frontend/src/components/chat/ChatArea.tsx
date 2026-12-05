"use client";

import { AlertCircle, Menu, PanelRight, X } from "lucide-react";
import type { ChatArtifact } from "@/lib/artifacts";
import { ChatMessage, InterruptData } from "@/lib/types";
import MessageList from "./MessageList";
import WelcomeScreen from "./WelcomeScreen";
import InputBar from "./InputBar";
import InterruptBanner from "@/components/interrupt/InterruptBanner";

interface Props {
  messages: ChatMessage[];
  streaming: boolean;
  interrupted: boolean;
  interruptData: InterruptData | null;
  pendingQueue: string[];
  threadId: string;
  phaseLabel: string;
  activityLabel: string;
  error: string | null;
  consoleOpen: boolean;
  onDismissError: () => void;
  onOpenSidebar: () => void;
  onOpenConsole: () => void;
  onSelectTool: (id: string) => void;
  onOpenArtifact: (artifact: ChatArtifact) => void;
  onSend: (msg: string) => void;
  onSupplement: (text: string) => void;
  onApprove: () => void;
  onReject: () => void;
  onEdit: (args: Record<string, unknown>, toolName: string) => void;
}

export default function ChatArea({
  messages,
  streaming,
  interrupted,
  interruptData,
  pendingQueue,
  threadId,
  phaseLabel,
  activityLabel,
  error,
  consoleOpen,
  onDismissError,
  onOpenSidebar,
  onOpenConsole,
  onSelectTool,
  onOpenArtifact,
  onSend,
  onSupplement,
  onApprove,
  onReject,
  onEdit,
}: Props) {
  const hasMessages = messages.length > 0;
  const lastQuestion = [...messages]
    .reverse()
    .find((message) => message.role === "user");
  const title = lastQuestion
    ? lastQuestion.content.split("\n")[0].slice(0, 48)
    : "新对话";

  const statusText = streaming
    ? activityLabel || phaseLabel || "正在执行"
    : interrupted
      ? "等待你确认"
      : hasMessages
        ? phaseLabel || "已完成"
        : "新建会话";

  return (
    <main className="flex min-h-0 min-w-0 flex-1 flex-col bg-surface">
      {error && (
        <div
          role="alert"
          className="flex h-9 shrink-0 items-center gap-2 border-b border-hairline bg-negative-soft px-4 text-[11px] text-negative"
        >
          <AlertCircle size={13} strokeWidth={1.5} className="shrink-0" />
          <span className="min-w-0 truncate">{error}</span>
          <button
            onClick={onDismissError}
            aria-label="关闭错误提示"
            className="ml-auto flex h-5 w-5 shrink-0 items-center justify-center rounded-[4px] hover:bg-raised"
          >
            <X size={12} strokeWidth={1.5} />
          </button>
        </div>
      )}

      <header className="flex h-16 shrink-0 items-center gap-2 border-b border-hairline px-5">
        <button
          onClick={onOpenSidebar}
          aria-label="打开工作区导航"
          className="-ml-1.5 flex h-8 w-8 items-center justify-center rounded-[6px] text-ink-2 hover:bg-surface-subtle lg:hidden"
        >
          <Menu size={17} strokeWidth={1.5} />
        </button>

        <div className="min-w-0 flex-1">
          <h1 className="truncate text-[15px] font-semibold leading-6 text-ink">
            {title}
          </h1>
          {hasMessages && (
            <p className="truncate text-[11px] leading-4 text-ink-3">
              {statusText}
            </p>
          )}
        </div>

        {hasMessages && !consoleOpen && (
          <button
            type="button"
            onClick={onOpenConsole}
            className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[8px] bg-primary px-3 text-[12px] font-semibold text-white transition-colors hover:bg-primary-light"
          >
            <PanelRight size={13} strokeWidth={1.5} />
            任务台
          </button>
        )}
      </header>

      <div className="relative flex min-h-0 flex-1 flex-col">
        {hasMessages ? (
          <MessageList
            messages={messages}
            streaming={streaming}
            interrupted={interrupted}
            onSelectTool={onSelectTool}
            onOpenArtifact={onOpenArtifact}
          />
        ) : (
          <WelcomeScreen onPromptClick={onSend} />
        )}
      </div>

      {interrupted && (
        <InterruptBanner
          data={interruptData ?? { interrupt_type: "" }}
          onSupplement={onSupplement}
          onApprove={onApprove}
          onReject={onReject}
          onEdit={onEdit}
        />
      )}

      <InputBar
        onSend={onSend}
        disabled={streaming}
        queued={pendingQueue.length}
        threadId={threadId}
      />
    </main>
  );
}
