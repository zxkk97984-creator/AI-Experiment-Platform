"""只读环境能力/缺失字段与导入结构化错误（专题10/14）。"""

from cryptography.fernet import Fernet

from app.models import EnvironmentProfile, EnvironmentVersion
from conftest import auth_header, create_user, login
from test_administrative_imports import confirm, preview
from test_administrative_classes import make_context


def test_available_environments_expose_readonly_capabilities_and_missing_state(
    client, db_session_factory,
):
    create_user(db_session_factory, "env-rm-teacher", "teacher")
    create_user(db_session_factory, "env-rm-student", "student")
    with db_session_factory() as db:
        stats = EnvironmentProfile(
            slug="stats-rm", display_name="统计分析", description="预装 pandas", status="active",
        )
        db.add(stats)
        db.flush()
        v1 = EnvironmentVersion(
            profile_id=stats.id, version_number=1, status="available",
            base_image_ref="python:3.12-slim", image_digest="sha256:" + "3" * 64,
            python_version="3.11.9", minimum_memory_mb=512, manifest_sha256="e" * 64,
            resolved_spec={
                "direct_python_packages": [
                    {"name": "pandas", "resolved_version": "2.2.3", "import_names": ["pandas"]},
                ],
                "system_packages": [],
            },
        )
        db.add(v1)
        db.flush()
        stats.current_version_id = v1.id
        building = EnvironmentProfile(
            slug="building-rm", display_name="构建中的环境", status="active",
        )
        db.add(building)
        db.flush()
        draft = EnvironmentVersion(
            profile_id=building.id, version_number=1, status="building",
            base_image_ref="python:3.12-slim", image_digest=None, python_version="3.12",
            minimum_memory_mb=256, manifest_sha256="f" * 64,
        )
        db.add(draft)
        db.flush()
        building.current_version_id = draft.id
        db.commit()
        v1_id, draft_id = v1.id, draft.id

    teacher = auth_header(login(client, "env-rm-teacher")[0])
    default_response = client.get("/api/v1/environments/available", headers=teacher)
    assert default_response.status_code == 200, default_response.text
    items = default_response.json()
    # 默认仍只返回可用版本，未安装占位卡不混入选择器。
    assert draft_id not in {item["environment_version_id"] for item in items}
    stats_item = next(item for item in items if item["environment_version_id"] == v1_id)
    assert stats_item["python_version"] == "3.11.9"
    assert stats_item["capabilities"] == ["pandas"]
    assert stats_item["read_only"] is True and stats_item["installed"] is True
    assert stats_item["availability"] == "available"
    assert stats_item["effective_scope"] == "teacher_selectable"
    assert stats_item["packages_status"] == "provided"
    assert stats_item["metadata_complete"] is True and stats_item["missing_fields"] == []
    for forbidden in ("image_digest", "image_tag", "base_image_ref", "manifest_sha256"):
        assert forbidden not in stats_item

    with_placeholders = client.get(
        "/api/v1/environments/available", params={"include_unavailable": "true"}, headers=teacher,
    )
    assert with_placeholders.status_code == 200, with_placeholders.text
    placeholder = next(
        item for item in with_placeholders.json()
        if item["environment_version_id"] == draft_id
    )
    assert placeholder["installed"] is False and placeholder["availability"] == "not_installed"
    assert placeholder["read_only"] is True
    assert placeholder["capabilities"] == [] and placeholder["packages"] == []
    assert placeholder["packages_status"] == "unknown" and placeholder["metadata_complete"] is False
    assert {"image", "packages"} <= set(placeholder["missing_fields"])
    for forbidden in ("image_digest", "image_tag", "base_image_ref", "manifest_sha256", "log_text"):
        assert forbidden not in with_placeholders.text

    # 学生仍被拒绝（只读视图不扩大任何权限）。
    student = auth_header(login(client, "env-rm-student")[0])
    assert client.get("/api/v1/environments/available", headers=student).status_code == 403
    assert client.get(
        "/api/v1/environments/available", params={"include_unavailable": "true"}, headers=student,
    ).status_code == 403

    # V2 构建器共用同一元数据；绑定历史版本只读范围标为 bound_history。
    from app.services.environment_editor_service import (
        list_current_available_options, teacher_option_for_version,
    )

    with db_session_factory() as db:
        v2_items = list_current_available_options(db)
        v2_stats = next(item for item in v2_items if item.environment_version_id == v1_id)
        assert v2_stats.python_version == "3.11.9"
        assert v2_stats.capabilities == ["pandas"]
        assert v2_stats.read_only is True and v2_stats.installed is True
        assert v2_stats.metadata_complete is True and v2_stats.missing_fields == []
        v2_with_unavailable = list_current_available_options(db, include_unavailable=True)
        assert any(
            item.environment_version_id == draft_id and item.installed is False
            and item.availability == "not_installed"
            for item in v2_with_unavailable
        )
        bound = teacher_option_for_version(db, v1_id, actor_role="admin")
        assert bound.effective_scope == "bound_history"
        assert bound.python_version == "3.11.9"
        assert bound.read_only is True


def test_import_preview_errors_are_structured_and_batch_stays_rejected(
    client, db_session_factory, test_settings,
):
    test_settings.account_security_keys = Fernet.generate_key().decode()
    context = make_context(client, db_session_factory)
    header = context[3]
    klass = context[5][0]
    batch = preview(client, header, [
        ["0240101", "甲同学", "计算机学院", klass["code"]],
        ["0240101", "乙同学", "计算机学院", klass["code"]],
    ])
    assert batch["summary"]["errors"] > 0
    detail = client.get(f"/api/v1/admin/batches/{batch['id']}", headers=header)
    assert detail.status_code == 200, detail.text
    items = detail.json()["items"]
    second = next(item for item in items if item["row_number"] == 3)
    result = second["result"]
    # 旧字段仍是可读字符串（报表/旧页面兼容），新增结构化明细。
    assert result["errors"] == ["同学号基础资料不一致"]
    conflict = result["error_details"][0]
    assert conflict == {
        "row": 3, "field": "real_name", "code": "STUDENT_IDENTITY_CONFLICT",
        "message": "同学号基础资料不一致", "conflict_with_row": 2,
    }
    assert result["conflict_with_row"] == 2
    # 有错误的批次仍整批拒绝确认（不产生部分导入）。
    assert confirm(client, header, batch).status_code == 409
    ok_batch = preview(client, header, [["0240102", "丙同学", "计算机学院", klass["code"]]])
    ok_detail = client.get(f"/api/v1/admin/batches/{ok_batch['id']}", headers=header).json()
    ok_result = ok_detail["items"][0]["result"]
    assert ok_result["error_details"] == [] and "conflict_with_row" not in ok_result
