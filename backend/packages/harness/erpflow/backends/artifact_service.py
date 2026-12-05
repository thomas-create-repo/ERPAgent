"""RustFS/S3-backed artifact service.

RustFS is the only durable store for generated outputs and uploaded files.
The local ``user-data`` directory is a short-lived staging area for the
sandbox bind mount; files are uploaded and then removed.

The service is deliberately synchronous: boto3 is synchronous and the tools
that generate artifacts are synchronous too. Gateway routes call it through
``asyncio.to_thread`` so the event loop is not blocked.
"""
from __future__ import annotations

import hashlib
import mimetypes
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..config import (
    AGENT_DB_CONNECT_TIMEOUT_SECONDS,
    AGENT_DB_SCHEMA,
    AGENT_DB_URL,
    RUSTFS_ACCESS_KEY,
    RUSTFS_BUCKET,
    RUSTFS_CONNECT_TIMEOUT_SECONDS,
    RUSTFS_ENABLED,
    RUSTFS_ENDPOINT,
    RUSTFS_MAX_POOL_CONNECTIONS,
    RUSTFS_PREFIX,
    RUSTFS_READ_TIMEOUT_SECONDS,
    RUSTFS_REGION,
    RUSTFS_SECRET_KEY,
)
from ..log_utils import agent_logger
from ..state_db import (
    ensure_state_schema,
    search_path_options,
    to_libpq_conninfo,
)
from ..tools.path_safety import (
    UnsafePathError,
    safe_relative_path,
)
from .user_data import outputs_dir, uploads_dir, user_data_dir_name

OUTPUT_KIND = "output"
UPLOAD_KIND = "upload"
_KIND_DIRS = {OUTPUT_KIND: "outputs", UPLOAD_KIND: "uploads"}


class ArtifactStoreUnavailable(RuntimeError):
    """RustFS/S3 is not configured or cannot be reached."""


class ArtifactNotFound(LookupError):
    """No artifact matches the user/path/version."""


class ArtifactRangeNotSatisfiable(LookupError):
    """The requested byte range cannot be served."""


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: str
    user_id: str
    kind: str
    relative_path: str
    object_key: str
    filename: str
    content_type: str
    size: int
    sha256: str
    thread_id: str | None
    status: str
    created_at: datetime | None
    updated_at: datetime | None

    @property
    def url(self) -> str:
        from .artifact_store import artifact_store

        return artifact_store.url_for(self.user_id, self.relative_path)

    def as_dict(self) -> dict[str, Any]:
        return {
            "artifact_id": self.artifact_id,
            "user_id": self.user_id,
            "kind": self.kind,
            "relative_path": self.relative_path,
            "filename": self.filename,
            "content_type": self.content_type,
            "size": self.size,
            "sha256": self.sha256,
            "thread_id": self.thread_id,
            "status": self.status,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "url": self.url,
        }


@dataclass
class OpenedArtifact:
    body: Any
    record: ArtifactRecord
    content_range: str | None = None
    accept_ranges: str = "bytes"


