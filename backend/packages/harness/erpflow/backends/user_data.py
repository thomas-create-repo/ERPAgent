"""用户级运行时 user-data staging 路径与挂载。

RustFS 是唯一的持久化存储。本模块只管理容器生命周期内的临时目录：

- ``/tmp/erp-agent-runtime/users/<user>/user-data/{uploads,outputs}``
- 容器销毁/启动清理时上传 outputs 并删除目录
- workspace 仍在容器 tmpfs，不进宿主机

这里不依赖 Docker，网关上传接口、清理任务和沙箱创建都能复用。
"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

from ..config import (
    SANDBOX_DATA_ROOT,
    SANDBOX_OUTPUTS_DIR,
    SANDBOX_UPLOADS_DIR,
)
from ..log_utils import sandbox_logger

META_FILENAME = ".meta.json"


def user_data_dir_name(user_id: str) -> str:
    """把 user_id 稳定映射成安全的单段目录名。

    只做字符替换会有碰撞（``a/b`` 与 ``a_b``），因此附加 user_id 的短哈希，
    保证不同用户不会共享同一个宿主机目录。
    """
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in user_id)
    if not safe or safe in {".", ".."}:
        safe = "user"
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:8]
    return f"{safe}-{digest}"


def user_data_root(user_id: str) -> Path:
    """``{runtime_root}/users/{safe_id}/user-data``（临时 staging）。"""
    return SANDBOX_DATA_ROOT / "users" / user_data_dir_name(user_id) / "user-data"


def uploads_dir(user_id: str) -> Path:
    return user_data_root(user_id) / "uploads"


def outputs_dir(user_id: str) -> Path:
    return user_data_root(user_id) / "outputs"


def ensure_user_data_dirs(user_id: str) -> Path:
    """创建 uploads/outputs 并写入用户元数据，返回 user-data 根目录。"""
    root = user_data_root(user_id)
    (root / "uploads").mkdir(parents=True, exist_ok=True)
    (root / "outputs").mkdir(parents=True, exist_ok=True)
    meta = root / META_FILENAME
    if not meta.exists():
        meta.write_text(
            json.dumps(
                {
                    "user_id": user_id,
                    "created_at": datetime.now(UTC).isoformat(),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    return root


def user_data_mounts(user_id: str) -> dict[str, str]:
    """返回 ``host_path -> container_path`` 的 bind mount 映射。

    这里的目录是 **运行时 staging**，不是持久化存储。产物会在容器销毁前
    上传到 RustFS，随后整个目录被删除。
    """
    root = ensure_user_data_dirs(user_id)
    return {
        str(root / "uploads"): SANDBOX_UPLOADS_DIR,
        str(root / "outputs"): SANDBOX_OUTPUTS_DIR,
    }


def clear_user_data(user_id: str) -> None:
    """删除该用户的运行时 staging 目录（仅应在容器销毁后调用）。"""
    root = user_data_root(user_id)
    try:
        shutil.rmtree(root)
    except FileNotFoundError:
        pass
    except OSError as exc:
        sandbox_logger.warning(f"Failed to clear runtime user-data for {user_id}: {exc}")
        return
    # 同时移除空的 users/<user_key> 目录，避免长期堆积空目录。
    try:
        root.parent.rmdir()
    except OSError:
        pass


__all__ = [
    "META_FILENAME",
    "clear_user_data",
    "ensure_user_data_dirs",
    "outputs_dir",
    "uploads_dir",
    "user_data_dir_name",
    "user_data_mounts",
    "user_data_root",
]