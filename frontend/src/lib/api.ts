import { Conversation, ChatRequest, ResumeRequest, InterruptData } from "./types";

// 默认走相对路径 /api，由 next.config.ts 的 rewrites 代理到后端；
// 需要直连后端时可通过 NEXT_PUBLIC_API_BASE 覆盖。
const BASE_URL = process.env.NEXT_PUBLIC_API_BASE ?? "/api";

// ===== 对话 API =====
export async function streamChat(
  request: ChatRequest,
  onChunk: (chunk: string) => void,
  signal?: AbortSignal
): Promise<void> {
  const response = await fetch(`${BASE_URL}/chat/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    signal,
  });

  if (!response.ok) {
    throw new Error(`Stream failed: ${response.status}`);
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error("No response body");

  const decoder = new TextDecoder();
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    onChunk(decoder.decode(value, { stream: true }));
  }
}

export async function resumeChat(
  request: ResumeRequest,
  onChunk: (chunk: string) => void,
  signal?: AbortSignal
): Promise<void> {
  const response = await fetch(
    `${BASE_URL}/chat/${request.thread_id}/resume`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ resume: request.resume_data }),
      signal,
    }
  );

  if (!response.ok) {
    throw new Error(`Resume failed: ${response.status}`);
  }

  const reader = response.body?.getReader();
  if (!reader) throw new Error("No response body");

  const decoder = new TextDecoder();
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    onChunk(decoder.decode(value, { stream: true }));
  }
}

export interface ChatStateResponse {
  thread_id: string;
  interrupted: boolean;
  // 待审批/待补充的中断内容；没有中断时为 null
  interrupt?: InterruptData | null;
}

export async function getChatState(threadId: string): Promise<ChatStateResponse> {
  const res = await fetch(`${BASE_URL}/chat/${threadId}/state`);
  if (!res.ok) throw new Error(`State failed: ${res.status}`);
  return res.json();
}

// ===== 历史 API =====
const USER_ID = "user-001";

export async function getConversations(): Promise<Conversation[]> {
  const res = await fetch(`${BASE_URL}/history?user_id=${USER_ID}`);
  if (!res.ok) throw new Error(`History failed: ${res.status}`);
  const data = await res.json();
  return data.conversations ?? [];
}

export async function getMessages(threadId: string) {
  const res = await fetch(`${BASE_URL}/history/${threadId}/messages`);
  if (!res.ok) throw new Error(`Messages failed: ${res.status}`);
  const data = await res.json();
  return data.messages ?? [];
}

export async function deleteConversation(threadId: string): Promise<void> {
  const res = await fetch(`${BASE_URL}/history/${threadId}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`Delete failed: ${res.status}`);
}

// ===== 文件上传 API =====
export interface UploadResult {
  filename: string;
  size: number;
}

