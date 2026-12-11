"""基础设施、路由门禁与权限检查顺序回归测试（Phase 1）。"""

from __future__ import annotations

from pathlib import Path
import re

from app.config import get_settings
from app.models import LabDatasetVersion, StorageObject
from tests.automated.conftest import (
    auth_header,
    create_user,
    login,
)


def test_nginx_upload_limits_for_notebook_datasets_and_reference_notebook():
    repo_root = Path(__file__).resolve().parents[3]
    conf = (repo_root / "frontend" / "nginx.conf").read_text(encoding="utf-8")

    # 1. notebook-datasets 走 512m 流式直传规则（避免 1m 默认拦截）
    stream_match = re.search(
        r"location\s+~\s+\^/api/v1/labs/\([^\n]*notebook-datasets[^\n]*\)\$\s*\{([^}]+)\}",
        conf,
    )
    assert stream_match is not None, "frontend/nginx.conf 缺少 notebook-datasets 的大文件流式上传 location"
    stream_block = stream_match.group(1)
    assert "client_max_body_size 512m;" in stream_block
    assert "proxy_request_buffering off;" in stream_block

    # 2. reference-notebook 支持最大 20MiB（Nginx 22m）上传
    ref_match = re.search(
        r"location\s+~\s+\^/api/v1/labs/entries/\(lesson\|module\)/\[0-9\]\+/assessment/reference-notebook\$\s*\{([^}]+)\}",
        conf,
    )
    assert ref_match is not None, "frontend/nginx.conf 缺少 reference-notebook 22m 上传 location"
    assert "client_max_body_size 22m;" in ref_match.group(1)


def test_lab_progression_router_returns_503_when_lab_disabled(app, client, db_session_factory, test_settings):
    student = create_user(db_session_factory, "gate_stu", "student")
    token, _ = login(client, student.username)

    disabled_settings = test_settings.model_copy(update={"lab_enabled": False})
    app.dependency_overrides[get_settings] = lambda: disabled_settings
    try:
        res = client.get("/api/v1/labs/records/1/progression", headers=auth_header(token))
        assert res.status_code == 503
        assert res.json()["detail"]["code"] == "LAB_DISABLED"
    finally:
        app.dependency_overrides[get_settings] = lambda: test_settings


def test_notebook_dataset_download_checks_permission_before_file_id_existence(
    client, db_session_factory
):
    teacher = create_user(db_session_factory, "ds_teacher", "teacher")
    outsider = create_user(db_session_factory, "ds_outsider", "student")
    with db_session_factory() as db:
        obj = StorageObject(
            namespace="lab_datasets",
            object_key="test/iris.csv",
            size_bytes=16,
            sha256="a" * 64,
            content_type="text/csv",
            status="active",
        )
        db.add(obj)
        db.flush()
        ds = LabDatasetVersion(
            owner_id=teacher.id,
            name="iris",
            task_type="notebook",
            status="ready",
            config={},
            summary={},
            raw_object_id=obj.id,
            sha256="a" * 64,
        )
        db.add(ds)
        db.commit()
        ds_id = ds.id

    token, _ = login(client, outsider.username)
    # 即使 file_id 根本不存在，无权下载的学生也必须先被 403 拦截，不能借 404/403 差异探测 file_id
    res = client.get(
        f"/api/v1/labs/notebook-datasets/{ds_id}/files/999999",
        headers=auth_header(token),
    )
    assert res.status_code == 403
