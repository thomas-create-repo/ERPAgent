# ERP Agent 交接文档

本文覆盖当前前端聊天体验、后端 SSE 链路、阶段状态、产物下载与查看页，以及后续维护时最容易被踩到的边界。

> 当前版本已移除 LLM 结果审查（RubricMiddleware）。不再有 rubric、grader、revision、草稿、最终稿重写回路。

---

## 1. 项目结构

```
backend/
  app/
    gateway/                 FastAPI 网关：对话、历史、上传、MCP、文件服务
    services/
      chat_stream.py         SSE 生命周期、心跳、done、最终落库
      chat_turn.py           chunk → SSE 事件、展示消息持久化
      langgraph_adapter.py   LangGraph SDK StreamPart → 统一输入
      sse.py                 SSE 线格式与响应头
    repositories/            PostgreSQL 读写
  packages/harness/erpflow/
    agent/build.py           Agent / 中间件 / 工具装配
    middlewares/phase.py     planning / executing / result 阶段状态
    prompts/agent/main.toml 主 Agent 系统提示词

frontend/
  src/app/page.tsx           页面装配、历史缓存、线程切换
  src/app/view/page.tsx      报告查看页（/view?href=...）
  src/hooks/useChat.ts       对话状态机、parts / 工具 / 阶段
  src/hooks/useSSE.ts        SSE 解析结果按 rAF 批量派发
  src/components/chat/
    MessageBubble.tsx        答案区 / 内联工具卡片 / footer
    ProcessHeader.tsx        “正在思考 / 思考完成”状态摘要
    StreamingMarkdown.tsx    按 block memo 的流式 Markdown
    Markdown.tsx             Markdown 渲染、产物链接下载
    ArtifactPanel.tsx        产物预览 / 下载 / 新标签
  src/lib/artifact-links.ts  产物链接归一化、下载与 viewer 地址
```

---

## 2. 启动与验证

```bash
# 依赖
docker compose up -d postgres qdrant rustfs
cd backend && uv run langgraph dev --no-browser --no-reload   # :2024
cd backend && uv run python -m app.gateway.app                # :8000
cd frontend && npm install && npm run dev                     # :3000

# 测试
cd backend && uv run pytest -q
cd backend && uv run ruff check app tests
cd frontend && npx tsc --noEmit
cd frontend && npm run build
```

网关文件服务：

- `/api/artifacts/{user_id}/{path}`：从 RustFS 代理读取用户产物（支持 Range）
- `/api/artifacts?user_id=&thread_id=&kind=`：artifact 列表
- `/api/download/{user_key}/{filename}`：旧路由；RustFS 开启时返回 410
- 默认文本/图片/PDF 为 `inline`；`?download=1` 时强制 `attachment`

---

## 3. 后端 SSE 链路

### 3.1 入口

`app/gateway/routers/chat.py`

- `POST /api/chat/stream` → `stream_chat_response`
- `POST /api/chat/{thread_id}/resume` → resume
- `GET /api/chat/{thread_id}/state` → 是否处于中断

`app/services/chat_stream.py`

1. `_prepare_turn` 读取/写入用户消息
2. `client.runs.stream` 消费 LangGraph Server 流
3. `_adapt_server_stream` 抹平 SDK StreamPart 差异
4. `_stream_turn` 调用 `ChatTurn` 产生事件
5. `_with_heartbeat` 在 10 秒无事件时写 `: keepalive`
6. 正常结束时先发 `done`，再执行 `finish_completed` 最终落库
7. `finally` 调用 `_final_persist` 兜底

### 3.2 事件契约

```text
thinking       {"status":"start"|"end"}
reasoning      {"content": "...", "source": "main"|"analyst"|"order"}
token          {"content": "...", "source": ...}
tool_start     {"name": "...", "id": "..."}
tool_args      {"args": "..."}
tool_result    {"name": "...", "id": "...", "content": "..."}
tool_end       {"id": "..."}
phase          {"phase": "...", "label": "..."}
todo_update    {"todos": ...}
interrupt      { ...HITL 载荷 }
done           {"thread_id": "...", "interrupted": bool}
error          {"message": "..."}
```

前端消费：`thinking / reasoning / token / tool_* / phase / todo_update / interrupt / done / error`。

### 3.3 `ChatTurn` 的展示消息

`backend/app/services/chat_turn.py`

每条 assistant 展示消息包含：

