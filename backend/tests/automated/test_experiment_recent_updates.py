"""实验列表最近内容更新时间排序/分页与独立模板的课程、教学班背景。"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, update

from app.models import (
    ExperimentModule,
    NotebookTemplate,
    NotebookTemplateVersion,
)
from conftest import auth_header, create_course_db, create_user, login
from teaching_test_support import grant_experiment

API = "/api/v1"


def _parse(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.tzinfo is not None, value
    return parsed.astimezone(timezone.utc)


def _publish_template_and_module(client, teacher_tok, name):
    created = client.post(
        f"{API}/experiments/modules", headers=auth_header(teacher_tok), json={"name": name},
    )
    assert created.status_code == 201, created.text
    module = created.json()
    published = client.post(
        f"{API}/studio/templates/{module['template_id']}/publish",
        headers=auth_header(teacher_tok),
    )
    assert published.status_code == 201, published.text
    module_published = client.post(
        f"{API}/experiments/modules/{module['id']}/publish",
        headers=auth_header(teacher_tok),
    )
    assert module_published.status_code == 200, module_published.text
    return module


def test_module_list_aggregates_content_times_sorts_desc_and_paginates(
    client, db_session_factory
):
    create_user(db_session_factory, "recent_t", "teacher")
    token, _ = login(client, "recent_t")
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    created = {}
    for name in ("A 最早", "B 改模块信息", "C 改 Notebook 草稿", "D 发布版本", "E 同时更新"):
        created[name] = client.post(
            f"{API}/experiments/modules", headers=auth_header(token), json={"name": name},
        ).json()
    # D 需要真实发布一个版本，再固定所有时间以验证“版本发布时间”独立参与聚合。
    d_version = client.post(
        f"{API}/studio/templates/{created['D 发布版本']['template_id']}/publish",
        headers=auth_header(token),
    )
    assert d_version.status_code == 201, d_version.text

    ids = {name: item["id"] for name, item in created.items()}
    template_ids = {name: item["template_id"] for name, item in created.items()}
    times = {
        "A 最早": (base + timedelta(hours=1), base + timedelta(hours=1), base + timedelta(hours=1)),
        "B 改模块信息": (base, base + timedelta(hours=2), base + timedelta(hours=1)),
        "C 改 Notebook 草稿": (base, base + timedelta(hours=1), base + timedelta(hours=3)),
        "D 发布版本": (base, base + timedelta(hours=1), base + timedelta(hours=1)),
        "E 同时更新": (base, base + timedelta(hours=1), base + timedelta(hours=4)),
    }
    with db_session_factory() as db:
        for name, module in created.items():
            module_time, _, template_time = times[name]
            db.execute(
                update(ExperimentModule)
                .where(ExperimentModule.id == module["id"])
                .values(created_at=base, updated_at=module_time)
            )
            db.execute(
                update(NotebookTemplate)
                .where(NotebookTemplate.id == module["template_id"])
                .values(created_at=base, updated_at=template_time)
            )
        version = db.scalar(
            select(NotebookTemplateVersion).where(
                NotebookTemplateVersion.template_id == template_ids["D 发布版本"]
            )
        )
        assert version is not None
        version.published_at = base + timedelta(hours=4)
        db.commit()
        assert ids["E 同时更新"] > ids["D 发布版本"]

    listed = client.get(f"{API}/experiments/modules", headers=auth_header(token))
    assert listed.status_code == 200, listed.text
    body = listed.json()
    expected_order = [
        ids["E 同时更新"], ids["D 发布版本"], ids["C 改 Notebook 草稿"],
        ids["B 改模块信息"], ids["A 最早"],
    ]
    # E 与 D 内容时间同为 base+4h，按 ID 降序（E 的 ID 更大）。
    assert [item["id"] for item in body["items"]] == expected_order
    assert body["total"] == 5
    by_id = {item["id"]: item for item in body["items"]}
    e_item = by_id[ids["E 同时更新"]]
    d_item = by_id[ids["D 发布版本"]]
    c_item = by_id[ids["C 改 Notebook 草稿"]]
    assert _parse(e_item["updated_at"]) == base + timedelta(hours=4)
    assert _parse(d_item["updated_at"]) == base + timedelta(hours=4)
    assert _parse(c_item["updated_at"]) == base + timedelta(hours=3)
    for item in body["items"]:
        assert item["updated_at"] == item["last_content_updated_at"]
        assert _parse(item["created_at"]) == base
        assert _parse(item["updated_at"]).tzinfo is not None
    assert e_item["latest_version_published_at"] is None
    assert _parse(d_item["latest_version_published_at"]) == base + timedelta(hours=4)

    # 翻页沿用同一排序：第 1 页 [E,D]，第 2 页 [C,B]，第 3 页 [A]。
    pages = []
    for page in (1, 2, 3, 4):
        response = client.get(
            f"{API}/experiments/modules", headers=auth_header(token),
            params={"page": page, "page_size": 2},
        )
        assert response.status_code == 200, response.text
        page_body = response.json()
        assert page_body["page"] == page and page_body["page_size"] == 2
        assert page_body["total"] == 5
        pages.append([item["id"] for item in page_body["items"]])
    assert pages == [expected_order[:2], expected_order[2:4], expected_order[4:], []]
    name_sorted = client.get(
        f"{API}/experiments/modules", headers=auth_header(token),
        params={"sort": "name_asc", "page": 1, "page_size": 10},
    ).json()
    assert [item["name"] for item in name_sorted["items"]] == sorted(item["name"] for item in body["items"])


def test_module_detail_adds_course_and_class_background_for_scheduled_template(
    client, db_session_factory
):
    create_user(db_session_factory, "bg_t", "teacher")
    create_user(db_session_factory, "bg_s", "student")
    create_user(db_session_factory, "bg_admin", "admin")
    create_user(db_session_factory, "bg_other_t", "teacher")
    t_tok, _ = login(client, "bg_t")
    other_t_tok, _ = login(client, "bg_other_t")
    s_tok, _ = login(client, "bg_s")
    admin_tok, _ = login(client, "bg_admin")
    cid = create_course_db(
        db_session_factory, teacher_username="bg_t", title="数据分析实验课",
        status="published", visibility="public",
    )
    module = _publish_template_and_module(client, t_tok, "已安排到班的独立实验")
    offering_id = grant_experiment(
        db_session_factory, "module", module["id"], ["bg_s"], course_id=cid,
    )

    detail = client.get(
        f"{API}/experiments/modules/{module['id']}", headers=auth_header(t_tok),
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["latest_version_published_at"] is not None
    assert body["updated_at"] is not None and body["last_content_updated_at"] == body["updated_at"]
    assert len(body["offerings"]) == 1
    offering = body["offerings"][0]
    assert offering["offering_id"] == offering_id
    assert offering["course_id"] == cid
    assert offering["course_title"] == "数据分析实验课"
    assert offering["class_name"] == "测试教学班"
    assert offering["offering_name"] == "测试教学班"
    assert offering["term_name"] == "测试学期"
    assert offering["offering_status"] == "active"
    assert offering["release_status"] == "published"
    assert offering["read_only"] is False
    assert offering["template_version_id"] is not None

    # 另一位教师把同一模板安排到自己的课程：模块负责人不因读到对方教学班背景而越权。
    other_course = create_course_db(
        db_session_factory, teacher_username="bg_other_t", title="他人的实验课",
        status="published", visibility="public",
    )
    other_offering_id = grant_experiment(
        db_session_factory, "module", module["id"], [], course_id=other_course,
    )
    teacher_view = client.get(
        f"{API}/experiments/modules/{module['id']}", headers=auth_header(t_tok),
    ).json()
    assert [item["offering_id"] for item in teacher_view["offerings"]] == [offering_id]
    other_teacher_view = client.get(
        f"{API}/experiments/modules/{module['id']}", headers=auth_header(other_t_tok),
    ).json()
    assert [item["offering_id"] for item in other_teacher_view["offerings"]] == [other_offering_id]
    admin_view = client.get(
        f"{API}/experiments/modules/{module['id']}", headers=auth_header(admin_tok),
    ).json()
    assert {item["offering_id"] for item in admin_view["offerings"]} == {
        offering_id, other_offering_id,
    }
    student_view = client.get(
        f"{API}/experiments/modules/{module['id']}", headers=auth_header(s_tok),
    ).json()
    assert [item["offering_id"] for item in student_view["offerings"]] == [offering_id]

    # 独立模板/模块提交的详情与列表补齐所属课程与授课班背景，不再误显示为独立实验。
    created = client.post(
        f"{API}/experiments/records/ensure-for-module/{module['id']}",
        params={"offering_id": offering_id}, headers=auth_header(s_tok),
    )
    assert created.status_code == 200, created.text
    receipt = client.post(
        f"{API}/experiments/records/{created.json()['id']}/submit",
        headers=auth_header(s_tok), json={"client_request_id": str(uuid4())},
    )
    assert receipt.status_code == 201, receipt.text
    sub_id = receipt.json()["id"]
    sub_detail = client.get(
        f"{API}/experiments/submissions/{sub_id}", headers=auth_header(t_tok),
    )
    assert sub_detail.status_code == 200, sub_detail.text
    sub_body = sub_detail.json()
    assert sub_body["entry_type"] == "module"
    assert sub_body["offering_id"] == offering_id
    assert sub_body["course_id"] == cid
    assert sub_body["course_name"] == "数据分析实验课"
    assert sub_body["class_name"] == "测试教学班"
    assert sub_body["offering_name"] == "测试教学班"
    assert sub_body["term_name"] == "测试学期"
    assert sub_body["review_revision"] == 1
    assert sub_body["reviewed_by_name"] is None

    listed = client.get(
        f"{API}/experiments/submissions", headers=auth_header(t_tok),
    )
    assert listed.status_code == 200, listed.text
    item = next(row for row in listed.json()["items"] if row["id"] == sub_id)
    assert item["course_id"] == cid and item["course_name"] == "数据分析实验课"
    assert item["class_name"] == "测试教学班"
    assert item["term_name"] == "测试学期"
