"""外部 Python 题库导入：``solve(data: str) -> str`` → 平台练习题。

外部题库的判题接口是「整段输入 → 整段输出」，平台的函数式判题接口是
「位置参数 → 返回值」；导入时把每题的输入包成单元素元组 ``(data,)``，
期望输出按题库声明的 ``trimmed_exact`` 规则规范化后作为 ``expected``。
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent, User
from app.models.practice import PracticeProblem
from app.schemas.practice import PracticeProblemCreate
from app.services import practice_service
from app.services.grading_values import encode_value

DIFFICULTY_MAP = {
    "入门": "easy",
    "简单": "easy",
    "中等": "medium",
    "较难": "hard",
}

PROMPT_TEMPLATE_LIMIT = 20000
# 与评分版本校验（单值 64 KiB）和容器单例帧上限一致
CASE_VALUE_LIMIT = 64 * 1024


class BankFormatError(ValueError):
    """题库记录不满足导入契约（记录级错误，不阻断其他题）。"""


def _trimmed(text: str) -> str:
    """题库的 trimmed_exact：统一换行、去掉每行行尾空白与整体首尾空白。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in normalized.split("\n")).strip()


def _require_text(record: dict, key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise BankFormatError(f"缺少字段 {key}")
    return value


def _require_cases(record: dict, key: str) -> list[dict]:
    items = record.get(key)
    if not isinstance(items, list) or not items:
        raise BankFormatError(f"字段 {key} 必须是非空数组")
    cases = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise BankFormatError(f"{key}[{index}] 必须是对象")
        case_input = item.get("input")
        case_output = item.get("output")
        if not isinstance(case_input, str) or not isinstance(case_output, str):
            raise BankFormatError(f"{key}[{index}] 需要字符串 input/output")
        cases.append({"input": case_input, "output": _trimmed(case_output)})
    return cases


def _build_prompt(record: dict, samples: list[dict]) -> str:
    sections = [
        _require_text(record, "description"),
        f"输入格式：{_require_text(record, 'input_format')}",
        f"输出格式：{_require_text(record, 'output_format')}",
        f"数据范围：{_require_text(record, 'constraints')}",
    ]
    sample_lines = ["示例："]
    for index, sample in enumerate(samples, 1):
        if len(samples) > 1:
            sample_lines.append(f"示例 {index}：")
        sample_lines.append(f"输入：\n{sample['input']}")
        sample_lines.append(f"输出：\n{sample['output']}")
    prompt = "\n\n".join(sections) + "\n\n" + "\n".join(sample_lines)
    if len(prompt) > PROMPT_TEMPLATE_LIMIT:
        raise BankFormatError(f"题面超过 {PROMPT_TEMPLATE_LIMIT} 字符")
    return prompt


def _build_tags(record: dict) -> list[str]:
    raw = [record.get("topic"), record.get("category"), *(record.get("tags") or [])]
    tags = []
    for item in raw:
        if isinstance(item, str) and item.strip() and item.strip() not in tags:
            tags.append(item.strip())
    return tags[:20]


def build_problem_fields(record: Any, *, line: int | None = None) -> dict:
    """单条题库记录 → ``PracticeProblemCreate`` 字段（未编码用例，便于校验/测试）。"""
    where = f"第 {line} 条" if line is not None else "记录"
    if not isinstance(record, dict):
        raise BankFormatError(f"{where}必须是对象")
    bank_id = _require_text(record, "id")
    title = _require_text(record, "title")
    difficulty = DIFFICULTY_MAP.get(record.get("difficulty"))
    if difficulty is None:
        raise BankFormatError(f"{where}的 difficulty 不受支持: {record.get('difficulty')!r}")
    samples = _require_cases(record, "samples")
    tests = _require_cases(record, "tests")
    judge = record.get("judge") or {}
    if not isinstance(judge, dict):
        raise BankFormatError(f"{where}的 judge 必须是对象")
    entry = judge.get("entry") or "solve"
    if not isinstance(entry, str) or not entry.isidentifier():
        raise BankFormatError(f"{where}的判题入口不合法: {entry!r}")
    comparison = judge.get("comparison")
    if comparison not in (None, "trimmed_exact"):
        raise BankFormatError(f"{where}的比较规则不受支持: {comparison!r}")
    payload = {
        "title": title,
        "difficulty": difficulty,
        "tags": _build_tags(record),
        "prompt": _build_prompt(record, samples),
        "starter_code": _require_text(record, "starter_code"),
        "public_cases": [
            {"id": f"p{index}", "args": [case["input"]], "expected": case["output"]}
            for index, case in enumerate(samples, 1)
        ],
        "hidden_tests": [
            {"id": f"t{index}", "args": [case["input"]], "expected": case["output"]}
            for index, case in enumerate(tests, 1)
        ],
        "time_limit_ms": int(judge.get("time_limit_ms") or 10000),
        "memory_limit_kb": int(judge.get("memory_limit_mb") or 256) * 1024,
        "function_name": entry,
        "reference_solution": _require_text(record, "reference_answer"),
    }
    validated = PracticeProblemCreate.model_validate(payload)
    fields = validated.model_dump()
    fields["bank_id"] = bank_id
    return fields


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _drop_oversized_cases(record: dict, *, record_id: str,
                          warnings: list[dict]) -> dict:
    """丢弃超出平台单值 64 KiB 上限的用例，并逐条报告（不静默改题）。"""
    cleaned = dict(record)
    for key, prefix in (("samples", "p"), ("tests", "t")):
        items = record.get(key)
        if not isinstance(items, list):
            continue
        kept = []
        for index, item in enumerate(items, 1):
            oversized = []
            if isinstance(item, dict):
                for field in ("input", "output"):
                    value = item.get(field)
                    if isinstance(value, str) and len(_canonical(
                            {"t": "str", "v": value}).encode("utf-8")) > CASE_VALUE_LIMIT:
                        oversized.append(field)
            if oversized:
                warnings.append({
                    "id": record_id, "case": f"{prefix}{index}",
                    "error": f"{'/'.join(oversized)} 超过平台 64 KiB 单值上限，已跳过",
                })
            else:
                kept.append(item)
        cleaned[key] = kept
    return cleaned


def _encoded_cases(cases: list[dict]) -> list[dict]:
    return [
        {
            "id": case["id"],
            "input": encode_value(tuple(case["args"])),
            "expected": encode_value(case["expected"]),
        }
        for case in cases
    ]


def _apply_fields(problem: PracticeProblem, fields: dict, *, actor_id: int) -> None:
    problem.title = fields["title"]
    problem.difficulty = fields["difficulty"]
    problem.tags = fields["tags"]
    problem.prompt = fields["prompt"]
    problem.starter_code = fields["starter_code"]
    problem.public_cases = _encoded_cases(fields["public_cases"])
    problem.hidden_tests = _encoded_cases(fields["hidden_tests"])
    problem.time_limit_ms = fields["time_limit_ms"]
    problem.memory_limit_kb = fields["memory_limit_kb"]
    problem.function_name = fields["function_name"]
    problem.reference_solution = fields["reference_solution"]
    constraints = dict(problem.teacher_constraints or {})
    constraints["bank_id"] = fields["bank_id"]
    problem.teacher_constraints = constraints
    problem.created_by_id = problem.created_by_id or actor_id


def _same_content(problem: PracticeProblem, fields: dict) -> bool:
    return (
        problem.title == fields["title"]
        and problem.difficulty == fields["difficulty"]
        and (problem.tags or []) == fields["tags"]
        and problem.prompt == fields["prompt"]
        and problem.starter_code == fields["starter_code"]
        and (problem.public_cases or []) == _encoded_cases(fields["public_cases"])
        and (problem.hidden_tests or []) == _encoded_cases(fields["hidden_tests"])
        and problem.time_limit_ms == fields["time_limit_ms"]
        and problem.memory_limit_kb == fields["memory_limit_kb"]
        and problem.function_name == fields["function_name"]
        and problem.reference_solution == fields["reference_solution"]
        and (problem.teacher_constraints or {}).get("bank_id") == fields["bank_id"]
    )


def import_bank(db: Session, records: list[Any], *, actor: User, publish: bool = True,
                dry_run: bool = False, source: str = "question_bank.json") -> dict:
    """导入题库（按题库 id 幂等；同标题的手工题冲突时报错而不是覆盖）。

    ``publish=False`` 只影响**新建**题目；已发布题目的内容一旦变更，仍会重新发布，
    避免「题面/用例已变但评分版本还停留在旧内容」。
    """
    if actor.role != "admin":
        raise PermissionError("只有管理员可以导入题库")
    summary: dict = {
        "total": len(records), "created": 0, "updated": 0, "unchanged": 0,
        "published": 0, "errors": [], "warnings": [], "dry_run": dry_run,
    }
    existing_rows = db.scalars(select(PracticeProblem)).all()
    by_bank_id = {
        str((row.teacher_constraints or {}).get("bank_id")): row
        for row in existing_rows
        if (row.teacher_constraints or {}).get("bank_id")
    }
    by_title = {row.title: row for row in existing_rows}
    seen_ids: set[str] = set()

    for index, record in enumerate(records, 1):
        record_id = str(record.get("id")) if isinstance(record, dict) else ""
        record_warnings: list[dict] = []
        prepared = (_drop_oversized_cases(record, record_id=record_id,
                                          warnings=record_warnings)
                    if isinstance(record, dict) else record)
        try:
            fields = build_problem_fields(prepared, line=index)
        except Exception as exc:  # noqa: BLE001 - 记录级错误继续处理后续题目
            summary["errors"].append({"id": record_id, "error": str(exc)})
            continue
        summary["warnings"].extend(record_warnings)
        if fields["bank_id"] in seen_ids:
            summary["errors"].append(
                {"id": record_id, "error": "题库内 id 重复"})
            continue
        seen_ids.add(fields["bank_id"])
        try:
            problem = by_bank_id.get(fields["bank_id"])
            if problem is not None and problem.status == "archived":
                summary["errors"].append(
                    {"id": record_id, "error": "题目已归档，未自动恢复"})
                continue
            if problem is None:
                clash = by_title.get(fields["title"])
                if clash is not None:
                    summary["errors"].append(
                        {"id": record_id,
                         "error": f"标题已被非导入题目占用，未覆盖: {fields['title']}"})
                    continue
                if dry_run:
                    summary["created"] += 1
                    continue
                problem = PracticeProblem(
                    title=fields["title"], difficulty=fields["difficulty"],
                    tags=[], prompt="", status="draft", grading_mode="deterministic",
                    source_kind="admin_made", created_by_id=actor.id,
                )
                _apply_fields(problem, fields, actor_id=actor.id)
                db.add(problem)
                db.flush()
                summary["created"] += 1
                by_bank_id[fields["bank_id"]] = problem
                by_title[problem.title] = problem
                should_publish = publish
            else:
                if _same_content(problem, fields):
                    summary["unchanged"] += 1
                    should_publish = publish and problem.status == "draft"
                else:
                    if dry_run:
                        summary["updated"] += 1
                        continue
                    _apply_fields(problem, fields, actor_id=actor.id)
                    summary["updated"] += 1
                    should_publish = publish or problem.status == "published"
            if should_publish and not dry_run:
                practice_service.publish_problem(db, problem=problem, actor=actor)
                summary["published"] += 1
            elif not dry_run and problem.status == "draft":
                db.commit()
        except Exception as exc:  # noqa: BLE001 - 单题失败不影响同一批的其他题
            db.rollback()
            summary["errors"].append({"id": record_id, "error": str(exc)})

    if not dry_run and (summary["created"] or summary["updated"] or summary["published"]):
        db.add(AuditEvent(
            actor_id=actor.id, action="practice.bank_imported",
            target_type="practice_bank", target_id=source,
            reason="导入外部Python题库",
            changes={key: summary[key] for key in
                     ("created", "updated", "unchanged", "published")}
            | {"errors": len(summary["errors"])},
        ))
        db.commit()
    return summary
