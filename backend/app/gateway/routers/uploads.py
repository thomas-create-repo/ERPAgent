"""用户上传路由：写入宿主机 user-data/uploads。

当前网关没有独立鉴权层，``user_id`` 与聊天接口一样由请求携带；生产接入登录后
必须改为从服务端 session 推导，不能信任客户端传入的 user_id。

上传文件平铺在 ``{data_root}/users/{user_id}/user-data/uploads``，沙箱启动时
通过 bind mount 看到 ``/mnt/user-data/uploads``。
"""
from __future__ import annotations

import asyncio
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from erpflow.backends.artifact_service import (
    UPLOAD_KIND,
    ArtifactStoreUnavailable,
    artifact_service,
)
from erpflow.backends.user_data import ensure_user_data_dirs, uploads_dir
from erpflow.config import SANDBOX_MAX_UPLOAD_MB, SANDBOX_MAX_USER_UPLOAD_MB
from erpflow.log_utils import web_logger
from erpflow.tools.path_safety import UnsafePathError, resolve_under, safe_filename

router = APIRouter(prefix="/api/uploads", tags=["uploads"])

MAX_UPLOAD_BYTES = SANDBOX_MAX_UPLOAD_MB * 1024 * 1024
MAX_USER_UPLOAD_BYTES = SANDBOX_MAX_USER_UPLOAD_MB * 1024 * 1024
_CHUNK_SIZE = 1024 * 1024

# 配额检查和最终 rename 必须在同一用户锁内完成，否则两个并发上传会同时
# 读到旧 usage，双双通过上限检查。
#
# asyncio.Lock 会绑定到首次使用的 event loop；TestClient 可能为每组请求创建
# 不同的 loop，复用同一个 Lock 会卡死。因此 key 带上 loop identity。
_user_locks: dict[tuple[int, str], asyncio.Lock] = {}
_user_locks_guard = threading.Lock()


def _lock_for(user_id: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    key = (id(loop), user_id)
    with _user_locks_guard:
        return _user_locks.setdefault(key, asyncio.Lock())


def _unique_target(base: Path, filename: str) -> Path:
    """避免同名覆盖；文件名已通过 safe_filename 校验。"""
    name = safe_filename(filename)
    # .part 是服务端临时文件后缀；用户不能把它当最终文件名，否则
    # _current_usage/list_uploads 都会忽略它，从而绕过配额和列表。
    if name.lower().endswith(".part"):
        raise UnsafePathError("文件名不能以 .part 结尾")
    target = base / name
    if not target.exists():
        return target
    stem = target.stem or target.name
    suffix = target.suffix
    return base / f"{stem}-{uuid.uuid4().hex[:8]}{suffix}"


def _file_info(path: Path) -> dict:
    stat = path.stat()
    return {
        "filename": path.name,
        "size": stat.st_size,
        "modified_at": stat.st_mtime,
    }


def _current_usage(base: Path) -> int:
    """当前用户 uploads 目录已占用字节数（忽略 .part）。"""
    return sum(
        p.stat().st_size
        for p in base.iterdir()
        if p.is_file() and not p.name.endswith(".part")
    )


async def _save_upload(upload: UploadFile, target: Path, usage_start: int = 0) -> int:
    """流式写入并限制单文件/用户总大小；先写 .part 再原子替换。"""
    size = 0
    tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        with tmp.open("wb") as fh:
            while chunk := await upload.read(_CHUNK_SIZE):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"文件超过上限 {SANDBOX_MAX_UPLOAD_MB} MB: {target.name}",
                    )
                if (
                    MAX_USER_UPLOAD_BYTES > 0
                    and usage_start + size > MAX_USER_UPLOAD_BYTES
                ):
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"用户上传空间超过上限 {SANDBOX_MAX_USER_UPLOAD_MB} MB: "
                            f"{target.name}"
                        ),
                    )
                fh.write(chunk)
        if size == 0:
            raise HTTPException(status_code=400, detail=f"文件为空: {target.name}")
        tmp.replace(target)
        return size
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()


