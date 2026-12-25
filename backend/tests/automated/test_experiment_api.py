"""实验 API 测试 — v5 统一模型后的验收测试"""
from sqlalchemy import select

from app.models import Course, ExperimentModule, ExperimentRecord, NotebookTemplate, User

from teaching_test_support import grant_course_students, grant_experiment
from conftest import auth_header, create_course_db, create_user, login, seed_basic_environment


def _seed_student_catalog(db_session_factory):
    seed_basic_environment(db_session_factory)
    """创建四态目录数据，并放入一条其他学生记录验证隔离。"""
    from datetime import datetime, timedelta, timezone

    from app.models import (
        ExperimentModule,
        ExperimentRecord,
        NotebookTemplate,
        NotebookTemplateVersion,
    )

    owner = create_user(db_session_factory, "catalog_owner", "teacher")
    student = create_user(db_session_factory, "catalog_student", "student")
    other_student = create_user(db_session_factory, "catalog_other", "student")

    with db_session_factory() as db:
        template = NotebookTemplate(
            name="Catalog template",
            status="published",
            owner_id=owner.id,
        )
        db.add(template)
        db.flush()
        version = NotebookTemplateVersion(
            template_id=template.id,
            version_number=1,
            sha256="catalog-v1",
            cells=[],
            published_by_id=owner.id,
        )
        db.add(version)
        db.flush()

        template.current_version_id = version.id
        course = Course(title="Catalog course", teacher_id=owner.id, status="published")
        db.add(course); db.flush()
        course_id = course.id
        modules = [
            ExperimentModule(name="01 Python 入门", status="published", owner_id=owner.id),
            ExperimentModule(name="02 NumPy 基础", status="published", owner_id=owner.id),
            ExperimentModule(name="03 可视化", status="published", owner_id=owner.id),
            ExperimentModule(name="04 数据清洗", status="published", owner_id=owner.id),
            ExperimentModule(name="隐藏草稿", status="draft", owner_id=owner.id),
        ]
        for module in modules: module.template_id = template.id
        db.add_all(modules)
        db.flush()

        now = datetime.now(timezone.utc)
        db.add_all([
            ExperimentRecord(
                module_id=modules[0].id,
                template_version_id=version.id,
                student_id=student.id,
                status="started",
                updated_at=now - timedelta(days=3),
            ),
            ExperimentRecord(
                module_id=modules[1].id,
                template_version_id=version.id,
                student_id=student.id,
                status="submitted",
                updated_at=now - timedelta(days=2),
            ),
            ExperimentRecord(
                module_id=modules[2].id,
                template_version_id=version.id,
                student_id=student.id,
                status="graded",
                updated_at=now - timedelta(days=1),
            ),
            ExperimentRecord(
                module_id=modules[3].id,
                template_version_id=version.id,
                student_id=other_student.id,
                status="graded",
                updated_at=now,
            ),
        ])
        db.commit()

    for module in modules[:4]:
        offering_id = grant_experiment(db_session_factory, 'module', module.id,
            ['catalog_student', 'catalog_other'], course_id=course_id)
        with db_session_factory() as db:
            for row in db.scalars(select(ExperimentRecord).where(ExperimentRecord.module_id == module.id)):
                row.offering_id, row.scope_key = offering_id, f'offering:{offering_id}'
                # Granting setup authority must not replace the intentionally
                # distinct history timestamps under test.
                from sqlalchemy.orm.attributes import flag_modified
                flag_modified(row, 'updated_at')
            db.commit()
    return student


def test_student_catalog_merges_status_summary_and_isolates_records(client, db_session_factory):
    _seed_student_catalog(db_session_factory)
    token, _ = login(client, "catalog_student")

    response = client.get(
        "/api/v1/experiments/modules/student-catalog",
        headers=auth_header(token),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["learning_status"] for item in body["items"]] == [
        "started", "submitted", "graded", "not_started",
    ]
    assert body["summary"] == {
        "total": 4,
        "not_started": 1,
        "started": 1,
        "submitted": 1,
        "graded": 1,
    }
    assert body["items"][3]["last_learning_at"] is None
    assert all(item["name"] != "隐藏草稿" for item in body["items"])


def test_student_catalog_search_filter_sort_and_pagination(client, db_session_factory):
    _seed_student_catalog(db_session_factory)
    token, _ = login(client, "catalog_student")
    headers = auth_header(token)

    filtered = client.get(
        "/api/v1/experiments/modules/student-catalog?status=submitted&q=NumPy",
        headers=headers,
    )
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["name"] == "02 NumPy 基础"
    assert filtered.json()["summary"]["total"] == 4

    recent = client.get(
        "/api/v1/experiments/modules/student-catalog?sort=recent_desc&page=2&page_size=2",
        headers=headers,
    )
    assert recent.status_code == 200, recent.text
    assert recent.json()["page"] == 2
    assert recent.json()["page_size"] == 2
    assert recent.json()["total"] == 4
    assert [item["name"] for item in recent.json()["items"]] == [
        "01 Python 入门", "04 数据清洗",
    ]


