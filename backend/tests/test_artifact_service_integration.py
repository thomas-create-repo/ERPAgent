"""Optional RustFS integration check.

Run with a live compose stack:

    RUSTFS_INTEGRATION=1 uv run pytest tests/test_artifact_service_integration.py
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from erpflow.backends.artifact_service import ArtifactService, S3Store
from erpflow.config import (
    RUSTFS_ACCESS_KEY,
    RUSTFS_BUCKET,
    RUSTFS_ENDPOINT,
    RUSTFS_REGION,
    RUSTFS_SECRET_KEY,
)

pytestmark = pytest.mark.skipif(
    not os.getenv("RUSTFS_INTEGRATION"),
    reason="set RUSTFS_INTEGRATION=1 with a live RustFS",
)


def test_rustfs_put_get_delete(tmp_path: Path):
    store = S3Store(
        endpoint=RUSTFS_ENDPOINT,
        access_key=RUSTFS_ACCESS_KEY,
        secret_key=RUSTFS_SECRET_KEY,
        bucket=RUSTFS_BUCKET,
        region=RUSTFS_REGION,
        enabled=True,
    )
    service = ArtifactService(store=store)
    user = f"integration-{uuid.uuid4().hex[:8]}"
    source = tmp_path / "transformer架构图.md"
    source.write_text("# hello", encoding="utf-8")

    record = service.put_file(user, "transformer架构图.md", source, thread_id="thread-it")
    assert record.url == f"/api/artifacts/{user}/transformer%E6%9E%B6%E6%9E%84%E5%9B%BE.md"
    assert service.open(user, "transformer架构图.md").body.read() == b"# hello"
    assert service.delete_by_user(user) == 1
