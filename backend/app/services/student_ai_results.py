"""构建学生端可见的 AI 评分结果，只暴露安全字段。"""

from __future__ import annotations

from typing import Any

from app.services.grading_evidence import evidence_version, group_counts


def _safe_items(ai: dict[str, Any], key: str) -> list[dict[str, Any]]:
    dimension = ai.get(key) if isinstance(ai, dict) else None
    if not isinstance(dimension, dict):
        return []
    items = dimension.get("items", [])
    if not isinstance(items, list):
        return []

    result: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        result.append({
            "criterion_id": item.get("criterion_id"),
            "criterion": item.get("criterion"),
            "level": item.get("level"),
            "score": item.get("score"),
            "max_score": item.get("max_score"),
            "code_lines": item.get("code_lines", []),
            "evidence": item.get("evidence"),
            "deduction_reason": item.get("deduction_reason"),
        })
    return result


def _safe_test_groups(deterministic: dict[str, Any]) -> list[dict[str, Any]]:
    """归一化测试分组，兼容 legacy (score + counts) 与 data_v1 (earned + passed/failed/platform_errors)。

    仅返回学生可见的脱敏汇总字段，不暴露 raw cases / platform_errors 内部细节。
    """
    raw_groups = deterministic.get("groups", []) if isinstance(deterministic, dict) else []
    if not isinstance(raw_groups, list):
        return []
    result: list[dict[str, Any]] = []
    for group in raw_groups:
        if not isinstance(group, dict):
            continue
        counts = group_counts(group)
        score_val = group.get("score")
        if score_val is None:
            score_val = group.get("earned")
        result.append({
            "id": group.get("id"),
            "name": group.get("name") or group.get("id"),
            "dimension": group.get("dimension"),
            "score": score_val,
            "max_score": group.get("max_score"),
            "counts": counts,
            "has_counts": counts is not None,
        })
    return result


def build_student_grading_breakdown(cg: Any, score_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """从 CodeGrade 生成学生可见的 grading_breakdown。"""
    ai = cg.ai_result or {}
    feedback = ai.get("student_feedback", {}) or {}
    deterministic = cg.deterministic_details or {}
    groups = _safe_test_groups(deterministic)

    snapshot = score_snapshot if isinstance(score_snapshot, dict) else {}

    def score(name: str):
        return snapshot[name] if name in snapshot else getattr(cg, name)

    return {
        "functional_score": score("functional_score"),
        "algorithm_score": score("algorithm_score"),
        "robustness_score": score("robustness_score"),
        "quality_score": score("quality_score"),
        "raw_total": score("raw_total"),
        "score_cap": score("score_cap"),
        "final_score_100": score("final_score_100"),
        "scaled_score": score("scaled_score"),
        "strengths": feedback.get("strengths", []),
        "issues": feedback.get("issues", []),
        "suggestions": feedback.get("suggestions", []),
        "code_suggestions": feedback.get("code_suggestions", []),
        "algorithm_items": _safe_items(ai, "algorithm"),
        "quality_items": _safe_items(ai, "code_quality"),
        "test_groups": groups,
        "grading_version_id": evidence_version(deterministic),
        "result_revision": int(getattr(cg, "result_revision", 0) or 0),
    }
