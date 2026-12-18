"""统一评分来源与提交绑定上下文读模型。

教师提交详情、统一提交列表、教师工作台与通知都从这里取同一套判定：

* 教师覆盖/人工定分优先（``manual``）；
* 只有正式 ``mode='active'`` 的 AI 评分参与正式分、待办与 ``ai_score``；
  ``shadow`` / 旧 ``legacy`` 记录不改变正式来源与分数列；
* 自动判题（``auto``）只在结果已终结且没有未决 AI 复核时成立；
* 其余待处理状态为 ``pending``；无法可信判定的历史记录返回 ``None``，
  由前端回退为「评分完成」，绝不从 stdout 文本猜测来源或分数。

绑定环境/规则信息按提交时冻结的版本读取；版本或语言元数据缺失时返回
``None``/仅语言标签，不回退到 3.12/3.11 等当前默认值。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    CodeGrade,
    EnvironmentProfile,
    EnvironmentVersion,
    JudgeGradingVersion,
)

SOURCE_MANUAL = "manual"
SOURCE_AI = "ai"
SOURCE_AUTO = "auto"
SOURCE_PENDING = "pending"

SOURCE_LABELS = {
    SOURCE_MANUAL: "教师已评定",
    SOURCE_AI: "AI 评分完成",
    SOURCE_AUTO: "自动判题完成",
    SOURCE_PENDING: "待处理",
}
UNKNOWN_SOURCE_LABEL = "评分完成"


def grading_source_label(source: str | None) -> str:
    return SOURCE_LABELS.get(source, UNKNOWN_SOURCE_LABEL)


def official_ai_mode_condition():
    """正式 AI 记录的唯一模式谓词：shadow / legacy 永不参与正式读模型。"""
    return CodeGrade.mode == "active"


def official_ai_review_condition():
    """正式 AI 待复核的可复用谓词：AI 列表/工作台/统一列表共用，shadow 不进入待办。

    使用方仍需叠加目标范围（课程/教师）与人工覆盖（manual_final）条件。
    """
    from sqlalchemy import and_

    return and_(CodeGrade.mode == "active", CodeGrade.needs_teacher_review.is_(True))


def resolve_assignment_grading_source(submission, code_grade: CodeGrade | None = None) -> str:
    """作业提交的最终评分来源（Python 侧，与统一列表 SQL 判定保持同序）。"""
    manual = (getattr(submission, "result_details", None) or {}).get("manual_review")
    if isinstance(manual, dict) and manual.get("score") is not None:
        return SOURCE_MANUAL
    grading_status = getattr(submission, "grading_status", None)
    status = getattr(submission, "status", None)
    score = getattr(submission, "score", None)
    official = code_grade if (code_grade is not None and code_grade.mode == "active") else None
    if official is not None:
        if (
            official.status == "completed"
            and not official.needs_teacher_review
            and grading_status == "completed"
            and score is not None
            and status != "system_error"
            and grading_status != "system_error"
        ):
            return SOURCE_AI
        return SOURCE_PENDING
    if grading_status in ("pending", "queued", "running", "system_error") or status == "system_error" or score is None:
        return SOURCE_PENDING
    if grading_status == "completed":
        return SOURCE_AUTO
    return SOURCE_PENDING


def resolve_experiment_grading_source(
    *, status: str, reviewed_by_id=None, published_source: str | None = None,
) -> str | None:
    """实验提交评分来源：人工复核优先，其次自动评测版本来源；旧记录不猜测。"""
    if status in ("pending_grading", "review_required", "failed"):
        return SOURCE_PENDING
    if reviewed_by_id is not None or published_source == "manual":
        return SOURCE_MANUAL
    if published_source == "automatic":
        return SOURCE_AUTO
    return None


def resolve_exam_grading_source(status: str) -> str | None:
    """考试提交整体来源：未终结为待处理；已评分的逐题来源不在提交行上猜测。"""
    if status in ("pending_grading", "review_required"):
        return SOURCE_PENDING
    return None


def language_label(language: str | None = "python", python_version: str | None = None) -> str:
    base = {"python": "Python", None: "Python"}.get(language, language or "Python")
    version = (python_version or "").strip()
    return f"{base} {version}" if version else base


def empty_environment_binding(version_id: int | None = None) -> dict:
    """绑定版本行缺失时的安全值：只给语言，不编造版本号或 Python 小版本。"""
    return {
        "environment_version_id": version_id,
        "environment_version_number": None,
        "environment_profile_id": None,
        "environment_slug": None,
        "environment_name": None,
        "python_version": None,
        "language": "python",
        "runtime_label": "Python",
    }


def _binding_from_rows(version: EnvironmentVersion | None, profile: EnvironmentProfile | None,
                       version_id: int | None = None) -> dict:
    if version is None:
        return empty_environment_binding(version_id)
    raw_version = getattr(version, "python_version", None)
    python_version = raw_version.strip() if isinstance(raw_version, str) and raw_version.strip() else None
    return {
        "environment_version_id": version.id,
        "environment_version_number": version.version_number,
        "environment_profile_id": version.profile_id,
        "environment_slug": profile.slug if profile is not None else None,
        "environment_name": profile.display_name if profile is not None else None,
        "python_version": python_version,
        "language": "python",
        "runtime_label": language_label("python", python_version),
    }


def environment_bindings(db: Session, version_ids) -> dict[int, dict]:
    """批量读取提交绑定的环境版本（按实际版本行，不套用今天的默认版本）。"""
    ids = {int(value) for value in version_ids if value is not None}
    if not ids:
        return {}
    rows = db.execute(
        select(EnvironmentVersion, EnvironmentProfile)
        .outerjoin(EnvironmentProfile, EnvironmentProfile.id == EnvironmentVersion.profile_id)
        .where(EnvironmentVersion.id.in_(ids))
    ).all()
    found = {version.id: _binding_from_rows(version, profile) for version, profile in rows}
    return {ident: found.get(ident) or empty_environment_binding(ident) for ident in ids}


def environment_binding(db: Session, version_id: int | None) -> dict:
    if version_id is None:
        return empty_environment_binding()
    return environment_bindings(db, [version_id])[version_id]


def _rule_from_version(version: JudgeGradingVersion | None) -> dict | None:
    if version is None:
        return None
    payload = version.payload if isinstance(version.payload, dict) else {}
    groups = payload.get("groups") if isinstance(payload.get("groups"), list) else []
    binary_cases = payload.get("binary_cases") if isinstance(payload.get("binary_cases"), list) else []
    case_count = len(binary_cases)
    for group in groups:
        if isinstance(group, dict) and isinstance(group.get("cases"), list):
            case_count += len(group["cases"])
    return {
        "id": version.id,
        "version": version.version,
        "version_label": f"v{version.version}",
        "status": version.status,
        "execution_mode": version.execution_mode,
        "grading_mode": version.grading_mode_snapshot,
        "entry_function": version.entry_function,
        "group_count": len(groups),
        "case_count": case_count,
    }


def grading_rule_infos(db: Session, version_ids) -> dict[int, dict | None]:
    """批量读取提交绑定的评分配置摘要；不存在/未绑定时为 None，不猜最新版本。"""
    ids = {int(value) for value in version_ids if value is not None}
    if not ids:
        return {}
    rows = db.scalars(select(JudgeGradingVersion).where(JudgeGradingVersion.id.in_(ids))).all()
    found = {row.id: _rule_from_version(row) for row in rows}
    return {ident: found.get(ident) for ident in ids}


def grading_rule_info(db: Session, version_id: int | None) -> dict | None:
    if version_id is None:
        return None
    return grading_rule_infos(db, [version_id])[version_id]


def offering_contexts(db: Session, offering_ids) -> dict[int, dict]:
    """批量读取教学班上下文（班级编码/名称、学期、课程、只读标识）。"""
    ids = {int(value) for value in offering_ids if value is not None}
    if not ids:
        return {}
    from app.models import AcademicTerm, Course, TeachingClass
    from app.models.teaching import CourseOffering
    from app.services.offering_service import offering_read_only

    rows = db.execute(
        select(CourseOffering, AcademicTerm, TeachingClass, Course)
        .outerjoin(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .outerjoin(Course, Course.id == CourseOffering.course_id)
        .where(CourseOffering.id.in_(ids))
    ).all()
    result: dict[int, dict] = {}
    for offering, term, klass, course in rows:
        result[offering.id] = {
            "offering_id": offering.id,
            "offering_code": offering.code,
            "offering_name": offering.name or (klass.name if klass is not None else None),
            "class_name": klass.name if klass is not None else (offering.name or None),
            "class_code": klass.code if klass is not None else offering.code,
            "term_name": term.name if term is not None else None,
            "term_status": term.status if term is not None else None,
            "course_id": offering.course_id,
            "course_title": course.title if course is not None else None,
            "read_only": offering_read_only(offering, term, klass),
        }
    return result