class S3Store:
    """Small boto3 wrapper configured for RustFS path-style S3."""

    def __init__(
        self,
        *,
        endpoint: str = RUSTFS_ENDPOINT,
        access_key: str = RUSTFS_ACCESS_KEY,
        secret_key: str = RUSTFS_SECRET_KEY,
        bucket: str = RUSTFS_BUCKET,
        region: str = RUSTFS_REGION,
        connect_timeout: int = RUSTFS_CONNECT_TIMEOUT_SECONDS,
        read_timeout: int = RUSTFS_READ_TIMEOUT_SECONDS,
        max_pool_connections: int = RUSTFS_MAX_POOL_CONNECTIONS,
        enabled: bool = RUSTFS_ENABLED,
    ) -> None:
        self.endpoint = endpoint
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.region = region
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.max_pool_connections = max_pool_connections
        self.enabled = bool(enabled and endpoint)
        self._client = None
        self._bucket_ready = False
        # RLock: ensure_bucket() may create the client while holding the lock.
        self._lock = threading.RLock()

    def client(self):
        if not self.enabled:
            raise ArtifactStoreUnavailable("RustFS is disabled (RUSTFS_ENABLED=false)")
        if not self.access_key or not self.secret_key:
            raise ArtifactStoreUnavailable(
                "RUSTFS_ACCESS_KEY / RUSTFS_SECRET_KEY are required"
            )
        if self._client is None:
            with self._lock:
                if self._client is None:
                    try:
                        import boto3
                        from botocore.config import Config
                    except ImportError as exc:  # pragma: no cover - dependency error
                        raise ArtifactStoreUnavailable(
                            "boto3 is required for RustFS artifact storage"
                        ) from exc
                    self._client = boto3.client(
                        "s3",
                        endpoint_url=self.endpoint,
                        aws_access_key_id=self.access_key or None,
                        aws_secret_access_key=self.secret_key or None,
                        region_name=self.region,
                        config=Config(
                            signature_version="s3v4",
                            s3={"addressing_style": "path"},
                            connect_timeout=self.connect_timeout,
                            read_timeout=self.read_timeout,
                            max_pool_connections=self.max_pool_connections,
                            retries={"max_attempts": 3, "mode": "standard"},
                        ),
                    )
        return self._client

    def ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        with self._lock:
            if self._bucket_ready:
                return
            client = self.client()
            try:
                client.head_bucket(Bucket=self.bucket)
            except Exception as exc:
                code = _error_code(exc)
                if code not in {"404", "NoSuchBucket", "NotFound"}:
                    raise ArtifactStoreUnavailable(
                        f"cannot access RustFS bucket {self.bucket!r}: {exc}"
                    ) from exc
                try:
                    client.create_bucket(Bucket=self.bucket)
                except Exception as create_exc:
                    raise ArtifactStoreUnavailable(
                        f"cannot create RustFS bucket {self.bucket!r}: {create_exc}"
                    ) from create_exc
            self._bucket_ready = True

    def put_file(
        self,
        local_path: Path,
        key: str,
        *,
        content_type: str,
        metadata: dict[str, str],
    ) -> None:
        self.ensure_bucket()
        self.client().upload_file(
            str(local_path),
            self.bucket,
            key,
            ExtraArgs={
                "ContentType": content_type,
                "Metadata": _ascii_metadata(metadata),
            },
        )

    def put_bytes(
        self,
        data: bytes,
        key: str,
        *,
        content_type: str,
        metadata: dict[str, str],
    ) -> None:
        self.ensure_bucket()
        self.client().put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata=_ascii_metadata(metadata),
        )

    def get_object(self, key: str, *, range_header: str | None = None):
        self.ensure_bucket()
        kwargs: dict[str, Any] = {"Bucket": self.bucket, "Key": key}
        if range_header:
            kwargs["Range"] = range_header
        return self.client().get_object(**kwargs)

    def delete_object(self, key: str) -> None:
        self.ensure_bucket()
        self.client().delete_object(Bucket=self.bucket, Key=key)

    def download_file(self, key: str, destination: Path) -> None:
        self.ensure_bucket()
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.client().download_file(self.bucket, key, str(destination))

    def list_keys(self, prefix: str) -> Iterator[str]:
        self.ensure_bucket()
        paginator = self.client().get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []) or []:
                key = item.get("Key")
                if key:
                    yield key


def _ascii_metadata(metadata: dict[str, str]) -> dict[str, str]:
    """S3 user metadata must be ASCII; URL-encode non-ASCII values.

    Object keys may contain UTF-8, but ``x-amz-meta-*`` values may not. The
    authoritative values live in PostgreSQL; this copy is for debugging/audit.
    """
    return {
        str(key): quote(str(value), safe="")
        for key, value in metadata.items()
        if value is not None
    }


