"""QA-008：数据题环境变体、精度边界、公开自测与演示评分版本。"""
from __future__ import annotations

import math
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models import (
    Assignment, EnvironmentVersion, ExamSubmission, JudgeGradingVersion, JudgeQuestion,
    QuestionRubric, Submission,
)
from app.seed_demo.tasks import (
    ZSCORE_NUMPY, ZSCORE_PURE, environment_supports, resolve_data_task,
)
from app.services.grading_compare import compare_case
from app.services.grading_values import encode_value
from app.services.public_case_assertions import render_public_case_suite
from test_seed_demo import _run_seed, _seed_basic_env


def _append_test(tests: dict, name: str, fn, ns: dict):
    with pytest.raises(AssertionError):
        fn()


def _public_suite_passes(solution: str, public_cases: list[dict]):
    namespace = {}
    exec(solution, namespace)
    namespace["zscore"] = namespace["zscore"]
    suite = render_public_case_suite("zscore", public_cases)
    exec(suite, namespace)
    namespace["test_public_cases"]()


def test_environment_supports_requires_available_digest_and_resolved_packages():
    basic = SimpleNamespace(status="available", image_digest="sha256:c9", resolved_packages={"pytest": "8"})
    draft = SimpleNamespace(status="draft", image_digest="", resolved_packages={"numpy": "2.1.3", "pandas": "2.2.3"})
    data = SimpleNamespace(status="available", image_digest="sha256:data", resolved_packages={"numpy": "2.1.3", "pandas": "2.2.3"})
    assert environment_supports(data, ["numpy", "pytest"]) is False
    assert environment_supports(draft, ["numpy"]) is False
    assert environment_supports(basic, ["numpy"]) is False
    assert environment_supports(data, ["numpy", "pandas"]) is True
    # 仅验证 data profile：draft/缺 digest 都不允许绑定 NumPy 原生题。
    task, env = resolve_data_task("zscore", {"data": draft, "basic": basic})
    assert task["variant"] == "pure_python" and env is basic
    task, env = resolve_data_task("zscore", {"data": data, "basic": basic})
    assert task["variant"] == "numpy" and env is data
    assert "NumPy 数据环境" in task["description"]
    assert "import numpy as np" in task["starter"]
    task, env = resolve_data_task("fill_missing_scores", {"data": data, "basic": basic})
    assert task["variant"] == "pandas" and env is data


@pytest.mark.parametrize("task", [ZSCORE_PURE])
def test_zscore_pure_reference_solution_and_hidden_contract(task):
    # 当前开发 venv 也未安装 numpy；纯 Python 回退参考解与隐藏契约先真实执行。
    namespace = {}
    exec(task["solution"], namespace)
    fn = namespace["zscore"]
    assert fn([]) == []
    assert fn([5.0]) == [0.0]
    assert fn([2.0, 2.0, 2.0]) == [0.0, 0.0, 0.0]
    result = fn([1.0, 2.0, 3.0])
    assert isinstance(result, list) and len(result) == 3
    for actual, expected in zip(result, [-1.224744871391589, 0.0, 1.224744871391589]):
        assert math.isclose(actual, expected, rel_tol=0.0, abs_tol=5e-5)
    # 单元素使用总体标准差 ddof=0；样本标准差实现或非有限值均不能过线。
    assert all(case.get("compare", {}).get("abs_tol") == 5e-5 for case in task["cases"])
    assert all(case.get("compare", {}).get("rel_tol") == 0.0 for case in task["cases"])
    assert task["cases"][0]["expected"][0] == -1.224744871391589
    assert "纯 Python" in ZSCORE_PURE["description"] and "NumPy" in ZSCORE_PURE["description"]
    assert "import numpy" not in ZSCORE_PURE["starter"] + ZSCORE_PURE["hidden"] + ZSCORE_PURE["solution"]
    assert "纯 Python" not in ZSCORE_NUMPY["description"]


def test_zscore_numpy_variant_is_explicit_and_not_bound_without_verified_env():
    assert ZSCORE_NUMPY["variant"] == "numpy"
    assert "NumPy 数据环境" in ZSCORE_NUMPY["description"]
    assert "import numpy as np" in ZSCORE_NUMPY["starter"]
    # 原生变体的真实 NumPy 执行需在已验证 data 镜像中验收；这里只核对任务契约。
    assert ZSCORE_NUMPY["cases"] == ZSCORE_PURE["cases"]


def test_public_self_test_uses_array_tolerance_and_rejects_wrong_shape_and_nonfinite():
    # 规范内：全精度参考解、四位小数展示值可通过（边界差 < 0.00005）。
    _public_suite_passes(ZSCORE_PURE["solution"], ZSCORE_PURE["cases"])
    rounded4 = "def zscore(values):\n    table = {(): [], (5.0,): [0.0], (4.0, 4.0, 4.0): [0.0, 0.0, 0.0]}\n    return table.get(tuple(values), [-1.2247, 0.0, 1.2247])\n"
    _public_suite_passes(rounded4, ZSCORE_PURE["cases"])

    def suite_fails(code):
        with pytest.raises(AssertionError):
            _public_suite_passes(code, ZSCORE_PURE["cases"])

    # 三位小数舍入超出 0.00005 边界；错误形状/非有限值/布尔伪装数值均失败。
    suite_fails("def zscore(values):\n    return [] if not values else ([0.0]*len(values)) if len(values)!=3 or len(set(values))==1 else [-1.225, 0.0, 1.225]\n")
    suite_fails("def zscore(values):\n    return [0.0, 0.0]\n")
    suite_fails("def zscore(values):\n    return [float('nan'), 0.0, 0.0]\n")
    suite_fails("def zscore(values):\n    return [False, 0, 0]\n")


