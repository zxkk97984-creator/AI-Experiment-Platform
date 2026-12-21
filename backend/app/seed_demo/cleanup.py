# -*- coding: utf-8 -*-
"""--reset-demo：仅按 demo_seed_marks 登记删除（评审 3）。

所有权以登记表为准：未登记业务行绝不删除（即使用户手动给 Demo 题目提交过）。
按外键拓扑逆序分批 DELETE，只对登记过的 (table_name, row_id) 执行；
外键阻断（未登记子行引用 Demo 行）时整体回滚并报告，绝不部分删除。

例外：
- 站内通知 / 通知已读 / 用户偏好属于 API 使用过程中自动产生的运行态数据，
  不是用户手工业务数据；重置时会一并清理“引用 Demo 用户”的这些行。
- grade_overrides 是教师对 Demo 成绩的复核/改分审计；若不清理会永久阻塞
  code_grades 删除，导致 --reset-demo 无法工作。重置时仅清理“引用已登记
  Demo code_grades”的改分审计，不触碰其他非 Demo 改分记录。
- exam_grades 是考试成绩汇总表，由运行时 finalizer 或 Demo seed 的可发布条件
  汇总产生；重置时清理引用已登记 Demo exams 的汇总行，避免删除考试时被外键阻断。
- 环境控制面保留，但其可空的审计用户引用在删除 Demo 用户前置空，避免历史构建
  任务或环境版本阻塞演示数据重建。
"""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.orm import Session

from .marks import all_marks, clear_marks, ensure_marks_table, validate_mark_tables

logger = logging.getLogger("dai.seed_demo.cleanup")

# 删除顺序：子表先于父表（外键拓扑逆序）。
# 依据 app/models/__init__.py 的外键定义核对：
# - code_grades -> submissions/exam_answers/question_rubrics
# - question_rubrics -> judge_questions/exam_questions
# - course_enrollments/course_teaching_classes -> courses
# - teaching_class_students -> teaching_classes；lessons -> chapters -> courses
DELETE_ORDER = [
    "grade_overrides",              # -> code_grades, users
    "code_grades",                  # -> submissions/exam_answers, question_rubrics
    "judge_grading_versions",       # -> judge_questions/exam_questions/question_rubrics
    "question_rubrics",             # -> judge_questions/exam_questions
    "submissions",                  # -> judge_questions, users, environment_versions
    "exam_answers",                 # -> exam_submissions, exam_questions
    "exam_submissions",             # -> exams, users
    "exam_grades",                  # -> exams, users（API 派生汇总）
    "gradebook_entries",            # -> gradebook_columns, users
    "gradebook_adjustments",        # -> gradebooks, users
    "gradebook_columns",            # -> gradebook_categories, users
    "gradebook_categories",         # -> gradebooks
    "gradebooks",                   # -> course_offerings
    "experiment_submissions",       # -> experiment_records, users
    "offering_experiments",         # -> course_offerings, notebook_template_versions
    "lab_runs",
    "lab_assessments",
    "experiment_records",           # -> lessons/modules, notebook_template_versions, users
    "lesson_progress",              # -> lessons, users
    "course_whitelist_students",    # -> courses, users
    "announcement_reads",           # -> announcements, users
    "announcements",                # -> courses, users
    "experiment_modules",           # -> notebook_templates, users
    "lessons",                      # -> chapters, notebook_templates
    "judge_questions",              # -> assignments
    "exam_audience_students",
    "exam_questions",               # -> exams
    "assignment_audience_students", # -> assignments, users
    "assignments",                  # -> courses, users
    "exams",                        # -> courses, users
    "chapters",                     # -> courses
    "course_enrollments",           # -> courses, users
    "offering_enrollments",         # -> course_offerings, users
    "course_offerings",             # -> courses, academic_terms, teaching_classes
    "course_teaching_classes",      # -> courses, teaching_classes
    "courses",                      # -> users, academic_terms
    "teaching_class_students",      # -> teaching_classes, users
    "teaching_classes",             # -> academic_terms
    "academic_terms",               # -> (none)
    "administrative_class_memberships", # -> administrative_classes, users
    "administrative_classes",       # -> majors
    "majors",                       # -> (none)
    "notebook_template_versions",   # -> notebook_templates, users
    "notebook_templates",           # -> users
    "users",                        # -> (none)
]


def _delete_derived_system_rows(db: Session, marks: dict[str, list[int]]) -> int:
    """清理 API 自动产生的、引用 Demo 用户的运行态数据。

    这些表不由 seed 直接创建，因此不在 demo_seed_marks 中；但它们会因调用
    /notifications 等接口而出现，若不清理会阻塞 users 删除。
    """
    user_ids = marks.get("users", [])
    if not user_ids:
        return 0
    placeholders = ",".join(f":uid{j}" for j in range(len(user_ids)))
    params = {f"uid{j}": uid for j, uid in enumerate(user_ids)}
    total = 0

    # 通知已读：先删“这些通知的被读记录”，再删“这些用户的已读记录”
    result = db.execute(
        text(
            "DELETE FROM notification_reads WHERE notification_id IN ("
            "  SELECT id FROM notifications WHERE recipient_id IN (" + placeholders + ")"
            ")"
        ),
        params,
    )
    total += result.rowcount or 0
    result = db.execute(
        text(f"DELETE FROM notification_reads WHERE user_id IN ({placeholders})"),
        params,
    )
    total += result.rowcount or 0

    result = db.execute(
        text(f"DELETE FROM notifications WHERE recipient_id IN ({placeholders})"),
        params,
    )
    total += result.rowcount or 0
    return total