def _new_catalog_offering(db, student, module, course, code):
    """Explicit fixture grant for a second term using the shared module."""
    from datetime import date
    from app.models import AcademicTerm
    from app.models.teaching import CourseOffering, OfferingExperiment
    from app.services.offering_service import enroll_student

    term = AcademicTerm(code=code, name=f"学期 {code}", start_date=date(2027, 9, 1),
                        end_date=date(2028, 1, 1), status="active")
    db.add(term); db.flush()
    offering = CourseOffering(
        course_id=course.id,
        academic_term_id=term.id,
        teaching_class_id=None,
        code=f"independent-{code}",
        name=f"教学班 {code}",
        teacher_id=course.teacher_id,
        status="active",
    )
    db.add(offering); db.flush()
    enroll_student(db, offering, student.id)
    version_id = db.get(NotebookTemplate, module.template_id).current_version_id
    db.add(OfferingExperiment(offering_id=offering.id, entry_kind="module", entry_id=module.id,
                             template_version_id=version_id, status="published"))
    db.flush()
    return offering, version_id


def test_student_catalog_new_term_does_not_reuse_archived_record(client, db_session_factory):
    from app.models import AcademicTerm
    from app.models.teaching import CourseOffering

    student = _seed_student_catalog(db_session_factory)
    with db_session_factory() as db:
        module = db.scalar(select(ExperimentModule).where(ExperimentModule.name == "03 可视化"))
        old_record = db.scalar(select(ExperimentRecord).where(
            ExperimentRecord.module_id == module.id, ExperimentRecord.student_id == student.id))
        old_offering = db.get(CourseOffering, old_record.offering_id)
        old_offering.status = "archived"
        db.get(AcademicTerm, old_offering.academic_term_id).status = "closed"
        course = db.get(Course, old_offering.course_id)
        new_offering, _ = _new_catalog_offering(db, student, module, course, "NEW-TERM")
        new_id, old_record_id = new_offering.id, old_record.id
        db.commit()

    token, _ = login(client, "catalog_student")
    response = client.get("/api/v1/experiments/modules/student-catalog", headers=auth_header(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    assert body["summary"] == {"total": 1, "not_started": 1, "started": 0, "submitted": 0, "graded": 0}
    item = body["items"][0]
    assert item["offering_id"] == new_id and item["learning_status"] == "not_started"
    assert item["last_learning_at"] is None
    assert (item["course_title"], item["term_name"], item["class_name"]) == (
        "Catalog course", "学期 NEW-TERM", "教学班 NEW-TERM")
    with db_session_factory() as db:
        assert db.get(ExperimentRecord, old_record_id).status == "graded"


def test_student_catalog_separates_shared_module_offerings_and_their_records(client, db_session_factory):
    from app.models.teaching import CourseOffering

    student = _seed_student_catalog(db_session_factory)
    with db_session_factory() as db:
        module = db.scalar(select(ExperimentModule).where(ExperimentModule.name == "02 NumPy 基础"))
        old_record = db.scalar(select(ExperimentRecord).where(
            ExperimentRecord.module_id == module.id, ExperimentRecord.student_id == student.id))
        original_id = old_record.offering_id
        course = db.get(Course, db.get(CourseOffering, original_id).course_id)
        new_offering, version_id = _new_catalog_offering(db, student, module, course, "PARALLEL")
        db.add(ExperimentRecord(module_id=module.id, template_version_id=version_id,
            student_id=student.id, offering_id=new_offering.id, scope_key=f"offering:{new_offering.id}", status="graded"))
        other_student = db.scalar(select(User).where(User.username == "catalog_other"))
        _new_catalog_offering(db, other_student, module, course, "OTHER-CLASS")
        new_id, module_id = new_offering.id, module.id
        db.commit()

    token, _ = login(client, "catalog_student")
    headers = auth_header(token)
    response = client.get("/api/v1/experiments/modules/student-catalog", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 5
    assert body["summary"] == {"total": 5, "not_started": 1, "started": 1, "submitted": 1, "graded": 2}
    assert [(item["offering_id"], item["learning_status"]) for item in body["items"] if item["id"] == module_id] == [
        (original_id, "submitted"), (new_id, "graded")]
    assert len({(item["offering_id"], item["id"]) for item in body["items"]}) == 5
    filtered = client.get("/api/v1/experiments/modules/student-catalog?status=graded&q=NumPy", headers=headers)
    assert filtered.status_code == 200, filtered.text
    assert filtered.json()["total"] == 1 and filtered.json()["items"][0]["offering_id"] == new_id
    assert filtered.json()["summary"] == body["summary"]
    paged = client.get("/api/v1/experiments/modules/student-catalog?page=2&page_size=2", headers=headers)
    assert paged.status_code == 200, paged.text
    assert paged.json()["total"] == 5
    assert [(item["id"], item["offering_id"]) for item in paged.json()["items"]][0] == (module_id, new_id)


def test_student_catalog_rejects_non_student_roles(client, db_session_factory):
    create_user(db_session_factory, "catalog_teacher", "teacher")
    token, _ = login(client, "catalog_teacher")
    response = client.get(
        "/api/v1/experiments/modules/student-catalog",
        headers=auth_header(token),
    )
    assert response.status_code == 403


def test_teacher_can_create_and_update_own_module_only(client, db_session_factory):
    """教师创建模块时同时获得一个可编辑的空白 Notebook。"""
    teacher = create_user(db_session_factory, "teacher_module", "teacher")
    create_user(db_session_factory, "teacher_module_other", "teacher")
    teacher_tok, _ = login(client, "teacher_module")
    other_teacher_tok, _ = login(client, "teacher_module_other")

    own = client.post(
        "/api/v1/experiments/modules",
        headers=auth_header(teacher_tok),
        json={"name": "教师实验模块", "description": "教师创建"},
    )
    assert own.status_code == 201, own.text
    assert own.json()["template_id"] is not None

    with db_session_factory() as db:
        module = db.get(ExperimentModule, own.json()["id"])
        template = db.get(NotebookTemplate, own.json()["template_id"])
        assert module.template_id == template.id
        assert module.owner_id == teacher.id
        assert template.owner_id == teacher.id
        assert template.draft_cells == []
        assert db.scalar(
            select(ExperimentModule).where(
                ExperimentModule.template_id == template.id
            )
        ).id == module.id

    own_update = client.post(
        f"/api/v1/experiments/modules/{own.json()['id']}/publish",
        headers=auth_header(teacher_tok),
    )
    # 空白模板尚未发布版本 → 仍不能直接发布模块
    assert own_update.status_code == 422, own_update.text
    assert own_update.json()["detail"]["code"] == "MODULE_TEMPLATE_NOT_READY"

    other = client.post(
        "/api/v1/experiments/modules",
        headers=auth_header(other_teacher_tok),
        json={"name": "其他教师实验模块"},
    )
    assert other.status_code == 201, other.text

    listed = client.get(
        "/api/v1/experiments/modules",
        headers=auth_header(teacher_tok),
    )
    assert [item["id"] for item in listed.json()["items"]] == [own.json()["id"]]

    other_update = client.patch(
        f"/api/v1/experiments/modules/{other.json()['id']}",
        headers=auth_header(teacher_tok),
        json={"name": "越权改名"},
    )
    assert other_update.status_code == 403


def test_admin_cannot_create_experiment_module(client, db_session_factory):
    create_user(db_session_factory, "module_admin", "admin")
    admin_token, _ = login(client, "module_admin")

    response = client.post(
        "/api/v1/experiments/modules",
        headers=auth_header(admin_token),
        json={"name": "管理员不应创建的模块"},
    )

    assert response.status_code == 403, response.text


def test_teacher_can_initialize_legacy_module_without_template(
    client, db_session_factory
):
    """历史孤立模块首次编辑时自动补齐空白 Notebook，且操作幂等。"""
    teacher = create_user(db_session_factory, "legacy_module_teacher", "teacher")
    teacher_token, _ = login(client, "legacy_module_teacher")

    with db_session_factory() as db:
        module = ExperimentModule(
            name="历史孤立实验",
            description="需要恢复编辑器",
            owner_id=teacher.id,
            status="draft",
        )
        db.add(module)
        db.commit()
        db.refresh(module)
        module_id = module.id

    first = client.post(
        f"/api/v1/experiments/modules/{module_id}/template",
        headers=auth_header(teacher_token),
    )
    assert first.status_code == 200, first.text
    template_id = first.json()["template_id"]
    assert template_id is not None

    second = client.post(
        f"/api/v1/experiments/modules/{module_id}/template",
        headers=auth_header(teacher_token),
    )
    assert second.status_code == 200, second.text
    assert second.json()["template_id"] == template_id


def test_student_cannot_read_draft_module(client, db_session_factory):
    """学生不能查看 draft 状态的实验模块"""
    create_user(db_session_factory, "teacher1", "teacher")
    create_user(db_session_factory, "student2", "student")
    d_tok, _ = login(client, "teacher1")
    s_tok, _ = login(client, "student2")

    m = client.post("/api/v1/experiments/modules", headers=auth_header(d_tok), json={
        "name": "Draft Module", "status": "draft",
    })
    assert m.status_code == 201
    mid = m.json()["id"]

    r = client.get("/api/v1/experiments/modules", headers=auth_header(s_tok))
    assert r.status_code == 200
    ids = [item["id"] for item in r.json()["items"]]
    assert mid not in ids


def test_module_publish_requires_template_ready(client, db_session_factory):
    """模块发布走专用端点；PATCH 不再能改 status"""
    create_user(db_session_factory, "teacher2", "teacher")
    d_tok, _ = login(client, "teacher2")

    m = client.post("/api/v1/experiments/modules", headers=auth_header(d_tok), json={
        "name": "To Publish", "status": "draft",
    })
    mid = m.json()["id"]

    # PATCH status 被拒绝（status 不在 Update Schema 中）
    r = client.patch(f"/api/v1/experiments/modules/{mid}", headers=auth_header(d_tok), json={
        "status": "published",
    })
    assert r.status_code == 422, r.text

    # 创建教师模块会自动绑定空白模板；模板尚无已发布版本时不能发布
    r = client.post(f"/api/v1/experiments/modules/{mid}/publish", headers=auth_header(d_tok))
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["code"] == "MODULE_TEMPLATE_NOT_READY"


def test_notebooks_deprecation_header(client, db_session_factory):
    """旧 notebooks API 返回 Deprecation 头"""
    create_user(db_session_factory, "student_dep", "student")
    tok, _ = login(client, "student_dep")
    r = client.get("/api/v1/notebooks/999", headers=auth_header(tok))
    assert r.headers.get("Deprecation") == "true"


def test_ensure_record_validation(client, db_session_factory):
    """ensure-for-lesson 不存在模板时返回 TEMPLATE_NOT_FOUND"""
    create_user(db_session_factory, "teacher_t", "teacher")
    create_user(db_session_factory, "student_s", "student")
    t_tok, _ = login(client, "teacher_t")
    s_tok, _ = login(client, "student_s")

    cid = create_course_db(
        db_session_factory, teacher_username="teacher_t", title="Test",
        status="published", visibility="public",
    )
    ch = client.post(f"/api/v1/courses/{cid}/chapters", headers=auth_header(t_tok), json={
        "title": "Ch1",
    })
    le = client.post(f"/api/v1/chapters/{ch.json()['id']}/lessons", headers=auth_header(t_tok), json={
        "title": "Lesson", "content_type": "markdown",
    })
    grant_course_students(db_session_factory, cid, ["student_s"])
    with db_session_factory() as db:
        from app.models import Lesson
        db.get(Lesson, le.json()["id"]).status = "published"
        db.commit()

    r = client.post(
        f"/api/v1/experiments/records/ensure-for-lesson/{le.json()['id']}",
        headers=auth_header(s_tok),
    )
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "EXPERIMENT_NOT_RELEASED"


def test_p0_4_teacher_submission_isolation(client, db_session_factory):
    """P0-4: 教师 A 不能看到教师 B 课程的实验提交"""
    # 创建教师 A 和课程 A
    teacher_a = create_user(db_session_factory, "t_iso_a", "teacher")
    create_user(db_session_factory, "s_iso_a", "student")
    t_a_tok, _ = login(client, "t_iso_a")
    s_a_tok, _ = login(client, "s_iso_a")

    # 教师 B 和课程 B
    create_user(db_session_factory, "t_iso_b", "teacher")
    create_user(db_session_factory, "s_iso_b", "student")
    t_b_tok, _ = login(client, "t_iso_b")
    s_b_tok, _ = login(client, "s_iso_b")

    # 教师 A 创建课程、章节、课时
    cid_a = create_course_db(
        db_session_factory, teacher_username="t_iso_a", title="教师A的课程",
        status="published", visibility="public",
    )
    client.post(f"/api/v1/courses/{cid_a}/enroll", headers=auth_header(s_a_tok))

    ch_a = client.post(f"/api/v1/courses/{cid_a}/chapters", headers=auth_header(t_a_tok), json={
        "title": "第一章", "order_index": 1,
    })
    chid_a = ch_a.json()["id"]

    # 需要创建模板才能创建课时（使用测试的 db_session_factory）
    from app.models import NotebookTemplate, NotebookTemplateVersion
    with db_session_factory() as db:
        tpl = NotebookTemplate(name="tpl_a", status="published", owner_id=teacher_a.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="abc",
            cells=[{"id": "c1", "type": "code", "source": "print(1)", "order": 0}],
            published_by_id=teacher_a.id,
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        db.commit()
        tpl_a_id = tpl.id

    les_a = client.post(f"/api/v1/chapters/{chid_a}/lessons", headers=auth_header(t_a_tok), json={
        "title": "课时A", "content_type": "markdown", "content": "# A",
        "order_index": 1,
    })
    lid_a = les_a.json()["id"]
    # 设置 template_id（LessonCreate schema 不含此字段，需单独更新）
    from app.database import SessionLocal as _SL
    from app.models import Lesson as _Lesson
    with db_session_factory() as db:
        lesson = db.get(_Lesson, lid_a)
        lesson.template_id = tpl_a_id
        db.commit()

    grant_experiment(db_session_factory, "lesson", lid_a, ["s_iso_a"])
    # 学生 A 创建实验记录并提交
    rec_a = client.post(f"/api/v1/experiments/records/ensure-for-lesson/{lid_a}",
                        headers=auth_header(s_a_tok))
    rid_a = rec_a.json()["id"]
    sub_a = client.post(f"/api/v1/experiments/records/{rid_a}/submit",
                        headers=auth_header(s_a_tok),
                        json={"client_request_id": "00000000-0000-0000-0000-000000000001"})
    assert sub_a.status_code == 201

    # 教师 A 可以查看自己课程的提交
    r_a = client.get("/api/v1/experiments/submissions", headers=auth_header(t_a_tok))
    assert r_a.status_code == 200
    items_a = r_a.json()["items"]
    assert len(items_a) >= 1, "教师 A 应该能看到自己课程的提交"

    # 教师 B 不应该看到教师 A 课程的提交（教师 B 没有任何课程）
    r_b = client.get("/api/v1/experiments/submissions", headers=auth_header(t_b_tok))
    assert r_b.status_code == 200
    items_b = r_b.json()["items"]
    assert len(items_b) == 0, f"教师 B 不应看到其他教师的提交，但看到了 {len(items_b)} 条"


def test_p0_4b_teacher_sees_own_module_submissions(client, db_session_factory):
    """回归：教师能看到自己实验模块（module 链路）的提交，其他教师不可见。

    曾按 Course.teacher_id 过滤教师可见提交，模块实验的 lesson_id 为 NULL、
    course 链路为空，所有模块实验提交被排除，教师端提交列表恒为空。
    """
    create_user(db_session_factory, "t_mod_a", "teacher")
    create_user(db_session_factory, "t_mod_b", "teacher")
    create_user(db_session_factory, "s_mod_a", "student")
    t_a_tok, _ = login(client, "t_mod_a")
    t_b_tok, _ = login(client, "t_mod_b")
    s_a_tok, _ = login(client, "s_mod_a")

    # 教师 A 创建实验模块（系统自动创建 Notebook 模板并绑定）
    mod = client.post("/api/v1/experiments/modules", headers=auth_header(t_a_tok),
                      json={"name": "模块A", "description": "desc"})
    assert mod.status_code == 201, mod.text
    mod_id = mod.json()["id"]
    tpl_id = mod.json()["template_id"]
    assert tpl_id, "创建模块应自动生成模板"

    # 发布模板版本 → 发布模块（与真实教师操作一致）
    pub_tpl = client.post(f"/api/v1/studio/templates/{tpl_id}/publish",
                          headers=auth_header(t_a_tok))
    assert pub_tpl.status_code == 201, pub_tpl.text
    pub_mod = client.post(f"/api/v1/experiments/modules/{mod_id}/publish",
                          headers=auth_header(t_a_tok))
    assert pub_mod.status_code == 200, pub_mod.text

    # 学生 A 创建模块实验记录并提交
    grant_experiment(db_session_factory, "module", mod_id, ["s_mod_a"])
    rec = client.post(f"/api/v1/experiments/records/ensure-for-module/{mod_id}",
                      headers=auth_header(s_a_tok))
    assert rec.status_code == 200, rec.text
    rid = rec.json()["id"]
    sub = client.post(f"/api/v1/experiments/records/{rid}/submit",
                      headers=auth_header(s_a_tok),
                      json={"client_request_id": "00000000-0000-0000-0000-000000000099"})
    assert sub.status_code == 201, sub.text
    sub_id = sub.json()["id"]

    # 教师 A 应能看到自己模块的提交
    r_a = client.get("/api/v1/experiments/submissions", headers=auth_header(t_a_tok))
    assert r_a.status_code == 200
    items_a = r_a.json()["items"]
    assert any(it["id"] == sub_id for it in items_a), \
        "教师 A 应能看到自己实验模块的提交"

    # 教师 B 不应看到教师 A 模块的提交
    r_b = client.get("/api/v1/experiments/submissions", headers=auth_header(t_b_tok))
    assert r_b.status_code == 200
    assert all(it["id"] != sub_id for it in r_b.json()["items"]), \
        "教师 B 不应看到其他教师模块的提交"


def test_s01_graded_record_normalizes_legacy_list_outputs_and_500_includes_request_id(
    client, db_session_factory
):
    """S01：历史列表格式 cells_outputs 不再触发 500；未预期 500 返回 X-Request-ID 且不泄露异常细节。"""
    seed_basic_environment(db_session_factory)
    create_user(db_session_factory, "s01_teacher", "teacher")
    student = create_user(db_session_factory, "s01_student", "student")
    t_tok, _ = login(client, "s01_teacher")
    s_tok, _ = login(client, "s01_student")

    mod = client.post(
        "/api/v1/experiments/modules",
        headers=auth_header(t_tok),
        json={"name": "Pandas 缺失值处理·基础实验", "description": "验证旧输出兼容"},
    )
    assert mod.status_code == 201, mod.text
    mod_id = mod.json()["id"]
    tpl_id = mod.json()["template_id"]

    saved = client.put(
        f"/api/v1/studio/templates/{tpl_id}/draft",
        headers=auth_header(t_tok),
        json={
            "draft_revision": 1,
            "cells": [
                {"id": "exercise", "type": "code", "source": "print(1)", "order": 0, "student_editable": True},
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    assert client.post(f"/api/v1/studio/templates/{tpl_id}/publish", headers=auth_header(t_tok)).status_code == 201
    assert client.post(f"/api/v1/experiments/modules/{mod_id}/publish", headers=auth_header(t_tok)).status_code == 200

    offering_id = grant_experiment(db_session_factory, "module", mod_id, ["s01_student"])
    ensured = client.post(
        f"/api/v1/experiments/records/ensure-for-module/{mod_id}?offering_id={offering_id}",
        headers=auth_header(s_tok),
    )
    assert ensured.status_code == 200, ensured.text
    record_id = ensured.json()["id"]

    # 模拟 dai_realistic_demo 历史数据：cells_outputs 的 cell 值为 list 而非 {outputs: [...]}
    with db_session_factory() as db:
        rec = db.get(ExperimentRecord, record_id)
        rec.status = "graded"
        rec.cells_outputs = {
            "exercise": [
                {"type": "stream", "name": "stdout", "text": "missing=3\n"},
            ]
        }
        db.commit()

    detail = client.get(
        f"/api/v1/experiments/records/{record_id}",
        headers=auth_header(s_tok),
    )
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "graded"
    exercise_cell = next(c for c in body["cells"] if c["id"] == "exercise")
    assert isinstance(exercise_cell["outputs"], dict)
    assert exercise_cell["outputs"]["outputs"][0]["text"] == "missing=3\n"

    # 验证全局 500 处理器附带 X-Request-ID 与 detail.fields.request_id 且不泄露堆栈/内部消息
    import asyncio
    from starlette.requests import Request
    from app.main import app as fastapi_app

    general_exception_handler = fastapi_app.exception_handlers[Exception]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/experiments/records/999",
        "headers": [(b"x-request-id", b"req-s01-trace-id")],
    }
    req = Request(scope)
    req.state.request_id = "req-s01-trace-id"
    resp = asyncio.run(general_exception_handler(req, RuntimeError("SECRET_DB_PASSWORD_LEAK")))
    assert resp.status_code == 500
    assert resp.headers.get("X-Request-ID") == "req-s01-trace-id"
    import json as _json
    err_body = _json.loads(resp.body.decode("utf-8"))
    assert err_body["detail"]["fields"]["request_id"] == "req-s01-trace-id"
    assert "SECRET_DB_PASSWORD_LEAK" not in resp.body.decode("utf-8")


def test_s05_catalog_and_detail_unify_open_window_status_and_allow_graded_readonly(
    client, db_session_factory
):
    """S05：列表与详情统一计算开放窗口（未开放/开放中/已截止），并在已截止时允许已评分记录只读查看。"""
    from datetime import datetime, timedelta, timezone
    from app.models.teaching import OfferingExperiment

    seed_basic_environment(db_session_factory)
    create_user(db_session_factory, "s05_teacher", "teacher")
    student = create_user(db_session_factory, "s05_student", "student")
    t_tok, _ = login(client, "s05_teacher")
    s_tok, _ = login(client, "s05_student")

    def _create_published_module(name: str) -> int:
        res = client.post(
            "/api/v1/experiments/modules",
            headers=auth_header(t_tok),
            json={"name": name, "description": "窗口测试"},
        )
        assert res.status_code == 201, res.text
        mid = res.json()["id"]
        tid = res.json()["template_id"]
        assert client.post(f"/api/v1/studio/templates/{tid}/publish", headers=auth_header(t_tok)).status_code == 201
        assert client.post(f"/api/v1/experiments/modules/{mid}/publish", headers=auth_header(t_tok)).status_code == 200
        return mid

    m_ended_started = _create_published_module("列表数据统计·已截止进行中")
    m_not_open = _create_published_module("未来开放实验")
    m_ended_graded = _create_published_module("历史已评分实验")

    off_ended = grant_experiment(db_session_factory, "module", m_ended_started, ["s05_student"])
    off_future = grant_experiment(db_session_factory, "module", m_not_open, ["s05_student"])
    off_graded = grant_experiment(db_session_factory, "module", m_ended_graded, ["s05_student"])

    # 先在窗口开放时创建 started / graded 两条记录，再把窗口调整为已截止/未开放
    r1 = client.post(
        f"/api/v1/experiments/records/ensure-for-module/{m_ended_started}?offering_id={off_ended}",
        headers=auth_header(s_tok),
    )
    assert r1.status_code == 200, r1.text
    r3 = client.post(
        f"/api/v1/experiments/records/ensure-for-module/{m_ended_graded}?offering_id={off_graded}",
        headers=auth_header(s_tok),
    )
    assert r3.status_code == 200, r3.text
    rec_graded_id = r3.json()["id"]

    now = datetime.now(timezone.utc)
    past_open = now - timedelta(days=20)
    past_due = now - timedelta(days=2)
    future_open = now + timedelta(days=3)
    future_due = now + timedelta(days=10)

    with db_session_factory() as db:
        db.get(ExperimentRecord, rec_graded_id).status = "graded"
        oe_ended = db.scalar(
            select(OfferingExperiment).where(
                OfferingExperiment.offering_id == off_ended,
                OfferingExperiment.entry_kind == "module",
                OfferingExperiment.entry_id == m_ended_started,
            )
        )
        oe_ended.opens_at = past_open
        oe_ended.deadline = past_due

        oe_future = db.scalar(
            select(OfferingExperiment).where(
                OfferingExperiment.offering_id == off_future,
                OfferingExperiment.entry_kind == "module",
                OfferingExperiment.entry_id == m_not_open,
            )
        )
        oe_future.opens_at = future_open
        oe_future.deadline = future_due

        oe_graded = db.scalar(
            select(OfferingExperiment).where(
                OfferingExperiment.offering_id == off_graded,
                OfferingExperiment.entry_kind == "module",
                OfferingExperiment.entry_id == m_ended_graded,
            )
        )
        oe_graded.opens_at = past_open
        oe_graded.deadline = past_due
        db.commit()

    catalog = client.get("/api/v1/experiments/modules/student-catalog", headers=auth_header(s_tok))
    assert catalog.status_code == 200, catalog.text
    by_id = {item["id"]: item for item in catalog.json()["items"]}

    # 已截止 + 进行中：列表与详情一致判定不可进入，并返回起止时间
    assert by_id[m_ended_started]["window_status"] == "ended"
    assert by_id[m_ended_started]["access_status"] == "ended"
    assert by_id[m_ended_started]["can_enter"] is False
    assert by_id[m_ended_started]["opens_at"] is not None
    assert by_id[m_ended_started]["deadline"] is not None
    blocked_ended = client.post(
        f"/api/v1/experiments/records/ensure-for-module/{m_ended_started}?offering_id={off_ended}",
        headers=auth_header(s_tok),
    )
    assert blocked_ended.status_code == 409
    assert blocked_ended.json()["detail"]["code"] == "EXPERIMENT_OUTSIDE_WINDOW"
    assert blocked_ended.json()["detail"]["fields"]["window_status"] == "ended"
    assert blocked_ended.json()["detail"]["fields"]["opens_at"] is not None
    assert blocked_ended.json()["detail"]["fields"]["deadline"] is not None

    # 未开放：列表与详情一致判定 not_open
    assert by_id[m_not_open]["window_status"] == "not_open"
    assert by_id[m_not_open]["access_status"] == "not_open"
    assert by_id[m_not_open]["can_enter"] is False
    blocked_future = client.post(
        f"/api/v1/experiments/records/ensure-for-module/{m_not_open}?offering_id={off_future}",
        headers=auth_header(s_tok),
    )
    assert blocked_future.status_code == 409
    assert blocked_future.json()["detail"]["code"] == "EXPERIMENT_OUTSIDE_WINDOW"
    assert blocked_future.json()["detail"]["fields"]["window_status"] == "not_open"

    # 已截止 + 已评分：列表可进入（read_only），详情返回 read_only=True
    assert by_id[m_ended_graded]["window_status"] == "ended"
    assert by_id[m_ended_graded]["access_status"] == "read_only"
    assert by_id[m_ended_graded]["can_enter"] is True
    ok_graded = client.post(
        f"/api/v1/experiments/records/ensure-for-module/{m_ended_graded}?offering_id={off_graded}",
        headers=auth_header(s_tok),
    )
    assert ok_graded.status_code == 200, ok_graded.text
    detail_graded = client.get(
        f"/api/v1/experiments/records/{ok_graded.json()['id']}",
        headers=auth_header(s_tok),
    )
    assert detail_graded.status_code == 200, detail_graded.text
    assert detail_graded.json()["read_only"] is True
    assert detail_graded.json()["window_status"] == "ended"


def test_t04_submission_detail_returns_original_task_requirements_and_contextual_source(
    client, db_session_factory
):
    """T04：批改提交详情返回原始实验任务要求、只读模板提示格（不含学生可编辑格）与有权限的源实验入口。"""
    from app.models import ExperimentSubmission, Lesson, NotebookTemplateVersion

    seed_basic_environment(db_session_factory)
    course_teacher = create_user(db_session_factory, "t04_course_teacher", "teacher")
    template_owner = create_user(db_session_factory, "t04_tpl_owner", "teacher")
    create_user(db_session_factory, "t04_student", "student")
    t_tok, _ = login(client, "t04_course_teacher")
    s_tok, _ = login(client, "t04_student")

    cid = create_course_db(
        db_session_factory,
        teacher_username="t04_course_teacher",
        title="Python 程序设计",
        status="published",
        visibility="public",
    )
    ch = client.post(f"/api/v1/courses/{cid}/chapters", headers=auth_header(t_tok), json={"title": "第 2 章"})
    les = client.post(
        f"/api/v1/chapters/{ch.json()['id']}/lessons",
        headers=auth_header(t_tok),
        json={
            "title": "条件判断与循环结构：动手实验",
            "content_type": "notebook",
            "content": "## 任务要求\n实现 1 到 n 的偶数求和。",
            "order_index": 1,
        },
    )
    lid = les.json()["id"]

    # 模板由另一位教师拥有（复现 #3630 场景：课程教师不能访问他人 Studio，但可进入自己课程管理页）
    with db_session_factory() as db:
        tpl = NotebookTemplate(name="循环结构模板", status="published", owner_id=template_owner.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id,
            version_number=1,
            sha256="t04-v1",
            cells=[
                {"id": "intro", "type": "markdown", "source": "### 背景说明\n仅教师只读说明", "order": 0, "student_editable": False, "source_hidden": False},
                {"id": "student_report", "type": "markdown", "source": "学生作答报告模板", "order": 1, "student_editable": True, "source_hidden": False},
                {"id": "hidden_init", "type": "markdown", "source": "隐藏说明", "order": 2, "student_editable": False, "source_hidden": True},
                {"id": "exercise", "type": "code", "source": "ans = 0", "order": 3, "student_editable": True, "source_hidden": False},
            ],
            published_by_id=template_owner.id,
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        lesson = db.get(Lesson, lid)
        lesson.template_id = tpl.id
        lesson.status = "published"
        db.commit()
        tpl_id = tpl.id

    offering_id = grant_experiment(db_session_factory, "lesson", lid, ["t04_student"], course_id=cid)
    rec = client.post(
        f"/api/v1/experiments/records/ensure-for-lesson/{lid}?offering_id={offering_id}",
        headers=auth_header(s_tok),
    )
    assert rec.status_code == 200, rec.text
    rid = rec.json()["id"]
    sub = client.post(
        f"/api/v1/experiments/records/{rid}/submit",
        headers=auth_header(s_tok),
        json={"client_request_id": "00000000-0000-0000-0000-000000000404"},
    )
    assert sub.status_code == 201, sub.text
    sub_id = sub.json()["id"]

    # 同时验证历史列表格式 outputs_snapshot 的归一化
    with db_session_factory() as db:
        row = db.get(ExperimentSubmission, sub_id)
        row.outputs_snapshot = {"exercise": [{"type": "stream", "name": "stdout", "text": "ok\n"}]}
        db.commit()

    detail = client.get(f"/api/v1/experiments/submissions/{sub_id}", headers=auth_header(t_tok))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["task_requirement"] == "## 任务要求\n实现 1 到 n 的偶数求和。"
    assert body["task_requirement_source"] == "lesson"
    assert [c["id"] for c in body["task_prompt_cells"]] == ["intro"]
    assert body["template_id"] == tpl_id
    # 课程教师无权管理他人模板 Studio，应落到有权限的课程管理入口
    assert body["source_experiment_status"] == "available"
    assert body["source_experiment_target"] == "course_manage"
    assert isinstance(body["outputs_snapshot"]["exercise"], dict)
    assert body["outputs_snapshot"]["exercise"]["outputs"][0]["text"] == "ok\n"

    student_view = client.get(f"/api/v1/experiments/submissions/{sub_id}", headers=auth_header(s_tok))
    assert student_view.status_code == 200
    assert student_view.json()["template_id"] is None
    assert student_view.json()["assessment_requirements"] is None
    assert student_view.json()["task_prompt_cells"] == []
    assert student_view.json()["entry_id"] == lid

    # 若模板归课程教师本人所有，则返回直接进入 Studio 的目标
    with db_session_factory() as db:
        db.get(NotebookTemplate, tpl_id).owner_id = course_teacher.id
        db.commit()
    detail_own = client.get(f"/api/v1/experiments/submissions/{sub_id}", headers=auth_header(t_tok))
    assert detail_own.status_code == 200, detail_own.text
    assert detail_own.json()["source_experiment_status"] == "available"
    assert detail_own.json()["source_experiment_target"] == "studio"
