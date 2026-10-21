"""外部题库导入：字段映射、幂等、发布版本与冲突保护。"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from conftest import create_user
from app.models import JudgeGradingVersion
from app.models.practice import PracticeProblem
from app.services.practice_bank_import import (
    BankFormatError, build_problem_fields, import_bank,
)

pytestmark = pytest.mark.usefixtures("db_session_factory")


def _record(*, bank_id="PY001", title="两数之和", difficulty="入门"):
    return {
        "id": bank_id,
        "title": title,
        "category": "Python 基础语法",
        "topic": "输入输出",
        "difficulty": difficulty,
        "description": "读入两个整数 a 和 b，计算并输出它们的和。",
        "input_format": "一行两个整数，用空格分隔。",
        "output_format": "一行一个整数。",
        "constraints": "-10^9 ≤ a, b ≤ 10^9。",
        "function_signature": "def solve(data: str) -> str",
        "starter_code": "def solve(data: str) -> str:\n    raise NotImplementedError\n",
        "samples": [{"input": "2 3", "output": "5\n"}],
        "tests": [{"input": "0 0", "output": "0"}, {"input": "-5 8", "output": "3 \n"}],
        "reference_answer": (
            "def solve(data: str) -> str:\n"
            "    a, b = map(int, data.split())\n"
            "    return str(a + b)\n"
        ),
        "explanation": "直接相加。",
        "tags": ["整数", "加法"],
        "source": "原创题目",
        "judge": {
            "mode": "function",
            "entry": "solve",
            "comparison": "trimmed_exact",
            "time_limit_ms": 2000,
            "memory_limit_mb": 128,
        },
    }


def test_build_fields_maps_bank_record_to_platform_problem():
    fields = build_problem_fields(_record())
    assert fields["difficulty"] == "easy"
    assert fields["function_name"] == "solve"
    assert fields["time_limit_ms"] == 2000
    assert fields["memory_limit_kb"] == 128 * 1024
    assert fields["tags"] == ["输入输出", "Python 基础语法", "整数", "加法"]
    assert fields["public_cases"] == [
        {"id": "p1", "args": ["2 3"], "expected": "5", "compare": None}]
    assert fields["hidden_tests"][1] == {
        "id": "t2", "args": ["-5 8"], "expected": "3", "compare": None}
    assert fields["bank_id"] == "PY001"
    assert "输入格式：" in fields["prompt"]
    assert "示例：" in fields["prompt"]


def test_import_publishes_and_is_idempotent(db_session_factory):
    actor = create_user(db_session_factory, "bank-admin", "admin")
    records = [
        _record(),
        _record(bank_id="PY002", title="正负判断", difficulty="较难"),
    ]
    with db_session_factory() as db:
        summary = import_bank(db, records, actor=actor)
        assert summary["created"] == 2
        assert summary["published"] == 2
        assert summary["errors"] == []

        rows = db.scalars(select(PracticeProblem).order_by(PracticeProblem.id)).all()
        assert [row.status for row in rows] == ["published", "published"]
        assert (rows[0].teacher_constraints or {})["bank_id"] == "PY001"
        assert (rows[1].teacher_constraints or {})["bank_id"] == "PY002"
        assert rows[0].difficulty == "easy"
        assert rows[1].difficulty == "hard"
        assert rows[0].hidden_tests[0]["input"] == {
            "t": "tuple", "v": [{"t": "str", "v": "0 0"}]}
        assert rows[0].hidden_tests[1]["expected"] == {"t": "str", "v": "3"}

        version = db.get(JudgeGradingVersion, rows[0].current_grading_version_id)
        assert version is not None
        assert version.payload["entry_function"] == "solve"
        assert len(version.payload["binary_cases"]) == 2

        again = import_bank(db, records, actor=actor)
        assert again["created"] == 0
        assert again["updated"] == 0
        assert again["unchanged"] == 2
        assert again["published"] == 0
        assert db.scalar(select(func.count()).select_from(PracticeProblem)) == 2


def test_import_drops_oversized_case_with_warning(db_session_factory):
    actor = create_user(db_session_factory, "bank-admin-oversized", "admin")
    record = _record(bank_id="FUN900", title="超长输出")
    record["tests"] = [
        *record["tests"],
        {"input": "1", "output": "x" * 70000},
    ]
    with db_session_factory() as db:
        summary = import_bank(db, [record], actor=actor)
        assert summary["created"] == 1
        assert summary["errors"] == []
        assert summary["warnings"] == [{
            "id": "FUN900", "case": "t3",
            "error": "output 超过平台 64 KiB 单值上限，已跳过",
        }]
        problem = db.scalar(select(PracticeProblem).where(
            PracticeProblem.title == "超长输出"))
        assert len(problem.hidden_tests) == 2


def test_import_keeps_good_records_when_others_are_invalid(db_session_factory):
    actor = create_user(db_session_factory, "bank-admin-invalid", "admin")
    broken = {**_record(bank_id="PY002", title="坏题"), "tests": []}
    with db_session_factory() as db:
        summary = import_bank(db, [_record(), broken], actor=actor)
        assert summary["created"] == 1
        assert [item["id"] for item in summary["errors"]] == ["PY002"]
        assert "tests" in summary["errors"][0]["error"]
        assert db.scalar(select(func.count()).select_from(PracticeProblem)) == 1


def test_import_does_not_overwrite_manual_problem_with_same_title(db_session_factory):
    actor = create_user(db_session_factory, "bank-admin-clash", "admin")
    with db_session_factory() as db:
        db.add(PracticeProblem(
            title="两数之和", difficulty="easy", tags=[], prompt="手工题",
            created_by_id=actor.id, status="published", grading_mode="deterministic",
            source_kind="admin_made",
        ))
        db.commit()
        summary = import_bank(db, [_record()], actor=actor)
        assert summary["created"] == 0
        assert "标题已被非导入题目占用" in summary["errors"][0]["error"]
        assert db.scalar(select(func.count()).select_from(PracticeProblem)) == 1


def test_rejects_unknown_difficulty_and_non_admin_actor(db_session_factory):
    with pytest.raises(BankFormatError, match="difficulty"):
        build_problem_fields(_record(difficulty="地狱"))
    student = create_user(db_session_factory, "bank-student", "student")
    with db_session_factory() as db:
        with pytest.raises(PermissionError):
            import_bank(db, [_record()], actor=student)