```json
{
  "role": "assistant",
  "content": "聚合后的正文",
  "toolCalls": [...],
  "parts": [
    { "type": "text", "text": "..." },
    { "type": "tool", "call": { ... } }
  ],
  "startedAt": 1760000000000,
  "endedAt": 1760000012345
}
```

- `parts`：保留正文/工具的真实顺序。
- `content / toolCalls`：兼容旧消息和产物提取。
- 新消息不再写 `finalStartIndex / firstRevisionIndex`。
- 旧历史里如果还有这两个字段，前端只把 `finalStartIndex` 当作“终稿起点”兼容读取，不再展示草稿。

### 3.4 持久化

- `maybe_persist` 只做节流判断，后台任务写入，不阻塞 token 循环。
- `flush_persist` 在完成/中断/断流时等待在途写入并保存最终快照。
- 最终快照会带 `endedAt`；流式中间快照 `endedAt = null`。

---

## 4. 阶段与工具额度

### 4.1 阶段状态

`backend/packages/harness/erpflow/middlewares/phase.py`

- `before_agent`：`planning`
- `after_model`：有工具调用时 `executing`，并把 todos 同步为 `plan`
- `after_agent`：`result`

这里只维护阶段和计划，不做任何结果审查，也不会触发模型重写。

### 4.2 工具额度

`ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS)` 仍然保留：

- 工具调用超过上限后，后续工具被拦截；
- 可能返回 `Tool call limit exceeded`；
- 前端把停在 running 的工具收口为 error，避免一直转圈。

### 4.3 硬校验

以下保护不依赖 LLM 审查，继续保留：

- 工具错误处理
- 订单字段校验 / 缺失字段中断
- 人工审批（HITL）
- 产物链接校验
- 沙箱熔断与健康检查

---

## 5. 前端对话与渲染

### 5.1 `useChat`

职责：

- 维护 `messages / streaming / activityLabel / lastEventAt / phase / finalizedAt`
- 维护本轮 ref：
  - `assistantMsgRef`
  - `toolCallsRef`
  - `partsRef`
  - `turnStartedAtRef`
- 不再处理 `revision` / `finalStartIndex` / `firstRevisionIndex`。
- `done / error / onError / onComplete` 会给最后一条 assistant 消息补 `endedAt`。

### 5.2 `useSSE`

- `SSEParser` 解析 `event: / data:`
- 解析结果先入队，按 `requestAnimationFrame` 批量派发
- 流结束/错误前先同步 flush，再 `onComplete / onError`
- 心跳注释行会被解析器忽略

### 5.3 答案区

`MessageBubble.tsx`：

- `parts` 中的 **text** → 答案区；
- 所有 **tool** → 按 part 顺序内联在对话中，可展开参数/结果 JSON；
- 新消息没有终稿分界字段，答案就是全部正文；
- 旧消息若带 `finalStartIndex`，只读取该下标之后的 text，避免把历史修订稿重新显示出来；
- `ProcessHeader`：正文上方一行“正在思考 / 思考完成”、耗时和步骤数；
- 工具卡片默认折叠，点击只展开该工具的参数/结果，不进入右侧面板。

### 5.4 不再有草稿

- 没有 `revision` 事件
- 没有“稳定草稿”
- 没有“审查中，完成后自动更新”
- 没有“审查后未生成终稿”
- 没有执行详情里的“过程正文 / 草稿”

### 5.5 流式 Markdown

`StreamingMarkdown.tsx`：

- 按顶层 block 切分；
- 稳定 block 用 `memo`，只重解析最后一段；
- 围栏代码、列表、表格尽量不拆断；
- `Markdown.tsx` 负责最终渲染和链接行为。

### 5.6 产物下载与查看页

`frontend/src/lib/artifact-links.ts`

- 只接受 `/api/download/` 与 `/api/artifacts/` 前缀；
- 外部 host 会被收敛为同源相对路径，避免任意跳转；
- `withDownloadFlag` 补 `?download=1`；
- `viewerHref` 生成 `/view?href=...`。

`Markdown.tsx`

- 产物链接默认下载：`?download=1` + `download` 属性；
- 不把 `.md` 链接拦截成预览弹窗；
- 外部普通链接仍然新标签打开；
- 图片仍以内嵌图片展示，点击打开原图。

`ArtifactPanel.tsx`

