"""AI source revisions distinguish deterministic input from accepted publication."""
import math

from pydantic import ValidationError
from sqlalchemy import select

from app.errors import api_error
from app.models import GradeOverride, JudgeGradingVersion, ManualScoreAudit
from app.schemas.ai_grading import AIGradeResponse


def source_revision(details):
    source = details.get("source") if isinstance(details, dict) else None
    if not isinstance(source, dict):
        return None
    return source.get("accepted_result_revision") if "accepted_result_revision" in source else source.get("result_revision")


def validate_retry_source(db, cg, target, target_kind):
    """Use the same grading version and revision checks for teacher and operator retries."""
    if target is None or target.grading_version_id is None:
        raise api_error(409, "GRADING_VERSION_REQUIRED", "没有可验证的评分版本基线，请转人工处理")
    version_id = target.grading_version_id
    version = db.get(JudgeGradingVersion, version_id)
    source = ((cg.deterministic_details or {}).get("source")
              if isinstance(cg.deterministic_details, dict) else None) or {}
    if not isinstance(source, dict):
        source = {}
    expected_revision = source_revision(cg.deterministic_details)
    expected_version = source.get("grading_version_id")
    if (version is None or version.id != expected_version
            or version.status not in ("active", "retired")
            or version.rubric_id != cg.rubric_id
            or version.grading_mode_snapshot not in ("active", "shadow")
            or (version.payload or {}).get("schema_version") != 2
            or (version.payload or {}).get("execution_model") != "isolated_case_v2"
            or not isinstance(expected_revision, int)
            or isinstance(expected_revision, bool)
            or expected_revision < 0
            or getattr(version, {"submission": "judge_question_id", "exam_answer": "exam_question_id", "practice_submission": "practice_problem_id"}[target_kind]) != (target.problem_id if target_kind == "practice_submission" else target.question_id)):
        raise api_error(409, "STALE_GRADING_SOURCE", "评分记录与当前可信版本/结果修订号不匹配，请人工复核")
    if (target.result_revision or 0) != expected_revision and not accept_legacy_publication(db, cg, target, version, target_kind):
        raise api_error(409, "STALE_GRADING_SOURCE", "评分记录与当前可信版本/结果修订号不匹配，请人工复核")
    return version


def accept_legacy_publication(db, grade, target, version, target_kind):
    """Verify an old AI-only N -> N+1 publication under target/grade locks.

    This is a lazy compatibility check, never a blanket historical backfill.
    An invalid explicit accepted revision must not fall back to the old source.
    """
    details = grade.deterministic_details or {}
    source = details.get("source") or {}
    original = source.get("result_revision")
    if ("accepted_result_revision" in source or type(original) is not int or original < 0
            or target.result_revision != original + 1 or grade.mode != "active"
            or grade.status != "completed" or grade.needs_teacher_review
            or grade.claim_token is not None or target.claim_token is not None
            or target.grading_status != "completed" or grade.finished_at is None
            or not grade.ai_result or version.status not in ("active", "retired")):
        return False
    try:
        AIGradeResponse.model_validate(grade.ai_result)
    except (ValidationError, TypeError):
        return False
    if target_kind == "exam_answer":
        from app.models import ExamSubmission
        from app.services.grading_version_service import frozen_points_for_question, version_id_from_map_entry
        from app.services.exam_service import round_score

        parent = db.get(ExamSubmission, target.submission_id)
        mapping = (parent.grading_version_map or {}) if parent is not None else {}
        points = frozen_points_for_question(parent, target.question_id) if parent else None
        if (points is None or points <= 0 or version_id_from_map_entry(mapping.get(str(target.question_id))) != version.id
                or target.manual_score_at is not None or target.manual_score_reason is not None
                or grade.scaled_score is None or grade.final_score_100 is None
                or not math.isfinite(grade.scaled_score)
                or not math.isclose(grade.scaled_score, grade.final_score_100 / 100 * points, abs_tol=1e-8)):
            return False
        expected = round_score(grade.scaled_score, points=points)
    else:
        manual = (target.result_details or {}).get("manual_review")
        if isinstance(manual, dict) and manual.get("score") is not None:
            return False
        expected = grade.final_score_100
    if (expected is None or target.score is None or not math.isfinite(expected)
            or not math.isfinite(target.score) or not math.isclose(target.score, expected, abs_tol=1e-8)):
        return False
    manual_audit = db.scalar(select(ManualScoreAudit.id).where(
        ManualScoreAudit.target_kind == target_kind, ManualScoreAudit.target_id == target.id
    ).limit(1).with_for_update())
    override = db.scalar(select(GradeOverride.id).where(
        GradeOverride.code_grade_id == grade.id).limit(1).with_for_update())
    if manual_audit is not None or override is not None:
        return False
    grade.deterministic_details = {**details, "source": {
        **source, "accepted_result_revision": target.result_revision,
    }}
    db.flush()
    return True
