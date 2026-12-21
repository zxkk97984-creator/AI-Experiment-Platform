"""E2E 种子数据——直接通过模型插入，绕过 API 认证。

幂等：按唯一标识（用户名/标题）检查，已存在则复用并跳过创建，可安全重复执行。
每次执行都会重置 E2E 学生的可变状态：考试提交、作业提交及其评分/异议、
实验记录（含执行与提交）、课时学习进度，保证 Playwright 每次都能重新走完
「开始 → 作答 → 交卷」「提交 → 判题」「运行 → 提交 → 评分」；
清理范围严格限定为本脚本创建的学生、课程与任务。

自 2026-10-12 起同时建立**授课安排（CourseOffering）**并把课程内任务挂到该 offering：
作业/考试列表与受众解析都以授课实例为范围，缺少 offering 的种子数据在真实全栈
E2E 里看不到任何考试（历史上该脚本缺少这一步）。
"""
# The script bootstraps backend imports after resolving the repository root.
# ruff: noqa: E402
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(ROOT))

# This script resets submissions. Never fall back to a developer's .env or
# reuse a production connection when a shell variable is missing.
if not (
    os.environ.get("DAI_ENVIRONMENT") == "development"
    and os.environ.get("DAI_MIGRATION_MODE") == "disposable"
    and os.environ.get("DAI_DATABASE_URL", "").strip()
):
    sys.exit("E2E 播种只允许显式指定开发测试库。请设置 DAI_ENVIRONMENT=development、"
             "DAI_MIGRATION_MODE=disposable 和专用 DAI_DATABASE_URL。")

from app.database import SessionLocal
from app.models import (
    User, Course, CourseEnrollment, Chapter, Lesson, LessonProgress,
    Assignment, JudgeQuestion, Submission, Exam, ExamQuestion,
    ExamSubmission, ExamAnswer, ExamGrade, CodeGrade,
    GradeAppeal, GradeOverride, Notification, NotificationRead,
    ExperimentModule, ExperimentRecord, ExperimentSubmission, KernelExecution,
    NotebookTemplate, NotebookTemplateVersion, AcademicTerm, CourseOffering, OfferingExperiment,
    CourseTeachingClass, TeachingClass,
)
from app.models.exam_event import ExamEvent
from app.security import hash_password
from app.services.offering_service import enroll_student
from app.services import grading_version_service as grading_versions
from app.services.grading_values import encode_value
from datetime import date, datetime, timedelta, timezone

db = SessionLocal()
now = datetime.now(timezone.utc)


def get_or_create(model, created_msg, **fields):
    """按 fields 中的唯一标识查询，存在则复用，不存在则创建并 flush。"""
    identity = {k: v for k, v in fields.items() if k in ("username", "title", "name")}
    obj = db.query(model).filter_by(**identity).first() if identity else None
    if obj:
        print(f"  [跳过] {created_msg}")
        return obj
    obj = model(**fields)
    db.add(obj)
    db.flush()
    print(f"  [创建] {created_msg} id={obj.id}")
    return obj


def purge_notifications(student_id, entity_kind, entity_ids):
    """删除派生通知及其已读回执，避免旧评分/异议在重跑后仍显示。"""
    if not entity_ids:
        return 0
    ids = [row.id for row in db.query(Notification.id).filter(
        Notification.recipient_id == student_id,
        Notification.entity_kind == entity_kind,
        Notification.entity_id.in_(entity_ids),
    ).all()]
    if not ids:
        return 0
    db.query(NotificationRead).filter(
        NotificationRead.notification_id.in_(ids),
    ).delete(synchronize_session=False)
    db.query(Notification).filter(Notification.id.in_(ids)).delete(synchronize_session=False)
    return len(ids)


