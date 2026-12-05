"""download_sandbox_file：outputs 直接走 artifact URL，不再复制到 download。"""
from __future__ import annotations

from erpflow.backends import user_data


def test_download_outputs_returns_artifact_url_without_copy(monkeypatch, tmp_path):
    from erpflow.tools import download_sandbox_file as module

    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    outputs = user_data.outputs_dir("alice")
    outputs.mkdir(parents=True)
    (outputs / "report.html").write_text("<html>ok</html>", encoding="utf-8")

    download_dir = tmp_path / "download"
    monkeypatch.setattr(module, "DOWNLOAD_DIR", download_dir)
    monkeypatch.setattr(module, "SANDBOX_USER_DATA_MOUNTS", True)
    monkeypatch.setattr(module, "get_current_user_id", lambda: "alice")
    monkeypatch.setattr(
        module,
        "_get_docker_container",
        lambda remote_path="": (_ for _ in ()).throw(AssertionError("must not touch Docker")),
    )

    result = module.download_sandbox_file.func("/mnt/user-data/outputs/report.html")

    assert "/api/artifacts/alice/report.html" in result
    assert "下载链接" in result
    assert "本地路径" not in result
    assert not (download_dir / "report.html").exists()


def test_download_outputs_uploads_to_rustfs_and_removes_staging(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from erpflow.tools import download_sandbox_file as module

    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    outputs = user_data.outputs_dir("alice")
    outputs.mkdir(parents=True)
    source = outputs / "report.html"
    source.write_text("<html>ok</html>", encoding="utf-8")

    calls = []

    class FakeArtifacts:
        enabled = True

        def path_lock(self, *args, **kwargs):
            from contextlib import nullcontext

            return nullcontext()

        def put_file(self, user_id, relative_path, local_path, **kwargs):
            calls.append((user_id, relative_path, kwargs))
            return SimpleNamespace(url=f"/api/artifacts/{user_id}/{relative_path}")

    monkeypatch.setattr(module, "artifact_service", FakeArtifacts())
    monkeypatch.setattr(module, "SANDBOX_USER_DATA_MOUNTS", True)
    monkeypatch.setattr(module, "get_current_user_id", lambda: "alice")
    monkeypatch.setattr(module, "current_thread_id", lambda: "thread-1")
    monkeypatch.setattr(
        module,
        "_get_docker_container",
        lambda remote_path="": (_ for _ in ()).throw(AssertionError("must not touch Docker")),
    )

    result = module.download_sandbox_file.func("/mnt/user-data/outputs/report.html")

    assert "/api/artifacts/alice/report.html" in result
    assert calls and calls[0][2]["thread_id"] == "thread-1"
    assert not source.exists()


def test_upload_success_cleanup_failure_still_returns_url(monkeypatch, tmp_path):
    from pathlib import Path
    from types import SimpleNamespace

    from erpflow.tools import download_sandbox_file as module

    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    outputs = user_data.outputs_dir("alice")
    outputs.mkdir(parents=True)
    source = outputs / "report.html"
    source.write_text("<html>ok</html>", encoding="utf-8")

    class FakeArtifacts:
        enabled = True

        def path_lock(self, *args, **kwargs):
            from contextlib import nullcontext

            return nullcontext()

        def put_file(self, user_id, relative_path, local_path, **kwargs):
            return SimpleNamespace(url=f"/api/artifacts/{user_id}/{relative_path}")

    monkeypatch.setattr(module, "artifact_service", FakeArtifacts())
    monkeypatch.setattr(module, "SANDBOX_USER_DATA_MOUNTS", True)
    monkeypatch.setattr(module, "get_current_user_id", lambda: "alice")
    monkeypatch.setattr(module, "current_thread_id", lambda: "")
    monkeypatch.setattr(Path, "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(OSError("denied")))

    result = module.download_sandbox_file.func("/mnt/user-data/outputs/report.html")

    assert "/api/artifacts/alice/report.html" in result
    assert "上传到 RustFS 失败" not in result
