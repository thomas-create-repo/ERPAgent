"use client";

import {
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import Sidebar from "@/components/sidebar/Sidebar";
import ChatArea from "@/components/chat/ChatArea";
import TaskConsole, { type ConsoleTab } from "@/components/console/TaskConsole";
import { useChat } from "@/hooks/useChat";
import { useHistory } from "@/hooks/useHistory";
import { getMessages, getChatState } from "@/lib/api";
import { ChatMessage, InterruptData } from "@/lib/types";
import type { ChatArtifact } from "@/lib/artifacts";
import {
  buildTaskTrace,
  type TraceArtifact,
  type TraceFilter,
} from "@/lib/task-trace";

/** 消息随带的待审批中断（与消息一起缓存） */
type MsgsWithInterrupt = ChatMessage[] & { _interrupt?: InterruptData | null };

type RawMsg = Record<string, unknown>;

function toChatMessages(raw: RawMsg[]): ChatMessage[] {
  return raw.map((m, idx) => ({
    id: (m.id as string) || `msg-${idx}`,
    role: (m.role as "user" | "assistant") || "assistant",
    content: (m.content as string) || "",
    source: m.source as string | undefined,
    toolCalls: (m.toolCalls as ChatMessage["toolCalls"]) ?? undefined,
    // 分段顺序只存在于后端返回的 parts 里，丢掉它正文和工具的交错关系就没了。
    // Mongo 里空值可能是 null，这里统一收敛成 undefined。
    parts: (m.parts as ChatMessage["parts"]) ?? undefined,
    timestamp: (m.timestamp as number) || Date.now(),
    startedAt: (m.startedAt as number) || undefined,
    endedAt: (m.endedAt as number) || undefined,
    // 兼容旧会话：新消息不会再产生 finalStartIndex
    finalStartIndex: (m.finalStartIndex as number) ?? undefined,
  }));
}

/** 内容签名：SWR 后台校验时，数据没变就不触发重新渲染 */
function signature(msgs: ChatMessage[]): string {
  return msgs
    .map(
      (m) =>
        `${m.role}:${m.content.length}:${(m.toolCalls ?? []).length}:${(m.parts ?? []).length}:${m.startedAt ?? 0}:${m.endedAt ?? 0}:${m.finalStartIndex ?? 0}`
    )
    .join("|");
}

export default function Home() {
  const chat = useChat();
  const history = useHistory();
  const lastFinalizedRef = useRef(0);
  const [sidebarOpen, setSidebarOpen] = useState(false);

  // ===== 任务控制台 =====
  const [consoleTab, setConsoleTab] = useState<ConsoleTab>("overview");
  const [consoleWidth, setConsoleWidth] = useState(400);
  const [traceFilter, setTraceFilter] = useState<TraceFilter>("all");
  const [panelOpen, setPanelOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [isNarrow, setIsNarrow] = useState<boolean | null>(null);
  const [artifactTabs, setArtifactTabs] = useState<TraceArtifact[]>([]);
  const [activeArtifactHref, setActiveArtifactHref] = useState<string | null>(
    null
  );
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const lastQuestionRef = useRef("");

  // 流式 token 每帧都会换 messages 引用；右栏的归并放到低优先级更新，
  // 避免长回答输出时和正文抢主线程。
  const deferredMessages = useDeferredValue(chat.messages);
  const trace = useMemo(
    () =>
      buildTaskTrace(
        deferredMessages,
        chat.todoItems.map((item) => item.content)
      ),
    [deferredMessages, chat.todoItems]
  );

  // 已加载会话的线程缓存：切回历史会话时零请求瞬时显示，
  // 后台静默校验（stale-while-revalidate），避免重复的全量 Markdown 挂载卡顿。
  const threadCacheRef = useRef(
    new Map<string, { msgs: ChatMessage[]; sig: string }>()
  );
  // 正在拉取的会话去重：点击与悬停预取不会重复发请求
  const inflightRef = useRef(new Map<string, Promise<ChatMessage[]>>());
  // 最近一次点击的会话。chat.threadIdRef 要等 loadThread 才更新，
  // 首次点击（未命中预取缓存）时不能拿它做目标校验，否则永远不装载。
  const requestedThreadRef = useRef<string>("");

  // 从网络拉取一个会话的消息（消息与状态接口并行，省一个往返）
  const fetchThread = useCallback((threadId: string) => {
    const inflight = inflightRef.current;
    const existing = inflight.get(threadId);
    if (existing) return existing;

    const task = (async () => {
      // 两个请求互不依赖，并行而非串行等待
      const [rawData, state] = await Promise.all([
        getMessages(threadId),
        getChatState(threadId).catch(() => null),
      ]);
      const msgs = toChatMessages(rawData.messages ?? rawData ?? []) as MsgsWithInterrupt;
      // 中断信息随消息一起缓存，命中缓存时也能补回审批卡片
      msgs._interrupt = state?.interrupt ?? null;
      return msgs;
    })();

    inflight.set(threadId, task);
    task.finally(() => inflight.delete(threadId));
    return task;
  }, []);

  // 聊天结束后自动刷新历史列表
  // 依赖 history.refresh（稳定）而不是整个 history 对象（每次渲染都是新对象，
  // 否则会导致 effect 每次渲染重复执行、疯狂请求 /api/history）。
  const refreshHistory = history.refresh;
  useEffect(() => {
    // finalizedAt 在 HTTP 流关闭后才更新；done 只代表不再有新事件，
    // 后端可能还在写 trace/会话标题，过早刷新会拿到旧数据。
    if (!chat.finalizedAt || chat.finalizedAt === lastFinalizedRef.current) return;
    lastFinalizedRef.current = chat.finalizedAt;
    // 这一轮刚落库，旧线程缓存已过时：下次切回时强制走网络拿新回答
    threadCacheRef.current.delete(chat.threadId);
    const timer = setTimeout(() => refreshHistory(), 100);
    return () => clearTimeout(timer);
  }, [chat.finalizedAt, chat.threadId, refreshHistory]);

  // 后台静默校验已展示的会话：有新内容才替换，无变化不触发重渲染
  const revalidate = useCallback(
    (threadId: string) => {
      fetchThread(threadId)
        .then((fresh) => {
          const interrupt = (fresh as MsgsWithInterrupt)._interrupt;
          const data = fresh as ChatMessage[];
          const sig = signature(data);
          const prevSig = threadCacheRef.current.get(threadId)?.sig;
          threadCacheRef.current.set(threadId, { msgs: data, sig });
          // 已切走、或后台校验发现内容没变：不触发重新渲染
          if (threadId !== chat.threadIdRef.current || prevSig === sig) return;
          chat.loadThread(threadId, data, interrupt ?? null);
        })
        .catch(() => {
          // 静默失败：缓存的旧内容继续可用
        });
    },
    [fetchThread, chat]
  );

  const handleSelectThread = useCallback(
    async (threadId: string) => {
      requestedThreadRef.current = threadId;
      const cached = threadCacheRef.current.get(threadId);
      if (cached) {
        // 命中缓存：瞬时展示，不再等待网络，卡顿主要在这里消除
        const interrupt = (cached.msgs as MsgsWithInterrupt)._interrupt;
        chat.loadThread(threadId, cached.msgs, interrupt ?? null);
        revalidate(threadId);
        return;
      }
      try {
        const msgs = await fetchThread(threadId);
        const interrupt = (msgs as MsgsWithInterrupt)._interrupt;
        threadCacheRef.current.set(threadId, {
          msgs,
          sig: signature(msgs),
        });
        // 请求期间用户可能已点了别的会话：只在仍是目标会话时装载
        if (threadId === requestedThreadRef.current) {
          chat.loadThread(threadId, msgs, interrupt ?? null);
        }
      } catch {
        // 交给 ChatArea 的错误条展示
        chat.showLoadError?.();
      }
    },
    [chat, fetchThread, revalidate]
  );

  // 悬停历史项时预取（触屏聚焦也触发），点击时大概率已命中缓存
  const handlePrefetchThread = useCallback(
    (threadId: string) => {
      if (threadCacheRef.current.has(threadId)) return;
      fetchThread(threadId)
        .then((msgs) => {
          threadCacheRef.current.set(threadId, {
            msgs,
            sig: signature(msgs),
          });
        })
        .catch(() => {
          // 预取失败静默处理
        });
    },
    [fetchThread]
  );

  const handleDeleteThread = useCallback(
    (threadId: string) => {
      threadCacheRef.current.delete(threadId);
      history.remove(threadId);
      if (threadId === chat.threadId) {
        chat.newChat();
      }
    },
    [history, chat]
  );

  const handleSupplement = useCallback(
    (text: string) => {
      chat.resumeWith({ supplement: text });
    },
    [chat]
  );

  const handleApprove = useCallback(() => {
    chat.resumeWith({ decisions: [{ type: "approve" }] });
  }, [chat]);

  const handleReject = useCallback(() => {
    chat.resumeWith({ decisions: [{ type: "reject" }] });
  }, [chat]);

  const handleEdit = useCallback(
    (args: Record<string, unknown>, toolName: string) => {
      // 后端据此补出框架要求的 edited_action，并把参数包回 order_data
      chat.resumeWith({ decisions: [{ type: "edit", tool_name: toolName, args }] });
    },
    [chat]
  );

  // 窄屏判定放到 effect 里，首帧不渲染右栏，避免 400px 面板闪一下再滑走
  useEffect(() => {
    const query = window.matchMedia("(max-width: 1023px)");
    const apply = () => setIsNarrow(query.matches);
    apply();
    query.addEventListener("change", apply);
    return () => query.removeEventListener("change", apply);
  }, []);

  // 控制台宽度 / Tab 只读一次；写入放在用户操作里，避免 StrictMode 首帧覆盖存档
  useEffect(() => {
    try {
      const savedWidth = Number(localStorage.getItem("erp-console-width"));
      if (Number.isFinite(savedWidth) && savedWidth >= 400 && savedWidth <= 760) {
        setConsoleWidth(savedWidth);
      }
      const savedTab = localStorage.getItem("erp-console-tab");
      if (
        savedTab === "overview" ||
        savedTab === "trace" ||
        savedTab === "outputs" ||
        savedTab === "details"
      ) {
        setConsoleTab(savedTab);
      }
    } catch {
      // 隐私模式下读不到存档就保持默认
    }
  }, []);

  const setConsoleTabPersisted = useCallback((tab: ConsoleTab) => {
    setConsoleTab(tab);
    try {
      localStorage.setItem("erp-console-tab", tab);
    } catch {
      // 忽略存储失败
    }
  }, []);

  const handleConsoleWidthChange = useCallback((width: number) => {
    setConsoleWidth(width);
    try {
      localStorage.setItem("erp-console-width", String(width));
    } catch {
      // 忽略存储失败
    }
  }, []);

  // 侧栏折叠只影响桌面；窄屏抽屉始终展开
  const sidebarWidth = isNarrow ? 260 : sidebarCollapsed ? 64 : 260;

  useEffect(() => {
    try {
      if (localStorage.getItem("erp-sidebar-collapsed") === "1") {
        setSidebarCollapsed(true);
      }
    } catch {
      // 隐私模式禁写 localStorage 时保持默认展开
    }
  }, []);

  const toggleSidebarCollapsed = useCallback(() => {
    setSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("erp-sidebar-collapsed", next ? "1" : "0");
      } catch {
        // 忽略存储失败
      }
      return next;
    });
  }, []);

  // 空会话不占右栏；第一条消息出现时自动展开，新建对话时收回。
  // 用户手动关闭后不会被后续 token 反复顶开：只在问题变化时触发。
  useEffect(() => {
    const question = trace.question;
    if (question) {
      if (question !== lastQuestionRef.current) {
        lastQuestionRef.current = question;
        if (!isNarrow) setPanelOpen(true);
      }
    } else if (lastQuestionRef.current) {
      lastQuestionRef.current = "";
      setDrawerOpen(false);
      if (!isNarrow) setPanelOpen(false);
    }
  }, [trace.question, isNarrow]);

  // 窗口变窄或侧栏折叠时，右栏宽度不能把中间区挤到无法阅读
  useEffect(() => {
    const max = Math.max(
      400,
      Math.min(760, window.innerWidth - sidebarWidth - 420)
    );
    const clamped = Math.min(max, Math.max(400, consoleWidth));
    if (clamped !== consoleWidth) setConsoleWidth(clamped);

    const onResize = () => {
      const nextMax = Math.max(
        400,
        Math.min(760, window.innerWidth - sidebarWidth - 420)
      );
      setConsoleWidth((width) => {
        const next = Math.min(nextMax, Math.max(400, width));
        return next === width ? width : next;
      });
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [sidebarWidth, consoleWidth]);

  // 新对话 / 切换会话后，上一轮的产物标签和筛选不再有意义
  useEffect(() => {
    setArtifactTabs([]);
    setActiveArtifactHref(null);
    setPreviewOpen(false);
    setTraceFilter("all");
  }, [chat.threadId]);

  // 默认选中最近一次调用，Details 打开时不至于空白
  useEffect(() => {
    setSelectedId((prev) => {
      if (prev && trace.tools.some((tool) => tool.id === prev)) return prev;
      return trace.tools[trace.tools.length - 1]?.id ?? null;
    });
  }, [trace.tools]);

  const revealConsole = useCallback(() => {
    if (isNarrow) setDrawerOpen(true);
    else setPanelOpen(true);
  }, [isNarrow]);

  const handleOpenTool = useCallback(
    (id: string) => {
      setSelectedId(id);
      setConsoleTabPersisted("details");
      setActiveArtifactHref(null);
      setPreviewOpen(false);
      revealConsole();
    },
    [revealConsole, setConsoleTabPersisted]
  );

  const handleOpenArtifact = useCallback(
    (raw: ChatArtifact) => {
      const found = trace.artifacts.find((item) => item.href === raw.href);
      const artifact: TraceArtifact = found ?? {
        ...raw,
        type:
          raw.kind === "image"
            ? "chart"
            : raw.kind === "csv" || raw.kind === "json"
              ? "dataset"
              : "report",
        sourceLabel: "正文引用",
      };
      setArtifactTabs((prev) =>
        prev.some((item) => item.href === artifact.href)
          ? prev
          : [...prev, artifact]
      );
      setActiveArtifactHref(artifact.href);
      setPreviewOpen(false);
      revealConsole();
    },
    [trace.artifacts, revealConsole]
  );

  const handleCloseConsole = useCallback(() => {
    setPreviewOpen(false);
    if (isNarrow) setDrawerOpen(false);
    else setPanelOpen(false);
  }, [isNarrow]);

  const handleCloseArtifactTab = useCallback((href: string) => {
    setArtifactTabs((prev) => prev.filter((item) => item.href !== href));
    setActiveArtifactHref((current) => (current === href ? null : current));
    setPreviewOpen(false);
  }, []);

  const handleBackToConsole = useCallback(() => {
    setActiveArtifactHref(null);
    setPreviewOpen(false);
  }, []);

  const handleConsoleTab = useCallback(
    (tab: ConsoleTab) => {
      setConsoleTabPersisted(tab);
      setActiveArtifactHref(null);
      setPreviewOpen(false);
    },
    [setConsoleTabPersisted]
  );

  const handleShowFailures = useCallback(() => {
    setConsoleTabPersisted("trace");
    setTraceFilter("failed");
    setActiveArtifactHref(null);
    setPreviewOpen(false);
    revealConsole();
  }, [revealConsole, setConsoleTabPersisted]);

  const handleOpenConsole = useCallback(() => {
    setActiveArtifactHref(null);
    setPreviewOpen(false);
    revealConsole();
  }, [revealConsole]);

  // Esc 分层退出：预览弹层 → 产物页 → 控制台抽屉 → 左侧导航
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (previewOpen) {
        setPreviewOpen(false);
        return;
      }
      if (activeArtifactHref) {
        setActiveArtifactHref(null);
        return;
      }
      if (isNarrow && drawerOpen) {
        setDrawerOpen(false);
        return;
      }
      if (sidebarOpen) {
        setSidebarOpen(false);
        return;
      }
      if (!isNarrow && panelOpen) {
        setPanelOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    previewOpen,
    activeArtifactHref,
    isNarrow,
    drawerOpen,
    sidebarOpen,
    panelOpen,
  ]);

  const activeArtifact = activeArtifactHref
    ? artifactTabs.find((item) => item.href === activeArtifactHref) ?? null
    : null;
  const consoleShown = isNarrow ? drawerOpen : panelOpen;

  return (
    <div className="flex h-dvh overflow-hidden bg-surface">
      <Sidebar
        conversations={history.conversations}
        activeThreadId={chat.threadId}
        searchQuery={history.searchQuery}
        onSearchChange={history.setSearchQuery}
        onNewChat={chat.newChat}
        onSelectThread={handleSelectThread}
        onPrefetchThread={handlePrefetchThread}
        onDeleteThread={handleDeleteThread}
        collapsed={sidebarCollapsed}
        onToggleCollapsed={toggleSidebarCollapsed}
        mobileOpen={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
      />

      <div className="flex min-w-0 flex-1">
        <ChatArea
          messages={chat.messages}
          streaming={chat.streaming}
          interrupted={chat.interrupted}
          interruptData={chat.interruptData}
          pendingQueue={chat.pendingQueue}
          threadId={chat.threadId}
          phaseLabel={chat.phaseLabel}
          activityLabel={chat.activityLabel}
          error={chat.error}
          consoleOpen={consoleShown}
          onDismissError={chat.dismissError}
          onOpenSidebar={() => setSidebarOpen(true)}
          onOpenConsole={handleOpenConsole}
          onSelectTool={handleOpenTool}
          onOpenArtifact={handleOpenArtifact}
          onSend={chat.sendMessage}
          onSupplement={handleSupplement}
          onApprove={handleApprove}
          onReject={handleReject}
          onEdit={handleEdit}
        />

        {isNarrow !== null && (
          <TaskConsole
            trace={trace}
            streaming={chat.streaming}
            interrupted={chat.interrupted}
            tab={consoleTab}
            onTabChange={handleConsoleTab}
            traceFilter={traceFilter}
            onTraceFilterChange={setTraceFilter}
            onShowFailures={handleShowFailures}
            width={consoleWidth}
            onWidthChange={handleConsoleWidthChange}
            sidebarWidth={sidebarWidth}
            narrow={isNarrow}
            open={isNarrow ? drawerOpen : panelOpen}
            onClose={handleCloseConsole}
            activeArtifact={activeArtifact}
            artifactTabs={artifactTabs}
            onSelectArtifactTab={setActiveArtifactHref}
            onCloseArtifactTab={handleCloseArtifactTab}
            onBackToConsole={handleBackToConsole}
            selectedId={selectedId}
            onSelectTool={setSelectedId}
            onOpenTool={handleOpenTool}
            onOpenArtifact={handleOpenArtifact}
            previewOpen={previewOpen}
            onPreviewOpenChange={setPreviewOpen}
          />
        )}
      </div>
    </div>
  );
}