- `预览`：弹窗内渲染；
- `下载`：`?download=1`；
- `新标签` / `新标签打开`：
  - 文本类 → `/view` 渲染页；
  - PDF/图片/其它 → 原始地址；
  - HTML → 不在同源新标签执行，只走 sandbox iframe 预览。

`app/view/page.tsx`

- 从 `?href=` 读取同源产物路径；
- Markdown 渲染为阅读页；
- JSON 美化、文本 `<pre>`、HTML sandbox iframe、PDF iframe、图片 `<img>`；
- 顶部提供“下载”。

---

## 6. 关键设计取舍

1. **不把原始 CoT 放进正文**
   - `reasoning_content` 发 `reasoning` 事件，当前只驱动活动状态；
   - 不展示、不落库。

2. **工具明细留在对话里**
   - 答案区只承载正文；
   - 工具卡片按真实调用顺序内联展示，展开后查看参数/结果；
   - 好处是证据和答案在同一阅读流里，不需要跳到侧边栏。

3. **移除 LLM 结果审查**
   - 不再有“生成 → grader 检查 → 重写 → 再检查”；
   - 用户只会看到一次连续输出；
   - 质量依赖提示词、工具证据和硬校验，而不是事后 LLM 批改。

4. **下载与预览分离**
   - 链接 = 下载；
   - 预览 = `/view` 或产物区预览弹窗；
   - HTML 不在同源新标签直接执行。

---

## 7. 已知限制与后续可做项

- **没有 LLM 结果审查**：模型可能偶尔多给建议、漏字段；需要靠提示词、工具错误处理、订单字段校验和 HITL 兜底。
- **旧历史消息**：可能仍有 `finalStartIndex` 或旧修订文本。前端只做最小兼容，不主动迁移旧数据。
- **原始 CoT**：默认不展示。如需展示，需要单独设计折叠区和脱敏/留存策略。
- **后台线程并发**：`partsRef / toolCallsRef` 仍是全局 ref；切换会话时已有既有设计，后续可改为按 thread 隔离。
- **HTML 新标签**：出于安全考虑不直接打开；如需要，应继续走 sandbox viewer。
- **报告导出格式**：目前报告多为 `.md`，通过 `/view` 渲染；如果希望浏览器原生打开，可以让工具直接生成 `.html`。
- **移动端**：本项目只做 Web 页面，没有独立移动客户端；窄窗口按普通响应式处理。

---

## 8. 常见排查

### 流式卡住

1. 看后端是否每 10 秒有 `: keepalive`；
2. 看 `done` 是否已经发出，前端是否仍在等后续写库；
3. 看工具是否停在 `running`，前端断流会把它们收口为 `error`。

### 输出重复 / 中途重写

当前版本不应再出现。若出现，检查：

1. 是否误把 `SafeRubricMiddleware` / `ReviewExecutionGate` 重新加回 `build.py`；
2. 是否有其他中间件调用 `jump_to="model"`；
3. 是否加载了旧版 LangGraph checkpoint。

### 下载变成显示正文

1. 确认 `MarkdownLink` 已走 `?download=1`；
2. 确认网关返回 `Content-Disposition: attachment`；
3. 确认没有旧的预览拦截逻辑。

### 新标签空白

1. 确认打开的是 `/view?href=...` 而不是原始 `.md`；
2. 确认 `href` 在同一前缀下；
3. 检查 viewer 的 fetch 是否 200。

---

## 9. 修改入口速查

| 想改什么 | 改哪里 |
|---|---|
| SSE 事件 | `backend/app/services/chat_turn.py` |
| 流生命周期 / 心跳 | `backend/app/services/chat_stream.py` |
| 阶段状态 | `packages/harness/erpflow/middlewares/phase.py` |
| 系统提示词 | `packages/harness/erpflow/prompts/agent/main.toml` |
| 消息状态 | `frontend/src/hooks/useChat.ts` |
| 答案区 / 内联工具卡片 | `frontend/src/components/chat/MessageBubble.tsx` |
| 执行状态摘要 | `frontend/src/components/chat/ProcessHeader.tsx` |
| 单个工具卡片 | `frontend/src/components/chat/ToolCallDisplay.tsx` |
| 流式 Markdown | `frontend/src/components/chat/StreamingMarkdown.tsx` |
| 下载/链接规则 | `frontend/src/lib/artifact-links.ts` |
| 报告查看页 | `frontend/src/app/view/page.tsx` |
| 产物面板 | `frontend/src/components/chat/ArtifactPanel.tsx` |