@router.post("")
async def upload_files(
    user_id: str = Form(...),
    thread_id: str = Form(""),
    files: list[UploadFile] = File(...),
):
    """上传文件：生产环境直接写 RustFS，本地目录只做当前沙箱的 staging。"""
    user_id = (user_id or "").strip()
    if not user_id:
        raise HTTPException(status_code=400, detail="user_id 不能为空")

    lock = _lock_for(user_id)
    async with lock:
        ensure_user_data_dirs(user_id)
        base = uploads_dir(user_id)
        base.mkdir(parents=True, exist_ok=True)

        saved = []
        if artifact_service.enabled:
            try:
                usage = await asyncio.to_thread(artifact_service.upload_usage, user_id)
            except ArtifactStoreUnavailable as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            remote_names = {
                record.relative_path
                for record in await asyncio.to_thread(
                    artifact_service.list, user_id, kind=UPLOAD_KIND
                )
            }
        else:
            usage = _current_usage(base)
            remote_names = set()

        for upload in files:
            try:
                original = safe_filename(upload.filename or "")
                if artifact_service.enabled:
                    target_name = original
                    if target_name in remote_names:
                        stem = Path(original).stem or original
                        suffix = Path(original).suffix
                        target_name = f"{stem}-{uuid.uuid4().hex[:8]}{suffix}"
                    target = resolve_under(base, target_name)
                else:
                    target = _unique_target(base, original)
                size = await _save_upload(upload, target, usage_start=usage)
            except UnsafePathError as exc:
                raise HTTPException(status_code=400, detail=f"文件名非法: {exc}") from exc

            if artifact_service.enabled:
                try:
                    record = await asyncio.to_thread(
                        artifact_service.put_file,
                        user_id,
                        target.name,
                        target,
                        kind=UPLOAD_KIND,
                        thread_id=thread_id.strip() or None,
                    )
                except Exception as exc:
                    target.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=503,
                        detail=f"上传到 RustFS 失败: {exc}",
                    ) from exc
                remote_names.add(record.relative_path)
                saved.append({"filename": record.filename, "size": record.size})
            else:
                saved.append({"filename": target.name, "size": size})
            usage += size

    web_logger.info(f"Uploaded {len(saved)} file(s) for user {user_id}")
    return {"user_id": user_id, "files": saved}


@router.get("")
async def list_uploads(user_id: str, thread_id: str | None = None):
    """列出当前用户的上传文件（RustFS 元数据）。"""
    if artifact_service.enabled:
        try:
            records = await asyncio.to_thread(
                artifact_service.list,
                user_id,
                kind=UPLOAD_KIND,
                thread_id=thread_id,
            )
        except ArtifactStoreUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {
            "user_id": user_id,
            "files": [
                {
                    "filename": record.filename,
                    "size": record.size,
                    "modified_at": record.updated_at.timestamp()
                    if record.updated_at
                    else 0,
                    "thread_id": record.thread_id,
                }
                for record in records
            ],
        }

    ensure_user_data_dirs(user_id)
    base = uploads_dir(user_id)
    base.mkdir(parents=True, exist_ok=True)
    files = sorted(
        (
            _file_info(p)
            for p in base.iterdir()
            if p.is_file() and not p.name.endswith(".part")
        ),
        key=lambda item: item["filename"],
    )
    return {"user_id": user_id, "files": files}


@router.delete("/{filename}")
async def delete_upload(filename: str, user_id: str):
    """删除一个上传文件（RustFS 对象 + 元数据 + staging 副本）。"""
    ensure_user_data_dirs(user_id)
    base = uploads_dir(user_id)
    try:
        target = resolve_under(base, filename)
    except UnsafePathError as exc:
        raise HTTPException(status_code=400, detail=f"文件名非法: {exc}") from exc

    if artifact_service.enabled:
        try:
            deleted = await asyncio.to_thread(
                artifact_service.delete,
                user_id,
                filename,
                kind=UPLOAD_KIND,
            )
        except ArtifactStoreUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if deleted == 0:
            raise HTTPException(status_code=404, detail=f"文件不存在: {filename}")
        target.unlink(missing_ok=True)
    else:
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"文件不存在: {filename}")
        target.unlink()

    web_logger.info(f"Deleted upload {filename} for user {user_id}")
    return {"user_id": user_id, "deleted": filename}
