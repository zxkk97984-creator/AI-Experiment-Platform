"""Bounded student observations are compared with private, versioned rules.

No student-provided pass/fail/score or measured time is accepted. Custom Python
is handled by the independent Docker checker, never executed in this module.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from app.services.lab_archive import LabDataError


def observation_requests(rules):
    return [{"id": rule["id"], "cell_id": rule["cell_id"], "variable": rule.get("variable", ""),
             "kind": rule["kind"]} for rule in rules
            if rule["kind"] in {"numeric_range", "numeric_close", "shape", "table", "array", "plot"}]


def stage_observation_requests(rules, *, cell_id_overrides=None):
    """将分关检查规则列表转换为 TRAINING_RUNNER 可用的安全观察请求（不含任何私有判据）。"""
    overrides = cell_id_overrides or {}
    requests = []
    for rule in rules or []:
        kind = getattr(rule, "kind", None) if not isinstance(rule, dict) else rule.get("kind")
        if kind not in {"numeric_range", "numeric_close", "shape", "table", "array", "plot"}:
            continue
        rid = getattr(rule, "id", None) if not isinstance(rule, dict) else rule.get("id")
        cid = getattr(rule, "cell_id", None) if not isinstance(rule, dict) else rule.get("cell_id")
        var = getattr(rule, "variable", "") if not isinstance(rule, dict) else rule.get("variable", "")
        requests.append({
            "id": str(rid),
            "cell_id": str(overrides.get(cid, cid)),
            "variable": str(var or ""),
            "kind": str(kind),
        })
    return requests


def stage_evidence_from_training(rules, training_observations, *, cell_id_overrides=None) -> dict:
    """把 TRAINING_RUNNER 采集的 per-cell observations 转换为 judge_stage_checks 契约格式。"""
    overrides = cell_id_overrides or {}
    obs_list = []
    stdout_parts = []
    seen_stdout_cells = set()
    all_completed = True
    for rule in rules or []:
        cid = overrides.get(rule.cell_id, rule.cell_id)
        cell_obs = (training_observations or {}).get(cid)
        if not isinstance(cell_obs, dict) or cell_obs.get("completed") is not True:
            all_completed = False
            continue
        if cid not in seen_stdout_cells:
            seen_stdout_cells.add(cid)
            stdout_parts.append(str(cell_obs.get("stdout") or ""))
        if rule.kind == "stdout":
            obs_list.append({"id": rule.id, "kind": "stdout", "ok": True,
                             "value": {"text": str(cell_obs.get("stdout") or "")}})
            continue
        if rule.kind == "python":
            continue
        raw_val = (cell_obs.get("values") or {}).get(rule.id)
        if raw_val is None:
            obs_list.append({"id": rule.id, "kind": rule.kind, "ok": False, "error": "observation missing"})
            continue
        if rule.kind in {"numeric_range", "numeric_close"}:
            val = raw_val.get("value") if isinstance(raw_val, dict) else raw_val
            obs_list.append({"id": rule.id, "kind": "numeric", "ok": True, "value": val})
        else:
            obs_list.append({"id": rule.id, "kind": rule.kind, "ok": True, "value": raw_val})
    return {
        "status": "succeeded" if all_completed else "error",
        "stdout": "\n".join(part for part in stdout_parts if part),
        "observations": obs_list,
    }


def negative_probe_evidence(rules) -> dict:
    """构造用于 §7.5 #6 反例验证的合成错误观察证据：有效规则必须拒绝此反例。"""
    obs_list = []
    stdout_probe = "__NEGATIVE_SAMPLE_MISMATCH__"
    for rule in rules or []:
        if rule.kind == "stdout":
            if rule.expected_output and stdout_probe in rule.expected_output:
                stdout_probe = ""
        elif rule.kind == "numeric_range":
            span = abs((rule.maximum or 0.0) - (rule.minimum or 0.0))
            bad = float(rule.minimum or 0.0) - span - 1000.0
            obs_list.append({"id": rule.id, "kind": "numeric", "ok": True, "value": bad})
        elif rule.kind == "numeric_close":
            tol = abs(float(rule.tolerance or 0.0))
            bad = float(rule.expected_value or 0.0) + max(tol * 10.0, 1000.0) + 1.0
            obs_list.append({"id": rule.id, "kind": "numeric", "ok": True, "value": bad})
        elif rule.kind == "shape":
            obs_list.append({"id": rule.id, "kind": "shape", "ok": True, "value": {"shape": [-1]}})
        elif rule.kind == "table":
            obs_list.append({
                "id": rule.id,
                "kind": "table",
                "ok": True,
                "value": {"columns": ["__invalid_col__"], "rows": 0, "dtypes": ["object"]},
            })
        elif rule.kind == "array":
            obs_list.append({
                "id": rule.id,
                "kind": "array",
                "ok": True,
                "value": {"length": 0, "unique": ["__invalid__"], "unique_count": 0},
            })
        elif rule.kind == "plot":
            obs_list.append({
                "id": rule.id,
                "kind": "plot",
                "ok": True,
                "value": {"present": False, "count": 0, "formats": []},
            })
    return {"status": "succeeded", "stdout": stdout_probe, "observations": obs_list}


