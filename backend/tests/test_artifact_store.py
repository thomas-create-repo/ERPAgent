"""产物访问层：用户隔离、outputs 相对路径、路径穿越与下载 URL。"""
from __future__ import annotations

import pytest

from erpflow.backends import user_data
from erpflow.backends.artifact_store import (
    ArtifactStore,
    artifact_store,
    output_relative_path,
)
from erpflow.tools.path_safety import UnsafePathError


@pytest.mark.parametrize(
    ("remote_path", "expected"),
    [
        ("/mnt/user-data/outputs/report.html", "report.html"),
        ("/mnt/user-data/outputs/charts/a.png", "charts/a.png"),
        ("report.html", "report.html"),
        ("charts/a.png", "charts/a.png"),
    ],
)
def test_output_relative_path_accepts_outputs(remote_path, expected):
    assert output_relative_path(remote_path) == expected


@pytest.mark.parametrize(
    "remote_path",
    [
        "/workspace/report.html",
        "/mnt/user-data/outputs/../secret.txt",
        "/mnt/user-data/outputs/",
        "a\\b.html",
        "",
        "/mnt/user-data/outputs/\x00x",
    ],
)
def test_output_relative_path_rejects_unsafe(remote_path):
    assert output_relative_path(remote_path) is None


def test_artifact_store_resolves_user_outputs(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    root = user_data.outputs_dir("alice")
    (root / "charts").mkdir(parents=True)
    target = root / "charts" / "a.png"
    target.write_bytes(b"png")

    store = ArtifactStore()
    assert store.resolve("alice", "charts/a.png") == target.resolve()
    assert store.url_for("alice", "charts/a.png") == "/api/artifacts/alice/charts/a.png"


def test_artifact_store_rejects_traversal(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    with pytest.raises(UnsafePathError):
        artifact_store.resolve("alice", "../secret.txt")


def test_artifact_store_rejects_symlink_escape(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    root = user_data.outputs_dir("alice")
    root.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = root / "link.txt"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不支持创建符号链接")

    with pytest.raises(UnsafePathError):
        artifact_store.resolve("alice", "link.txt")


def test_artifact_url_encodes_chinese_filename(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    url = artifact_store.url_for("alice", "采购报告.html")
    assert url == "/api/artifacts/alice/%E9%87%87%E8%B4%AD%E6%8A%A5%E5%91%8A.html"


def test_sandbox_cache_schema_setup_retries_after_failure(monkeypatch):
    from erpflow.backends import sandbox_cache as cache_module

    calls = []

    def fake_ensure(conn, schema):
        calls.append(schema)
        if len(calls) == 1:
            raise RuntimeError("postgres down")

    monkeypatch.setattr(cache_module, "ensure_state_schema", fake_ensure)
    cache = cache_module.SandboxCache()
    with pytest.raises(RuntimeError, match="postgres down"):
        cache._ensure_schema(object())
    assert cache._schema_ready is False
    assert calls == [cache._schema]

    cache._ensure_schema(object())
    assert cache._schema_ready is True
    assert calls == [cache._schema, cache._schema]


def test_s3_metadata_values_are_ascii():
    from urllib.parse import quote

    from erpflow.backends.artifact_service import _ascii_metadata

    meta = _ascii_metadata(
        {
            "relative_path": "transformer架构图.jpeg",
            "thread_id": "线程-1",
            "sha256": "abc123",
        }
    )

    assert all(value.isascii() for value in meta.values())
    assert meta["relative_path"] == quote("transformer架构图.jpeg", safe="")
    assert meta["thread_id"] == quote("线程-1", safe="")
    assert meta["sha256"] == "abc123"
