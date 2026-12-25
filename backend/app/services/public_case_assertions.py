"""Render public-sample pytest assertions with the same tolerance semantics as grading_compare.

Public cases without ``compare`` keep the historical exact-equality assertion.
Array/float cases declare explicit tolerances on the case itself; only those
cases receive the helper below, so other tasks keep their existing rules.
"""
from __future__ import annotations

import json
import re
from typing import Any

_MAX_PREVIEW_CHARS = 500
_SENSITIVE_PATH_RE = re.compile(
    r'(?:File\s+"[^"]+"|(?:[A-Za-z]:\\|/(?:work|app|opt|var|tmp|home|usr|srv|etc|root|Users|sandbox)/)[^\s:\'",)]+)'
)
_PY_EXCEPTION_LINE_RE = re.compile(
    r"^(?:E\s+)?([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception))(?::\s*(.*))?$"
)
_COMPILE_ERRORS = frozenset({"SyntaxError", "IndentationError", "TabError"})


def _truncate_text(text: str, limit: int = _MAX_PREVIEW_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "…（已截断）"


def format_sample_value(value: Any) -> str:
    """将公开样例的输入/期望输出格式化为可读文本，并限制长度。"""
    if value is None:
        return "None"
    try:
        rendered = repr(value)
    except Exception:
        rendered = str(value)
    return _truncate_text(rendered)


def format_sample_input(case: dict[str, Any]) -> str:
    raw_args = case.get("args") if "args" in case else case.get("input", [])
    if isinstance(raw_args, list):
        if len(raw_args) == 1:
            return format_sample_value(raw_args[0])
        return _truncate_text(", ".join(format_sample_value(arg) for arg in raw_args))
    return format_sample_value(raw_args)


def sanitize_sample_error_text(raw: str) -> str:
    """剥离沙箱/宿主路径与内部协议标记，只保留对学生安全的错误说明。"""
    if not raw:
        return ""
    cleaned = _SENSITIVE_PATH_RE.sub("<submission>", raw)
    cleaned = re.sub(r"__DAI_[A-Z0-9_]+__", "", cleaned)
    return _truncate_text(cleaned.strip(), 600)


def render_public_case_suite(function_name: str, public_cases: list[dict]) -> str:
    lines: list[str] = []
    needs_float = False
    needs_array = False
    body: list[str] = []
    for case in public_cases or []:
        args = case.get("args", [])
        expected = case.get("expected")
        args_text = ", ".join(repr(arg) for arg in args)
        rule = case.get("compare") if isinstance(case.get("compare"), dict) else None
        kind = rule.get("kind") if rule else None
        if kind == "array":
            needs_array = True
            abs_tol = float(rule.get("abs_tol", 1e-9))
            rel_tol = float(rule.get("rel_tol", 0.0))
            body.append(
                f"    _dai_assert_array({function_name}({args_text}), {expected!r}, "
                f"abs_tol={abs_tol!r}, rel_tol={rel_tol!r})"
            )
        elif kind == "float":
            needs_float = True
            abs_tol = float(rule.get("abs_tol", 1e-9))
            rel_tol = float(rule.get("rel_tol", 1e-9))
            body.append(
                f"    _dai_assert_float({function_name}({args_text}), {expected!r}, "
                f"abs_tol={abs_tol!r}, rel_tol={rel_tol!r})"
            )
        else:
            body.append(f"    assert {function_name}({args_text}) == {expected!r}")
    if needs_float or needs_array:
        lines.append("import math as _dai_math")
        lines.append("")
        if needs_float:
            lines.extend([
                "def _dai_assert_float(actual, expected, *, abs_tol, rel_tol):",
                "    assert isinstance(actual, (int, float)) and not isinstance(actual, bool)",
                "    assert _dai_math.isfinite(float(actual))",
                "    assert _dai_math.isclose(float(actual), float(expected), rel_tol=rel_tol, abs_tol=abs_tol)",
                "",
            ])
        if needs_array:
            lines.extend([
                "def _dai_assert_array(actual, expected, *, abs_tol, rel_tol):",
                "    assert isinstance(actual, (list, tuple)), '结果必须是数值列表'",
                "    assert len(actual) == len(expected), '结果长度/形状不符'",
                "    for _dai_i, (_dai_a, _dai_e) in enumerate(zip(actual, expected)):",
                "        assert isinstance(_dai_a, (int, float)) and not isinstance(_dai_a, bool), '数组元素必须是数值'",
                "        assert _dai_math.isfinite(float(_dai_a)), f'数组元素 {_dai_i} 非有限值'",
                "        assert _dai_math.isclose(float(_dai_a), float(_dai_e), rel_tol=rel_tol, abs_tol=abs_tol), "
                "f'数组元素 {_dai_i} 超出容差'",
                "",
            ])
    lines.append("def test_public_cases():")
    lines.extend(body)
    return "\n".join(lines) + "\n"


def render_sample_run_suite(
    student_code: str,
    function_name: str,
    public_cases: list[dict],
    *,
    marker: str,
) -> str:
    """构建带公开样例逐例诊断上报的 pytest 自测文件（绝不含隐藏测试）。"""
    spec_cases: list[dict[str, Any]] = []
    for idx, case in enumerate(public_cases or [], start=1):
        raw_args = case.get("args") if "args" in case else case.get("input", [])
        args_list = list(raw_args) if isinstance(raw_args, list) else [raw_args]
        rule = case.get("compare") if isinstance(case.get("compare"), dict) else None
        spec_cases.append({
            "index": idx,
            "args": args_list,
            "expected": case.get("expected"),
            "compare": rule,
            "input_text": format_sample_input(case),
            "expected_text": format_sample_value(case.get("expected")),
        })

    harness = f"""

import copy as _dai_copy
import json as _dai_json
import math as _dai_math

_DAI_MARKER = {marker!r}
_DAI_FUNC_NAME = {function_name!r}
_DAI_PUBLIC_CASES = {spec_cases!r}


def _dai_safe_repr(val, limit=500):
    try:
        text = repr(val)
    except Exception:
        text = f"<{{type(val).__name__}}>"
    if len(text) > limit:
        return text[:limit] + "…（已截断）"
    return text


def _dai_compare(actual, expected, rule):
    kind = rule.get("kind") if isinstance(rule, dict) else None
    if kind == "float":
        abs_tol = float(rule.get("abs_tol", 1e-9))
        rel_tol = float(rule.get("rel_tol", 1e-9))
        if not (isinstance(actual, (int, float)) and not isinstance(actual, bool)):
            return False, "返回值必须是数值类型"
        if not _dai_math.isfinite(float(actual)):
            return False, "返回值必须是有限数值"
        if not _dai_math.isclose(float(actual), float(expected), rel_tol=rel_tol, abs_tol=abs_tol):
            return False, f"数值超出允许误差范围（abs_tol={{abs_tol}}, rel_tol={{rel_tol}}）"
        return True, None
    if kind == "array":
        abs_tol = float(rule.get("abs_tol", 1e-9))
        rel_tol = float(rule.get("rel_tol", 0.0))
        if not isinstance(actual, (list, tuple)):
            return False, "结果必须是数值列表"
        if len(actual) != len(expected):
            return False, f"结果长度不符：预期 {{len(expected)}} 项，实际 {{len(actual)}} 项"
        for _i, (_a, _e) in enumerate(zip(actual, expected)):
            if not (isinstance(_a, (int, float)) and not isinstance(_a, bool)):
                return False, f"数组元素 {{_i}} 必须是数值"
            if not _dai_math.isfinite(float(_a)):
                return False, f"数组元素 {{_i}} 非有限值"
            if not _dai_math.isclose(float(_a), float(_e), rel_tol=rel_tol, abs_tol=abs_tol):
                return False, f"数组元素 {{_i}} 超出容差"
        return True, None
    if actual == expected:
        return True, None
    return False, None


def test_public_cases():
    fn = globals().get(_DAI_FUNC_NAME)
    if not callable(fn):
        report = {{
            "tests_passed": 0,
            "tests_total": len(_DAI_PUBLIC_CASES),
            "error_category": "runtime_error",
            "error_message": f"未找到入口函数 `{{_DAI_FUNC_NAME}}`，请检查函数名称是否与题目签名一致。",
            "cases": [],
        }}
        print(_DAI_MARKER + _dai_json.dumps(report, ensure_ascii=False), flush=True)
        raise NameError(report["error_message"])

    results = []
    passed_count = 0
    first_runtime = None
    first_wrong = None

    for spec in _DAI_PUBLIC_CASES:
        args = _dai_copy.deepcopy(spec["args"])
        try:
            actual = fn(*args)
        except Exception as exc:
            err_type = type(exc).__name__
            raw_msg = str(exc) or ""
            if len(raw_msg) > 300:
                raw_msg = raw_msg[:300] + "…（已截断）"
            entry = {{
                "index": spec["index"],
                "passed": False,
                "input": spec["input_text"],
                "expected": spec["expected_text"],
                "actual": None,
                "error_type": err_type,
                "error_message": raw_msg or err_type,
                "detail": None,
            }}
            results.append(entry)
            if first_runtime is None:
                first_runtime = f"样例 #{{spec['index']}} 运行错误（{{err_type}}）：{{entry['error_message']}}"
            continue

        ok, detail = _dai_compare(actual, spec["expected"], spec.get("compare"))
        if ok:
            passed_count += 1
        entry = {{
            "index": spec["index"],
            "passed": bool(ok),
            "input": spec["input_text"],
            "expected": spec["expected_text"],
            "actual": _dai_safe_repr(actual),
            "error_type": None,
            "error_message": None,
            "detail": detail,
        }}
        results.append(entry)
        if not ok and first_wrong is None:
            first_wrong = detail or f"样例 #{{spec['index']}} 输出与预期不一致"

    error_category = None
    error_message = None
    if first_runtime is not None:
        error_category = "runtime_error"
        error_message = first_runtime
    elif first_wrong is not None:
        error_category = "wrong_answer"
        error_message = first_wrong

    report = {{
        "tests_passed": passed_count,
        "tests_total": len(_DAI_PUBLIC_CASES),
        "error_category": error_category,
        "error_message": error_message,
        "cases": results,
    }}
    print(_DAI_MARKER + _dai_json.dumps(report, ensure_ascii=False), flush=True)

    if first_runtime is not None:
        raise RuntimeError(first_runtime)
    if first_wrong is not None:
        assert False, first_wrong
"""
    return f"{student_code}\n{harness}"


def _extract_fallback_error(stdout: str, stderr: str, returncode: int, timeout_seconds: int) -> tuple[str | None, str | None, str | None]:
    """当容器未能输出结构化报告时，从输出提取清洗后的错误分类与说明。"""
    if returncode == 124:
        return (
            "time_limit_exceeded",
            "time_limit_exceeded",
            f"代码执行超过时间限制（{timeout_seconds} 秒），请检查是否存在死循环或过高时间复杂度。",
        )
    if returncode == 137:
        return (
            "runtime_error",
            "runtime_error",
            "代码运行超出内存限制或进程被中止，请检查数据结构占用。",
        )
    combined_lines = [line.strip() for line in f"{stdout}\n{stderr}".splitlines() if line.strip()]
    for line in reversed(combined_lines):
        match = _PY_EXCEPTION_LINE_RE.match(line)
        if not match:
            continue
        exc_type, exc_msg = match.group(1), (match.group(2) or "").strip()
        summary = sanitize_sample_error_text(f"{exc_type}: {exc_msg}" if exc_msg else exc_type)
        if exc_type in _COMPILE_ERRORS:
            return "compile_error", "compile_error", summary
        if exc_type == "AssertionError":
            return "wrong_answer", "wrong_answer", summary
        return "runtime_error", "runtime_error", summary
    return None, None, None


def parse_sample_run_result(
    stdout: str,
    stderr: str,
    returncode: int,
    *,
    marker: str,
    public_cases: list[dict],
    timeout_seconds: int,
    fallback_status: str,
) -> dict[str, Any]:
    """解析公开样例自测输出，剥离内部标记并返回结构化诊断。"""
    report: dict[str, Any] | None = None
    cleaned_lines: list[str] = []
    for line in (stdout or "").splitlines():
        if marker and marker in line:
            _, _, payload_str = line.partition(marker)
            try:
                parsed = json.loads(payload_str.strip())
                if isinstance(parsed, dict):
                    report = parsed
            except Exception:
                pass
            continue
        cleaned_lines.append(line)
    cleaned_stdout = "\n".join(cleaned_lines)
    raw_output = _truncate_text(_SENSITIVE_PATH_RE.sub("<submission>", f"{cleaned_stdout}\n{stderr}").strip(), 4000)

    if returncode == 124:
        return {
            "output": raw_output,
            "status": "time_limit_exceeded",
            "tests_passed": 0,
            "tests_total": len(public_cases),
            "error_category": "time_limit_exceeded",
            "error_message": f"代码执行超过时间限制（{timeout_seconds} 秒），请检查是否存在死循环或过高时间复杂度。",
            "cases": [],
        }

    if report is not None:
        # 容器标准输出是非可信输入，协议损坏时沿用 pytest 的结果和错误分类。
        raw_cases = report.get("cases")
        if (not isinstance(raw_cases, list) or len(raw_cases) > len(public_cases)
                or report.get("tests_total") != len(public_cases)
                or type(report.get("tests_passed")) is not int
                or any(not isinstance(item, dict) or item.get("index") != index
                       or type(item.get("passed")) is not bool
                       for index, item in enumerate(raw_cases, 1))
                or sum(item["passed"] for item in raw_cases) != report["tests_passed"]):
            report = None

    if report is not None:
        cases: list[dict[str, Any]] = []
        for index, item in enumerate(raw_cases, 1):
            public_case = public_cases[index - 1]
            cases.append({
                "index": index,
                "passed": item["passed"],
                "input": format_sample_input(public_case),
                "expected": format_sample_value(public_case.get("expected")),
                "actual": None if item.get("actual") is None else _truncate_text(str(item["actual"])),
                "error_type": str(item["error_type"]) if item.get("error_type") else None,
                "error_message": sanitize_sample_error_text(str(item["error_message"])) if item.get("error_message") else None,
                "detail": sanitize_sample_error_text(str(item["detail"])) if item.get("detail") else None,
            })
        tests_total = len(public_cases)
        tests_passed = report["tests_passed"]
        err_cat = report.get("error_category")
        err_msg = sanitize_sample_error_text(str(report["error_message"])) if report.get("error_message") else None
        if err_cat == "runtime_error" or any(c.get("error_type") for c in cases):
            resolved_status = "runtime_error"
            err_cat = "runtime_error"
        elif tests_total > 0 and tests_passed == tests_total and fallback_status == "accepted":
            resolved_status = "accepted"
            err_cat = None
            err_msg = None
        elif any(not c["passed"] for c in cases) or err_cat == "wrong_answer":
            resolved_status = "wrong_answer"
            err_cat = "wrong_answer"
        else:
            resolved_status = fallback_status
        return {
            "output": raw_output,
            "status": resolved_status,
            "tests_passed": tests_passed,
            "tests_total": tests_total,
            "error_category": err_cat,
            "error_message": err_msg,
            "cases": cases,
        }

    # 无结构化报告（例如模块加载阶段即报错、或单测 mock 了 _run_docker_pytest）
    if fallback_status == "accepted":
        return {
            "output": raw_output,
            "status": "accepted",
            "tests_passed": len(public_cases),
            "tests_total": len(public_cases),
            "error_category": None,
            "error_message": None,
            "cases": [],
        }

    inferred_status, inferred_category, inferred_message = _extract_fallback_error(
        cleaned_stdout, stderr, returncode, timeout_seconds,
    )
    resolved_status = inferred_status or fallback_status
    resolved_category = inferred_category or (
        resolved_status if resolved_status in ("wrong_answer", "runtime_error", "compile_error", "time_limit_exceeded", "system_error") else None
    )
    return {
        "output": raw_output,
        "status": resolved_status,
        "tests_passed": 0 if public_cases else None,
        "tests_total": len(public_cases) if public_cases else None,
        "error_category": resolved_category,
        "error_message": inferred_message,
        "cases": [],
    }