def _delete_dependent_audit_rows(db: Session, marks: dict[str, list[int]]) -> int:
    """清理引用 Demo code_grades 的教师改分审计（grade_overrides）。

    这些行不是 seed 直接创建的，但不清理会导致删除 code_grades 时外键阻断，
    使 --reset-demo 在测试过“教师改分”后无法重复初始化。
    """
    code_grade_ids = marks.get("code_grades", [])
    if not code_grade_ids:
        return 0
    total = 0
    for i in range(0, len(code_grade_ids), 200):
        chunk = code_grade_ids[i : i + 200]
        placeholders = ",".join(f":id{j}" for j in range(len(chunk)))
        params = {f"id{j}": rid for j, rid in enumerate(chunk)}
        result = db.execute(
            text(f"DELETE FROM grade_overrides WHERE code_grade_id IN ({placeholders})"),
            params,
        )
        total += result.rowcount or 0
    return total


def _delete_dependent_exam_rows(db: Session, marks: dict[str, list[int]]) -> int:
    """清理引用 Demo 考试的成绩汇总行。"""
    exam_ids = marks.get("exams", [])
    if not exam_ids:
        return 0
    total = 0
    for i in range(0, len(exam_ids), 200):
        chunk = exam_ids[i : i + 200]
        placeholders = ",".join(f":id{j}" for j in range(len(chunk)))
        params = {f"id{j}": rid for j, rid in enumerate(chunk)}
        result = db.execute(
            text(f"DELETE FROM exam_grades WHERE exam_id IN ({placeholders})"),
            params,
        )
        total += result.rowcount or 0
    return total


def _delete_demo_audit_events(db: Session, marks: dict[str, list[int]]) -> int:
    """清理 Demo 用户产生的成绩册/发布审计，避免 users 外键阻断。"""
    user_ids = marks.get("users", [])
    if not user_ids:
        return 0
    total = 0
    for i in range(0, len(user_ids), 200):
        chunk = user_ids[i:i + 200]
        placeholders = ",".join(f":id{j}" for j in range(len(chunk)))
        params = {f"id{j}": rid for j, rid in enumerate(chunk)}
        result = db.execute(
            text(f"DELETE FROM audit_events WHERE actor_id IN ({placeholders})"),
            params,
        )
        total += result.rowcount or 0
    # 再移除目标为已登记成绩册的审计（即使由非 Demo 管理员操作）。
    book_ids = marks.get("gradebooks", [])
    for i in range(0, len(book_ids), 200):
        chunk = book_ids[i:i + 200]
        placeholders = ",".join(f":id{j}" for j in range(len(chunk)))
        params = {f"id{j}": rid for j, rid in enumerate(chunk)}
        result = db.execute(
            text(
                "DELETE FROM audit_events WHERE target_type = 'gradebook' "
                f"AND target_id IN ({placeholders})"
            ),
            params,
        )
        total += result.rowcount or 0
    return total


def _delete_dependent_exam_submission_rows(db: Session, marks: dict[str, list[int]]) -> int:
    """清理已登记考试提交上由运行时自动生成的答案/事件/评分子行。

    开放考试的自动收卷会在标记过的 ExamSubmission 上新增未登记的 ExamAnswer；
    若不先清理，reset 会被外键阻断。这里只处理已登记提交的子行，不触碰其他考试。
    """
    submission_ids = marks.get("exam_submissions", [])
    if not submission_ids:
        return 0
    total = 0
    for i in range(0, len(submission_ids), 200):
        chunk = submission_ids[i:i + 200]
        placeholders = ",".join(f":id{j}" for j in range(len(chunk)))
        params = {f"id{j}": rid for j, rid in enumerate(chunk)}
        answer_filter = (
            "SELECT id FROM exam_answers WHERE submission_id IN (" + placeholders + ")"
        )
        result = db.execute(text(
            f"DELETE FROM exam_events WHERE submission_id IN ({placeholders})"
        ), params)
        total += result.rowcount or 0
        grade_filter = (
            "SELECT id FROM code_grades WHERE exam_answer_id IN ("
            + answer_filter + ")"
        )
        for table, column in (("grade_appeals", "code_grade_id"),
                              ("grade_overrides", "code_grade_id")):
            result = db.execute(text(
                f"DELETE FROM {table} WHERE {column} IN ({grade_filter})"
            ), params)
            total += result.rowcount or 0
        result = db.execute(text(
            f"DELETE FROM code_grades WHERE exam_answer_id IN ({answer_filter})"
        ), params)
        total += result.rowcount or 0
        result = db.execute(text(
            f"DELETE FROM exam_answers WHERE submission_id IN ({placeholders})"
        ), params)
        total += result.rowcount or 0
    return total


