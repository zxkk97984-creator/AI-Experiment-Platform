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
    AuditEvent,
    CodeGrade,
    EnvironmentProfile,
    EnvironmentVersion,
    GradeOverride,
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
REVIEW_ACTION_LABELS = {
    "confirmed": "教师已复核，分数未变",
    "adjusted": "教师已调整评分",
    "manual": "教师已人工评定",
}


def grading_source_label(source: str | None) -> str:
    return SOURCE_LABELS.get(source, UNKNOWN_SOURCE_LABEL)


def _number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _timestamp(value) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else None


def _override_entry(override: GradeOverride) -> dict:
    original = override.original_snapshot if isinstance(override.original_snapshot, dict) else {}
    replacement = override.replacement_snapshot if isinstance(override.replacement_snapshot, dict) else {}
    before = _number(original.get("final_score_100"))
    after = _number(replacement.get("final_score_100"))
    return {
        "action": "adjusted",
        "label": "教师调整",
        "score_before": before,
        "score_after": after,
        "changed": before != after,
        "at": _timestamp(override.created_at),
        "result_revision": replacement.get("result_revision"),
    }


def _build_assignment_review_context(
    submission,
    official: CodeGrade | None,
    overrides: list[GradeOverride],
    confirms: list[AuditEvent],
) -> dict:
    """Pure computation of assignment grading provenance from pre-fetched rows."""
    details = submission.result_details if isinstance(submission.result_details, dict) else {}
    manual = details.get("manual_review") if isinstance(details.get("manual_review"), dict) else None
    manual_final = bool(
        manual is not None and manual.get("score") is not None and submission.score is not None
    )
    base_source = resolve_assignment_grading_source(submission, official)
    action: str | None = None
    original_ai_score: float | None = None
    history: list[dict] = []
    override_chain: list[GradeOverride] = []
    effective_confirm: AuditEvent | None = None
    original_ai_snapshot: dict | None = None

    if official is not None:
        if overrides:
            latest = overrides[-1]
            replacement = latest.replacement_snapshot if isinstance(latest.replacement_snapshot, dict) else {}
            if (
                official.status == "completed"
                and replacement.get("result_revision") is not None
                and int(replacement.get("result_revision")) == int(official.result_revision or 0)
            ):
                override_chain = [latest]
                for previous in reversed(overrides[:-1]):
                    previous_replacement = (
                        previous.replacement_snapshot
                        if isinstance(previous.replacement_snapshot, dict) else {}
                    )
                    current_original = (
                        override_chain[0].original_snapshot
                        if isinstance(override_chain[0].original_snapshot, dict) else {}
                    )
                    if previous_replacement.get("result_revision") == current_original.get("result_revision"):
                        override_chain.insert(0, previous)
                    else:
                        break
                original = latest.original_snapshot if isinstance(latest.original_snapshot, dict) else {}
                # The first snapshot of a contiguous chain is the AI result
                # before any teacher edits; later originals are previous teacher values.
                original_ai_score = _number(override_chain[0].original_snapshot.get("final_score_100"))
                original_ai_snapshot = (
                    override_chain[0].original_snapshot
                    if isinstance(override_chain[0].original_snapshot, dict) else None
                )
                if original_ai_score is None:
                    original_ai_score = _number(original.get("final_score_100"))
        if confirms:
            candidate = confirms[-1]
            changes = candidate.changes if isinstance(candidate.changes, dict) else {}
            if (
                official.status == "completed"
                and changes.get("result_revision_after") is not None
                and int(changes.get("result_revision_after")) == int(official.result_revision or 0)
                and not override_chain
            ):
                effective_confirm = candidate

    if manual_final:
        source = SOURCE_MANUAL
        action = "manual"
        history.extend(_override_entry(item) for item in override_chain)
        raw_history = details.get("manual_review_history")
        manual_entries = raw_history if isinstance(raw_history, list) and raw_history else [manual]
        for record in manual_entries:
            if not isinstance(record, dict) or record.get("score") is None:
                continue
            score = _number(record.get("score"))
            if score is None:
                continue
            history.append({
                "action": "manual",
                "label": "教师人工评分",
                "score_before": None,
                "score_after": score,
                "changed": True,
                "reason": record.get("reason") if isinstance(record.get("reason"), str) else None,
                "at": record.get("at") if isinstance(record.get("at"), str) else None,
                "result_revision": None,
            })
        if original_ai_score is None and official is not None:
            original_ai_score = _number(official.final_score_100)
    elif override_chain:
        source = SOURCE_MANUAL
        action = "adjusted"
        history = [_override_entry(item) for item in override_chain]
    elif effective_confirm is not None:
        source = SOURCE_MANUAL
        action = "confirmed"
        changes = effective_confirm.changes if isinstance(effective_confirm.changes, dict) else {}
        original = changes.get("original_snapshot") if isinstance(changes.get("original_snapshot"), dict) else {}
        replacement = changes.get("replacement_snapshot") if isinstance(changes.get("replacement_snapshot"), dict) else {}
        before = _number(original.get("final_score_100"))
        after = _number(replacement.get("final_score_100"))
        original_ai_score = before if before is not None else _number(official.final_score_100 if official else None)
        original_ai_snapshot = original or None
        history = [{
            "action": "confirmed",
            "label": "教师核对无误",
            "score_before": before,
            "score_after": after,
            "changed": before != after,
            "at": _timestamp(effective_confirm.created_at),
            "result_revision": changes.get("result_revision_after"),
        }]
    else:
        source = base_source

    if source == SOURCE_MANUAL:
        label = REVIEW_ACTION_LABELS.get(action or "manual", SOURCE_LABELS[SOURCE_MANUAL])
    else:
        label = grading_source_label(source) if source is not None else None
    return {
        "grading_source": source,
        "grading_source_label": label,
        "teacher_review_action": action,
        "original_ai_score": original_ai_score,
        "review_history": history if source == SOURCE_MANUAL else [],
        # Internal only: lets the result endpoint render the pre-teacher AI
        # breakdown. Never serialized directly to a student response.
        "_original_ai_snapshot": original_ai_snapshot if source == SOURCE_MANUAL else None,
    }


