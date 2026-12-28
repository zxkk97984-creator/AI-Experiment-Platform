"""评分版本服务（批次三 3B）：创建草稿、确认、启用、退役与绑定。

不可变性契约：

* ``draft`` 可编辑（编辑即另存新版本）；
* ``confirmed`` 之后 payload/规则/摘要不可修改——再次修改必须创建新版本；
* ``active`` 只影响**新**绑定；``retired`` 只禁止新绑定，历史绑定继续可读；
* 每个题目最多一个 ``active``：启用新版本时自动退役旧版本。

绑定契约：

* 作业提交：创建时绑定题目当前 ``active`` 版本；没有则留空（后续评分转人工，
  绝不静默绑定"最新配置"）；
* 考试：``start_exam`` 时把逐代码题版本冻结进 ``ExamSubmission.grading_version_map``，
  创建/补建答案只从该映射复制，考试中途改题目配置不影响已开始的考试。
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timezone

from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import (
    ExamAnswer,
    ExamQuestion,
    ExamSubmission,
    JudgeGradingVersion,
    JudgeQuestion,
    QuestionRubric,
    Submission,
)
from app.schemas.ai_grading import ScoreCapRule
from app.services.grading_compare import DEFAULT_ABS_TOL, DEFAULT_REL_TOL

EXECUTION_MODES = ("data_v1", "manual_review")
GRADING_MODES = ("legacy", "shadow", "active")
SOURCE_KINDS = ("manual", "converted_from_pytest", "ai_draft")
PAYLOAD_SCHEMA_VERSION = 2
MAX_CASES_PER_VERSION = 256
MAX_VERSION_JSON_BYTES = 1024 * 1024

# F/R 权重（功能 60 / 边界 10）：数据用例的分值上限
MAX_FUNCTIONAL_SCORE = 60.0
MAX_ROBUSTNESS_SCORE = 10.0
# 题型上限（AI 算法 20 + 代码质量 10 由 AI 侧给出）
MAX_AI_ALGORITHM_SCORE = 20.0
MAX_AI_QUALITY_SCORE = 10.0

DEFAULT_COMPARE_RULE = {"kind": "literal"}
DEFAULT_FLOAT_RULE = {"kind": "float", "abs_tol": DEFAULT_ABS_TOL, "rel_tol": DEFAULT_REL_TOL}


class GradingVersionError(ValueError):
    """评分版本不合法（配置问题）——调用方应转 4xx，不产生自动成绩。"""

    def __init__(self, message: str, *, code: str | None = None,
                 fields: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.fields = dict(fields or {})


def normalize_score_cap_rules(rules: list) -> list[dict]:
    """题目配置和评分版本只保存通过校验且可以写入 JSON 的规则。"""
    try:
        normalized = [ScoreCapRule.model_validate(item).model_dump(mode="json") for item in rules]
    except ValidationError as exc:
        raise GradingVersionError("封顶规则配置无效，请检查规则编号、触发条件、说明及分数上限") from exc
    if len({item["id"] for item in normalized}) != len(normalized):
        raise GradingVersionError("封顶规则标识不能重复")
    return normalized


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_source_digest(payload: dict, entry_function: str) -> str:
    """来源摘要：只覆盖用例数据与入口函数（不含教师备注/上下文）。"""
    material = _canonical({"payload": payload, "entry_function": entry_function})
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def compute_spec_digest(payload: dict, entry_function: str, compare_rules: dict,
                        context_snapshot: dict, rubric_id: int | None,
                        score_cap_rules: list | None = None) -> str:
    """规范摘要：覆盖一切会影响评分结果的内容（确认时重算并核对）。"""
    material = _canonical({
        "payload": payload,
        "entry_function": entry_function,
        "compare_rules": compare_rules,
        "context_snapshot": context_snapshot,
        "rubric_id": rubric_id,
        "score_cap_rules": list(score_cap_rules or []),
    })
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def validate_payload(payload: dict) -> dict:
    """校验数据用例结构并返回归一化结果（F/R 权重与用例格式）。"""
    if not isinstance(payload, dict):
        raise GradingVersionError("payload 必须是对象")
    groups = payload.get("groups", [])
    binary_cases = payload.get("binary_cases", [])
    if not isinstance(groups, list) or not isinstance(binary_cases, list):
        raise GradingVersionError("groups 和 binary_cases 必须是数组")
    if not groups and not binary_cases:
        raise GradingVersionError("payload 必须包含 groups 或 binary_cases")
    total_f = total_r = 0.0
    seen_ids: set[str] = set()
    seen_case_ids: set[str] = set()
    normalized_groups = []

    def validate_case_value(case_id: str, encoded_input, encoded_expected) -> None:
        from app.services.grading_values import ValueEncodingError, decode_value

        for label, value in (("input", encoded_input), ("expected", encoded_expected)):
            if len(_canonical(value).encode("utf-8")) > 64 * 1024:
                raise GradingVersionError(f"case {case_id} 的 {label} 超过 64 KiB")
            try:
                decoded = decode_value(value)
            except (ValueEncodingError, TypeError, ValueError) as exc:
                raise GradingVersionError(f"case {case_id} 的 {label} 协议非法: {exc}") from exc
            if label == "input" and not isinstance(decoded, tuple):
                raise GradingVersionError(f"case {case_id} 的输入必须是位置参数元组，单个列表参数请写成 ([2],)")

    for group in groups:
        if not isinstance(group, dict):
            raise GradingVersionError("group 必须是对象")
        group_id = group.get("id")
        if not isinstance(group_id, str) or not group_id:
            raise GradingVersionError("group 缺少 id")
        if group_id in seen_ids:
            raise GradingVersionError(f"group id 重复: {group_id}")
        seen_ids.add(group_id)
        dimension = group.get("dimension")
        if dimension not in ("F", "R"):
            raise GradingVersionError(f"group {group_id} 的 dimension 必须是 F 或 R")
        max_score = group.get("max_score")
        if not isinstance(max_score, (int, float)) or isinstance(max_score, bool) or max_score <= 0:
            raise GradingVersionError(f"group {group_id} 的 max_score 必须是正数")
        cases = group.get("cases")
        if not isinstance(cases, list) or not cases:
            raise GradingVersionError(f"group {group_id} 必须包含非空 cases")
        for case in cases:
            if not isinstance(case, dict):
                raise GradingVersionError(f"group {group_id} 的 case 必须是对象")
            case_id = case.get("id")
            if not isinstance(case_id, str) or not case_id:
                raise GradingVersionError(f"group {group_id} 的 case 缺少 id")
            if case_id in seen_case_ids:
                raise GradingVersionError(f"case id 重复: {case_id}")
            seen_case_ids.add(case_id)
            if not isinstance(case.get("input"), dict):
                raise GradingVersionError(f"case {case_id} 缺少协议化的 input")
            if not isinstance(case.get("expected"), dict):
                raise GradingVersionError(f"case {case_id} 缺少协议化的 expected")
            validate_case_value(case_id, case["input"], case["expected"])
            rule = case.get("compare") or DEFAULT_COMPARE_RULE
            if not isinstance(rule, dict) or rule.get("kind") not in (
                    "literal", "identity", "float", "array", "exception"):
                raise GradingVersionError(f"case {case_id} 的比较规则非法")
        normalized_cases = [{**case, "compare": case.get("compare") or DEFAULT_COMPARE_RULE}
                            for case in cases]
        normalized_groups.append({
            "id": group_id,
            "name": str(group.get("name") or group_id),
            "dimension": dimension,
            "max_score": float(max_score),
            "cases": normalized_cases,
        })
        if dimension == "F":
            total_f += float(max_score)
        else:
            total_r += float(max_score)
    if total_f > MAX_FUNCTIONAL_SCORE + 1e-9:
        raise GradingVersionError(f"F 组满分合计 {total_f} 超过 {MAX_FUNCTIONAL_SCORE}")
    if total_r > MAX_ROBUSTNESS_SCORE + 1e-9:
        raise GradingVersionError(f"R 组满分合计 {total_r} 超过 {MAX_ROBUSTNESS_SCORE}")
    normalized_binary = []
    for case in binary_cases:
        if not isinstance(case, dict):
            raise GradingVersionError("binary case 必须是对象")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id:
            raise GradingVersionError("binary case 缺少 id")
        if case_id in seen_case_ids:
            raise GradingVersionError(f"case id 重复: {case_id}")
        seen_case_ids.add(case_id)
        if not isinstance(case.get("input"), dict) or not isinstance(case.get("expected"), dict):
            raise GradingVersionError(f"binary case {case_id} 缺少 input 或 expected")
        validate_case_value(case_id, case["input"], case["expected"])
        rule = case.get("compare") or DEFAULT_COMPARE_RULE
        if not isinstance(rule, dict) or rule.get("kind") not in (
                "literal", "identity", "float", "array", "exception"):
            raise GradingVersionError(f"binary case {case_id} 的比较规则非法")
        normalized_binary.append({**case, "compare": rule})
    if len(seen_case_ids) > MAX_CASES_PER_VERSION:
        raise GradingVersionError(f"评分版本用例总数超过 {MAX_CASES_PER_VERSION}")
    return {
        "schema_version": int(payload.get("schema_version") or PAYLOAD_SCHEMA_VERSION),
        "entry_function": payload.get("entry_function"),
        "execution_model": payload.get("execution_model") or "data_v1",
        "binary_cases": normalized_binary,
        "groups": normalized_groups,
        "functional_total": total_f,
        "robustness_total": total_r,
    }


def _lock_parent_question_row(db: Session, *, model, question_id: int) -> None:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        # SQLite 忽略 FOR UPDATE。先取得写锁，不改变题目内容或更新时间。
        db.execute(
            update(model)
            .where(model.id == question_id)
            .values(updated_at=model.updated_at)
            .execution_options(synchronize_session=False)
        )
    else:
        db.scalar(select(model.id).where(model.id == question_id).with_for_update())


def _next_version(db: Session, *, judge_question_id: int | None,
                  exam_question_id: int | None,
                  practice_problem_id: int | None = None) -> int:
    query = select(JudgeGradingVersion)
    if practice_problem_id is not None:
        query = query.where(JudgeGradingVersion.practice_problem_id == practice_problem_id)
    elif judge_question_id is not None:
        query = query.where(JudgeGradingVersion.judge_question_id == judge_question_id)
    else:
        query = query.where(JudgeGradingVersion.exam_question_id == exam_question_id)
    latest = db.scalars(
        query.order_by(JudgeGradingVersion.version.desc()).limit(1).with_for_update()
    ).first()
    return (latest.version + 1) if latest else 1


QUESTION_KINDS = ("assignment", "exam", "practice_problem")


def question_model_for(question_kind: str):
    """题目模型：练习目标是平台级题库（批次 5），与作业题/考试题三选一。"""
    from app.models import ExamQuestion, JudgeQuestion
    from app.models.practice import PracticeProblem

    if question_kind == "assignment":
        return JudgeQuestion
    if question_kind == "exam":
        return ExamQuestion
    if question_kind == "practice_problem":
        return PracticeProblem
    raise GradingVersionError(f"question_kind 必须是 {QUESTION_KINDS}")


def practice_version_mode(problem) -> str:
    """练习题目口径（deterministic|ai）→ 评分版本口径（legacy|active）。"""
    from app.services.practice_service import version_mode_for

    return version_mode_for(getattr(problem, "grading_mode", "deterministic")
                            or "deterministic")


def _rubric_matches_question(
    rubric: QuestionRubric, *, question_kind: str, question_id: int
) -> bool:
    if question_kind == "assignment":
        return (
            rubric.judge_question_id == question_id
            and rubric.exam_question_id is None
            and rubric.practice_problem_id is None
        )
    if question_kind == "exam":
        return (
            rubric.exam_question_id == question_id
            and rubric.judge_question_id is None
            and rubric.practice_problem_id is None
        )
    if question_kind == "practice_problem":
        return (
            rubric.practice_problem_id == question_id
            and rubric.judge_question_id is None
            and rubric.exam_question_id is None
        )
    return False


def _rubric_matches_version(
    rubric: QuestionRubric, version: JudgeGradingVersion
) -> bool:
    if version.judge_question_id is not None:
        return _rubric_matches_question(
            rubric, question_kind="assignment", question_id=version.judge_question_id
        )
    if version.exam_question_id is not None:
        return _rubric_matches_question(
            rubric, question_kind="exam", question_id=version.exam_question_id
        )
    if version.practice_problem_id is not None:
        return _rubric_matches_question(
            rubric, question_kind="practice_problem", question_id=version.practice_problem_id
        )
    return False


def create_draft(db: Session, *, question_kind: str, question_id: int, payload: dict,
                 entry_function: str, compare_rules: dict | None = None,
                 score_cap_rules: list | None = None, context_snapshot: dict | None = None,
                 rubric_id: int | None = None, source_kind: str = "manual",
                 execution_mode: str = "data_v1", grading_mode_snapshot: str | None = None,
                 actor_id: int | None = None, commit: bool = False) -> JudgeGradingVersion:
    """创建草稿版本（不激活、不绑定任何提交）。

    ``commit`` 默认 False（与历史行为一致：只 flush，由调用方决定事务边界）；
    「保存并启用」传 ``commit=False`` 与其余步骤共用同一事务。
    """
    if question_kind not in QUESTION_KINDS:
        raise GradingVersionError(f"question_kind 必须是 {QUESTION_KINDS}")
    if execution_mode not in EXECUTION_MODES:
        raise GradingVersionError(f"execution_mode 必须是 {EXECUTION_MODES}")
    if source_kind not in SOURCE_KINDS:
        raise GradingVersionError(f"source_kind 必须是 {SOURCE_KINDS}")

    normalized = validate_payload(payload)
    if not isinstance(entry_function, str) or not entry_function.isidentifier():
        raise GradingVersionError("entry_function 必须是合法标识符")

    question = db.get(question_model_for(question_kind), question_id)
    if question is None:
        raise GradingVersionError("题目不存在")
    rubric = None
    if rubric_id is not None:
        rubric = db.get(QuestionRubric, rubric_id)
        if rubric is None or not _rubric_matches_question(
            rubric, question_kind=question_kind, question_id=question_id
        ):
            # 先校验存在性与题目归属：防止绑定其他题目/课程的 Rubric 或外键 500
            raise GradingVersionError("指定的 Rubric 不存在或不属于当前题目")

    if grading_mode_snapshot is not None:
        mode_snapshot = grading_mode_snapshot
    elif question_kind == "practice_problem":
        # 练习题目口径是 deterministic|ai，版本口径是 legacy|active
        mode_snapshot = practice_version_mode(question)
    else:
        mode_snapshot = getattr(question, "grading_mode", "legacy") or "legacy"
    if mode_snapshot not in GRADING_MODES:
        raise GradingVersionError(f"grading_mode_snapshot 必须是 {GRADING_MODES}")

    # A newly created version is an explicit migration candidate. Persist v2 semantics
    # on the new row; already confirmed v1 rows are never rewritten or reinterpreted.
    normalized["schema_version"] = PAYLOAD_SCHEMA_VERSION
    normalized["execution_model"] = "isolated_case_v2"
    if mode_snapshot == "legacy" and not normalized["binary_cases"] and normalized["groups"]:
        # A manually authored data-case draft under legacy keeps its trusted cases but
        # uses the documented binary pass rule; F/R group weights are not adopted.
        normalized["binary_cases"] = [case for group in normalized["groups"]
                                      for case in group["cases"]]
        normalized["groups"] = []
        normalized["functional_total"] = 0.0
        normalized["robustness_total"] = 0.0
    if mode_snapshot == "legacy" and not normalized["binary_cases"]:
        raise GradingVersionError("legacy 模式必须包含可信 binary_cases")
    if mode_snapshot == "shadow" and not normalized["binary_cases"]:
        raise GradingVersionError("shadow 模式必须包含可信 binary_cases")
    if mode_snapshot == "active" and normalized["binary_cases"]:
        raise GradingVersionError("active 模式不允许配置 binary_cases，请使用 F/R 用例组")
    serialized = _canonical(normalized).encode("utf-8")
    if len(serialized) > MAX_VERSION_JSON_BYTES:
        raise GradingVersionError(f"评分规范超过 {MAX_VERSION_JSON_BYTES} 字节")

    rules = dict(compare_rules or {})
    rules.setdefault("default", DEFAULT_COMPARE_RULE)
    rules.setdefault("float", DEFAULT_FLOAT_RULE)
    context = dict(context_snapshot or {})
    context.setdefault("prompt", getattr(question, "title", None) or getattr(question, "prompt", ""))
    context.setdefault("title", getattr(question, "title", None) or getattr(question, "prompt", ""))
    context.setdefault("description", getattr(question, "description", None)
                       or getattr(question, "prompt", "")
                       or getattr(question, "title", ""))
    context.setdefault("function_name", entry_function)
    context.setdefault("teacher_constraints", dict(getattr(question, "teacher_constraints", {}) or {}))
    context["grading_mode"] = mode_snapshot
    context["execution_mode"] = execution_mode
    context.setdefault("isolated_case_v2_confirmed", False)
    if rubric is not None:
        context.setdefault("rubric_snapshot", dict(rubric.rubric_json or {}))
        context.setdefault("rubric_version", rubric.version)
    # 手动编辑器省略该字段时沿用题目配置，显式空数组才清空本版本的封顶规则。
    cap_rules = normalize_score_cap_rules(
        score_cap_rules if score_cap_rules is not None else getattr(question, "score_cap_rules", None) or [])
    frozen_spec = {
        "payload": normalized, "entry_function": entry_function,
        "compare_rules": rules, "context_snapshot": context,
        "rubric_id": rubric_id, "score_cap_rules": cap_rules,
    }
    if len(_canonical(frozen_spec).encode("utf-8")) > MAX_VERSION_JSON_BYTES:
        raise GradingVersionError(f"完整评分规范超过 {MAX_VERSION_JSON_BYTES} 字节")

    # 按父题目行串行分配版本号，防止并发 create_draft 撞上 uq_grading_version_*_ver。
    _lock_parent_question_row(
        db, model=question_model_for(question_kind), question_id=question_id,
    )

    version = JudgeGradingVersion(
        judge_question_id=question_id if question_kind == "assignment" else None,
        exam_question_id=question_id if question_kind == "exam" else None,
        practice_problem_id=question_id if question_kind == "practice_problem" else None,
        version=_next_version(
            db,
            judge_question_id=question_id if question_kind == "assignment" else None,
            exam_question_id=question_id if question_kind == "exam" else None,
            practice_problem_id=question_id if question_kind == "practice_problem" else None,
        ),
        status="draft",
        execution_mode=execution_mode,
        grading_mode_snapshot=mode_snapshot,
        entry_function=entry_function,
        payload=normalized,
        compare_rules=rules,
        score_cap_rules=cap_rules,
        context_snapshot=context,
        rubric_id=rubric_id,
        source_kind=source_kind,
        source_digest=compute_source_digest(normalized, entry_function),
        spec_digest=compute_spec_digest(normalized, entry_function, rules, context, rubric_id,
                                        cap_rules),
        created_by_id=actor_id,
    )
    db.add(version)
    if commit:
        db.commit()
    else:
        db.flush()
    return version


def confirm_version(db: Session, version: JudgeGradingVersion, *, actor_id: int | None = None,
                    expected_spec_digest: str | None = None,
                    confirm_isolated_case_v2: bool = False,
                    commit: bool = False) -> JudgeGradingVersion:
    """确认草稿：payload 冻结；摘要变化（被改动）时拒绝确认。

    ``commit`` 默认 False（与历史行为一致：只 flush）。
    """
    if version.status != "draft":
        raise GradingVersionError("只有 draft 版本可以确认")
    current = compute_spec_digest(version.payload, version.entry_function, version.compare_rules,
                                 version.context_snapshot, version.rubric_id,
                                 version.score_cap_rules)
    if current != version.spec_digest:
        raise GradingVersionError("版本内容与摘要不一致（草稿被修改），请重新保存")
    if expected_spec_digest and expected_spec_digest != current:
        raise GradingVersionError("候选版本已变化，请重新读取后再确认")
    if (version.payload or {}).get("execution_model") != "isolated_case_v2" \
            or (version.payload or {}).get("schema_version") != 2:
        raise GradingVersionError("旧执行规范不能重新解释，请预检并创建新的逐例隔离版本")
    # 迟到的确认不能把另一窗口已经启用的版本重新写回 confirmed。
    validate_payload(version.payload)
    _lock_task_version(db, version)
    context = dict(version.context_snapshot or {})
    if not context.get("isolated_case_v2_confirmed"):
        if not confirm_isolated_case_v2:
            raise GradingVersionError(
                "确认前必须明确接受逐例独立执行；依赖跨用例共享状态的旧测试需人工处理"
            )
        context["isolated_case_v2_confirmed"] = True
        version.context_snapshot = context
        version.spec_digest = compute_spec_digest(
            version.payload, version.entry_function, version.compare_rules,
            context, version.rubric_id, version.score_cap_rules,
        )
    version.status = "confirmed"
    version.confirmed_by_id = actor_id
    version.confirmed_at = datetime.now(timezone.utc)
    if commit:
        db.commit()
    else:
        db.flush()
    return version


def _lock_task_version(db: Session, version: JudgeGradingVersion) -> None:
    """同题的切换按题目行串行，再核对窗口先前读到的版本状态。"""
    if version.judge_question_id is not None:
        model, target = JudgeQuestion, JudgeGradingVersion.judge_question_id
        question_id = version.judge_question_id
    elif version.exam_question_id is not None:
        model, target = ExamQuestion, JudgeGradingVersion.exam_question_id
        question_id = version.exam_question_id
    elif version.practice_problem_id is not None:
        from app.models.practice import PracticeProblem

        model, target = PracticeProblem, JudgeGradingVersion.practice_problem_id
        question_id = version.practice_problem_id
    else:
        return
    _lock_parent_question_row(db, model=model, question_id=question_id)
    status = db.scalar(select(JudgeGradingVersion.status).where(
        JudgeGradingVersion.id == version.id,
        target == question_id,
    ).with_for_update())
    if status != version.status:
        raise GradingVersionError("评分版本状态已变化，请刷新后重试")


_UNSET = object()


def _active_version_ids(db: Session, version: JudgeGradingVersion) -> set[int]:
    query = select(JudgeGradingVersion.id).where(JudgeGradingVersion.status == "active")
    if version.practice_problem_id is not None:
        # 练习两种口径各自保留一个 active 版本（与启用时退役范围一致）。
        query = query.where(
            JudgeGradingVersion.practice_problem_id == version.practice_problem_id,
            JudgeGradingVersion.grading_mode_snapshot == version.grading_mode_snapshot,
        )
    elif version.judge_question_id is not None:
        query = query.where(JudgeGradingVersion.judge_question_id == version.judge_question_id)
    else:
        query = query.where(JudgeGradingVersion.exam_question_id == version.exam_question_id)
    if db.get_bind().dialect.name != "sqlite":
        # The expected-active check runs after _lock_task_version waited for the
        # previous activator. InnoDB's plain REPEATABLE READ snapshot may still
        # predate that commit; force a current read so stale tabs receive 409.
        query = query.with_for_update().execution_options(populate_existing=True)
    return set(db.scalars(query).all())


def activate_version(db: Session, version: JudgeGradingVersion, *,
                     actor_id: int | None = None,
                     commit: bool = False,
                     expected_version_id: int | None = None,
                     expected_spec_digest: str | None = None,
                     expected_active_version_id=_UNSET) -> JudgeGradingVersion:
    """启用版本：同题目的旧 active 自动退役（只禁止新绑定，不影响历史绑定）。

    ``commit`` 默认 False（与历史行为一致：只 flush）。
    """
    if version.status not in ("confirmed", "retired"):
        raise GradingVersionError("只有 confirmed 版本可以启用")
    _lock_task_version(db, version)
    locked = db.scalar(
        select(JudgeGradingVersion).where(JudgeGradingVersion.id == version.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if locked is None:
        raise GradingVersionError("评分版本不存在，请刷新后重试")
    version = locked
    if expected_version_id is not None and int(expected_version_id) != version.id:
        raise GradingVersionError(
            "请求的评分版本与当前记录不一致，请刷新后重试",
            code="GRADING_VERSION_CONFLICT",
            fields={"reason": "STALE_VERSION_ID",
                    "expected_version_id": expected_version_id,
                    "version_id": version.id, "version_number": version.version},
        )
    current_digest = compute_spec_digest(
        version.payload, version.entry_function, version.compare_rules,
        version.context_snapshot, version.rubric_id, version.score_cap_rules,
    )
    if version.spec_digest != current_digest:
        raise GradingVersionError(
            "版本内容与摘要不一致（配置已变更），请重新保存后再启用",
            code="GRADING_VERSION_CONFLICT",
            fields={"reason": "SPEC_DIGEST_MISMATCH", "version_id": version.id,
                    "version_number": version.version, "spec_digest": version.spec_digest},
        )
    if expected_spec_digest is not None and expected_spec_digest != version.spec_digest:
        raise GradingVersionError(
            "候选评分版本已变化，请重新预检后再启用",
            code="GRADING_VERSION_CONFLICT",
            fields={"reason": "STALE_SPEC_DIGEST", "version_id": version.id,
                    "version_number": version.version,
                    "expected_spec_digest": expected_spec_digest,
                    "spec_digest": version.spec_digest},
        )
    if expected_active_version_id is not _UNSET:
        active_ids = _active_version_ids(db, version)
        expected = (None if expected_active_version_id is None
                    else int(expected_active_version_id))
        fresh = (not active_ids) if expected is None else (active_ids == {expected})
        if not fresh:
            current_active = next(iter(active_ids)) if len(active_ids) == 1 else None
            raise GradingVersionError(
                "当前启用的评分版本已变化，请重新预检后再启用",
                code="GRADING_VERSION_CONFLICT",
                fields={"reason": "STALE_ACTIVE_VERSION",
                        "expected_active_version_id": expected,
                        "current_active_version_id": current_active,
                        "current_active_version_ids": sorted(active_ids),
                        "version_id": version.id, "version_number": version.version,
                        "spec_digest": version.spec_digest},
            )
    validate_payload(version.payload)
    _validate_activation_strategy(db, version)
    query = select(JudgeGradingVersion).where(JudgeGradingVersion.status == "active")
    if version.practice_problem_id is not None:
        # 练习题两种口径（普通判题/AI 综合）各自保留一个 active 版本：
        # 全局开关关掉 AI 后新提交仍要能绑定普通判题版本，历史成绩也按口径分榜。
        query = query.where(
            JudgeGradingVersion.practice_problem_id == version.practice_problem_id,
            JudgeGradingVersion.grading_mode_snapshot == version.grading_mode_snapshot,
        )
    elif version.judge_question_id is not None:
        query = query.where(JudgeGradingVersion.judge_question_id == version.judge_question_id)
    else:
        query = query.where(JudgeGradingVersion.exam_question_id == version.exam_question_id)
    # InnoDB 的普通读可能仍在使用鉴权时的旧快照；锁后必须以当前读退役全部旧 active（含练习题）。
    query = query.with_for_update().execution_options(populate_existing=True)
    for previous in db.scalars(query).all():
        if previous.id != version.id:
            previous.status = "retired"
    version.status = "active"
    version.activated_at = datetime.now(timezone.utc)
    if version.confirmed_at is None:
        version.confirmed_by_id = actor_id
        version.confirmed_at = datetime.now(timezone.utc)
    if commit:
        db.commit()
    else:
        db.flush()
    return version


def retire_version(db: Session, version: JudgeGradingVersion) -> JudgeGradingVersion:
    if version.status != "active":
        raise GradingVersionError("只有 active 版本可以退役")
    _lock_task_version(db, version)
    version.status = "retired"
    db.flush()
    return version


def _validate_activation_strategy(db: Session, version: JudgeGradingVersion) -> None:
    payload = version.payload or {}
    if payload.get("schema_version") != 2 or payload.get("execution_model") != "isolated_case_v2":
        raise GradingVersionError("旧执行规范不能新启用；请迁移为逐例隔离版本")
    context = version.context_snapshot or {}
    if context.get("isolated_case_v2_confirmed") is not True:
        raise GradingVersionError("教师尚未确认逐例独立执行规则")
    groups = payload.get("groups") or []
    binary_cases = payload.get("binary_cases") or []
    if version.grading_mode_snapshot == "legacy":
        if not binary_cases:
            raise GradingVersionError("legacy 模式必须包含可信 binary_cases")
        return
    f_total = sum(float(group.get("max_score", 0)) for group in groups
                  if group.get("dimension") == "F")
    r_total = sum(float(group.get("max_score", 0)) for group in groups
                  if group.get("dimension") == "R")
    if abs(f_total - MAX_FUNCTIONAL_SCORE) > 1e-6 \
            or abs(r_total - MAX_ROBUSTNESS_SCORE) > 1e-6:
        raise GradingVersionError(
            f"{version.grading_mode_snapshot} 模式要求 F=60、R=10，当前 F={f_total}、R={r_total}"
        )
    if version.grading_mode_snapshot == "shadow" and not binary_cases:
        raise GradingVersionError("shadow 模式必须包含可信 binary_cases")
    if not rubric_binding_ok(db, version):
        raise GradingVersionError("AI 评分模式必须绑定已锁定且已冻结的 Rubric")


def active_version_for(db: Session, *, question_kind: str,
                       question_id: int) -> JudgeGradingVersion | None:
    query = select(JudgeGradingVersion).where(JudgeGradingVersion.status == "active")
    if question_kind == "assignment":
        query = query.where(JudgeGradingVersion.judge_question_id == question_id)
    elif question_kind == "practice_problem":
        query = query.where(JudgeGradingVersion.practice_problem_id == question_id)
    else:
        query = query.where(JudgeGradingVersion.exam_question_id == question_id)
    return db.scalars(query.order_by(JudgeGradingVersion.version.desc()).limit(1)).first()


def _executable_current_version(db: Session, *, question_kind: str, question):
    """Read a locked, confirmed v2 baseline belonging to this question only."""
    target_column = (JudgeGradingVersion.judge_question_id if question_kind == "assignment"
                     else JudgeGradingVersion.exam_question_id)
    version = db.scalar(select(JudgeGradingVersion).where(
        JudgeGradingVersion.id == question.current_grading_version_id,
        target_column == question.id,
        JudgeGradingVersion.status == "active",
    ).with_for_update().execution_options(populate_existing=True))
    if version is None or version.execution_mode != "data_v1" \
            or version.grading_mode_snapshot != (question.grading_mode or "legacy") \
            or version.confirmed_at is None or version.activated_at is None:
        return None
    try:
        validate_payload(version.payload)
        _validate_activation_strategy(db, version)
        if version.source_digest != compute_source_digest(version.payload, version.entry_function) \
                or version.spec_digest != compute_spec_digest(
                    version.payload, version.entry_function, version.compare_rules,
                    version.context_snapshot, version.rubric_id, version.score_cap_rules):
            return None
        if version.grading_mode_snapshot != "legacy":
            rubric_column = (QuestionRubric.judge_question_id if question_kind == "assignment"
                             else QuestionRubric.exam_question_id)
            rubric = db.scalar(select(QuestionRubric).where(
                QuestionRubric.id == version.rubric_id,
                rubric_column == question.id,
            ).with_for_update().execution_options(populate_existing=True))
            if rubric is None or rubric.status != "locked" \
                    or rubric.rubric_json != version.context_snapshot.get("rubric_snapshot") \
                    or rubric.version != version.context_snapshot.get("rubric_version"):
                return None
    except (GradingVersionError, TypeError, ValueError, KeyError):
        return None
    return version


def require_task_grading_versions_for_publish(db: Session, *, question_kind: str,
                                              questions) -> None:
    """Reject newly published code tasks without an executable trusted baseline."""
    from app.errors import api_error

    model = question_model_for(question_kind)
    missing = []
    for question in sorted(questions, key=lambda item: item.id):
        if question_kind == "exam" and question.question_type != "code":
            continue
        current = db.scalar(select(model).where(model.id == question.id)
                            .with_for_update().execution_options(populate_existing=True))
        if current is None or _executable_current_version(
                db, question_kind=question_kind, question=current) is None:
            missing.append(str(question.id))
    if missing:
        raise api_error(422, "GRADING_VERSION_REQUIRED",
                        "以下编程题缺少已启用的可信逐例隔离评分版本，请先确认并启用评分配置："
                        + "、".join(missing))


def clone_current_version_for_question(db: Session, *, question_kind: str,
                                      original_question, copied_question,
                                      actor_id: int) -> JudgeGradingVersion | None:
    """Clone an eligible current baseline and AI rubric inside the copy transaction.

    The caller locks source questions before entering. Ineligible templates remain
    editable drafts; publishing is the point at which a baseline is mandatory.
    """
    copied_question.current_grading_version_id = None
    source = _executable_current_version(db, question_kind=question_kind,
                                         question=original_question)
    if source is None:
        return None
    context = deepcopy(source.context_snapshot)
    context["copied_from"] = {"question_kind": question_kind,
                              "question_id": original_question.id,
                              "grading_version_id": source.id}
    rubric_id = None
    if source.grading_mode_snapshot != "legacy":
        original_rubric = db.get(QuestionRubric, source.rubric_id)
        rubric = QuestionRubric(
            **{"judge_question_id" if question_kind == "assignment" else "exam_question_id": copied_question.id},
            version=1, status="locked", source_hash=original_rubric.source_hash,
            source_snapshot=deepcopy(original_rubric.source_snapshot),
            rubric_json=deepcopy(original_rubric.rubric_json),
            model_name=original_rubric.model_name, raw_response=original_rubric.raw_response,
            locked_at=datetime.now(timezone.utc),
        )
        db.add(rubric)
        db.flush()
        rubric_id = rubric.id
        context["rubric_version"] = rubric.version
        context["rubric_snapshot"] = deepcopy(rubric.rubric_json)
    version = create_draft(
        db, question_kind=question_kind, question_id=copied_question.id,
        payload=deepcopy(source.payload), entry_function=source.entry_function,
        compare_rules=deepcopy(source.compare_rules), score_cap_rules=deepcopy(source.score_cap_rules),
        context_snapshot=context, rubric_id=rubric_id, source_kind=source.source_kind,
        execution_mode=source.execution_mode, grading_mode_snapshot=source.grading_mode_snapshot,
        actor_id=actor_id,
    )
    confirm_version(db, version, actor_id=actor_id, confirm_isolated_case_v2=True)
    activate_version(db, version, actor_id=actor_id)
    copied_question.current_grading_version_id = version.id
    db.flush()
    return version


def bind_submission_version(db: Session, submission: Submission) -> int | None:
    """提交创建时绑定题目当前 active 版本；没有则留空（后续转人工，不猜最新配置）。"""
    # 与教师切换顺序一致：题目 → 活动版本。共享当前读避免沿用登录时的
    # InnoDB 旧快照，其他学生可以并行读；只取 ID，不加载评分用例和上下文。
    submission.grading_version_id = db.scalar(
        select(JudgeGradingVersion.id).select_from(JudgeQuestion)
        .outerjoin(JudgeGradingVersion, (
            (JudgeGradingVersion.judge_question_id == JudgeQuestion.id)
            & (JudgeGradingVersion.status == "active")
        ))
        .where(JudgeQuestion.id == submission.question_id)
        .order_by(JudgeGradingVersion.version.desc()).limit(1)
        .with_for_update(read=True)
    )
    return submission.grading_version_id


def freeze_exam_versions(db: Session, submission: ExamSubmission) -> dict:
    """考试开始时冻结逐代码题的版本映射与分值。

    每道题都记录 ``{"version_id": int|None, "points": float}``：代码题版本与全部题目
    分值都在**开始考试时**冻结，教师之后修改实时题目不会影响本场考试。
    """
    # 开考鉴权的普通读可能已建立旧快照。按题目 → 版本的顺序一次共享当前读，
    # 只取映射需要的列；非代码题和无活动版本的题也必须保留原始分值。
    rows = db.execute(
        select(ExamQuestion.id, ExamQuestion.points, JudgeGradingVersion.id)
        .select_from(ExamQuestion)
        .outerjoin(JudgeGradingVersion, (
            (JudgeGradingVersion.exam_question_id == ExamQuestion.id)
            & (ExamQuestion.question_type == "code")
            & (JudgeGradingVersion.status == "active")
        ))
        .where(ExamQuestion.exam_id == submission.exam_id)
        .order_by(ExamQuestion.id, JudgeGradingVersion.version.desc())
        .with_for_update(read=True)
    )
    mapping: dict[str, dict] = {}
    for question_id, points, version_id in rows:
        # 若历史数据留下多个活动版本，仍按原有规则取最高版本号，不改写历史。
        mapping.setdefault(str(question_id), {"version_id": version_id, "points": float(points or 0)})
    submission.grading_version_map = mapping
    db.flush()
    return mapping


def frozen_points_for_question(submission: ExamSubmission, question_id: int) -> float | None:
    """从冻结映射读取该题在开始考试时的分值（兼容裸 int 旧数据）。"""
    entry = (submission.grading_version_map or {}).get(str(question_id))
    if isinstance(entry, dict):
        points = entry.get("points")
        return float(points) if points is not None else None
    return None


def version_id_from_map_entry(entry) -> int | None:
    """冻结映射条目 → 版本 ID（兼容旧数据裸 int）。"""
    if isinstance(entry, dict):
        return entry.get("version_id")
    return entry


def version_for_answer(db: Session, answer: ExamAnswer) -> JudgeGradingVersion | None:
    """答案的版本只从父级冻结映射解析；映射缺失/为空一律返回 None（转人工）。"""
    if answer.grading_version_id is None:
        return None
    return db.get(JudgeGradingVersion, answer.grading_version_id)


def apply_frozen_version(db: Session, answer: ExamAnswer,
                         submission: ExamSubmission) -> int | None:
    """创建/补建答案时从父级映射复制版本（禁止读取题目最新配置）。"""
    mapping = submission.grading_version_map or {}
    version_id = version_id_from_map_entry(mapping.get(str(answer.question_id)))
    answer.grading_version_id = version_id
    db.flush()
    return version_id


def bind_exam_answer_version(db: Session, answer: ExamAnswer) -> int | None:
    """答案入库时的绑定入口：父级已有冻结映射则复制；否则保持空并转人工。"""
    submission = db.get(ExamSubmission, answer.submission_id)
    if submission is None:
        answer.grading_version_id = None
        return None
    if submission.grading_version_map is None:
        # 旧会话没有基线：不静默绑定最新版本，交由人工/显式预检处理
        answer.grading_version_id = None
        return None
    return apply_frozen_version(db, answer, submission)


def set_question_current_version(db: Session, *, question_kind: str, question_id: int,
                                 version_id: int | None) -> None:
    """更新题目的 current_grading_version_id（启用/退役时保持一致）。"""
    model = question_model_for(question_kind)
    db.execute(update(model).where(model.id == question_id).values(
        current_grading_version_id=version_id))
    db.flush()


def rubric_binding_ok(db: Session, version: JudgeGradingVersion) -> bool:
    """需要 AI 的模式必须绑定仍存在且属于本题的 Rubric；否则版本不可启用。"""
    if version.grading_mode_snapshot == "legacy":
        return True
    if version.rubric_id is None:
        return False
    rubric = db.get(QuestionRubric, version.rubric_id)
    return frozen_rubric_matches(version, rubric)


def frozen_rubric_matches(version: JudgeGradingVersion, rubric: QuestionRubric | None) -> bool:
    """单题校验和批量预检共用冻结规则，避免两处对所属题目或版本的判断不同。"""
    context = version.context_snapshot or {}
    return bool(rubric and rubric.id == version.rubric_id and rubric.status == "locked"
                and _rubric_matches_version(rubric, version)
                and isinstance(context, dict)
                and isinstance(context.get("rubric_snapshot"), dict)
                and context.get("rubric_version") == rubric.version)


STEP_SAVE_DRAFT = "save_draft"
STEP_CONFIRM = "confirm"
STEP_ACTIVATE = "activate"


def version_case_count(version: JudgeGradingVersion) -> int:
    """用例总数：可信 binary_cases + 逐例隔离 groups 内用例数。"""
    payload = version.payload if isinstance(version.payload, dict) else {}
    binary = payload.get("binary_cases") or []
    groups = payload.get("groups") or []
    return len(binary) + sum(
        len(group.get("cases") or []) for group in groups if isinstance(group, dict)
    )


def version_summary(version: JudgeGradingVersion | None) -> dict | None:
    """结构化版本摘要：记录 ID 与版本序号分列，不把 ID 当序号展示。"""
    if version is None:
        return None
    payload = version.payload if isinstance(version.payload, dict) else {}
    context = version.context_snapshot if isinstance(version.context_snapshot, dict) else {}
    return {
        "version_id": version.id,
        "version_number": version.version,
        "status": version.status,
        "execution_mode": version.execution_mode,
        "grading_mode_snapshot": version.grading_mode_snapshot,
        "entry_function": version.entry_function,
        "case_count": version_case_count(version),
        "binary_case_count": len(payload.get("binary_cases") or []),
        "group_count": len(payload.get("groups") or []),
        "schema_version": payload.get("schema_version"),
        "execution_model": payload.get("execution_model"),
        "functional_total": payload.get("functional_total"),
        "robustness_total": payload.get("robustness_total"),
        "spec_digest": version.spec_digest,
        "source_digest": version.source_digest,
        "rubric_id": version.rubric_id,
        "confirmed_at": version.confirmed_at,
        "activated_at": version.activated_at,
        "isolated_case_v2_confirmed": context.get("isolated_case_v2_confirmed") is True,
    }


def _question_expected_grading_mode(question_kind: str, question) -> str:
    if question_kind == "practice_problem":
        return practice_version_mode(question)
    return getattr(question, "grading_mode", "legacy") or "legacy"


def _version_issue(version: JudgeGradingVersion | None, code: str, step: str,
                   message: str, *, reason: str | None = None) -> dict:
    summary = version_summary(version) or {}
    return {
        "code": code,
        "step": step,
        "reason_code": code,
        "reason": reason or message,
        "message": message,
        "version_id": summary.get("version_id"),
        "version_number": summary.get("version_number"),
        "version_status": summary.get("status"),
        "case_count": summary.get("case_count"),
        "spec_digest": summary.get("spec_digest"),
        "source_digest": summary.get("source_digest"),
    }


def _candidate_blockers(db: Session, *, question_kind: str, question,
                        candidate: JudgeGradingVersion | None) -> list[dict]:
    """A specific version's path to activation, as structured blockers.

    Drafts only need explicit confirmation (``confirm_version`` accepts the
    isolated-case acknowledgement in the same call), so strategy checks run
    once a version is confirmed/retired/active.  Never relaxes the existing
    per-case isolation, F/R weight, digest or Rubric requirements.
    """
    if candidate is None:
        return [_version_issue(
            None, "GRADING_VERSION_MISSING", STEP_SAVE_DRAFT,
            "尚未保存评分版本草稿", reason="no_grading_version",
        )]
    issues: list[dict] = []
    version_label = f"第 {candidate.version} 版（记录 ID {candidate.id}）"
    payload = candidate.payload if isinstance(candidate.payload, dict) else {}
    fmt_bad = (
        payload.get("schema_version") != 2
        or payload.get("execution_model") != "isolated_case_v2"
        or candidate.execution_mode != "data_v1"
    )
    if candidate.status == "draft":
        issues.append(_version_issue(
            candidate, "GRADING_VERSION_DRAFT_NOT_CONFIRMED", STEP_CONFIRM,
            f"{version_label}仍是草稿，需教师核对后确认并冻结逐例独立执行规则",
            reason="status_draft",
        ))
    elif candidate.status == "active":
        if candidate.confirmed_at is None:
            issues.append(_version_issue(
                candidate, "GRADING_VERSION_NOT_CONFIRMED", STEP_CONFIRM,
                f"{version_label}缺少确认记录", reason="missing_confirmed_at",
            ))
        if candidate.activated_at is None:
            issues.append(_version_issue(
                candidate, "GRADING_VERSION_NOT_ACTIVATED", STEP_ACTIVATE,
                f"{version_label}缺少启用记录", reason="missing_activated_at",
            ))
    elif candidate.status == "retired":
        # Retired versions may be activated again (activate_version permits it);
        # only real config problems block the path.
        if candidate.confirmed_at is None:
            issues.append(_version_issue(
                candidate, "GRADING_VERSION_NOT_CONFIRMED", STEP_CONFIRM,
                f"{version_label}缺少确认记录，请重新确认后再启用",
                reason="missing_confirmed_at",
            ))
    if fmt_bad:
        issues.append(_version_issue(
            candidate, "GRADING_VERSION_LEGACY_FORMAT", STEP_CONFIRM,
            f"{version_label}不是 schema_version=2 的逐例隔离开关配置，需重新预检并保存新版本",
            reason="legacy_execution_format",
        ))
    expected_mode = _question_expected_grading_mode(question_kind, question)
    if candidate.grading_mode_snapshot != expected_mode:
        issues.append(_version_issue(
            candidate, "GRADING_MODE_MISMATCH", STEP_CONFIRM,
            f"{version_label}的评分模式为 {candidate.grading_mode_snapshot}，当前题目为 {expected_mode}，请重新保存版本",
            reason="grading_mode_snapshot_mismatch",
        ))
    try:
        source_digest = compute_source_digest(candidate.payload, candidate.entry_function)
        if candidate.source_digest != source_digest:
            issues.append(_version_issue(
                candidate, "GRADING_VERSION_SOURCE_DIGEST_MISMATCH", STEP_CONFIRM,
                f"{version_label}的来源摘要与内容不一致，请重新保存", reason="source_digest_mismatch",
            ))
    except (TypeError, ValueError):
        issues.append(_version_issue(
            candidate, "GRADING_VERSION_INVALID_PAYLOAD", STEP_CONFIRM,
            f"{version_label}的用例内容无法计算来源摘要", reason="invalid_payload",
        ))
    try:
        spec_digest = compute_spec_digest(
            candidate.payload, candidate.entry_function, candidate.compare_rules,
            candidate.context_snapshot, candidate.rubric_id, candidate.score_cap_rules,
        )
        if candidate.spec_digest != spec_digest:
            issues.append(_version_issue(
                candidate, "GRADING_VERSION_SPEC_DIGEST_MISMATCH", STEP_CONFIRM,
                f"{version_label}的内容与冻结摘要不一致，请重新保存", reason="spec_digest_mismatch",
            ))
    except (TypeError, ValueError):
        issues.append(_version_issue(
            candidate, "GRADING_VERSION_INVALID_PAYLOAD", STEP_CONFIRM,
            f"{version_label}的配置无法计算冻结摘要", reason="invalid_spec",
        ))
    try:
        validate_payload(candidate.payload)
    except (GradingVersionError, TypeError, ValueError) as exc:
        issues.append(_version_issue(
            candidate, "GRADING_VERSION_INVALID_PAYLOAD", STEP_CONFIRM,
            f"{version_label}的用例数据不合法：{exc}", reason="invalid_payload",
        ))
    if candidate.status in ("confirmed", "retired", "active") and not fmt_bad:
        try:
            _validate_activation_strategy(db, candidate)
        except GradingVersionError as exc:
            message = str(exc)
            if "逐例" in message or "确认" in message:
                code, step = "GRADING_VERSION_ISOLATION_NOT_CONFIRMED", STEP_CONFIRM
            elif "F=60" in message:
                code, step = "GRADING_VERSION_INVALID_WEIGHTS", STEP_ACTIVATE
            elif "Rubric" in message or "rubric" in message:
                code, step = "GRADING_VERSION_RUBRIC_REQUIRED", STEP_ACTIVATE
            elif "binary_cases" in message:
                code, step = "GRADING_VERSION_INVALID_PAYLOAD", STEP_CONFIRM
            else:
                code, step = "GRADING_VERSION_STRATEGY_INVALID", STEP_ACTIVATE
            issues.append(_version_issue(
                candidate, code, step, f"{version_label}：{message}", reason=code.lower(),
            ))
    return issues


def diagnose_question_baseline(db: Session, *, question_kind: str, question,
                               lock: bool = False) -> dict:
    """Read-only diagnosis of whether a question has an executable current baseline.

    Mirrors ``_executable_current_version`` for publish preflight without
    returning secret payloads, and explains every gap as a structured issue
    (record ID vs ordinal kept separate).  ``lock=True`` takes current locking
    reads for use inside the publish confirmation transaction.
    """
    model = question_model_for(question_kind)
    target = (
        JudgeGradingVersion.judge_question_id if question_kind == "assignment"
        else JudgeGradingVersion.exam_question_id if question_kind == "exam"
        else JudgeGradingVersion.practice_problem_id
    )
    query = (
        select(JudgeGradingVersion).where(target == question.id)
        .order_by(JudgeGradingVersion.version.desc(), JudgeGradingVersion.id.desc())
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    versions = db.scalars(query).all()
    if lock:
        refreshed = db.scalar(
            select(model).where(model.id == question.id).with_for_update()
            .execution_options(populate_existing=True)
        )
        if refreshed is not None:
            question = refreshed
    by_id = {row.id: row for row in versions}
    active = next((row for row in versions if row.status == "active"), None)
    latest = versions[0] if versions else None
    current_id = getattr(question, "current_grading_version_id", None)
    current = by_id.get(current_id) if current_id is not None else None

    executable = None
    issues: list[dict] = []
    if not versions:
        issues = _candidate_blockers(db, question_kind=question_kind, question=question,
                                     candidate=None)
    else:
        candidate = current or active or latest
        issues = _candidate_blockers(db, question_kind=question_kind, question=question,
                                     candidate=candidate)
        if current is None and active is not None:
            issues.append(_version_issue(
                active, "GRADING_VERSION_NOT_BOUND", STEP_ACTIVATE,
                f"已有启用版本第 {active.version} 版（记录 ID {active.id}），但题目尚未绑定当前启用版本",
                reason="current_grading_version_id_missing",
            ))
        if candidate.status == "confirmed":
            issues.append(_version_issue(
                candidate, "GRADING_VERSION_NOT_ACTIVE", STEP_ACTIVATE,
                f"第 {candidate.version} 版（记录 ID {candidate.id}）已确认但尚未启用",
                reason="status_confirmed_not_active",
            ))
        elif candidate.status == "retired":
            issues.append(_version_issue(
                candidate, "GRADING_VERSION_RETIRED", STEP_ACTIVATE,
                f"第 {candidate.version} 版（记录 ID {candidate.id}）已退役且当前未启用",
                reason="status_retired",
            ))
        if (current is not None and active is not None and candidate is current
                and current.id == active.id and current.status == "active" and not issues):
            executable = current

    # Dedupe while preserving order.
    seen: set[tuple] = set()
    unique_issues: list[dict] = []
    for issue in issues:
        key = (issue.get("code"), issue.get("step"), issue.get("version_id"), issue.get("message"))
        if key not in seen:
            seen.add(key)
            unique_issues.append(issue)
    return {
        "ready": executable is not None,
        "question_id": question.id,
        "grading_mode": getattr(question, "grading_mode", None),
        "current_grading_version_id": current_id,
        "active_version": version_summary(active),
        "latest_version": version_summary(latest),
        "executable_version": version_summary(executable),
        "issues": unique_issues,
    }


# ─────────────────────────────────────────────────────────────
# 启用前预检（批次三 3E）：不得自行假定"没有教学影响"
# ─────────────────────────────────────────────────────────────

IN_FLIGHT_STATUSES = ("queued", "running")


def _question_order_index(db: Session, question_kind: str, question_id: int) -> int | None:
    """1-based position of the question inside its task (by question ID order)."""
    if question_kind not in ("assignment", "exam"):
        return None
    model = question_model_for(question_kind)
    scope_column = model.assignment_id if question_kind == "assignment" else model.exam_id
    scope_id = db.scalar(select(scope_column).where(model.id == question_id))
    if scope_id is None:
        return None
    ids = db.scalars(
        select(model.id).where(scope_column == scope_id).order_by(model.id)
    ).all()
    try:
        return ids.index(question_id) + 1
    except ValueError:
        return None


def enablement_preflight(db: Session, *, question_kind: str, question_id: int,
                         version_id: int | None = None) -> dict:
    """启用 data_v1 前的影响面核查。

    返回：

    * ``active_version``：当前启用的版本（若有）；
    * ``in_flight``：该题正在排队/判题中的任务数（**切换前必须等它们结束**）；
    * ``unbound_legacy``：已终态但没有版本基线的历史提交/答案数——启用后这些记录若被
      重新判题会 fail-closed 转人工，教师需要知道数量；
    * ``started_exams``（考试题）：仍在进行中的考试场次数——这些场次使用开考时冻结的
      版本，不受后续切换影响；
    * ``blocking`` / ``warnings``：给调用方直接展示的结论。

    结构化字段（兼容原有 ``blocking`` / ``warnings`` 字符串）：

    * ``blockers``：每项含 ``code`` / ``step`` / ``reason`` / ``question_id`` /
      ``question_index`` / ``version_id`` / ``version_number`` / ``case_count`` /
      ``spec_digest`` 等，记录 ID 与版本序号分列；
    * ``steps``：保存草稿、确认并冻结逐例规则、启用三个独立步骤的状态与阻塞项；
    * ``candidate_version``：本次预检针对的版本摘要（默认最新版，可用 ``version_id`` 指定）；
    * ``expected_active_version_id``：页面调用激活接口时回传的当前活动版本记录 ID。
    """
    if question_kind not in ("assignment", "exam", "practice_problem"):
        raise GradingVersionError("question_kind 必须是 assignment 或 exam 或 practice_problem")
    report: dict = {"question_kind": question_kind, "question_id": question_id,
                    "in_flight": 0, "unbound_legacy": 0, "started_exams": 0,
                    "active_version": None, "blocking": [], "warnings": []}

    if question_kind == "practice_problem":
        from app.models.practice import PracticeSubmission

        in_flight = db.scalar(
            select(func.count()).select_from(PracticeSubmission).where(
                PracticeSubmission.problem_id == question_id,
                PracticeSubmission.grading_status.in_(IN_FLIGHT_STATUSES))
        ) or 0
        unbound = db.scalar(
            select(func.count()).select_from(PracticeSubmission).where(
                PracticeSubmission.problem_id == question_id,
                PracticeSubmission.grading_version_id.is_(None),
                PracticeSubmission.grading_status.notin_(IN_FLIGHT_STATUSES))
        ) or 0
    elif question_kind == "assignment":
        in_flight = db.scalar(
            select(func.count()).select_from(Submission).where(
                Submission.question_id == question_id,
                Submission.grading_status.in_(IN_FLIGHT_STATUSES))
        ) or 0
        unbound = db.scalar(
            select(func.count()).select_from(Submission).where(
                Submission.question_id == question_id,
                Submission.grading_version_id.is_(None),
                Submission.grading_status.notin_(IN_FLIGHT_STATUSES))
        ) or 0
    else:
        in_flight = db.scalar(
            select(func.count()).select_from(ExamAnswer).where(
                ExamAnswer.question_id == question_id,
                ExamAnswer.grading_status.in_(IN_FLIGHT_STATUSES))
        ) or 0
        unbound = db.scalar(
            select(func.count()).select_from(ExamAnswer).where(
                ExamAnswer.question_id == question_id,
                ExamAnswer.grading_version_id.is_(None),
                ExamAnswer.grading_status.notin_(IN_FLIGHT_STATUSES))
        ) or 0
        report["started_exams"] = db.scalar(
            select(func.count()).select_from(ExamSubmission).join(
                ExamQuestion, ExamQuestion.exam_id == ExamSubmission.exam_id).where(
                ExamQuestion.id == question_id,
                ExamSubmission.status.in_(("started", "submitted", "grading")))
        ) or 0

    active = active_version_for(db, question_kind=question_kind, question_id=question_id)
    if active is not None:
        report["active_version"] = {"id": active.id, "version": active.version,
                                    "execution_mode": active.execution_mode,
                                    "status": active.status}
    report["in_flight"] = int(in_flight)
    report["unbound_legacy"] = int(unbound)
    question_model = question_model_for(question_kind)
    question = db.get(question_model, question_id)
    target_column = (
        JudgeGradingVersion.judge_question_id if question_kind == "assignment"
        else JudgeGradingVersion.exam_question_id if question_kind == "exam"
        else JudgeGradingVersion.practice_problem_id
    )
    candidate = None
    if version_id is not None:
        candidate = db.get(JudgeGradingVersion, version_id)
        if candidate is None or getattr(candidate, target_column.key) != question_id:
            raise GradingVersionError("指定的评分版本不存在或不属于该题目")
    else:
        candidate = db.scalar(
            select(JudgeGradingVersion).where(target_column == question_id)
            .order_by(JudgeGradingVersion.version.desc(), JudgeGradingVersion.id.desc())
            .limit(1)
        )
    index = _question_order_index(db, question_kind, question_id)
    question_label = getattr(question, "title", None) or getattr(question, "prompt", None)
    candidate_summary = version_summary(candidate)
    structural_blockers: list[dict] = []
    structural_warnings: list[dict] = []
    if in_flight:
        message = f"有 {in_flight} 个任务正在排队或判题中，切换版本前必须先等它们结束"
        report["blocking"].append(message)
        structural_blockers.append({
            "code": "IN_FLIGHT_GRADING",
            "step": STEP_ACTIVATE,
            "reason_code": "IN_FLIGHT_GRADING",
            "reason": "in_flight_grading",
            "message": message,
            "question_id": question_id,
            "question_index": index,
            "question_title": question_label,
            "version_id": candidate_summary["version_id"] if candidate_summary else None,
            "version_number": candidate_summary["version_number"] if candidate_summary else None,
            "case_count": candidate_summary["case_count"] if candidate_summary else None,
            "spec_digest": candidate_summary["spec_digest"] if candidate_summary else None,
            "source_digest": candidate_summary["source_digest"] if candidate_summary else None,
            "in_flight": int(in_flight),
        })
    candidate_issues = (
        _candidate_blockers(db, question_kind=question_kind, question=question,
                            candidate=candidate) if question is not None else []
    )
    for issue in candidate_issues:
        enriched = {
            **issue,
            "question_id": question_id,
            "question_index": index,
            "question_title": question_label,
        }
        structural_blockers.append(enriched)
        message = enriched.get("message") or enriched.get("reason") or "评分版本尚未满足启用条件"
        if message not in report["blocking"]:
            report["blocking"].append(message)
    if unbound:
        message = f"有 {unbound} 条历史记录没有评分版本基线：启用后若被重新判题将转人工复核"
        report["warnings"].append(message)
        structural_warnings.append({
            "code": "UNBOUND_LEGACY_RECORDS", "reason_code": "UNBOUND_LEGACY_RECORDS",
            "reason": "unbound_legacy", "message": message, "count": int(unbound),
            "question_id": question_id, "question_index": index,
        })
    if report["started_exams"]:
        message = f"有 {report['started_exams']} 场考试仍在进行：它们使用开考时冻结的版本，不受本次切换影响"
        report["warnings"].append(message)
        structural_warnings.append({
            "code": "STARTED_EXAMS_FROZEN", "reason_code": "STARTED_EXAMS_FROZEN",
            "reason": "started_exams", "message": message,
            "count": int(report["started_exams"]),
            "question_id": question_id, "question_index": index,
        })
    confirm_blockers = [
        item for item in structural_blockers
        if item.get("step") == STEP_CONFIRM
        and item.get("code") != "GRADING_VERSION_DRAFT_NOT_CONFIRMED"
    ]
    activate_blockers = [
        item for item in structural_blockers if item.get("step") == STEP_ACTIVATE
    ]

    def step(key: str, label: str, done: bool, blocked: list[dict]) -> dict:
        status = "done" if done else ("blocked" if blocked else "pending")
        return {"key": key, "label": label, "status": status,
                "done": done, "issues": blocked}

    confirm_done = bool(
        candidate is not None and candidate.status in ("confirmed", "active", "retired")
        and not confirm_blockers
    )
    activate_done = bool(
        candidate is not None and candidate.status == "active" and not activate_blockers
    )
    steps = [
        # 缺少草稿是“待保存”的可执行步骤，不是保存动作被阻塞。
        step(STEP_SAVE_DRAFT, "保存评分版本草稿", candidate is not None, []),
        step(STEP_CONFIRM, "确认并冻结逐例独立执行规则", confirm_done, confirm_blockers),
        step(STEP_ACTIVATE, "启用版本", activate_done, activate_blockers),
    ]
    report.update({
        "question": {
            "id": question_id,
            "index": index,
            "title": question_label,
            "grading_mode": getattr(question, "grading_mode", None) if question is not None else None,
            "current_grading_version_id": getattr(question, "current_grading_version_id", None)
            if question is not None else None,
        },
        "question_index": index,
        "candidate_version": candidate_summary,
        "active_version_detail": version_summary(active),
        "expected_active_version_id": active.id if active is not None else None,
        "blockers": structural_blockers,
        "warnings_detail": structural_warnings,
        "steps": steps,
    })
    report["ready"] = not structural_blockers
    return report


def assert_enablement_allowed(db: Session, *, question_kind: str, question_id: int,
                             acknowledge_in_flight: bool = False) -> dict:
    """启用前门禁：在途任务未确认时必须拒绝，避免判到一半切换协议。"""
    report = enablement_preflight(db, question_kind=question_kind, question_id=question_id)
    if report["in_flight"] and not acknowledge_in_flight:
        raise GradingVersionError(
            f"有 {report['in_flight']} 个任务正在排队或判题中，请等待结束后再启用"
            "（如确认无影响，可显式确认在途任务后继续）")
    return report


def build_data_payload_from_generated_groups(groups, *, entry_function: str,
                                             max_score: float = 60.0) -> tuple[dict, dict]:
    """逐组静态转换 AI 生成用例，保留 F/R 边界与每组权重。

    每组独立解析；任一组有未转换断言、无用例或不支持语义时整批拒绝，
    不留下部分候选。源码不执行，返回 ``(payload, 预检报告)``。
    """
    from app.services import grading_conversion

    if not groups:
        raise GradingVersionError("AI 未生成任何测试代码")
    converted_groups = []
    group_reports = []
    combined_cases = []
    combined_functions = []
    f_total = r_total = 0.0
    seen_ids = set()
    for group in groups:
        raw = group.model_dump() if hasattr(group, "model_dump") else dict(group)
        group_id = raw.get("id")
        name = raw.get("name")
        dimension = raw.get("dimension")
        weight = raw.get("max_score")
        source = raw.get("tests")
        if not isinstance(group_id, str) or not group_id or group_id in seen_ids:
            raise GradingVersionError("AI 测试组缺少唯一 ID")
        seen_ids.add(group_id)
        if dimension not in ("F", "R") or not isinstance(weight, (int, float)) \
                or isinstance(weight, bool) or weight <= 0:
            raise GradingVersionError(f"测试组 {group_id} 的维度或权重无效")
        try:
            report = grading_conversion.analyze_pytest_source(
                source, entry_function=entry_function)
        except (TypeError, ValueError) as exc:
            raise GradingVersionError(f"测试组 {group_id} 无法静态分析：{exc}") from exc
        group_report = {
            "id": group_id, "name": str(name or group_id), "dimension": dimension,
            "max_score": float(weight), "convertible_count": report["convertible_count"],
            "unsupported_count": report["unsupported_count"],
            "fully_convertible": report["fully_convertible"],
            "cases": report["cases"],
        }
        group_reports.append(group_report)
        if not report["fully_convertible"] or report["unsupported_count"]:
            reasons = "；".join(sorted({case.get("reason") or "未知原因"
                                        for case in report["cases"]
                                        if case.get("status") == "unsupported"})) or "没有可转换用例"
            raise GradingVersionError(
                f"测试组 {group_id} 未完整转换（unsupported={report['unsupported_count']}）：{reasons}"
            )
        one_group = grading_conversion.build_conversion_payload(
            report, entry_function=entry_function, group_id=group_id,
            group_name=str(name or group_id), max_score=float(weight), dimension=dimension)
        converted_groups.extend(one_group["groups"])
        combined_cases.extend({**case, "case_id": f"{group_id}:{case['case_id']}"}
                              for case in report["cases"])
        combined_functions.extend({**item, "group_id": group_id} for item in report["functions"])
        if dimension == "F":
            f_total += float(weight)
        else:
            r_total += float(weight)
    if abs(f_total - 60.0) > 1e-6 or abs(r_total - 10.0) > 1e-6:
        raise GradingVersionError(f"AI 用例分组权重必须满足 F=60、R=10，当前 F={f_total}、R={r_total}")
    report = {
        "schema_version": 2, "entry_function": entry_function,
        "cases": combined_cases, "functions": combined_functions,
        "convertible_count": sum(item["convertible_count"] for item in group_reports),
        "unsupported_count": 0, "fully_convertible": True,
        "groups": group_reports, "notes": [],
    }
    payload = {
        "schema_version": 2, "entry_function": entry_function,
        "execution_model": "isolated_case_v2", "binary_cases": [],
        "groups": converted_groups,
    }
    return payload, report
