"""产物路径工具（运行时 staging + 稳定 URL）。

沙箱把产物写到容器内 ``/mnt/user-data/outputs``，bind mount 到：

``/tmp/erp-agent-runtime/users/<user>/user-data/outputs``

这是短期 staging，不是持久化存储；真正的对象在 RustFS，由
:mod:`erpflow.backends.artifact_service` 管理。本模块只负责把“用户 +
输出目录相对路径”解析成安全的 staging 路径，并生成稳定的同源 URL。
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from urllib.parse import quote

from ..config import SANDBOX_OUTPUTS_DIR
from ..tools.path_safety import (
    UnsafePathError,
    resolve_relative_under,
    safe_relative_path,
)
from .user_data import outputs_dir


def output_relative_path(remote_path: str) -> str | None:
    """把沙箱内路径转成 outputs 下的相对路径。

    接受：

    - ``/mnt/user-data/outputs/report.html``
    - ``/mnt/user-data/outputs/charts/a.png``
    - ``report.html`` / ``charts/a.png``（相对 outputs）

    不接受 outputs 之外的路径，也不接受 ``..``、反斜杠等不安全输入。
    """
    if not isinstance(remote_path, str) or not remote_path or "\x00" in remote_path:
        return None
    if "\\" in remote_path:
        return None

    path = PurePosixPath(remote_path)
    outputs = PurePosixPath(SANDBOX_OUTPUTS_DIR)

    if path.is_absolute():
        try:
            relative = path.relative_to(outputs)
        except ValueError:
            return None
    else:
        relative = path

    if not relative.parts:
        return None
    try:
        return safe_relative_path(relative.as_posix())
    except UnsafePathError:
        return None


class ArtifactStore:
    """运行时 staging 路径解析；持久化由 RustFS artifact service 负责。"""

    def root_for(self, user_id: str) -> Path:
        return outputs_dir(user_id)

    def resolve(self, user_id: str, relative_path: str) -> Path:
        """解析到宿主机 outputs 内，越界/符号链接逃逸抛 UnsafePathError。"""
        return resolve_relative_under(self.root_for(user_id), relative_path)

    def url_for(self, user_id: str, relative_path: str) -> str:
        safe_path = safe_relative_path(relative_path)
        return (
            f"/api/artifacts/{quote(user_id, safe='')}/"
            f"{quote(safe_path, safe='/')}"
        )


artifact_store = ArtifactStore()

__all__ = ["ArtifactStore", "artifact_store", "output_relative_path"]
