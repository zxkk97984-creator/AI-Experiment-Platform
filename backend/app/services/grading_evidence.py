"""只读判题证据。历史 pytest 和逐用例判题均须有完整、可核实的通过数。"""
from typing import Any


def _count(value: Any) -> int | None:
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 10:
        value = int(value)
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else None


def valid_test_counts(passed: Any, total: Any) -> tuple[int | None, int | None]:
    passed, total = _count(passed), _count(total)
    if passed is None or not total or passed > total:
        return None, None
    return passed, total


def group_counts(group: Any) -> dict[str, int] | None:
    if not isinstance(group, dict) or group.get("has_counts") is False:
        return None
    raw = group.get("counts")
    if not isinstance(raw, dict) or not raw:
        raw = group
    errors = raw.get("platform_errors")
    counts = {
        "passed": _count(raw.get("passed")),
        "failed": _count(raw.get("failed", 0)),
        "errors": len(errors) if isinstance(errors, list) else _count(raw.get("errors", 0)),
        "skipped": _count(raw.get("skipped", 0)),
    }
    if None in counts.values():
        return None
    total = sum(counts.values())
    if not total or (group.get("case_total") is not None and _count(group["case_total"]) != total):
        return None
    return counts


def tests_from_groups(details: Any) -> tuple[int | None, int | None]:
    groups = details.get("groups") if isinstance(details, dict) else None
    if not isinstance(groups, list) or not groups:
        return None, None
    passed = total = 0
    for group in groups:
        counts = group_counts(group)
        if counts is None:
            # 不能把部分分组的结果标成整份提交的通过率。
            return None, None
        passed += counts["passed"]
        total += sum(counts.values())
    return passed, total


def evidence_version(details: Any) -> int | None:
    if not isinstance(details, dict):
        return None
    source = details.get("source")
    version = source.get("grading_version_id") if isinstance(source, dict) else None
    return _count(version or details.get("grading_version_id")) or None