def read_observations(directory):
    path = Path(directory) / ".platform-cell-evidence.json"
    if not path.is_file() or path.stat().st_size > 1048576:
        raise LabDataError("未获得有效的 Cell 运行证据，请重新运行或联系教师")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise LabDataError("Cell 运行证据格式无效") from exc
    if not isinstance(raw, dict) or len(raw) > 200:
        raise LabDataError("Cell 运行证据超过限制")
    result = {}
    for cell_id, cell in raw.items():
        if (not isinstance(cell_id, str) or not isinstance(cell, dict)
                or type(cell.get("completed")) is not bool
                or not isinstance(cell.get("stdout", ""), str)
                or len(cell.get("stdout", "")) > 32768
                or not isinstance(cell.get("values", {}), dict)
                or len(cell.get("values", {})) > 60):
            raise LabDataError("Cell 运行证据无效")
        result[cell_id] = {"completed": cell["completed"], "stdout": cell.get("stdout", ""),
                           "values": cell.get("values", {})}
    return result


def template_marks(rules, observations):
    result = {}
    for rule in rules:
        if rule["kind"] == "python":
            continue
        observed = observations.get(rule["cell_id"], {})
        passed = False
        if observed.get("completed") is True:
            kind = rule["kind"]
            value = observed.get("values", {}).get(rule["id"], {})
            if kind == "stdout":
                actual = observed.get("stdout", "").replace("\r\n", "\n").rstrip("\n")
                expected = rule.get("expected_output", "").replace("\r\n", "\n").rstrip("\n")
                passed = expected in actual if rule.get("stdout_mode") == "contains" else expected == actual
            elif kind == "shape":
                shape = value.get("shape") if isinstance(value, dict) else None
                passed = (isinstance(shape, list) and all(type(v) is int for v in shape)
                          and shape == rule.get("shape"))
            else:
                number = value.get("value") if isinstance(value, dict) else None
                if type(number) in (int, float) and math.isfinite(number):
                    if kind == "numeric_range":
                        passed = rule["minimum"] <= number <= rule["maximum"]
                    elif kind == "numeric_close":
                        passed = math.isclose(number, rule["expected_value"], rel_tol=0,
                                              abs_tol=rule.get("tolerance", 1e-6))
        result[rule["id"]] = {"passed": bool(passed),
                              "message": "检查通过" if passed else "尚未满足本单元格要求，请检查代码与运行顺序"}
    return result


