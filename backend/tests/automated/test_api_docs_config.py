"""API 文档路由默认关闭，只有显式开启才挂载。"""

from fastapi.testclient import TestClient

from app.main import create_app


def test_api_docs_disabled_by_default(test_settings):
    assert test_settings.api_docs_enabled is False
    client = TestClient(create_app(test_settings))
    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_api_docs_can_be_enabled_explicitly(test_settings):
    test_settings.api_docs_enabled = True
    client = TestClient(create_app(test_settings))
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
