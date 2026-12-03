"""沙箱映射持久化：PostgreSQL ``agent_state.sandbox_cache``（user_id → container）。

服务重启后靠这张表恢复用户容器，避免把已认领容器当孤儿删掉。
持久化失败只降级（打 warning），绝不影响主流程：沙箱缓存丢了顶多重建容器。

每次操作独立开关连接：这些调用都在锁外、低频（认领/恢复/回收），
共享长连接反而要在进程关停时处理更多生命周期问题。
"""

from __future__ import annotations

import threading
from datetime import datetime

from ..config import (
    AGENT_DB_CONNECT_TIMEOUT_SECONDS,
    AGENT_DB_SCHEMA,
    AGENT_DB_URL,
)
from ..log_utils import sandbox_logger
from ..state_db import (
    ensure_state_schema,
    to_libpq_conninfo,
    validate_schema,
)

TABLE_NAME = "sandbox_cache"


def _timestamp(value):
    """ISO 字符串 → 带时区 datetime。

    ``SandboxEntry.to_dict()`` 产出的时间没有时区（本地时间）。直接交给
    timestamptz 会被按数据库会话时区解释，导致 last_active_at 偏移。
    这里先按本机时区补上 tzinfo。
    """
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return value
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return parsed
    return value


class SandboxCacheUnavailable(RuntimeError):
    """Postgres 暂时不可用；调用方必须与“确实没有缓存”区分开。"""


class SandboxCache:
    """``sandbox_cache`` 表的读写封装。"""

    def __init__(
        self,
        url: str | None = None,
        schema: str | None = None,
        timeout_ms: int | None = None,
    ):
        self._conninfo = to_libpq_conninfo(url or AGENT_DB_URL)
        self._schema = validate_schema(schema or AGENT_DB_SCHEMA)
        self._timeout_seconds = max(
            1,
            int(timeout_ms // 1000) if timeout_ms is not None else AGENT_DB_CONNECT_TIMEOUT_SECONDS,
        )
        self._schema_ready = False
        self._schema_lock = threading.Lock()

    @property
    def _table(self) -> str:
        return f"{self._schema}.{TABLE_NAME}"

    def _ensure_schema(self, conn) -> None:
        """保证 schema / 表存在；失败时保持未就绪，下次操作重试。"""
        if self._schema_ready:
            return
        with self._schema_lock:
            if self._schema_ready:
                return
            ensure_state_schema(conn, self._schema)
            self._schema_ready = True

    def _connect(self):
        """返回一个 autocommit 的 psycopg 连接；调用方用 with 关闭。"""
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(
            self._conninfo,
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=self._timeout_seconds,
        )

    def persist(self, payload: dict) -> bool:
        """按 user_id upsert 一条映射；成功返回 True。"""
        user_id = payload.get("user_id")
        if not user_id:
            return False
        try:
            with self._connect() as conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        INSERT INTO {self._table} (
                            user_id, container_name, container_id, state,
                            created_at, claimed_at, last_active_at,
                            active_runs, lease_last_updated, updated_at
                        ) VALUES (
                            %s, %s, %s, %s,
                            %s, %s, %s,
                            %s, %s, now()
                        )
                        ON CONFLICT (user_id) DO UPDATE SET
                            container_name = EXCLUDED.container_name,
                            container_id = EXCLUDED.container_id,
                            state = EXCLUDED.state,
                            created_at = EXCLUDED.created_at,
                            claimed_at = EXCLUDED.claimed_at,
                            last_active_at = EXCLUDED.last_active_at,
                            active_runs = EXCLUDED.active_runs,
                            lease_last_updated = EXCLUDED.lease_last_updated,
                            updated_at = now()
                        """,
                        (
                            user_id,
                            payload.get("container_name") or "",
                            payload.get("container_id"),
                            payload.get("state") or "cached",
                            _timestamp(payload.get("created_at")),
                            _timestamp(payload.get("claimed_at")),
                            _timestamp(payload.get("last_active_at")),
                            int(payload.get("active_runs") or 0),
                            _timestamp(payload.get("lease_last_updated")),
                        ),
                    )
            sandbox_logger.debug(f"Persisted sandbox cache for {user_id}")
            return True
        except Exception as exc:
            sandbox_logger.warning(f"Failed to persist sandbox cache: {exc}")
            return False

    def find_strict(self, user_id: str) -> dict | None:
        """查询用户映射；Postgres 异常时抛 SandboxCacheUnavailable。

        与 ``find`` 不同，调用方不会把它误当成“没有缓存”而创建第二个容器。
        """
        try:
            with self._connect() as conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"SELECT * FROM {self._table} WHERE user_id = %s",
                        (user_id,),
                    )
                    return cur.fetchone()
        except Exception as exc:
            sandbox_logger.warning(f"Failed to read sandbox cache: {exc}")
            raise SandboxCacheUnavailable(str(exc)) from exc

    def find(self, user_id: str) -> dict | None:
        """兼容接口：读不到或 Postgres 不可用时返回 None。"""
        try:
            return self.find_strict(user_id)
        except SandboxCacheUnavailable:
            return None

    def delete(self, user_id: str) -> None:
        """删除一条失效映射。"""
        try:
            with self._connect() as conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"DELETE FROM {self._table} WHERE user_id = %s",
                        (user_id,),
                    )
        except Exception as exc:
            sandbox_logger.warning(f"Failed to cleanup sandbox cache: {exc}")

    def touch(self, user_id: str, container_name: str) -> None:
        """跨进程记录容器最近使用时间，供 cached 容器回收判断。"""
        try:
            with self._connect() as conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        UPDATE {self._table}
                           SET last_active_at = now(), updated_at = now()
                         WHERE user_id = %s AND container_name = %s
                        """,
                        (user_id, container_name),
                    )
        except Exception as exc:
            sandbox_logger.warning(f"Failed to touch sandbox cache: {exc}")

    def list_all(self) -> list[dict] | None:
        """读取全部缓存；Postgres 异常返回 None（清理方必须放弃）。"""
        try:
            with self._connect() as conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute(f"SELECT * FROM {self._table}")
                    return list(cur.fetchall())
        except Exception as exc:
            sandbox_logger.warning(f"Skip cached container cleanup, cache unreadable: {exc}")
            return None

    def delete_if_current(self, user_id: str, container_name: str) -> None:
        """只删除仍指向旧容器的映射，避免清掉并发创建的新容器缓存。"""
        try:
            with self._connect() as conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        DELETE FROM {self._table}
                         WHERE user_id = %s AND container_name = %s
                        """,
                        (user_id, container_name),
                    )
        except Exception as exc:
            sandbox_logger.warning(f"Failed to cleanup sandbox cache: {exc}")

    def protected_container_names(self) -> set[str] | None:
        """所有已登记容器名。

        返回 None 表示缓存读不到 —— 调用方必须放弃清理，
        宁可留几个空闲容器，也不能误删用户数据所在的容器。
        """
        try:
            with self._connect() as conn:
                self._ensure_schema(conn)
                with conn.cursor() as cur:
                    cur.execute(f"SELECT container_name FROM {self._table} WHERE container_name IS NOT NULL")
                    return {str(row["container_name"]) for row in cur.fetchall() if row.get("container_name")}
        except Exception as exc:
            sandbox_logger.warning(f"Skip stale warm cleanup, cache unreadable: {exc}")
            return None


sandbox_cache = SandboxCache()
