# -*- coding: utf-8 -*-
"""播种后校验：表计数、外键抽查、状态分布、幂等断言（评审 3.7）。"""
from __future__ import annotations

import logging
import math

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import (
    AcademicTerm, AdministrativeClass, AdministrativeClassMembership, Major,
    Announcement,
    Assignment,
    AssignmentAudienceStudent,
    Chapter,
    CodeGrade,
    Course,
    CourseEnrollment,
    CourseTeachingClass,
    CourseWhitelistStudent,
    EnvironmentBuildJob,
    EnvironmentVersion,
    Exam,
    ExamAnswer,
    ExamGrade,
    ExamQuestion,
    ExamSubmission,
    ExperimentModule,
    ExperimentRecord,
    ExperimentSubmission,
    Gradebook,
    GradebookAdjustment,
    GradebookCategory,
    GradebookColumn,
    GradebookEntry,
    GradebookSnapshot,
    JudgeGradingVersion,
    JudgeQuestion,
    Lesson,
    LessonProgress,
    NotebookTemplate,
    NotebookTemplateVersion,
    QuestionRubric,
    Submission,
    StorageObject,
    TeachingClass,
    TeachingClassStudent,
    User,
)
from app.models.teaching import CourseOffering, OfferingEnrollment, OfferingExperiment
from .marks import all_marks

logger = logging.getLogger("dai.seed_demo.verify")


from app.models import ExamAudienceStudent, LabAssessment, LabRun

MARKED_MODELS = {
    "lab_assessments": LabAssessment,
    "lab_runs": LabRun,
    "exam_audience_students": ExamAudienceStudent,
    "users": User,
    "academic_terms": AcademicTerm,
    "majors": Major,
    "administrative_classes": AdministrativeClass,
    "administrative_class_memberships": AdministrativeClassMembership,
    "teaching_classes": TeachingClass,
    "teaching_class_students": TeachingClassStudent,
    "course_teaching_classes": CourseTeachingClass,
    "course_offerings": CourseOffering,
    "offering_enrollments": OfferingEnrollment,
    "courses": Course,
    "chapters": Chapter,
    "lessons": Lesson,
    "course_enrollments": CourseEnrollment,
    "course_whitelist_students": CourseWhitelistStudent,
    "lesson_progress": LessonProgress,
    "assignments": Assignment,
    "assignment_audience_students": AssignmentAudienceStudent,
    "judge_questions": JudgeQuestion,
    "judge_grading_versions": JudgeGradingVersion,
    "submissions": Submission,
    "question_rubrics": QuestionRubric,
    "code_grades": CodeGrade,
    "exams": Exam,
    "exam_questions": ExamQuestion,
    "exam_submissions": ExamSubmission,
    "exam_answers": ExamAnswer,
    "gradebooks": Gradebook,
    "gradebook_categories": GradebookCategory,
    "gradebook_columns": GradebookColumn,
    "gradebook_entries": GradebookEntry,
    "gradebook_adjustments": GradebookAdjustment,
    "notebook_templates": NotebookTemplate,
    "notebook_template_versions": NotebookTemplateVersion,
    "experiment_modules": ExperimentModule,
    "offering_experiments": OfferingExperiment,
    "experiment_records": ExperimentRecord,
    "experiment_submissions": ExperimentSubmission,
    "announcements": Announcement,
    "announcement_reads": None,  # no standalone ORM model is needed here
}


def count(db: Session, model) -> int:
    return int(db.scalar(select(func.count()).select_from(model)) or 0)


