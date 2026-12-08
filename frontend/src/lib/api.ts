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


// ===== 跨会话记忆 API =====
export interface MemoryFact {
  id: number;
  kind: "fact";
  subject: string;
  content: string;
  source: string;
  created_at: string;
}

export interface MemoryEpisode {
  id: number;
  kind: "episode";
  content: string;
  happened_at: string;
  created_at: string;
}

export type MemoryEntry = MemoryFact | MemoryEpisode;

export async function getMemory(
  kind: "fact" | "episode" = "fact",
  limit = 100
): Promise<MemoryEntry[]> {
  const res = await fetch(
    `${BASE_URL}/memory?user_id=${USER_ID}&kind=${kind}&limit=${limit}`
  );
  if (!res.ok) throw new Error(`Memory failed: ${res.status}`);
  return res.json();
}

export async function searchMemory(
  q: string,
  kind: "fact" | "episode" = "fact"
): Promise<MemoryEntry[]> {
  const params = new URLSearchParams({
    user_id: USER_ID,
    kind,
    q,
  });
  const res = await fetch(`${BASE_URL}/memory/search?${params}`);
  if (!res.ok) throw new Error(`Memory search failed: ${res.status}`);
  return res.json();
}

export async function getMemoryStats(): Promise<{
  facts: number;
  episodes: number;
  preferences: number;
  pending: number;
}> {
  const res = await fetch(`${BASE_URL}/memory/stats?user_id=${USER_ID}`);
  if (!res.ok) throw new Error(`Memory stats failed: ${res.status}`);
  return res.json();
}

export async function updateMemoryFact(
  id: number,
  body: { subject?: string; content?: string }
): Promise<MemoryFact> {
  const res = await fetch(`${BASE_URL}/memory/facts/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: USER_ID, ...body }),
  });
  if (!res.ok) throw new Error(`Memory update failed: ${res.status}`);
  return res.json();
}

export async function deleteMemoryFact(id: number): Promise<void> {
  const res = await fetch(
    `${BASE_URL}/memory/facts/${id}?user_id=${USER_ID}`,
    { method: "DELETE" }
  );
  if (!res.ok) throw new Error(`Memory delete failed: ${res.status}`);
}

export async function deleteMemoryEpisode(id: number): Promise<void> {
  const res = await fetch(
    `${BASE_URL}/memory/episodes/${id}?user_id=${USER_ID}`,
    { method: "DELETE" }
  );
  if (!res.ok) throw new Error(`Memory delete failed: ${res.status}`);
}

export interface MemoryPreference {
  id: number;
  scope: string;
  key: string;
  value: string;
  source: string;
  created_at: string;
  updated_at: string;
}

export async function getPreferences(
  scope?: string
): Promise<MemoryPreference[]> {
  const params = new URLSearchParams({ user_id: USER_ID });
  if (scope) params.set("scope", scope);
  const res = await fetch(`${BASE_URL}/memory/preferences?${params}`);
  if (!res.ok) throw new Error(`Preferences failed: ${res.status}`);
  return res.json();
}

export async function setPreference(body: {
  scope: string;
  key: string;
  value: string;
}): Promise<MemoryPreference> {
  const res = await fetch(`${BASE_URL}/memory/preferences`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: USER_ID, ...body }),
  });
  if (!res.ok) throw new Error(`Preference save failed: ${res.status}`);
  return res.json();
}

export async function updatePreference(
  id: number,
  body: { scope?: string; key?: string; value?: string }
): Promise<MemoryPreference> {
  const res = await fetch(`${BASE_URL}/memory/preferences/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ user_id: USER_ID, ...body }),
  });
  if (!res.ok) throw new Error(`Preference update failed: ${res.status}`);
  return res.json();
}

export async function deletePreference(id: number): Promise<void> {
  const res = await fetch(
    `${BASE_URL}/memory/preferences/${id}?user_id=${USER_ID}`,
    { method: "DELETE" }
  );
  if (!res.ok) throw new Error(`Preference delete failed: ${res.status}`);
}