# ═══════════════════════════════════════════════════════════════════════════
# 分关过程检查：使用本次执行的结构化观察证据判定（规格 §4.3 / §5.1 / §5.2）
#
# 与旧 ``template_marks`` 的区别：
# - 证据来自 ``KernelExecution.evidence``（runner 采集的结构化 observations），
#   不再重跑前置代码、也不再读取普通打印文本作为控制信号；
# - 所有 kind 都先要求「证据完整且该项观察成功」，否则返回 ``unavailable``
#   （证据不足），绝不把缺失证据当作学生未通过；
# - 学生可见消息只使用规则自带的 ``message_pass`` / ``message_fail`` 与固定
#   文案，私有脚本的输出与异常永远不进入学生投影。
# ═══════════════════════════════════════════════════════════════════════════

CHECK_PASSED = "passed"
CHECK_FAILED = "failed"
CHECK_UNAVAILABLE = "unavailable"

UNAVAILABLE_EVIDENCE_MESSAGE = "检查证据不足，请重新运行本关后再试"
GENERIC_FAILED_MESSAGE = "尚未满足本关要求，请检查代码与运行顺序"


def observation_unavailable(reason: str = "") -> dict:
    """证据不足的统一内部结果（``reason`` 仅供教师/日志，不返回学生）。"""
    return {"status": CHECK_UNAVAILABLE, "reason": reason}


def _finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return float(value)


def evidence_observations(evidence) -> dict[str, dict]:
    """把 ``KernelExecution.evidence`` 的 observations 列表转成 id → 条目。"""
    if not isinstance(evidence, dict):
        return {}
    result: dict[str, dict] = {}
    observations = evidence.get("observations")
    if isinstance(observations, list):
        for item in observations:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                result[item["id"]] = item
    # 兼容旧格式：{"values": {id: {...}}} / {"observations": {id: {...}}}
    legacy = evidence.get("values")
    if isinstance(legacy, dict):
        for key, value in legacy.items():
            result.setdefault(str(key), {"id": str(key), "ok": True, "value": value})
    return result


def evidence_stdout(evidence) -> str:
    """本次执行的 stdout 证据（仅作为证据负载，不参与完成判定）。"""
    if not isinstance(evidence, dict):
        return ""
    direct = evidence.get("stdout")
    if isinstance(direct, str):
        return direct
    for item in evidence.get("observations") or []:
        if isinstance(item, dict) and item.get("kind") == "stdout" and item.get("ok"):
            value = item.get("value")
            if isinstance(value, dict) and isinstance(value.get("text"), str):
                return value["text"]
    return ""


def _observation_value(evidence: dict, rule_id: str, truncated: bool):
    """取出某规则观察值；缺失/失败/截断时返回 ``(None, unavailable)``。"""
    observations = evidence_observations(evidence)
    item = observations.get(rule_id)
    if item is None:
        return None, observation_unavailable("observation missing")
    if item.get("ok") is False:
        return None, observation_unavailable(str(item.get("error") or "observation failed"))
    if truncated and item.get("truncated"):
        return None, observation_unavailable("observation truncated")
    value = item.get("value")
    if value is None:
        return None, observation_unavailable("observation value missing")
    return value, None


def _message_for(rule, status: str, *, specific_failed: str = "") -> str:
    if status == CHECK_PASSED:
        return rule.message_pass or "检查通过"
    if status == CHECK_FAILED:
        return specific_failed or rule.message_fail or GENERIC_FAILED_MESSAGE
    return UNAVAILABLE_EVIDENCE_MESSAGE


def _judge_numeric(rule, value) -> tuple[str, str]:
    number = _finite_number(value)
    if number is None:
        return CHECK_UNAVAILABLE, "观察值不是有限数值"
    if rule.kind == "numeric_range":
        if rule.minimum is None or rule.maximum is None:
            return CHECK_UNAVAILABLE, "规则缺少有效区间"
        passed = rule.minimum <= number <= rule.maximum
        return (CHECK_PASSED if passed else CHECK_FAILED), ""
    expected = _finite_number(rule.expected_value)
    if expected is None:
        return CHECK_UNAVAILABLE, "规则缺少期望值"
    tolerance = float(rule.tolerance or 0)
    passed = math.isclose(number, expected, rel_tol=0, abs_tol=tolerance)
    return (CHECK_PASSED if passed else CHECK_FAILED), ""