def verify_demo_data(db: Session) -> dict:
    """运行播种后校验；返回各表计数。失败抛 RuntimeError。"""
    marks = all_marks(db)
    counts = {
        "users": count(db, User),
        "academic_terms": count(db, AcademicTerm),
        "majors": count(db, Major),
        "administrative_classes": count(db, AdministrativeClass),
        "administrative_class_memberships": count(db, AdministrativeClassMembership),
        "teaching_classes": count(db, TeachingClass),
        "teaching_class_students": count(db, TeachingClassStudent),
        "course_offerings": count(db, CourseOffering),
        "offering_enrollments": count(db, OfferingEnrollment),
        "courses": count(db, Course),
        "chapters": count(db, Chapter),
        "lessons": count(db, Lesson),
        "course_enrollments": count(db, CourseEnrollment),
        "course_whitelist_students": count(db, CourseWhitelistStudent),
        "lesson_progress": count(db, LessonProgress),
        "assignments": count(db, Assignment),
        "judge_questions": count(db, JudgeQuestion),
        "submissions": count(db, Submission),
        "judge_grading_versions": count(db, JudgeGradingVersion),
        "exams": count(db, Exam),
        "exam_questions": count(db, ExamQuestion),
        "exam_submissions": count(db, ExamSubmission),
        "exam_answers": count(db, ExamAnswer),
        "exam_grades": count(db, ExamGrade),
        "gradebooks": count(db, Gradebook),
        "gradebook_categories": count(db, GradebookCategory),
        "gradebook_columns": count(db, GradebookColumn),
        "gradebook_entries": count(db, GradebookEntry),
        "gradebook_adjustments": count(db, GradebookAdjustment),
        "gradebook_snapshots": count(db, GradebookSnapshot),
        "notebook_templates": count(db, NotebookTemplate),
        "notebook_template_versions": count(db, NotebookTemplateVersion),
        "experiment_modules": count(db, ExperimentModule),
        "offering_experiments": count(db, OfferingExperiment),
        "experiment_records": count(db, ExperimentRecord),
        "experiment_submissions": count(db, ExperimentSubmission),
        "question_rubrics": count(db, QuestionRubric),
        "code_grades": count(db, CodeGrade),
        "announcements": count(db, Announcement),
        "storage_objects": count(db, StorageObject),
        "environment_versions": count(db, EnvironmentVersion),
        "environment_build_jobs": count(db, EnvironmentBuildJob),
    }

    errors: list[str] = []
    # 基础断言：核心实体必须存在
    if counts["users"] < 64:
        errors.append(f"用户数不足 64：{counts['users']}")
    if counts["administrative_classes"] < 6:
        errors.append(f"行政班数不足 6：{counts['administrative_classes']}")
    if counts["administrative_class_memberships"] < 60:
        errors.append(f"行政班成员数不足 60：{counts['administrative_class_memberships']}")
    if counts["courses"] < 8:
        errors.append(f"课程数不足 8：{counts['courses']}")
    if counts["course_offerings"] < 8:
        errors.append(f"课程教学班数不足 8：{counts['course_offerings']}")
    if counts["course_whitelist_students"] < 3:
        errors.append(f"课程白名单数不足 3：{counts['course_whitelist_students']}")
    if counts["assignments"] < 10:
        errors.append(f"作业数不足 10：{counts['assignments']}")
    restricted = db.scalar(select(func.count()).select_from(Assignment).where(
        Assignment.audience_mode != "all_enrolled")) or 0
    if restricted < 1:
        errors.append("缺少限制发布范围的作业场景")
    if counts["submissions"] < 200:
        errors.append(f"提交数不足 200：{counts['submissions']}")
    if counts["exams"] < 4:
        errors.append(f"考试数不足 4：{counts['exams']}")
    if counts["code_grades"] < 100:
        errors.append(f"AI 评分记录不足 100：{counts['code_grades']}")
    if counts["judge_grading_versions"] < 1:
        errors.append("缺少可自动判题的可信评分版本")
    if counts["offering_experiments"] < 1:
        errors.append("缺少已发布到班级的实验")
    if counts["gradebooks"] < 1:
        errors.append(f"成绩册数不足 1：{counts['gradebooks']}")
    if counts["gradebook_snapshots"] < 2:
        errors.append(f"成绩册历史快照不足 2：{counts['gradebook_snapshots']}")
    makeup_count = db.scalar(
        select(func.count()).select_from(Exam).where(Exam.makeup_for_id.is_not(None))
    ) or 0
    if makeup_count != 1:
        errors.append(f"补考关联数应为 1：{makeup_count}")
    invalid_makeup = db.scalar(
        select(func.count()).select_from(Exam).where(
            Exam.makeup_for_id.is_not(None),
            ~Exam.makeup_rule.in_(("highest", "replace", "capped")),
        )
    ) or 0
    if invalid_makeup:
        errors.append(f"存在 {invalid_makeup} 条非法补考规则")
    exam_kinds = set(db.scalars(select(Exam.exam_kind).distinct()).all())
    if not {"quiz", "midterm", "final"}.issubset(exam_kinds):
        errors.append(f"考试类型覆盖不足：{sorted(exam_kinds)}")

    # Demo 用户角色闭集：只检查本次登记的 Demo 用户，不误伤同库中的其他租户/测试用户。
    demo_user_ids = marks.get("users", [])
    if demo_user_ids:
        invalid_roles = db.execute(
            select(User.username, User.role)
            .where(User.id.in_(demo_user_ids), ~User.role.in_(("student", "teacher", "admin")))
        ).all()
        if invalid_roles:
            errors.append(f"Demo 用户存在非法角色: {invalid_roles}")

    # 所有权登记必须可追溯：未知表名或已被外部删除的标记一律报警，防止
    # reset-demo 静默漏删/误删。announcement_reads 是派生表，使用专门查询。
    for table_name, row_ids in marks.items():
        if table_name not in MARKED_MODELS:
            errors.append(f"demo_seed_marks 存在未允许的表: {table_name}")
            continue
        if table_name == "announcement_reads":
            if row_ids:
                placeholders = ",".join(f":id{i}" for i in range(len(row_ids)))
                existing = {
                    int(row[0])
                    for row in db.execute(
                        text(f"SELECT id FROM announcement_reads WHERE id IN ({placeholders})"),
                        {f"id{i}": value for i, value in enumerate(row_ids)},
                    ).all()
                }
                missing = sorted(set(row_ids) - existing)
                if missing:
                    errors.append(f"Demo 标记引用不存在的 announcement_reads: {missing[:10]}")
            continue
        model = MARKED_MODELS[table_name]
        if model is None or not row_ids:
            continue
        existing_ids = set(
            db.scalars(select(model.id).where(model.id.in_(row_ids))).all()
        )
        missing = sorted(set(row_ids) - existing_ids)
        if missing:
            errors.append(f"Demo 标记引用不存在的 {table_name}: {missing[:10]}")

    # Seed 不生成上传型文件：封面使用明确的 data URI 兼容数据，Notebook/实验
    # 内容写入 JSON 字段，Studio 目录字段保持空值；因此本轮不应新增 StorageObject。
    # 非 Demo 的既有 StorageObject 不参与此断言，也不会被 reset-demo 触碰。
    if marks.get("storage_objects"):
        errors.append("当前 Demo seed 不应登记 StorageObject 上传文件")

    # 环境控制面只做状态不变量校验，不创建/修复环境数据。
    succeeded_with_error = db.scalar(
        select(func.count()).select_from(EnvironmentBuildJob).where(
            EnvironmentBuildJob.status == "succeeded",
            (EnvironmentBuildJob.error_code.is_not(None) | EnvironmentBuildJob.error_message.is_not(None)),
        )
    ) or 0
    if succeeded_with_error:
        errors.append(f"存在 {succeeded_with_error} 条 succeeded 但残留错误的环境任务")
    available_without_digest = db.scalar(
        select(func.count()).select_from(EnvironmentVersion).where(
            EnvironmentVersion.status == "available",
            EnvironmentVersion.image_digest.is_(None),
        )
    ) or 0
    if available_without_digest:
        errors.append(f"存在 {available_without_digest} 个 available 但无 image_digest 的环境版本")
    queued_without_job = db.scalar(
        select(func.count()).select_from(EnvironmentVersion).where(
            EnvironmentVersion.status == "queued",
            ~select(EnvironmentBuildJob.id).where(
                EnvironmentBuildJob.environment_version_id == EnvironmentVersion.id,
                EnvironmentBuildJob.status.in_(("queued", "building")),
            ).exists(),
        )
    ) or 0
    if queued_without_job:
        errors.append(f"存在 {queued_without_job} 个 queued 环境版本没有活动构建任务")

    # 状态抽查：真实/Fixture 判题都不应残留 system_error
    # （技术债修复：占位 digest / Docker 级失败必须降级 Fixture，不得写坏状态）
    demo_submission_ids = marks.get("submissions", [])
    syserr = db.scalar(
        select(func.count()).select_from(Submission).where(
            Submission.id.in_(demo_submission_ids),
            Submission.status == "system_error",
        )
    ) or 0
    if syserr:
        errors.append(f"存在 {syserr} 条 system_error 提交（判题降级链路异常）")

    demo_exam_answer_ids = marks.get("exam_answers", [])
    exam_syserr = db.scalar(
        select(func.count()).select_from(ExamAnswer).where(
            ExamAnswer.id.in_(demo_exam_answer_ids),
            ExamAnswer.grading_status == "system_error",
        )
    ) or 0
    if exam_syserr:
        errors.append(f"存在 {exam_syserr} 条 system_error 考试答案（不得生成 ExamGrade）")

    # QA-004：演示答卷必须来自冻结快照，客观题分数由正式评分函数得出；
    # 代码题必须绑定当时冻结的可信版本。不能靠今天题目的分值或固定满分回填。
    from app.services.exam_service import score_non_code_answer
    from app.services.grading_version_service import version_id_from_map_entry

    demo_exam_submissions = list(db.scalars(
        select(ExamSubmission).where(ExamSubmission.id.in_(marks.get("exam_submissions", [])))
    ).all()) if marks.get("exam_submissions") else []
    questions_by_exam: dict[int, dict[int, ExamQuestion]] = {}
    for submission in demo_exam_submissions:
        if submission.exam_id not in questions_by_exam:
            questions_by_exam[submission.exam_id] = {
                q.id: q for q in db.scalars(
                    select(ExamQuestion).where(ExamQuestion.exam_id == submission.exam_id)
                ).all()
            }
        questions = questions_by_exam[submission.exam_id]
        mapping = submission.grading_version_map
        if not isinstance(mapping, dict) or not mapping:
            errors.append(f"考试提交 {submission.id} 缺少开始时冻结的评分/分值快照")
            continue
        for qid, question in questions.items():
            entry = mapping.get(str(qid))
            points = entry.get("points") if isinstance(entry, dict) else None
            if points is None or not math.isfinite(float(points)) or float(points) <= 0:
                errors.append(f"考试提交 {submission.id} 缺少题目 {qid} 的冻结分值")
            if question.question_type == "code":
                version_id = version_id_from_map_entry(entry)
                if version_id is None:
                    errors.append(f"自动评分代码题 {qid} 在提交 {submission.id} 缺少冻结可信版本")
        for answer in db.scalars(
            select(ExamAnswer).where(ExamAnswer.submission_id == submission.id)
        ).all():
            question = questions.get(answer.question_id)
            if question is None:
                continue
            entry = mapping.get(str(answer.question_id))
            if question.question_type == "code":
                expected_version = version_id_from_map_entry(entry)
                if expected_version is not None and answer.grading_version_id != expected_version:
                    errors.append(
                        f"考试答案 {answer.id} 的版本 {answer.grading_version_id} 与提交冻结版本 {expected_version} 不一致"
                    )
            elif answer.grading_status == "completed" and answer.score is not None:
                frozen = float(entry.get("points")) if isinstance(entry, dict) and entry.get("points") is not None else question.points
                expected_score = score_non_code_answer(question, answer, points=frozen)
                if abs(float(answer.score) - float(expected_score)) > 0.001:
                    errors.append(
                        f"考试答案 {answer.id}（题 {answer.question_id}）得分 {answer.score} 与冻结分值正式评分 {expected_score} 不一致"
                    )

    demo_exam_submission_ids = marks.get("exam_submissions", [])
    grade_missing = db.scalar(
        select(func.count()).select_from(ExamSubmission).where(
            ExamSubmission.id.in_(demo_exam_submission_ids),
            ExamSubmission.status == "graded",
            ExamSubmission.score.is_not(None),
            ~select(ExamGrade.id).where(
                ExamGrade.exam_id == ExamSubmission.exam_id,
                ExamGrade.student_id == ExamSubmission.student_id,
            ).exists(),
        )
    ) or 0
    if grade_missing:
        errors.append(f"存在 {grade_missing} 条 graded 考试提交没有 ExamGrade 汇总")

    for submission in demo_exam_submissions:
        if submission.status not in ("graded", "submitted"):
            continue
        answers = list(db.scalars(
            select(ExamAnswer).where(ExamAnswer.submission_id == submission.id)
        ).all())
        if submission.status == "graded":
            if any(a.grading_status != "completed" or a.score is None for a in answers):
                errors.append(f"graded 考试提交 {submission.id} 仍有未完成或无分的题目")
                continue
            # 与正式 finalizer 相同：先取 SQL FLOAT 合计，再十进制四舍五入到一位。
            raw_total = db.scalar(
                select(func.sum(ExamAnswer.score)).where(ExamAnswer.submission_id == submission.id)
            )
            from decimal import Decimal, ROUND_HALF_UP
            total = float(Decimal(str(raw_total or 0)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
            if submission.score is None or abs(float(submission.score) - total) > 0.01:
                errors.append(f"graded 考试提交 {submission.id} 总分 {submission.score} 与逐题合计 {total} 不一致")
            grade = db.scalar(select(ExamGrade).where(
                ExamGrade.exam_id == submission.exam_id, ExamGrade.student_id == submission.student_id,
            ))
            if grade is None or abs(float(grade.score) - total) > 0.01:
                errors.append(f"graded 考试提交 {submission.id} 的 ExamGrade 与逐题合计 {total} 不一致")
        elif submission.status == "submitted":
            if submission.score is not None:
                errors.append(f"submitted 考试提交 {submission.id} 不应提前暴露总分")
            has_grade = db.scalar(select(ExamGrade.id).where(
                ExamGrade.exam_id == submission.exam_id, ExamGrade.student_id == submission.student_id,
            ))
            if has_grade is not None:
                errors.append(f"submitted 考试提交 {submission.id} 不应生成 ExamGrade")

    review_with_grade = db.scalar(
        select(func.count()).select_from(ExamSubmission)
        .join(
            ExamGrade,
            (ExamGrade.exam_id == ExamSubmission.exam_id)
            & (ExamGrade.student_id == ExamSubmission.student_id),
        )
        .where(
            ExamSubmission.id.in_(demo_exam_submission_ids),
            ExamSubmission.status == "review_required",
        )
    ) or 0
    if review_with_grade:
        errors.append(f"存在 {review_with_grade} 条 review_required 提交错误生成 ExamGrade")

    # 唯一键抽查：用户名无重复
    dup = db.execute(
        text("SELECT username, COUNT(*) c FROM users GROUP BY username HAVING c > 1")
    ).all()
    if dup:
        errors.append(f"用户名重复: {dup}")

    # 白名单课程必须存在且仅白名单学生可见（权限场景）
    whitelist_course = db.scalar(
        select(Course).where(Course.title == "AI 创新实践（白名单）")
    )
    if whitelist_course is None:
        errors.append("缺少白名单课程：AI 创新实践（白名单）")
    else:
        if whitelist_course.visibility != "whitelist":
            errors.append("白名单课程 visibility 不是 whitelist")
        if whitelist_course.status != "published":
            errors.append("白名单课程未发布")

    demo_assignment_ids, demo_exam_ids = marks.get("assignments", []), marks.get("exams", [])
    unbound_tasks = 0
    if demo_assignment_ids:
        unbound_tasks += db.scalar(select(func.count()).select_from(Assignment).where(
            Assignment.id.in_(demo_assignment_ids), Assignment.offering_id.is_(None))) or 0
    if demo_exam_ids:
        unbound_tasks += db.scalar(select(func.count()).select_from(Exam).where(
            Exam.id.in_(demo_exam_ids), Exam.offering_id.is_(None))) or 0
    if unbound_tasks:
        errors.append(f"存在 {unbound_tasks} 个未绑定课程教学班的作业或考试")

    # 外键抽查：随机查询存在性
    orphan = db.execute(
        text("SELECT COUNT(*) FROM lessons l LEFT JOIN chapters c ON l.chapter_id = c.id WHERE c.id IS NULL")
    ).scalar()
    if orphan:
        errors.append(f"课时存在悬空章节引用: {orphan}")

    demo_course_ids = marks.get("courses", [])
    course_teacher_errors = db.scalar(
        select(func.count())
        .select_from(Course)
        .join(User, User.id == Course.teacher_id)
        .where(Course.id.in_(demo_course_ids), User.role != "teacher")
    ) or 0
    if course_teacher_errors:
        errors.append(f"存在 {course_teacher_errors} 门课程未由 teacher 负责")

    if errors:
        raise RuntimeError("Demo 数据校验失败: " + "; ".join(errors))
    return counts