def _detach_makeup_links(db: Session, marks: dict[str, list[int]]) -> int:
    """解除补考自引用后再删考试，避免自外键阻断同批 DELETE。"""
    exam_ids = marks.get("exams", [])
    if not exam_ids:
        return 0
    placeholders = ",".join(f":id{j}" for j in range(len(exam_ids)))
    params = {f"id{j}": rid for j, rid in enumerate(exam_ids)}
    result = db.execute(
        text(
            "UPDATE exams SET makeup_for_id = NULL, makeup_rule = NULL "
            f"WHERE id IN ({placeholders})"
        ),
        params,
    )
    return result.rowcount or 0


def _delete_dependent_gradebook_rows(db: Session, marks: dict[str, list[int]]) -> int:
    """删除已登记成绩册的快照（UUID 主键无法写入 BIGINT 所有权表）。"""
    book_ids = marks.get("gradebooks", [])
    if not book_ids:
        return 0
    total = 0
    for i in range(0, len(book_ids), 200):
        chunk = book_ids[i:i + 200]
        placeholders = ",".join(f":id{j}" for j in range(len(chunk)))
        params = {f"id{j}": rid for j, rid in enumerate(chunk)}
        result = db.execute(
            text(f"DELETE FROM gradebook_snapshots WHERE gradebook_id IN ({placeholders})"),
            params,
        )
        total += result.rowcount or 0
    return total


def _detach_environment_user_references(db: Session, marks: dict[str, list[int]]) -> int:
    """保留环境控制面，只移除指向将被删除用户的可空审计引用。"""
    user_ids = marks.get("users", [])
    if not user_ids:
        return 0
    placeholders = ",".join(f":uid{j}" for j in range(len(user_ids)))
    params = {f"uid{j}": uid for j, uid in enumerate(user_ids)}
    total = 0
    for table, column in (
        ("package_catalog", "created_by_id"),
        ("package_catalog", "updated_by_id"),
        ("environment_profiles", "created_by_id"),
        ("environment_versions", "created_by_id"),
        ("environment_build_jobs", "created_by_id"),
    ):
        result = db.execute(
            text(f"UPDATE {table} SET {column} = NULL WHERE {column} IN ({placeholders})"),
            params,
        )
        total += result.rowcount or 0
    return total


def reset_demo_data(db: Session) -> int:
    """删除所有登记过的 Demo 数据；返回删除行数。若外键阻断则回滚并抛异常。"""
    ensure_marks_table(db)
    marks = all_marks(db)
    validate_mark_tables(marks)
    total = 0
    blocked: list[str] = []

    try:
        total += _delete_derived_system_rows(db, marks)
        total += _delete_dependent_audit_rows(db, marks)
        total += _delete_dependent_exam_submission_rows(db, marks)
        total += _delete_dependent_exam_rows(db, marks)
        total += _delete_demo_audit_events(db, marks)
        total += _detach_makeup_links(db, marks)
        total += _delete_dependent_gradebook_rows(db, marks)
        total += _detach_environment_user_references(db, marks)
        # 先断开 notebook_templates 的循环外键（current_version_id）——
        # 仅对登记过的 Demo 模板置空，不触碰非 Demo 模板
        tmpl_ids = marks.get("notebook_templates", [])
        if tmpl_ids:
            placeholders = ",".join(f":id{j}" for j in range(len(tmpl_ids)))
            params = {f"id{j}": rid for j, rid in enumerate(tmpl_ids)}
            db.execute(
                text(
                    "UPDATE notebook_templates SET current_version_id = NULL"
                    f" WHERE id IN ({placeholders})"
                ),
                params,
            )

        for table in DELETE_ORDER:
            ids = marks.get(table, [])
            if not ids:
                continue
            # 分片删除，避免超长 IN 列表
            for i in range(0, len(ids), 200):
                chunk = ids[i : i + 200]
                placeholders = ",".join(f":id{j}" for j in range(len(chunk)))
                params = {f"id{j}": rid for j, rid in enumerate(chunk)}
                try:
                    result = db.execute(
                        text(f"DELETE FROM {table} WHERE id IN ({placeholders})"),
                        params,
                    )
                    total += result.rowcount or 0
                except Exception as exc:  # noqa: BLE001
                    db.rollback()
                    blocked.append(f"{table}({len(chunk)} ids): {exc}")
                    raise RuntimeError(
                        "Demo 数据删除被外键阻断，已整体回滚。请先处理引用 Demo 数据的"
                        f"非 Demo 记录。阻断详情: {'; '.join(blocked)}"
                    ) from exc
        clear_marks(db)
        db.commit()
        logger.info("[reset-demo] 已删除 %d 行 Demo 数据", total)
        return total
    except Exception:
        db.rollback()
        raise
