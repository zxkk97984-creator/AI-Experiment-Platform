"""章节活动列表与关联候选：查询按类型批量执行，不随活动数线性增长。"""

from sqlalchemy import event

from app import models
from app.models.course_material import ChapterActivityLink
from app.models.teaching import OfferingExperiment
from conftest import make_template_version, seed_basic_environment
import test_course_materials

context = test_course_materials.context
request = test_course_materials.request


def _add_group(db, ctx, version, index):
    course_id, offering_id = ctx["cid"], ctx["offering"]
    targets = {
        "exam": models.Exam(course_id=course_id, offering_id=offering_id, title=f"考试{index}", status="published"),
        "lesson": models.Lesson(chapter_id=ctx["chapter"], title=f"课时{index}", content_type="notebook",
                                status="published"),
        "assignment": models.Assignment(course_id=course_id, offering_id=offering_id,
                                        title=f"作业{index}", status="published"),
        "module": models.ExperimentModule(name=f"模块{index}", status="published"),
    }
    db.add_all(targets.values())
    db.flush()
    for order, (kind, target) in enumerate(targets.items()):
        if kind in ("lesson", "module"):
            db.add(OfferingExperiment(offering_id=offering_id, entry_kind=kind, entry_id=target.id,
                                      template_version_id=version, status="published"))
        db.add(ChapterActivityLink(offering_id=offering_id, chapter_id=ctx["chapter"],
                                   order_index=index * 4 + order, **{f"{kind}_id": target.id}))
    return targets


def test_chapter_queries_scale_by_kind_and_keep_delivery_scopes(client, context, db_session_factory):
    seed_basic_environment(db_session_factory)
    version = make_template_version(db_session_factory)
    engine = db_session_factory.kw["bind"]
    base = f"/offerings/{context['offering']}"
    cases = [
        ("material-student", "/chapter-activities"),
        ("material-teacher", "/chapter-activities"),
        ("material-teacher", "/chapter-activity-options"),
    ]

    def measure(groups):
        counts = []
        for who, endpoint in cases:
            count = 0

            def capture(conn, cursor, statement, parameters, execution, many):
                nonlocal count
                if statement.lstrip().upper().startswith("SELECT"):
                    count += 1

            event.listen(engine, "before_cursor_execute", capture)
            try:
                response = request(client, context, "get", base + endpoint, who=who)
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            assert response.status_code == 200, response.text
            items = response.json()
            assert len(items) == 4 * groups
            assert {row["title"] for row in items} == {
                f"{label}{i}" for i in range(groups) for label in ("课时", "模块", "作业", "考试")
            }
            if endpoint == "/chapter-activities":
                assert [row["target_type"] for row in items] == ["exam", "lesson", "assignment", "module"] * groups
                assert all(f"offering_id={context['offering']}" in row["route"] for row in items)
            counts.append(count)
        return counts

    with db_session_factory.begin() as db:
        _add_group(db, context, version, 0)
    small = measure(1)
    with db_session_factory.begin() as db:
        for index in range(1, 6):
            _add_group(db, context, version, index)
    large = measure(6)
    assert large == small, (small, large)


def test_mixed_chapter_targets_respect_individual_publication_rules(client, context, db_session_factory):
    seed_basic_environment(db_session_factory)
    version = make_template_version(db_session_factory)
    student = context["users"]["material-student"].id
    with db_session_factory.begin() as db:
        first = _add_group(db, context, version, 0)
        second = _add_group(db, context, version, 1)
        first["assignment"].audience_mode = "whitelist_only"
        first["exam"].audience_mode = "whitelist_only"
        db.add(models.ExamAudienceStudent(exam_id=first["exam"].id, student_id=student, kind="include"))
        second["exam"].status = "draft"
        second["lesson"].status = "draft"
        db.query(OfferingExperiment).filter_by(offering_id=context["offering"], entry_kind="module",
                                               entry_id=first["module"].id).one().status = "draft"

    base = f"/offerings/{context['offering']}"
    rows = request(client, context, "get", base + "/chapter-activities", who="material-student")
    assert rows.status_code == 200, rows.text
    assert [row["title"] for row in rows.json()] == ["考试0", "课时0", "作业1", "模块1"]
    options = request(client, context, "get", base + "/chapter-activity-options", who="material-teacher")
    assert options.status_code == 200, options.text
    statuses = {row["title"]: row["status"] for row in options.json()}
    assert len(statuses) == 8
    assert statuses["模块0"] == "draft"
    assert statuses["课时1"] == "published"  # 候选展示授课班发布状态，不是源课时状态。