def assignment_review_contexts(
    db: Session,
    pairs: list[tuple[object, CodeGrade | None]],
) -> dict[int, dict]:
    """Batch version of assignment_review_context: at most 2 IN queries for all rows."""
    if not pairs:
        return {}
    official_ids = sorted({
        cg.id for _, cg in pairs
        if cg is not None and cg.mode == "active" and cg.id is not None
    })
    overrides_by_grade: dict[int, list[GradeOverride]] = {}
    confirms_by_grade: dict[str, list[AuditEvent]] = {}
    if official_ids:
        for row in db.scalars(
            select(GradeOverride)
            .where(GradeOverride.code_grade_id.in_(official_ids))
            .order_by(GradeOverride.code_grade_id.asc(), GradeOverride.id.asc())
        ).all():
            overrides_by_grade.setdefault(row.code_grade_id, []).append(row)
        str_ids = [str(ident) for ident in official_ids]
        for ev in db.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.action == "ai_grade.review_confirmed",
                AuditEvent.target_type == "code_grade",
                AuditEvent.target_id.in_(str_ids),
            )
            .order_by(AuditEvent.id.asc())
        ).all():
            confirms_by_grade.setdefault(ev.target_id, []).append(ev)
    result: dict[int, dict] = {}
    for submission, cg in pairs:
        official = cg if (cg is not None and cg.mode == "active") else None
        overrides = overrides_by_grade.get(official.id, []) if official is not None else []
        confirms = confirms_by_grade.get(str(official.id), []) if official is not None else []
        result[submission.id] = _build_assignment_review_context(
            submission, official, overrides, confirms,
        )
    return result


def assignment_review_context(
    db: Session, submission, code_grade: CodeGrade | None = None,
) -> dict:
    """Resolve the current final source and a student-safe review provenance.

    Effective manual finals, a teacher override chain ending at the current
    CodeGrade revision, and an immutable "confirmed no change" event are
    deliberately distinct. Old audit rows after a later AI regrade are not
    allowed to impersonate the current final source.
    """
    return assignment_review_contexts(db, [(submission, code_grade)])[submission.id]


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
