"""
FastAPI Gateway 装配入口

职责边界：
- 只做装配：lifespan、router 注册、静态下载路由、健康检查
- 不实现业务逻辑；业务编排在 ``app.services``，数据访问在 ``app.repositories``
- 不承载 Agent 生命周期：Agent 在 ``AGENT_BACKEND=local`` 时随建图懒加载到本进程；
  ``AGENT_BACKEND=server`` 时只活在 LangGraph Server 进程
- 运行：在 ``backend/`` 下 ``uv run python -m app.gateway.app``（监听 8000）
"""
import asyncio
from contextlib import asynccontextmanager
from mimetypes import guess_type
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse

from app.gateway.config import get_gateway_config
from app.gateway.routers.chat import router as chat_router
from app.gateway.routers.history import router as history_router
from app.gateway.routers.mcp import router as mcp_router
from app.gateway.routers.memory import router as memory_router
from app.gateway.routers.uploads import router as uploads_router
from app.repositories.postgres import close_postgres_pool
from erpflow.backends.artifact_service import (
    ArtifactNotFound,
    ArtifactRangeNotSatisfiable,
    ArtifactStoreUnavailable,
    artifact_service,
)
from erpflow.backends.artifact_store import artifact_store
from erpflow.config import DOWNLOAD_DIR
from erpflow.log_utils import web_logger
from erpflow.tools.path_safety import UnsafePathError, resolve_under


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理。"""
    config = get_gateway_config()
    web_logger.info(f"Starting ERP Agent Gateway on {config.host}:{config.port}")
    local_backend = config.agent_backend.strip().lower() != "server"
    if local_backend:
        # 进程内后端：checkpointer 在事件循环里创建，再交给建图线程复用。
        from erpflow.agent.graph_cache import set_checkpointer_factory
        from erpflow.checkpointer import make_inprocess_checkpointer

        saver = await make_inprocess_checkpointer()
        set_checkpointer_factory(lambda: saver)
        web_logger.info("Agent backend: local (in-process)")
    else:
        web_logger.info(f"Agent backend: server ({config.langgraph_url})")
    try:
        yield
    finally:
        web_logger.info("Shutting down ERP Agent Gateway...")
        await close_postgres_pool()
        if local_backend:
            from erpflow.checkpointer import close_inprocess_checkpointer
            from erpflow.store import close_store

            await close_inprocess_checkpointer()
            close_store()


def create_app() -> FastAPI:
    """创建并装配 FastAPI 应用。"""
    config = get_gateway_config()

    app = FastAPI(
        title="DeepAgent 智能采购助手",
        description="基于 Harness Engineering 架构的摩托车零部件采购智能助手 API",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 路由注册（每个模块只暴露一个 router）
    app.include_router(chat_router)      # /api/chat/*
    app.include_router(history_router)   # /api/history
    app.include_router(mcp_router)       # /api/mcp/*
    app.include_router(memory_router)    # /api/memory
    app.include_router(uploads_router)   # /api/uploads

    def _file_response(file_path, display_name: str, *, force_download: bool = False):
        """统一的文件响应：图片/PDF/文本默认 inline，其余 attachment。"""
        media_type = guess_type(display_name)[0] or "application/octet-stream"
        inline = (
            media_type.startswith("image/")
            or media_type == "application/pdf"
            or media_type.startswith("text/")
        )
        disposition = "attachment" if force_download or not inline else "inline"
        try:
            encoded_name = quote(display_name)
        except Exception:
            encoded_name = display_name
        headers = {
            "Content-Disposition": f"{disposition}; filename*=utf-8''{encoded_name}",
            "X-Content-Type-Options": "nosniff",
        }
        # HTML 即使 inline 也必须处于不透明源：直接打开 artifact URL 时
        # 不能让生成的脚本拿到本站 cookie/storage。前端 /view 的 iframe
        # 已有 sandbox，这里补一层顶层的 CSP sandbox。
        if media_type in {"text/html", "image/svg+xml"}:
            headers["Content-Security-Policy"] = "sandbox allow-scripts"
        return FileResponse(
            path=str(file_path),
            media_type=media_type,
            headers=headers,
        )

    @app.get("/api/artifacts")
    async def list_artifacts(
        user_id: str,
        thread_id: str | None = None,
        kind: str | None = None,
    ):
        """List the current user's RustFS artifacts."""
        if not artifact_service.enabled:
            return {"user_id": user_id, "artifacts": []}
        try:
            records = await asyncio.to_thread(
                artifact_service.list,
                user_id,
                kind=kind,
                thread_id=thread_id,
            )
        except ArtifactStoreUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"user_id": user_id, "artifacts": [record.as_dict() for record in records]}

    @app.get("/api/artifacts/{user_id}/{file_path:path}")
    async def artifact_file(
        request: Request,
        user_id: str,
        file_path: str,
        download: bool = False,
        v: str | None = None,
    ):
        """Serve an artifact from RustFS (Gateway proxy, no presigned URL).

        RustFS is private; the browser only sees the same-origin gateway URL.
        Range requests are forwarded so images/PDFs keep normal browser behavior.
        """
        if not artifact_service.enabled:
            # Local development/tests only. Production always uses RustFS.
            try:
                resolved = artifact_store.resolve(user_id, file_path)
            except UnsafePathError as exc:
                raise HTTPException(status_code=400, detail=f"文件路径非法: {exc}") from exc
            if not resolved.exists() or not resolved.is_file():
                raise HTTPException(status_code=404, detail="文件不存在")
            return _file_response(resolved, resolved.name, force_download=download)

        try:
            opened = await asyncio.to_thread(
                artifact_service.open,
                user_id,
                file_path,
                kind="output",
                version=v,
                range_header=request.headers.get("range"),
            )
        except ArtifactRangeNotSatisfiable as exc:
            raise HTTPException(status_code=416, detail="请求的字节范围不可满足") from exc
        except ArtifactNotFound as exc:
            raise HTTPException(status_code=404, detail="文件不存在") from exc
        except ArtifactStoreUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        record = opened.record
        media_type = record.content_type or "application/octet-stream"
        inline = (
            media_type.startswith("image/")
            or media_type == "application/pdf"
            or media_type.startswith("text/")
        )
        disposition = "attachment" if download or not inline else "inline"
        encoded_name = quote(record.filename)
        headers = {
            "Content-Disposition": f"{disposition}; filename*=utf-8''{encoded_name}",
            "X-Content-Type-Options": "nosniff",
            "Accept-Ranges": opened.accept_ranges or "bytes",
        }
        if opened.content_range:
            headers["Content-Range"] = opened.content_range
        if media_type in {"text/html", "image/svg+xml"}:
            headers["Content-Security-Policy"] = "sandbox allow-scripts"
        return StreamingResponse(
            opened.body,
            media_type=media_type,
            headers=headers,
            status_code=206 if opened.content_range else 200,
        )

    @app.get("/api/download/{user_key}/{filename}")
    async def download_file(user_key: str, filename: str, download: bool = False):
        """Legacy download route.

        New artifacts are served by ``/api/artifacts`` from RustFS. The local
        fallback stays only for tests/local development when RustFS is disabled.
        """
        if artifact_service.enabled:
            raise HTTPException(
                status_code=410,
                detail="旧下载路由已停用，请使用 /api/artifacts/{user_id}/{path}",
            )
        if (
            not user_key
            or user_key in {".", ".."}
            or Path(user_key).name != user_key
        ):
            raise HTTPException(status_code=400, detail="用户目录非法")
        try:
            file_path = resolve_under(DOWNLOAD_DIR / user_key, filename)
        except UnsafePathError as exc:
            raise HTTPException(status_code=400, detail=f"文件名非法: {exc}") from exc
        if not file_path.exists() or not file_path.is_file():
            raise HTTPException(status_code=404, detail=f"文件不存在: {filename}")
        return _file_response(file_path, filename, force_download=download)

    @app.get("/")
    async def root():
        return {"message": "DeepAgent 智能采购助手 API", "version": "1.0.0"}

    @app.get("/health")
    async def health():
        return {"status": "healthy", "service": "erp-agent-gateway"}

    return app


# uvicorn 入口：app.gateway.app:app
app = create_app()


if __name__ == "__main__":
    import uvicorn

    _config = get_gateway_config()
    uvicorn.run(app, host=_config.host, port=_config.port)