def _judge_shape(rule, value) -> tuple[str, str]:
    # runner 的证据形状为 {"shape": [...]}；兼容宿主/测试直接给出的维度列表。
    if isinstance(value, list):
        value = {"shape": value}
    if not isinstance(value, dict):
        return CHECK_UNAVAILABLE, "形状证据结构无效"
    shape = value.get("shape")
    if not isinstance(shape, list) or any(
            isinstance(dimension, bool) or not isinstance(dimension, int)
            for dimension in shape):
        return CHECK_UNAVAILABLE, "形状证据结构无效"
    return (CHECK_PASSED if shape == list(rule.shape) else CHECK_FAILED), ""


def _normalize_stdout(text: str) -> str:
    return str(text or "").replace("\r\n", "\n").rstrip("\n")


def _judge_stdout(rule, evidence) -> tuple[str, str]:
    if rule.id in evidence_observations(evidence):
        value, unavailable = _observation_value(evidence, rule.id, bool(evidence.get("truncated")))
        if unavailable or not isinstance(value, dict) or value.get("truncated"):
            return CHECK_UNAVAILABLE, "输出证据缺失或被截断"
        text = value.get("text")
    else:
        text = evidence.get("stdout")
    if not isinstance(text, str):
        return CHECK_UNAVAILABLE, "输出证据缺失"
    actual = _normalize_stdout(text)
    expected = _normalize_stdout(rule.expected_output)
    if rule.stdout_mode == "contains":
        passed = bool(expected) and expected in actual
    else:
        passed = expected == actual
    return (CHECK_PASSED if passed else CHECK_FAILED), ""


def _judge_table(rule, value) -> tuple[str, str]:
    if not isinstance(value, dict):
        return CHECK_UNAVAILABLE, "表格证据结构无效"
    columns = value.get("columns")
    rows = value.get("rows")
    dtypes = value.get("dtypes")
    if not isinstance(columns, list) or not isinstance(dtypes, list) or not isinstance(rows, int):
        return CHECK_UNAVAILABLE, "表格证据结构无效"
    expected_columns = [str(column) for column in rule.table_columns]
    if sorted(str(column) for column in columns) != sorted(expected_columns):
        return CHECK_FAILED, f"表格列应为 {', '.join(expected_columns)}"
    if rule.minimum_rows is not None and rows < rule.minimum_rows:
        return CHECK_FAILED, f"表格行数应不少于 {rule.minimum_rows}"
    if rule.maximum_rows is not None and rows > rule.maximum_rows:
        return CHECK_FAILED, f"表格行数应不多于 {rule.maximum_rows}"
    position = {str(column): index for index, column in enumerate(columns)}
    for column, expected_dtype in rule.expected_dtypes.items():
        index = position.get(column)
        if index is None or index >= len(dtypes):
            return CHECK_FAILED, f"表格缺少列 {column} 的数据类型"
        actual = str(dtypes[index]).strip().lower()
        expected = str(expected_dtype).strip().lower()
        if not actual.startswith(expected):
            return CHECK_FAILED, f"列 {column} 的类型应为 {expected_dtype}"
    return CHECK_PASSED, ""