export async function uploadFiles(
  files: File[],
  threadId?: string
): Promise<UploadResult[]> {
  const form = new FormData();
  form.append("user_id", USER_ID);
  if (threadId) form.append("thread_id", threadId);
  files.forEach((file) => form.append("files", file));

  const res = await fetch(`${BASE_URL}/uploads`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  const data = await res.json();
  return data.files ?? [];
}

export async function deleteUpload(filename: string): Promise<void> {
  const res = await fetch(
    `${BASE_URL}/uploads/${encodeURIComponent(filename)}?user_id=${USER_ID}`,
    { method: "DELETE" }
  );
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
}

// ===== MCP 管理 API =====
export interface McpServer {
  name: string;
  description: string;
  enabled: boolean;
  locked: boolean;
  tool_count: number;
}

export async function getMcpServers(): Promise<McpServer[]> {
  const res = await fetch(`${BASE_URL}/mcp/servers`);
  if (!res.ok) throw new Error(`MCP servers failed: ${res.status}`);
  const data = await res.json();
  return data.servers ?? [];
}

export async function toggleMcpServer(
  name: string,
  enabled: boolean
): Promise<string> {
  const res = await fetch(`${BASE_URL}/mcp/servers/${name}/toggle`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  const data = await res.json();
  return data.message ?? "已应用";
}

// ===== 记忆管理 API =====
export interface MemoryItem {
  id: string;
  type: string;
  key: string;
  subject: string;
  category: string;
  content: string;
  summary: string;
  tags: string[];
  source: Record<string, unknown>;
  confidence: number;
  pinned: boolean;
  evidence: string;
  valid_from: string;
  invalidated_at: string | null;
  created_at: string;
  updated_at: string;
  ttl_days: number | null;
  access_count: number;
  last_accessed_at: string;
}

export interface MemoryStats {
  by_type?: Record<string, number>;
  total?: number;
  pending_reviews?: number;
  journal_pending?: number;
  revision?: number;
}

export interface MemoryListResponse {
  items: MemoryItem[];
  stats: MemoryStats;
  total: number;
}

export interface MemoryReview {
  id: number;
  item_id: string;
  kind: string;
  payload: Record<string, unknown>;
  status: string;
  created_at: string;
  reviewed_at?: string | null;
  reviewer?: string | null;
}

export async function getMemory(params?: {
  type?: string;
  category?: string;
  includeInvalid?: boolean;
  limit?: number;
}): Promise<MemoryListResponse> {
  const search = new URLSearchParams({ user_id: USER_ID });
  if (params?.type) search.set("type", params.type);
  if (params?.category) search.set("category", params.category);
  if (params?.includeInvalid) search.set("include_invalid", "true");
  if (params?.limit) search.set("limit", String(params.limit));
  const res = await fetch(`${BASE_URL}/memory?${search}`);
  if (!res.ok) throw new Error(`Memory failed: ${res.status}`);
  return res.json();
}

export async function searchMemory(
  q: string,
  type?: string
): Promise<MemoryListResponse> {
  const search = new URLSearchParams({ user_id: USER_ID, q });
  if (type) search.set("type", type);
  const res = await fetch(`${BASE_URL}/memory/search?${search}`);
  if (!res.ok) throw new Error(`Memory search failed: ${res.status}`);
  return res.json();
}

export async function updateMemoryItem(
  id: string,
  fields: { content?: string; subject?: string; category?: string; pinned?: boolean }
): Promise<MemoryItem> {
  const res = await fetch(`${BASE_URL}/memory/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: USER_ID, ...fields }),
  });
  if (!res.ok) throw new Error(`Memory update failed: ${res.status}`);
  return res.json();
}

export async function deleteMemoryItem(id: string): Promise<void> {
  const res = await fetch(
    `${BASE_URL}/memory/${encodeURIComponent(id)}?user_id=${USER_ID}`,
    { method: "DELETE" }
  );
  if (!res.ok) throw new Error(`Memory delete failed: ${res.status}`);
}

export async function getMemoryReviews(): Promise<MemoryReview[]> {
  const res = await fetch(`${BASE_URL}/memory/review?user_id=${USER_ID}`);
  if (!res.ok) throw new Error(`Memory reviews failed: ${res.status}`);
  return res.json();
}

export async function decideMemoryReview(
  id: number,
  action: "approve" | "reject"
): Promise<void> {
  const res = await fetch(`${BASE_URL}/memory/review/${id}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: USER_ID, action }),
  });
  if (!res.ok) throw new Error(`Memory review failed: ${res.status}`);
}

export async function clearMemory(scope = "all"): Promise<void> {
  const res = await fetch(`${BASE_URL}/memory/clear`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: USER_ID, scope }),
  });
  if (!res.ok) throw new Error(`Memory clear failed: ${res.status}`);
}

export interface MemoryEvent {
  id: number;
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export async function getMemoryEvents(limit = 30): Promise<MemoryEvent[]> {
  const res = await fetch(
    `${BASE_URL}/memory/events?user_id=${USER_ID}&limit=${limit}`
  );
  if (!res.ok) throw new Error(`Memory events failed: ${res.status}`);
  return res.json();
}