def test_formal_array_comparator_uses_exact_shape_declared_tolerance_and_rejects_nonfinite():
    rule = {"kind": "array", "shape": "exact", "abs_tol": 0.00005, "rel_tol": 0.0}
    expected = encode_value([-1.224744871391589, 0.0, 1.224744871391589])
    assert compare_case(encode_value([-1.2247, 0.0, 1.2247]), expected, rule)["outcome"] == "passed"
    assert compare_case(encode_value([-1.225, 0.0, 1.225]), expected, rule)["outcome"] == "failed"
    assert compare_case(encode_value([-1.2247, 0.0]), expected, rule)["outcome"] == "failed"
    manual = lambda bad: {"t": "list", "v": [bad, {"t": "float", "v": 0.0}, {"t": "float", "v": 0.0}]}
    assert compare_case(manual({"t": "float", "v": float("nan")}), expected, rule)["outcome"] != "passed"
    assert compare_case(manual({"t": "float", "v": float("inf")}), expected, rule)["outcome"] != "passed"
    assert compare_case(encode_value([False, 0.0, 0.0]), expected, rule)["outcome"] != "passed"


def test_demo_seed_binds_versions_rubrics_environment_and_pure_vector_fallback(db_session_factory):
    _seed_basic_env(db_session_factory)
    _run_seed(db_session_factory)
    with db_session_factory() as db:
        published = list(db.scalars(
            select(Assignment).where(Assignment.status == "published")
        ).all())
        assert published
        active_ai_count = legacy_count = 0
        for assignment in published:
            questions = list(db.scalars(
                select(JudgeQuestion).where(JudgeQuestion.assignment_id == assignment.id)
            ).all())
            assert questions
            for question in questions:
                active = db.scalar(select(JudgeGradingVersion).where(
                    JudgeGradingVersion.judge_question_id == question.id,
                    JudgeGradingVersion.status == "active",
                ))
                assert active is not None, f"已发布题目缺少 active 可信版本: {assignment.title}/{question.title}"
                assert question.current_grading_version_id == active.id
                assert (active.context_snapshot or {}).get("isolated_case_v2_confirmed") is True
                if active.grading_mode_snapshot in ("active", "shadow"):
                    active_ai_count += 1
                    assert active.grading_mode_snapshot == "active"
                    rubric = db.get(QuestionRubric, active.rubric_id)
                    assert rubric is not None and rubric.status == "locked"
                    groups = active.payload.get("groups") or []
                    assert sum(g["max_score"] for g in groups if g["dimension"] == "F") == 60
                    assert sum(g["max_score"] for g in groups if g["dimension"] == "R") == 10
                    assert all(g["cases"] for g in groups)
                else:
                    legacy_count += 1
                    assert active.payload.get("binary_cases")
                subs = list(db.scalars(select(Submission).where(Submission.question_id == question.id)).all())
                for sub in subs:
                    assert sub.grading_version_id == active.id, "新播种提交必须冻结当时 active 版本"
                    assert sub.environment_version_id == (
                        question.environment_version_id or assignment.environment_version_id
                    )
                    assert sub.allowed_imports_snapshot == list(assignment.allowed_imports or [])
                    assert sub.import_policy_mode_snapshot == "restricted"
        assert active_ai_count >= 2 and legacy_count >= 8

        vector = db.scalar(select(Assignment).where(Assignment.title.like("%向量标准化")))
        assert vector is not None
        question = db.scalar(select(JudgeQuestion).where(JudgeQuestion.assignment_id == vector.id))
        env = db.get(EnvironmentVersion, vector.environment_version_id)
        assert env.status == "available"
        assert not environment_supports(env, ["numpy"])
        assert not environment_supports(env, ["pandas"])
        assert "纯 Python 兼容模式" in vector.description and "纯 Python 兼容模式" in question.description
        assert "NumPy" in question.description
        assert "import numpy" not in question.starter_code + question.hidden_tests + (question.reference_solution or "")
        assert "pandas" not in question.starter_code + question.hidden_tests + (question.reference_solution or "")
        assert answer_is_ok(question.reference_solution)
        assert vector.allowed_imports == ["pytest"]
        assert vector.import_policy_mode == "restricted"
        # 原生变体的版本/报告仍保留说明但当前环境未绑定 NumPy，不冒充可用。
        active = db.scalar(select(JudgeGradingVersion).where(
            JudgeGradingVersion.judge_question_id == question.id,
            JudgeGradingVersion.status == "active",
        ))
        assert (active.context_snapshot or {}).get("task_variant") == "pure_python"
        # 考试冻结快照未受本次作业版本准备影响。
        assert db.scalar(select(ExamSubmission.id).limit(1)) is not None


def answer_is_ok(solution: str) -> bool:
    namespace = {}
    exec(solution, namespace)
    fn = namespace["zscore"]
    try:
        _public_suite_passes(solution, ZSCORE_PURE["cases"])
    except AssertionError:
        return False
    return fn([1.0, 2.0, 3.0])[1] == 0.0