def _error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None) or {}
    return str((response.get("Error") or {}).get("Code") or "")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _object_key(user_id: str, kind: str, artifact_id: str, filename: str) -> str:
    kind_dir = _KIND_DIRS.get(kind)
    if not kind_dir:
        raise ValueError(f"unsupported artifact kind: {kind!r}")
    user_key = user_data_dir_name(user_id)
    safe_name = Path(filename).name
    return f"{RUSTFS_PREFIX}/{user_key}/{kind_dir}/{artifact_id}/{safe_name}"


def _record_from_row(row: dict[str, Any]) -> ArtifactRecord:
    return ArtifactRecord(
        artifact_id=str(row["artifact_id"]),
        user_id=str(row["user_id"]),
        kind=str(row["kind"]),
        relative_path=str(row["relative_path"]),
        object_key=str(row["object_key"]),
        filename=str(row["filename"]),
        content_type=str(row["content_type"]),
        size=int(row["size"]),
        sha256=str(row["sha256"]),
        thread_id=str(row["thread_id"]) if row.get("thread_id") else None,
        status=str(row["status"]),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


class ArtifactService:
    def __init__(self, *, store: S3Store | None = None) -> None:
        self.store = store or S3Store()
        self._schema_ready = False
        self._schema_lock = threading.Lock()
        self._path_locks: dict[tuple[str, str, str], threading.Lock] = {}
        self._path_locks_guard = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.store.enabled)

    @contextmanager
    def path_lock(
        self,
        user_id: str,
        relative_path: str,
        *,
        kind: str = OUTPUT_KIND,
    ):
        """Serialize export/upload/delete for one logical artifact path.

        This is not content deduplication: it prevents the export tool and the
        end-of-run flush from racing on the same file and uploading it twice.
        """
        safe_path = safe_relative_path(relative_path)
        key = (user_id, kind, safe_path)
        with self._path_locks_guard:
            lock = self._path_locks.setdefault(key, threading.Lock())
        with lock:
            yield

    # ------------------------------------------------------------------ DB
    def _connect(self):
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:  # pragma: no cover
            raise ArtifactStoreUnavailable("psycopg is required") from exc
        return psycopg.connect(
            to_libpq_conninfo(AGENT_DB_URL),
            autocommit=True,
            row_factory=dict_row,
            options=search_path_options(AGENT_DB_SCHEMA),
            connect_timeout=AGENT_DB_CONNECT_TIMEOUT_SECONDS,
        )

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._schema_lock:
            if self._schema_ready:
                return
            with self._connect() as conn:
                ensure_state_schema(conn, AGENT_DB_SCHEMA)
            self._schema_ready = True

    # ------------------------------------------------------------- key/url
    def url_for(self, user_id: str, relative_path: str) -> str:
        from .artifact_store import artifact_store

        return artifact_store.url_for(user_id, relative_path)

    # --------------------------------------------------------------- writes
    def put_file(
        self,
        user_id: str,
        relative_path: str,
        local_path: Path,
        *,
        kind: str = OUTPUT_KIND,
        thread_id: str | None = None,
        content_type: str | None = None,
    ) -> ArtifactRecord:
        if not self.enabled:
            raise ArtifactStoreUnavailable("RustFS artifact storage is disabled")
        try:
            safe_path = safe_relative_path(relative_path)
        except UnsafePathError as exc:
            raise ValueError(f"unsafe artifact path: {relative_path!r}") from exc
        if not local_path.is_file():
            raise FileNotFoundError(f"artifact source does not exist: {local_path}")

        filename = Path(safe_path).name
        artifact_id = uuid.uuid4().hex
        object_key = _object_key(user_id, kind, artifact_id, filename)
        media_type = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        size = local_path.stat().st_size
        checksum = _sha256(local_path)

        self.store.put_file(
            local_path,
            object_key,
            content_type=media_type,
            metadata={
                "user_id": user_id,
                "kind": kind,
                "relative_path": safe_path,
                "sha256": checksum,
                "thread_id": thread_id or "",
            },
        )
        try:
            record = self._insert_record(
                artifact_id=artifact_id,
                user_id=user_id,
                kind=kind,
                relative_path=safe_path,
                object_key=object_key,
                filename=filename,
                content_type=media_type,
                size=size,
                sha256=checksum,
                thread_id=thread_id,
            )
        except Exception:
            # DB failure after a successful upload: do not leave an unreferenced object.
            try:
                self.store.delete_object(object_key)
            except Exception:
                pass
            raise
        agent_logger.info(
            f"Artifact uploaded: {user_id}/{kind}/{safe_path} -> {object_key} "
            f"({size} bytes)"
        )
        return record

    def put_bytes(
        self,
        user_id: str,
        relative_path: str,
        data: bytes,
        *,
        kind: str = OUTPUT_KIND,
        thread_id: str | None = None,
        content_type: str | None = None,
    ) -> ArtifactRecord:
        if not self.enabled:
            raise ArtifactStoreUnavailable("RustFS artifact storage is disabled")
        try:
            safe_path = safe_relative_path(relative_path)
        except UnsafePathError as exc:
            raise ValueError(f"unsafe artifact path: {relative_path!r}") from exc
        filename = Path(safe_path).name
        artifact_id = uuid.uuid4().hex
        object_key = _object_key(user_id, kind, artifact_id, filename)
        media_type = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        checksum = hashlib.sha256(data).hexdigest()

        self.store.put_bytes(
            data,
            object_key,
            content_type=media_type,
            metadata={
                "user_id": user_id,
                "kind": kind,
                "relative_path": safe_path,
                "sha256": checksum,
                "thread_id": thread_id or "",
            },
        )
        try:
            return self._insert_record(
                artifact_id=artifact_id,
                user_id=user_id,
                kind=kind,
                relative_path=safe_path,
                object_key=object_key,
                filename=filename,
                content_type=media_type,
                size=len(data),
                sha256=checksum,
                thread_id=thread_id,
            )
        except Exception:
            try:
                self.store.delete_object(object_key)
            except Exception:
                pass
            raise

    def _insert_record(self, **fields) -> ArtifactRecord:
        self.ensure_schema()
        now = datetime.now(UTC)
        with self._connect() as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        f"""
                        UPDATE {AGENT_DB_SCHEMA}.artifacts
                           SET status = 'superseded', updated_at = now()
                         WHERE user_id = %s AND kind = %s
                           AND relative_path = %s AND status = 'ready'
                        """,
                        (fields["user_id"], fields["kind"], fields["relative_path"]),
                    )
                    cur.execute(
                        f"""
                        INSERT INTO {AGENT_DB_SCHEMA}.artifacts
                            (artifact_id, user_id, kind, relative_path, object_key,
                             filename, content_type, size, sha256, thread_id,
                             status, created_at, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                'ready', %s, %s)
                        RETURNING *
                        """,
                        (
                            fields["artifact_id"],
                            fields["user_id"],
                            fields["kind"],
                            fields["relative_path"],
                            fields["object_key"],
                            fields["filename"],
                            fields["content_type"],
                            fields["size"],
                            fields["sha256"],
                            fields.get("thread_id"),
                            now,
                            now,
                        ),
                    )
                    row = cur.fetchone()
        if not row:
            raise ArtifactStoreUnavailable("artifact metadata insert returned no row")
        return _record_from_row(row)

    # ---------------------------------------------------------------- reads
    def get(
        self,
        user_id: str,
        relative_path: str,
        *,
        kind: str = OUTPUT_KIND,
        version: str | None = None,
    ) -> ArtifactRecord:
        self.ensure_schema()
        try:
            safe_path = safe_relative_path(relative_path)
        except UnsafePathError as exc:
            raise ArtifactNotFound(relative_path) from exc
        with self._connect() as conn:
            with conn.cursor() as cur:
                if version:
                    cur.execute(
                        f"""
                        SELECT * FROM {AGENT_DB_SCHEMA}.artifacts
                         WHERE artifact_id = %s AND user_id = %s AND kind = %s
                           AND status IN ('ready', 'superseded')
                        """,
                        (version, user_id, kind),
                    )
                else:
                    cur.execute(
                        f"""
                        SELECT * FROM {AGENT_DB_SCHEMA}.artifacts
                         WHERE user_id = %s AND kind = %s
                           AND relative_path = %s AND status = 'ready'
                        """,
                        (user_id, kind, safe_path),
                    )
                row = cur.fetchone()
        if not row:
            raise ArtifactNotFound(f"{user_id}/{kind}/{safe_path}")
        return _record_from_row(row)

    def open(
        self,
        user_id: str,
        relative_path: str,
        *,
        kind: str = OUTPUT_KIND,
        version: str | None = None,
        range_header: str | None = None,
    ) -> OpenedArtifact:
        record = self.get(user_id, relative_path, kind=kind, version=version)
        try:
            response = self.store.get_object(record.object_key, range_header=range_header)
        except Exception as exc:
            code = _error_code(exc)
            if code == "InvalidRange":
                raise ArtifactRangeNotSatisfiable(relative_path) from exc
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise ArtifactNotFound(relative_path) from exc
            raise ArtifactStoreUnavailable(f"cannot read artifact from RustFS: {exc}") from exc
        return OpenedArtifact(
            body=response.get("Body"),
            record=record,
            content_range=response.get("ContentRange"),
            accept_ranges=response.get("AcceptRanges", "bytes"),
        )

    def list(
        self,
        user_id: str,
        *,
        kind: str | None = None,
        thread_id: str | None = None,
        include_superseded: bool = False,
    ) -> list[ArtifactRecord]:
        self.ensure_schema()
        clauses = ["user_id = %s"]
        params: list[Any] = [user_id]
        if kind:
            clauses.append("kind = %s")
            params.append(kind)
        if thread_id:
            clauses.append("thread_id = %s")
            params.append(thread_id)
        if not include_superseded:
            clauses.append("status = 'ready'")
        where = " AND ".join(clauses)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT * FROM {AGENT_DB_SCHEMA}.artifacts
                     WHERE {where}
                     ORDER BY updated_at DESC, artifact_id DESC
                    """,
                    params,
                )
                rows = cur.fetchall()
        return [_record_from_row(row) for row in rows]

    def upload_usage(self, user_id: str) -> int:
        self.ensure_schema()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT COALESCE(SUM(size), 0) AS total
                      FROM {AGENT_DB_SCHEMA}.artifacts
                     WHERE user_id = %s AND kind = 'upload' AND status = 'ready'
                    """,
                    (user_id,),
                )
                row = cur.fetchone()
        return int(row["total"] if row else 0)

    # --------------------------------------------------------------- deletes
    def delete(
        self,
        user_id: str,
        relative_path: str | None = None,
        *,
        kind: str | None = None,
        thread_id: str | None = None,
        delete_all: bool = False,
    ) -> int:
        self.ensure_schema()
        clauses = ["user_id = %s"]
        params: list[Any] = [user_id]
        if relative_path is not None:
            try:
                safe_path = safe_relative_path(relative_path)
            except UnsafePathError as exc:
                raise ArtifactNotFound(relative_path) from exc
            clauses.append("relative_path = %s")
            params.append(safe_path)
        if kind:
            clauses.append("kind = %s")
            params.append(kind)
        if thread_id:
            clauses.append("thread_id = %s")
            params.append(thread_id)
        if not delete_all and relative_path is None and not thread_id:
            raise ValueError("delete requires relative_path, thread_id, or delete_all=True")

        where = " AND ".join(clauses)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT artifact_id, object_key, kind, relative_path
                      FROM {AGENT_DB_SCHEMA}.artifacts WHERE {where}
                    """,
                    params,
                )
                rows = cur.fetchall()
            for row in rows:
                self.store.delete_object(row["object_key"])
                self._unlink_staging(user_id, row["kind"], row["relative_path"])
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        f"DELETE FROM {AGENT_DB_SCHEMA}.artifacts WHERE {where}",
                        params,
                    )
        return len(rows)

    def _unlink_staging(self, user_id: str, kind: str, relative_path: str) -> None:
        base = uploads_dir(user_id) if kind == UPLOAD_KIND else outputs_dir(user_id)
        try:
            target = (base / relative_path).resolve()
            target.relative_to(base.resolve())
            target.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def delete_by_thread(self, thread_id: str) -> int:
        self.ensure_schema()
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT DISTINCT user_id FROM {AGENT_DB_SCHEMA}.artifacts WHERE thread_id = %s",
                    (thread_id,),
                )
                users = [row["user_id"] for row in cur.fetchall()]
        total = 0
        for user_id in users:
            total += self.delete(user_id, thread_id=thread_id, delete_all=True)
        return total

    def delete_by_user(self, user_id: str) -> int:
        return self.delete(user_id, delete_all=True)

    # ------------------------------------------------------------- staging
    def hydrate_uploads(self, user_id: str, destination: Path) -> int:
        """Materialize a user's uploads into the sandbox staging directory."""
        if not self.enabled:
            return 0
        destination.mkdir(parents=True, exist_ok=True)
        uploaded = 0
        for record in self.list(user_id, kind=UPLOAD_KIND):
            target = destination / record.relative_path
            try:
                target.resolve().relative_to(destination.resolve())
            except ValueError as exc:
                raise ArtifactStoreUnavailable(
                    f"unsafe upload path in metadata: {record.relative_path!r}"
                ) from exc
            if target.is_file() and target.stat().st_size == record.size:
                continue
            tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.part")
            try:
                self.store.download_file(record.object_key, tmp)
                tmp.replace(target)
                uploaded += 1
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                raise ArtifactStoreUnavailable(
                    f"cannot hydrate upload {record.relative_path!r}: {exc}"
                ) from exc
        if uploaded:
            agent_logger.info(f"Hydrated {uploaded} upload(s) for {user_id} from RustFS")
        return uploaded

    def flush_outputs(
        self,
        user_id: str,
        outputs_dir: Path,
        *,
        thread_id: str | None = None,
    ) -> int:
        """Upload every artifact under outputs, then remove the staged files."""
        if not self.enabled or not outputs_dir.is_dir():
            return 0
        uploaded = 0
        for path in sorted(outputs_dir.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            if path.name.startswith(".") or path.suffix in {".part", ".tmp"}:
                continue
            relative = path.relative_to(outputs_dir).as_posix()
            with self.path_lock(user_id, relative, kind=OUTPUT_KIND):
                # Another exporter may have removed it while we waited.
                if not path.is_file():
                    continue
                try:
                    self.put_file(
                        user_id,
                        relative,
                        path,
                        kind=OUTPUT_KIND,
                        thread_id=thread_id,
                    )
                except Exception as exc:
                    agent_logger.warning(
                        f"Failed to upload artifact {path} for {user_id}: {exc}"
                    )
                    continue
                uploaded += 1
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    # Upload succeeded; cleanup failure must not make the caller
                    # retry the upload. Keep the file for a later cleanup pass.
                    agent_logger.warning(
                        f"Uploaded but could not remove staging file {path}: {exc}"
                    )
        # Remove now-empty directories (best effort).
        for path in sorted(outputs_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_dir():
                try:
                    path.rmdir()
                except OSError:
                    pass
        return uploaded


artifact_service = ArtifactService()

__all__ = [
    "ArtifactNotFound",
    "ArtifactRangeNotSatisfiable",
    "ArtifactRecord",
    "ArtifactService",
    "ArtifactStoreUnavailable",
    "OpenedArtifact",
    "S3Store",
    "artifact_service",
]