def purge_code_grades(grade_ids, student_id, target_kind, target_ids):
    """按 异议/改分审计 → 通知 → AI 评分 的顺序清理，避免外键阻塞。"""
    if not grade_ids:
        return
    appeal_ids = {
        row.id for row in db.query(GradeAppeal.id).filter(
            GradeAppeal.code_grade_id.in_(grade_ids),
        ).all()
    }
    if target_ids:
        appeal_ids |= {
            row.id for row in db.query(GradeAppeal.id).filter(
                GradeAppeal.target_kind == target_kind,
                GradeAppeal.target_id.in_(target_ids),
            ).all()
        }
    purge_notifications(student_id, "grade_appeal", appeal_ids)
    purge_notifications(student_id, "code_grade", grade_ids)
    if appeal_ids:
        db.query(GradeAppeal).filter(GradeAppeal.id.in_(appeal_ids)).delete(
            synchronize_session=False,
        )
    db.query(GradeOverride).filter(
        GradeOverride.code_grade_id.in_(grade_ids),
    ).delete(synchronize_session=False)
    db.query(CodeGrade).filter(CodeGrade.id.in_(grade_ids)).delete(synchronize_session=False)


try:
    # ── 1. 用户（已存在则跳过；admin 密码以现有数据库为准） ──
    print("1. 用户")
    admin = get_or_create(User, "admin", username="admin", real_name="管理员",
                          role="admin", status="active",
                          password_hash=hash_password("Passw0rd!"))
    teacher = get_or_create(User, "teacher", username="teacher", real_name="测试教师",
                            role="teacher", status="active",
                            password_hash=hash_password("Passw0rd!"))
    student = get_or_create(User, "student", username="student", real_name="测试学生",
                            role="student", status="active",
                            password_hash=hash_password("Passw0rd!"))

    # ── 2. 课程 ──
    print("2. 课程")
    course = get_or_create(Course, "E2E 测试课程",
                           title="E2E 测试课程", description="Playwright E2E",
                           status="published", teacher_id=teacher.id)
    cid = course.id

    # ── 3. 选课（同一课程+学生已选则跳过） ──
    print("3. 学生选课")
    enroll = db.query(CourseEnrollment).filter_by(course_id=cid, student_id=student.id).first()
    if not enroll:
        db.add(CourseEnrollment(course_id=cid, student_id=student.id, status="enrolled"))
        db.flush()
        print(f"  [创建] 选课 course={cid} student={student.id}")
    else:
        print("  [跳过] 选课")

    # ── 3b. 授课安排（offering）：任务列表与受众都以它为范围 ──
    print("3b. 授课安排")
    term = db.query(AcademicTerm).filter_by(code="e2e-term").first()
    if not term:
        term = AcademicTerm(code="e2e-term", name="E2E 学期",
                            start_date=date.today(),
                            end_date=date.today() + timedelta(days=180),
                            status="active")
        db.add(term)
        db.flush()
        print(f"  [创建] 学期 id={term.id}")
    klass = db.query(TeachingClass).filter_by(code="e2e-class").first()
    if not klass:
        klass = TeachingClass(academic_term_id=term.id, code="e2e-class",
                              name="E2E 教学班", status="active")
        db.add(klass)
        db.flush()
        db.add(CourseTeachingClass(course_id=cid, teaching_class_id=klass.id))
        print(f"  [创建] 教学班 id={klass.id}")
    offering = db.query(CourseOffering).filter_by(course_id=cid, teacher_id=teacher.id,
                                                  status="active").first()
    if not offering:
        offering = CourseOffering(course_id=cid, academic_term_id=term.id,
                                  teaching_class_id=klass.id, code="e2e-offering",
                                  name="E2E 教学班", teacher_id=teacher.id,
                                  status="active")
        db.add(offering)
        db.flush()
        print(f"  [创建] 授课实例 id={offering.id}")
    else:
        offering.code = offering.code or "e2e-offering"
        offering.name = offering.name or "E2E 教学班"
    enroll_student(db, offering, student.id, origin="class")
    print(f"  [就绪] 学生已加入授课实例 offering={offering.id}")

    # ── 4. 章节 + 课时 ──
    print("4. 章节和课时")
    chapter = db.query(Chapter).filter_by(course_id=cid, title="第一章").first()
    if not chapter:
        chapter = Chapter(course_id=cid, title="第一章", order_index=1)
        db.add(chapter)
        db.flush()
        print(f"  [创建] 章节 id={chapter.id}")
    lesson = db.query(Lesson).filter_by(chapter_id=chapter.id, title="第一课").first()
    if not lesson:
        lesson = Lesson(chapter_id=chapter.id, title="第一课", content_type="markdown",
                        content="# 测试课时", status="published", order_index=1)
        db.add(lesson)
        db.flush()
        print(f"  [创建] 课时 id={lesson.id}")
    elif lesson.status != "published":
        lesson.status = "published"
    reset_progress = db.query(LessonProgress).filter_by(
        lesson_id=lesson.id, student_id=student.id,
    ).delete(synchronize_session=False)
    if reset_progress:
        print(f"  [清理] 课时学习进度 {reset_progress} 条")

    # ── 5. 作业 + 判题题目 ──
    print("5. 作业和判题题目")
    assignment = db.query(Assignment).filter_by(course_id=cid, title="E2E 测试作业").first()
    if not assignment:
        assignment = Assignment(course_id=cid, title="E2E 测试作业", status="published")
        db.add(assignment)
        db.flush()
        print(f"  [创建] 作业 id={assignment.id}")
    question = db.query(JudgeQuestion).filter_by(assignment_id=assignment.id, title="加法函数").first()
    if not question:
        question = JudgeQuestion(
            assignment_id=assignment.id,
            title="加法函数", function_name="add",
            public_cases=[{"args": [1, 2], "expected": 3}],
            hidden_tests="import user_code\n\ndef test_hidden():\n    assert user_code.add(1, 2) == 3\n",
            time_limit_ms=10000, memory_limit_mb=256,
        )
        db.add(question)
        db.flush()
        print(f"  [创建] 题目 id={question.id}")

    # 可信评分版本是自动判题的前置条件；缺失时 Worker 会按设计转人工复核。
    grading_version = grading_versions.active_version_for(
        db, question_kind="assignment", question_id=question.id,
    )
    if grading_version is None:
        payload = {
            "schema_version": 1,
            "entry_function": "add",
            "execution_model": "data_v1",
            "binary_cases": [{
                "id": "E2E-1",
                "input": encode_value((1, 2)),
                "expected": encode_value(3),
                "compare": {"kind": "literal"},
            }],
            "groups": [],
        }
        grading_version = grading_versions.create_draft(
            db,
            question_kind="assignment",
            question_id=question.id,
            payload=payload,
            entry_function="add",
            context_snapshot={"prompt": question.title},
            source_kind="manual",
            actor_id=teacher.id,
        )
        grading_versions.confirm_version(
            db, grading_version, actor_id=teacher.id, confirm_isolated_case_v2=True,
        )
        grading_versions.activate_version(db, grading_version, actor_id=teacher.id)
        print(f"  [创建] 可信评分版本 id={grading_version.id}")
    grading_versions.set_question_current_version(
        db,
        question_kind="assignment",
        question_id=question.id,
        version_id=grading_version.id,
    )

    # ── 5b. 清理 E2E 学生的历史作业提交 ──
    # 提交结果会进入只读态，且教师/AI 评分与异议累积后会污染后续验收；
    # 只删除本脚本作业题目下该学生的数据。
    print("5b. 清理历史作业提交")
    question_ids = [
        row.id for row in db.query(JudgeQuestion.id).filter_by(
            assignment_id=assignment.id,
        ).all()
    ]
    stale_submission_ids = [
        row.id for row in db.query(Submission.id).filter(
            Submission.question_id.in_(question_ids),
            Submission.student_id == student.id,
        ).all()
    ] if question_ids else []
    if stale_submission_ids:
        stale_grade_ids = [
            row.id for row in db.query(CodeGrade.id).filter(
                CodeGrade.submission_id.in_(stale_submission_ids),
            ).all()
        ]
        purge_code_grades(
            stale_grade_ids, student.id, "submission", stale_submission_ids,
        )
        db.query(Submission).filter(
            Submission.id.in_(stale_submission_ids),
        ).delete(synchronize_session=False)
        print(f"  [清理] 作业提交 {len(stale_submission_ids)} 条（含评分/异议）")
    else:
        print("  [跳过] 无历史作业提交")

    # ── 6. 考试 ──
    print("6. 考试")
    exam = db.query(Exam).filter_by(course_id=cid, title="E2E 测试考试").first()
    if not exam:
        exam = Exam(course_id=cid, title="E2E 测试考试", status="published",
                    duration_minutes=60)
        db.add(exam)
        db.flush()
        print(f"  [创建] 考试 id={exam.id}")
    eq = db.query(ExamQuestion).filter_by(exam_id=exam.id, prompt="1+1=?").first()
    if not eq:
        eq = ExamQuestion(
            exam_id=exam.id, question_type="single_choice",
            prompt="1+1=?",
            options={"A": "1", "B": "2", "C": "3", "D": "4"},
            correct_answer={"correct": ["B"]},
            points=10, order_index=1,
        )
        db.add(eq)
        db.flush()
        print(f"  [创建] 考试题目 id={eq.id}")

    # ── 6b. 清理 E2E 学生的历史考试提交 ──
    # (exam_id, student_id) 唯一约束意味着旧提交会让考试页直接进入只读结果态；
    # 只删除本脚本考试下该学生的数据，不触碰其他账号或其他考试的记录。
    print("6b. 清理历史考试提交")
    stale_ids = [
        row.id for row in db.query(ExamSubmission.id).filter_by(
            exam_id=exam.id, student_id=student.id,
        ).all()
    ]
    if stale_ids:
        answer_ids = [
            row.id for row in db.query(ExamAnswer.id).filter(
                ExamAnswer.submission_id.in_(stale_ids),
            ).all()
        ]
        if answer_ids:
            stale_grade_ids = [
                row.id for row in db.query(CodeGrade.id).filter(
                    CodeGrade.exam_answer_id.in_(answer_ids),
                ).all()
            ]
            purge_code_grades(
                stale_grade_ids, student.id, "exam_answer", answer_ids,
            )
        db.query(ExamEvent).filter(
            ExamEvent.submission_id.in_(stale_ids),
        ).delete(synchronize_session=False)
        db.query(ExamAnswer).filter(
            ExamAnswer.submission_id.in_(stale_ids),
        ).delete(synchronize_session=False)
        db.query(ExamGrade).filter_by(
            exam_id=exam.id, student_id=student.id,
        ).delete(synchronize_session=False)
        db.query(ExamSubmission).filter(
            ExamSubmission.id.in_(stale_ids),
        ).delete(synchronize_session=False)
        print(f"  [清理] 考试提交 {len(stale_ids)} 条（含答案/事件/评分）")
    else:
        print("  [跳过] 无历史考试提交")

    # ── 7. Notebook Template + 实验模块 ──
    print("7. Notebook Template 和实验模块")
    tpl = db.query(NotebookTemplate).filter_by(name="E2E 测试模板").first()
    if not tpl:
        tpl = NotebookTemplate(name="E2E 测试模板", description="E2E",
                               status="published", owner_id=teacher.id,
                               draft_cells=[], draft_revision=1)
        db.add(tpl)
        db.flush()
        print(f"  [创建] 模板 id={tpl.id}")

        version = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="e2e-seed-sha",
            cells=[{"id": "c1", "type": "code", "source": "print('hello e2e')",
                    "order": 0, "student_editable": True, "source_hidden": False}],
            cell_order=["c1"],
            published_by_id=teacher.id,
        )
        db.add(version)
        db.flush()
        tpl.current_version_id = version.id
        db.flush()
        print(f"  [创建] 模板版本 id={version.id}")

    # 教师默认每页 10 项。未发布的分页样例不绑定教学班，不出现在学生目录。
    for index in range(1, 11):
        name = f"E2E 分页草稿 {index:02d}"
        if not db.query(ExperimentModule.id).filter_by(owner_id=teacher.id, name=name).first():
            db.add(ExperimentModule(
                name=name, owner_id=teacher.id, status="draft",
                created_at=now - timedelta(days=1), updated_at=now - timedelta(days=1),
            ))
    db.flush()
    module = db.query(ExperimentModule).filter_by(name="E2E 测试实验", owner_id=teacher.id).first()
    if not module:
        module = ExperimentModule(name="E2E 测试实验", description="Playwright E2E",
                                  template_id=tpl.id, owner_id=teacher.id,
                                  status="published")
        db.add(module)
        db.flush()
        print(f"  [创建] 模块 id={module.id}")
    else:
        module.template_id = tpl.id
        module.owner_id = teacher.id
        module.status = "published"

    delivery = db.query(OfferingExperiment).filter_by(
        offering_id=offering.id, entry_kind="module", entry_id=module.id,
    ).first()
    if not delivery:
        delivery = OfferingExperiment(
            offering_id=offering.id,
            entry_kind="module",
            entry_id=module.id,
            template_version_id=tpl.current_version_id,
            status="published",
        )
        db.add(delivery)
        db.flush()
        print(f"  [创建] 实验发布记录 id={delivery.id}")
    else:
        delivery.template_version_id = tpl.current_version_id
        delivery.status = "published"

    # ── 8. 学生实验记录（每次重建，保证从 started 态重新走提交流程） ──
    # 上轮验收会发布评分并把记录推进到 graded，复用旧记录会让学生提交被拒。
    print("8. 学生实验记录")
    stale_record_ids = [
        row.id for row in db.query(ExperimentRecord.id).filter_by(
            module_id=module.id, student_id=student.id,
        ).all()
    ]
    if stale_record_ids:
        stale_runs = db.query(KernelExecution).filter(
            KernelExecution.record_id.in_(stale_record_ids),
        ).delete(synchronize_session=False)
        stale_submissions = db.query(ExperimentSubmission).filter(
            ExperimentSubmission.record_id.in_(stale_record_ids),
        ).delete(synchronize_session=False)
        db.query(ExperimentRecord).filter(
            ExperimentRecord.id.in_(stale_record_ids),
        ).delete(synchronize_session=False)
        print(
            f"  [清理] 实验记录 {len(stale_record_ids)} 条"
            f"（执行 {stale_runs} / 提交 {stale_submissions}）"
        )

    record = ExperimentRecord(
        module_id=module.id,
        offering_id=offering.id,
        scope_key=f"offering:{offering.id}",
        template_version_id=tpl.current_version_id,
        student_id=student.id,
        status="started",
        started_at=now,
        cells_sources={"c1": "print('hello e2e')"},
    )
    db.add(record)
    db.flush()
    print(f"  [创建] 实验记录 id={record.id}")

    # ── 9. 任务挂到授课实例（受众/列表范围） ──
    print("9. 任务归属授课实例")
    bound = 0
    for task in (assignment, exam):
        if task.offering_id is None:
            task.offering_id = offering.id
            bound += 1
    print(f"  [就绪] 已绑定 {bound} 个任务到 offering={offering.id}")

    db.commit()
    print("\n[创建] 种子数据就绪！")

except Exception as e:
    db.rollback()
    print(f"失败: {e}")
    raise
finally:
    db.close()