def _judge_array(rule, value) -> tuple[str, str]:
    if not isinstance(value, dict):
        return CHECK_UNAVAILABLE, "数组证据结构无效"
    length = value.get("length")
    unique_count = value.get("unique_count")
    if isinstance(unique_count, bool) or not isinstance(unique_count, int):
        unique = value.get("unique")
        if isinstance(unique, list):
            unique_count = len(unique)
        else:
            unique_count = None
    if isinstance(length, bool) or not isinstance(length, int):
        return CHECK_UNAVAILABLE, "数组长度证据无效"
    if rule.expected_length is not None and length != rule.expected_length:
        return CHECK_FAILED, f"数组长度应为 {rule.expected_length}"
    if rule.expected_unique is not None:
        if unique_count is None:
            return CHECK_UNAVAILABLE, "数组唯一值证据无效"
        if unique_count != rule.expected_unique:
            return CHECK_FAILED, f"数组唯一值数量应为 {rule.expected_unique}"
    if rule.array_kind == "labels":
        unique = value.get("unique")
        if not isinstance(unique, list) or not unique:
            return CHECK_UNAVAILABLE, "标签取值证据无效"
        for item in unique:
            text = str(item).strip()
            try:
                number = float(text)
            except (TypeError, ValueError):
                return CHECK_FAILED, "预测标签应为数值类别"
            if not math.isfinite(number) or number != int(number) or number < 0:
                return CHECK_FAILED, "预测标签应为非负整数类别"
    return CHECK_PASSED, ""


def _judge_plot(rule, value) -> tuple[str, str]:
    if not isinstance(value, dict):
        return CHECK_UNAVAILABLE, "图表证据结构无效"
    present = value.get("present")
    formats = value.get("formats")
    if not isinstance(present, bool):
        return CHECK_UNAVAILABLE, "图表证据结构无效"
    if rule.plot_kind == "image":
        image_formats = [str(fmt) for fmt in formats or [] if str(fmt).startswith("image/")]
        if not present or not image_formats:
            return CHECK_FAILED, "请生成图表输出（未检测到图像）"
    elif not present:
        return CHECK_FAILED, "请生成要求的图表输出"
    if rule.expected_annotations:
        # runner 只采集图表存在性与输出类型，标注/数据条件无法从证据确认。
        return CHECK_UNAVAILABLE, "图表标注条件无法从观察证据验证"
    return CHECK_PASSED, ""


def judge_stage_rule(rule, evidence, python_result=None) -> dict:
    """判定单条过程检查规则（不执行代码）。

    返回 ``{"id", "status", "message", "message_fail"}``；``status`` ∈
    passed / failed / unavailable。``python_result`` 为隔离检查器结果：
    ``{"passed": bool, "message": str}``，缺失或异常时按证据不足处理。
    """
    truncated = bool(isinstance(evidence, dict) and evidence.get("truncated"))
    status = CHECK_UNAVAILABLE
    specific = ""
    kind = rule.kind
    if kind == "python":
        if not isinstance(python_result, dict) or python_result.get("error"):
            status, specific = CHECK_UNAVAILABLE, ""
        else:
            passed = python_result.get("passed")
            if isinstance(passed, bool):
                status = CHECK_PASSED if passed else CHECK_FAILED
            else:
                status, specific = CHECK_UNAVAILABLE, ""
        return {
            "id": rule.id,
            "status": status,
            "message": _message_for(rule, status, specific_failed=rule.message_fail),
            "message_fail": rule.message_fail,
        }
    if not isinstance(evidence, dict):
        return {"id": rule.id, "status": CHECK_UNAVAILABLE,
                "message": UNAVAILABLE_EVIDENCE_MESSAGE,
                "message_fail": rule.message_fail}
    if evidence.get("status") not in (None, "succeeded"):
        return {"id": rule.id, "status": CHECK_UNAVAILABLE,
                "message": UNAVAILABLE_EVIDENCE_MESSAGE,
                "message_fail": rule.message_fail}
    if kind == "stdout":
        status, specific = _judge_stdout(rule, evidence)
    else:
        value, unavailable = _observation_value(evidence, rule.id, truncated)
        if unavailable is not None:
            status, specific = CHECK_UNAVAILABLE, unavailable.get("reason", "")
        elif kind in ("numeric_range", "numeric_close"):
            status, specific = _judge_numeric(rule, value)
        elif kind == "shape":
            status, specific = _judge_shape(rule, value)
        elif kind == "table":
            status, specific = _judge_table(rule, value)
        elif kind == "array":
            status, specific = _judge_array(rule, value)
        elif kind == "plot":
            status, specific = _judge_plot(rule, value)
        else:  # pragma: no cover - schema 已限制
            status, specific = CHECK_UNAVAILABLE, "不支持的检查类型"
    if status == CHECK_UNAVAILABLE:
        return {"id": rule.id, "status": status,
                "message": UNAVAILABLE_EVIDENCE_MESSAGE,
                "message_fail": rule.message_fail}
    return {
        "id": rule.id,
        "status": status,
        "message": _message_for(rule, status, specific_failed=specific),
        "message_fail": rule.message_fail,
    }


