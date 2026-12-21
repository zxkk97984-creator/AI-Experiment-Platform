"""Render public-sample pytest assertions with the same tolerance semantics as grading_compare.

Public cases without ``compare`` keep the historical exact-equality assertion.
Array/float cases declare explicit tolerances on the case itself; only those
cases receive the helper below, so other tasks keep their existing rules.
"""
from __future__ import annotations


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
