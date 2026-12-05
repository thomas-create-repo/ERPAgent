"""gateway /api/artifacts: 直接提供 user-data outputs，并保留旧下载路由。"""
from __future__ import annotations

from fastapi.testclient import TestClient

import app.gateway.app as gateway_app
from app.gateway.app import create_app
from erpflow.backends import user_data


def test_artifacts_route_serves_user_output(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    outputs = user_data.outputs_dir("alice")
    outputs.mkdir(parents=True)
    (outputs / "report.html").write_text("<html>ok</html>", encoding="utf-8")

    client = TestClient(create_app())
    response = client.get("/api/artifacts/alice/report.html")

    assert response.status_code == 200
    assert response.text == "<html>ok</html>"
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["content-disposition"].startswith("inline")
    assert "sandbox" in response.headers["content-security-policy"]


def test_artifacts_route_force_download(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    outputs = user_data.outputs_dir("alice")
    outputs.mkdir(parents=True)
    (outputs / "report.html").write_text("<html>ok</html>", encoding="utf-8")

    client = TestClient(create_app())
    response = client.get("/api/artifacts/alice/report.html?download=1")

    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith("attachment")


def test_artifacts_route_is_user_scoped(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    outputs = user_data.outputs_dir("alice")
    outputs.mkdir(parents=True)
    (outputs / "report.html").write_text("alice", encoding="utf-8")

    client = TestClient(create_app())
    assert client.get("/api/artifacts/alice/report.html").status_code == 200
    assert client.get("/api/artifacts/bob/report.html").status_code == 404


def test_artifacts_route_rejects_traversal(monkeypatch, tmp_path):
    monkeypatch.setattr(user_data, "SANDBOX_DATA_ROOT", tmp_path)
    client = TestClient(create_app())

    response = client.get("/api/artifacts/alice/%2E%2E/secret.txt")

    assert response.status_code == 400
    assert "路径非法" in response.text


def test_legacy_download_route_is_user_scoped(monkeypatch, tmp_path):
    download_root = tmp_path / "download"
    (download_root / "alice-key").mkdir(parents=True)
    (download_root / "alice-key" / "report.txt").write_text("alice", encoding="utf-8")
    monkeypatch.setattr(gateway_app, "DOWNLOAD_DIR", download_root)

    client = TestClient(create_app())
    assert client.get("/api/download/alice-key/report.txt").status_code == 200
    assert client.get("/api/download/bob-key/report.txt").status_code == 404
    # 旧的全局单段路由已移除，不能按文件名跨用户取文件。
    assert client.get("/api/download/report.txt").status_code == 404


def _fake_s3_service(*, content=b"<html>s3</html>", range_body=False):
    from types import SimpleNamespace

    from erpflow.backends.artifact_service import ArtifactNotFound, OpenedArtifact

    class FakeService:
        enabled = True

        def open(self, user_id, file_path, **kwargs):
            if user_id != "alice" or file_path != "report.html":
                raise ArtifactNotFound(file_path)
            body = content[:6] if kwargs.get("range_header") else content
            return OpenedArtifact(
                body=__import__("io").BytesIO(body),
                record=SimpleNamespace(
                    filename="report.html",
                    content_type="text/html",
                ),
                content_range="bytes 0-5/16" if kwargs.get("range_header") else None,
            )

        def list(self, user_id, **kwargs):
            return [
                SimpleNamespace(
                    **{
                        "artifact_id": "a1",
                        "user_id": user_id,
                        "kind": "output",
                        "relative_path": "report.html",
                        "filename": "report.html",
                        "content_type": "text/html",
                        "size": len(content),
                        "sha256": "x",
                        "thread_id": "t1",
                        "status": "ready",
                        "created_at": None,
                        "updated_at": None,
                        "object_key": "k",
                        "as_dict": lambda: {
                            "filename": "report.html",
                            "url": "/api/artifacts/alice/report.html",
                        },
                    }
                )
            ]

    return FakeService()


def test_s3_artifact_route_streams_with_csp(monkeypatch):
    import app.gateway.app as gateway_app

    monkeypatch.setattr(gateway_app, "artifact_service", _fake_s3_service())
    client = TestClient(create_app())

    response = client.get("/api/artifacts/alice/report.html")

    assert response.status_code == 200
    assert response.text == "<html>s3</html>"
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["content-security-policy"] == "sandbox allow-scripts"
    assert response.headers["accept-ranges"] == "bytes"


def test_s3_artifact_route_supports_range(monkeypatch):
    import app.gateway.app as gateway_app

    monkeypatch.setattr(gateway_app, "artifact_service", _fake_s3_service())
    client = TestClient(create_app())

    response = client.get(
        "/api/artifacts/alice/report.html",
        headers={"Range": "bytes=0-5"},
    )

    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 0-5/16"
    assert response.text == "<html>"


def test_s3_artifact_route_404_and_legacy_410(monkeypatch):
    import app.gateway.app as gateway_app

    monkeypatch.setattr(gateway_app, "artifact_service", _fake_s3_service())
    client = TestClient(create_app())

    assert client.get("/api/artifacts/bob/report.html").status_code == 404
    assert client.get("/api/artifacts/alice/other.html").status_code == 404
    assert client.get("/api/download/x/y").status_code == 410