def judge_stage_checks(rules, evidence, python_results=None) -> dict:
    """判定一关的全部检查，返回 ``{checks, summary, stage_status}``。

    关卡通过条件（§3.3 / §4.3）：必过检查全部 ``passed``；任一必过检查
    ``failed`` 视为未通过；仅出现 ``unavailable`` 时按证据不足处理，既不
    解锁也不把学生判成未通过。非必过检查失败只影响展示。
    """
    python_results = python_results or {}
    checks: list[dict] = []
    for rule in rules:
        python_result = python_results.get(rule.id)
        checks.append(judge_stage_rule(rule, evidence, python_result=python_result))
    required = [rule for rule in rules if rule.required]
    required_results = [check for check, rule in zip(checks, rules) if rule.required]
    passed_ids = [check["id"] for check in required_results if check["status"] == CHECK_PASSED]
    failed_ids = [check["id"] for check in required_results if check["status"] == CHECK_FAILED]
    unavailable_ids = [check["id"] for check in required_results
                       if check["status"] == CHECK_UNAVAILABLE]
    if not required:
        # 选做关允许只配置非必过检查：全部通过即通过，否则保持未通过。
        non_required = [check for check, rule in zip(checks, rules) if not rule.required]
        if non_required and any(check["status"] == CHECK_FAILED for check in non_required):
            stage_status = CHECK_FAILED
        elif non_required and any(check["status"] == CHECK_UNAVAILABLE for check in non_required):
            stage_status = CHECK_UNAVAILABLE
        else:
            stage_status = CHECK_PASSED
    elif failed_ids:
        stage_status = CHECK_FAILED
    elif unavailable_ids:
        stage_status = CHECK_UNAVAILABLE
    else:
        stage_status = CHECK_PASSED
    summary = {
        "required_total": len(required),
        "required_passed": len(passed_ids),
        "required_failed": len(failed_ids),
        "required_unavailable": len(unavailable_ids),
        "total": len(checks),
    }
    return {
        "checks": checks,
        "summary": summary,
        "stage_status": stage_status,
        "passed_check_ids": passed_ids,
    }


def check_unavailable_reason(evidence) -> str:
    """证据整体不可用的原因（教师侧诊断；不返回学生）。"""
    if not isinstance(evidence, dict):
        return "no evidence"
    if evidence.get("status") not in (None, "succeeded"):
        return f"execution status: {evidence.get('status')}"
    if evidence.get("truncated"):
        return "evidence truncated"
    return ""


__all__ = [
    "CHECK_FAILED",
    "CHECK_PASSED",
    "CHECK_UNAVAILABLE",
    "UNAVAILABLE_EVIDENCE_MESSAGE",
    "check_unavailable_reason",
    "evidence_observations",
    "evidence_stdout",
    "judge_stage_checks",
    "judge_stage_rule",
    "negative_probe_evidence",
    "observation_requests",
    "read_observations",
    "stage_evidence_from_training",
    "stage_observation_requests",
    "template_marks",
]
