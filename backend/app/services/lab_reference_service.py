"""教师备课：参考 Notebook 解析、关卡配对、检查草稿与发布前校验（规格 §4.2 / §4.3 / §7.5）。

本模块是**纯计算服务**：不读写数据库、不调用外部 AI、不启动容器。所有函数只接收
字节或普通 dict/list 并返回 dict，便于 API 层（backend-core 接线）复用与测试：

- :func:`parse_reference_notebook` / :func:`export_reference_notebook`
  参考 Notebook 的无损解析与导出：稳定 ``cell_id``、markdown ``attachments``
  （图片附件）、原始 ``outputs``、cell metadata 全部保留；仅生成**建议标记**，
  不自动改写教师内容（§4.2）。
- :func:`match_reference_to_stages`
  先按稳定 ``cell_id`` 自动配对，再按标题/位置/代码相似度给出候选；不自动决定，
  结果交教师确认（§4.2）。
- :func:`generate_stage_checks_draft`
  基于参考代码的静态结构给出保守检查草稿（表格列集合、可推导形状、标签簇数、
  图表存在性），**不猜测数值预期**、不调用 AI；每条草稿都通过
  :class:`~app.schemas.lab_progression.LabStageCheckRule` 校验，仍需教师确认（§4.3）。
- :func:`validate_progression_against_notebook`
  保存/发布前校验关卡映射：单元格存在且可见、报告格为可填写 Markdown、触发块可
  推导、必做关有必过检查、选做加分绑定合法（§6.1 / §7.5）。
- :func:`validate_publish_readiness`
  实现规格 §7.5 可离线校验项（1 关卡映射、2 必做关检查、3 数据版本、7 评分量表），
  其余项标记 ``manual_required`` 由发布页/教师确认。

越界约定：路由、权限、事务与异常包络属于 backend-core；本模块的**输入结构错误**
通过 :func:`app.errors.api_error` 抛出 ``422``/``400``，**业务判定**统一用返回的
``errors`` / ``blockers`` 表达，不抛异常，便于 API 聚合。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from difflib import SequenceMatcher
from typing import Any, Iterable

from pydantic import ValidationError

from app.errors import api_error
from app.schemas.lab import LabAssessmentConfig
from app.schemas.lab_progression import (
    LabBonusCriterion,
    LabProgression,
    LabStage,
    LabStageCheckRule,
    resolve_trigger_cell_id,
)

# ── 上限（与 Studio 导入上限、规格 §6.1「现有导入限制统一校验」对齐） ─────────
MAX_REFERENCE_NOTEBOOK_BYTES = 50 * 1024 * 1024
MAX_REFERENCE_CELLS = 1000
MAX_TITLE_LENGTH = 120
MAX_PAIRING_CANDIDATES = 200

SUPPORTED_CELL_TYPES = ("markdown", "code", "raw")
EXECUTABLE_CELL_TYPES = ("code",)

# ── 单元格建议（只提示，不自动改写） ─────────────────────────────────────────
SUGGESTION_CONVERT_ANSWER_CELL = "CONVERT_ANSWER_CELL_TO_FILLABLE_MARKDOWN"
SUGGESTION_USE_COURSE_PATH = "USE_COURSE_DATA_PATH"

# ── 解析告警码（API 返回给教师端） ──────────────────────────────────────────
WARNING_ANSWER_CELL = "ANSWER_CELL_CONVERSION_CANDIDATE"
WARNING_RELATIVE_DATA_PATH = "RELATIVE_DATA_PATH_SUGGESTION"
WARNING_MISSING_CELL_ID = "MISSING_CELL_ID_GENERATED"
WARNING_INVALID_CELL_ID = "INVALID_CELL_ID_REPLACED"
WARNING_RAW_CELL = "RAW_CELL_KEPT"

# ── 关卡映射校验错误码（对应规格 §6.1 / §7.5-1/2） ─────────────────────────
ERROR_PROGRESSION_MISSING = "PROGRESSION_MISSING"
ERROR_PROGRESSION_INVALID = "PROGRESSION_INVALID"
ERROR_STAGE_CELL_NOT_FOUND = "STAGE_CELL_NOT_FOUND"
ERROR_STAGE_CELL_HIDDEN = "STAGE_CELL_HIDDEN"
ERROR_STAGE_CELL_TYPE = "STAGE_CELL_TYPE_UNSUPPORTED"
ERROR_STAGE_WITHOUT_CODE_CELL = "STAGE_WITHOUT_CODE_CELL"
ERROR_STAGE_TRIGGER_MISSING = "STAGE_TRIGGER_MISSING"
ERROR_REPORT_CELL_NOT_FOUND = "REPORT_CELL_NOT_FOUND"
ERROR_REPORT_CELL_NOT_FILLABLE = "REPORT_CELL_NOT_FILLABLE_MARKDOWN"
ERROR_CHECK_CELL_NOT_FOUND = "CHECK_CELL_NOT_FOUND"
ERROR_CHECK_CELL_NOT_EXECUTABLE = "CHECK_CELL_NOT_EXECUTABLE"
ERROR_CHECK_STAGE_UNKNOWN = "CHECK_STAGE_UNKNOWN"
ERROR_STAGE_REQUIRED_CHECK_MISSING = "STAGE_REQUIRED_CHECK_MISSING"
ERROR_BONUS_STAGE_INVALID = "BONUS_STAGE_INVALID"
ERROR_BONUS_STAGE_BOUND_REQUIRED = "BONUS_STAGE_BOUND_REQUIRED"
ERROR_CELL_IN_MULTIPLE_STAGES = "CELL_IN_MULTIPLE_STAGES"

WARNING_ANSWER_CELL_IN_STAGE = "ANSWER_CELL_IN_STAGE_NEEDS_CONVERSION"
WARNING_CHECK_NOT_ON_TRIGGER = "CHECK_CELL_NOT_TRIGGER_CELL"

# ── 发布前校验码（规格 §7.5，item 编号与规格一致） ─────────────────────────
ITEM_STAGE_MAPPING = 1
ITEM_REQUIRED_CHECKS = 2
ITEM_DATASET = 3
ITEM_RUBRIC = 7
MANUAL_PUBLISH_ITEMS = (
    (4, "ENVIRONMENT_CAPABILITY_MANUAL", "环境与设备能力需在发布页确认（GPU 需管理员完成验证）"),
    (5, "REFERENCE_SOLUTION_MANUAL", "参考解答需能完成全部必做与已配置的选做内容"),
    (6, "NEGATIVE_SAMPLE_MANUAL", "每个必做关至少需要一个被确认的错误样例被拒绝"),
    (8, "TRIAL_RUN_VALIDITY_MANUAL", "当前配置的参考试跑结果需仍然有效"),
    (9, "TEACHER_CONFIRMATION_MANUAL", "教师需在发布页完成最终发布确认"),
)
BLOCKER_CONFIGURATION_INVALID = "CONFIGURATION_INVALID"
BLOCKER_RUBRIC_REQUIRED = "RUBRIC_REQUIRED"
BLOCKER_BONUS_TOTAL_EXCEEDED = "BONUS_TOTAL_EXCEEDED"
BLOCKER_BONUS_STAGE_INVALID = "BONUS_STAGE_INVALID"
BLOCKER_DATASET_NOT_READY = "DATASET_NOT_READY"

MANUAL_DATASET_VERIFICATION = "DATASET_VERIFICATION_MANUAL"

_ANSWER_PREFIX_RE = re.compile(r"^\s*答\s*[:：]")
_VALID_CELL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_RELATIVE_DATA_PATH_RE = re.compile(
    r"""['"](\.\/[^'"]+\.(?:csv|tsv|txt|json|npy|npz|png|jpe?g|gif|webp))['"]""",
    re.IGNORECASE,
)
_READ_TABLE_RE = re.compile(
    r"\b([A-Za-z_]\w*)\s*=\s*(?:(?:pd|pandas)\.)?read_(?:csv|table|excel|json)\s*\("
)
_DROP_RE = re.compile(
    r"\b([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\.drop\s*\(\s*['\"]([^'\"]+)['\"]"
)
_PCA_RE = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*(?:(?:sklearn\.decomposition\.)?)PCA\s*\(")
_KMEANS_RE = re.compile(
    r"\b([A-Za-z_]\w*)\s*=\s*(?:(?:sklearn\.cluster\.)?)KMeans\s*\("
)
_FIT_TRANSFORM_RE = re.compile(
    r"\b([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\.fit_transform\s*\("
)
_FIT_PREDICT_RE = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\.fit_predict\s*\(")
_NUMERIC_METRIC_RE = re.compile(
    r"\b([A-Za-z_]\w*)\s*=\s*(?:adjusted_rand_score|silhouette_score|calinski_harabasz_score"
    r"|davies_bouldin_score)\s*\("
)
_PLOT_CALL_RE = re.compile(
    r"\b(?:sns\.(?:pairplot|scatterplot|lineplot|barplot|heatmap|countplot|boxplot"
    r"|histplot|kdeplot|jointplot|lmplot)|plt\.(?:plot|scatter|figure|show|imshow|hist|bar))\s*\("
)
_PLOT_TEXT_RE = re.compile(r"plt\.(?:title|xlabel|ylabel)\s*\(\s*[rf]?['\"]([^'\"]{1,200})['\"]")
_PRINT_RE = re.compile(r"\bprint\s*\(")


# ── 通用单元格归一化 ───────────────────────────────────────────────────────


def _cell_type(cell: dict) -> str:
    return str(cell.get("type") or cell.get("cell_type") or "")


def _cell_source(cell: dict) -> str:
    source = cell.get("source", "")
    if isinstance(source, list):
        return "".join(str(part) for part in source)
    return str(source or "")


def _cell_id(cell: dict) -> str:
    value = cell.get("id")
    return value.strip() if isinstance(value, str) else ""


def _is_answer_candidate(cell_type: str, source: str) -> bool:
    """学生版“答：……”代码格：应提示教师转换为可填写 Markdown（§4.2）。"""
    return cell_type == "code" and bool(_ANSWER_PREFIX_RE.match(source or ""))


def _relative_data_path_suggestions(source: str) -> list[dict]:
    suggestions: list[dict] = []
    seen: set[str] = set()
    for match in _RELATIVE_DATA_PATH_RE.finditer(source or ""):
        original = match.group(1)
        if original in seen:
            continue
        seen.add(original)
        suggestions.append({"original": original, "suggested": "/course/" + original.lstrip("./")})
    return suggestions


def _normalized_text(value: str, *, drop_comments: bool = False) -> str:
    text = value or ""
    if drop_comments:
        text = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    return re.sub(r"\s+", " ", text).strip().lower()


def _extract_title(cell_type: str, source: str) -> str:
    """从 markdown 标题/加粗行或代码首行注释提取人类可读标题（≤120 字符）。"""
    for raw_line in (source or "").splitlines():
        text = raw_line.strip()
        if not text:
            continue
        text = re.sub(r"^<br\s*/?>", "", text, flags=re.IGNORECASE).strip()
        text = text.lstrip("#").strip()
        text = re.sub(r"^\*+|\*+$", "", text).strip()
        text = re.sub(r"<br\s*/?>$", "", text, flags=re.IGNORECASE).strip()
        text = text.strip("*").strip()
        if not text:
            continue
        if cell_type == "code" and text.startswith("#"):
            text = text.lstrip("#").strip()
        return text[:MAX_TITLE_LENGTH]
    return ""


def _stable_reference_cell_id(index: int, cell_type: str, source: str) -> str:
    digest = hashlib.sha256(
        f"{index}\0{cell_type}\0{source}".encode("utf-8")
    ).hexdigest()[:20]
    return f"cell-{digest}"


def _normalize_cells(
    value: Any,
    *,
    label: str = "cells",
    allow_duplicates: bool = False,
) -> list[dict]:
    """把 parse 结果 / Studio 版本单元格列表归一化为统一 dict 列表。

    接受的输入：``{"cells": [...]}``、cell dict 列表、Studio 版本单元
    （``id/type/source/student_editable/source_hidden``）。结构错误抛 422，
    数据内容（如缺失单元格）由调用方以 ``errors`` 表达。
    """
    if isinstance(value, dict):
        raw_cells = value.get("cells")
    elif isinstance(value, (list, tuple)):
        raw_cells = list(value)
    else:
        raw_cells = None
    if not isinstance(raw_cells, list):
        raise api_error(
            422,
            "STAGE_CONFIGURATION_INVALID",
            f"{label} 必须是单元格数组或包含 cells 的对象",
        )
    cells: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_cells):
        if not isinstance(raw, dict):
            raise api_error(
                422,
                "STAGE_CONFIGURATION_INVALID",
                f"{label} 第 {index + 1} 个单元格不是对象",
            )
        cell_type = _cell_type(raw)
        if cell_type not in SUPPORTED_CELL_TYPES:
            raise api_error(
                422,
                "STAGE_CONFIGURATION_INVALID",
                f"{label} 第 {index + 1} 个单元格类型不受支持：{cell_type or '(空)'}",
            )
        cell_id = _cell_id(raw)
        if not _VALID_CELL_ID_RE.match(cell_id):
            raise api_error(
                422,
                "STAGE_CONFIGURATION_INVALID",
                f"{label} 第 {index + 1} 个单元格缺少合法 id",
            )
        if cell_id in seen and not allow_duplicates:
            raise api_error(
                422,
                "STAGE_CONFIGURATION_INVALID",
                f"{label} 单元格 id 重复：{cell_id}",
            )
        seen.add(cell_id)
        source = _cell_source(raw)
        cell: dict = {
            "id": cell_id,
            "type": cell_type,
            "title": str(raw.get("title") or _extract_title(cell_type, source)),
            "source": source,
            "index": int(raw.get("index", index)),
            "student_editable": bool(raw.get("student_editable", cell_type == "code")),
            "source_hidden": bool(raw.get("source_hidden", False)),
        }
        for extra in ("attachments", "metadata", "outputs", "execution_count"):
            if extra in raw and raw.get(extra) is not None:
                cell[extra] = copy.deepcopy(raw.get(extra))
        if raw.get("answer_candidate") is True or _is_answer_candidate(cell_type, source):
            cell["answer_candidate"] = True
        path_suggestions = raw.get("data_path_suggestions")
        if isinstance(path_suggestions, list) and path_suggestions:
            cell["data_path_suggestions"] = copy.deepcopy(path_suggestions)
        cells.append(cell)
    return cells


def _is_executable_code(cell: dict) -> bool:
    return (
        _cell_type(cell) == "code"
        and not cell.get("source_hidden", False)
        and not cell.get("answer_candidate", False)
    )


def _stage_view(stage: Any) -> dict:
    """接受 LabStage 或 dict，返回只读视图；结构非法抛 422。"""
    if isinstance(stage, LabStage):
        return {
            "id": stage.id,
            "cell_ids": list(stage.cell_ids),
            "required": bool(stage.required),
            "check_ids": list(stage.check_ids),
            "report_cell_ids": list(stage.report_cell_ids),
        }
    if isinstance(stage, dict):
        stage_id = stage.get("id")
        cell_ids = stage.get("cell_ids")
        if not isinstance(stage_id, str) or not stage_id:
            raise api_error(422, "STAGE_CONFIGURATION_INVALID", "关卡缺少 id")
        if not isinstance(cell_ids, list) or not cell_ids:
            raise api_error(
                422, "STAGE_CONFIGURATION_INVALID", f"关卡 {stage_id} 缺少 cell_ids"
            )
        return {
            "id": stage_id,
            "cell_ids": [str(cell_id) for cell_id in cell_ids],
            "required": bool(stage.get("required", True)),
            "check_ids": [str(item) for item in (stage.get("check_ids") or [])],
            "report_cell_ids": [str(item) for item in (stage.get("report_cell_ids") or [])],
        }
    raise api_error(422, "STAGE_CONFIGURATION_INVALID", "关卡定义必须是对象")


def _stage_views(stages: Any) -> list[dict]:
    if isinstance(stages, LabProgression):
        raw_stages: Any = [stage.model_dump(mode="json") for stage in stages.stages]
    elif isinstance(stages, (list, tuple)):
        raw_stages = list(stages)
    else:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "stages 必须是关卡数组")
    if not raw_stages:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "stages 不可为空")
    views = [_stage_view(stage) for stage in raw_stages]
    if len({view["id"] for view in views}) != len(views):
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "关卡 id 不可重复")
    return views


# ── 参考 Notebook 解析 / 导出（§4.2） ─────────────────────────────────────


def parse_reference_notebook(content: bytes, *, filename: str = "") -> dict:
    """解析参考 Notebook，保留稳定 cell id、附件、输出与 metadata（§4.2）。

    返回::

        {
          "nbformat": 4, "nbformat_minor": 5,
          "metadata": {...},                      # Notebook 级 metadata，原样保留
          "cells": [{
              "id": str, "type": "markdown|code|raw",
              "title": str, "source": str, "index": int,
              "student_editable": bool, "source_hidden": bool,
              # 可选：attachments / metadata / outputs / execution_count / index /
              #       answer_candidate / suggestions / data_path_suggestions
          }],
          "cell_count": int, "code_cell_count": int, "markdown_cell_count": int,
          "warnings": [{"code", "cell_id", "message"}],
          "sha256": str, "byte_size": int,
        }

    只生成建议标记，不自动改写教师内容；``cells`` 可直接传给
    :func:`export_reference_notebook` 做无损往返。
    """
    if not isinstance(content, (bytes, bytearray)):
        raise api_error(
            400, "REFERENCE_NOTEBOOK_INVALID", "参考 Notebook 内容必须为字节"
        )
    data = bytes(content)
    if len(data) > MAX_REFERENCE_NOTEBOOK_BYTES:
        raise api_error(
            400,
            "REFERENCE_NOTEBOOK_TOO_LARGE",
            f"参考 Notebook 超过大小上限 {MAX_REFERENCE_NOTEBOOK_BYTES} 字节",
        )
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise api_error(
            400, "REFERENCE_NOTEBOOK_INVALID", f"参考 Notebook 不是 UTF-8：{exc}"
        ) from exc
    try:
        notebook = json.loads(text)
    except ValueError as exc:
        raise api_error(
            400, "REFERENCE_NOTEBOOK_INVALID", f"参考 Notebook 不是合法 JSON：{exc}"
        ) from exc
    if not isinstance(notebook, dict) or notebook.get("nbformat") != 4:
        raise api_error(
            400, "REFERENCE_NOTEBOOK_INVALID", "仅支持 nbformat 4 的 Jupyter Notebook"
        )
    raw_cells = notebook.get("cells")
    if not isinstance(raw_cells, list):
        raise api_error(
            400, "REFERENCE_NOTEBOOK_INVALID", "参考 Notebook 缺少 cells 数组"
        )
    if len(raw_cells) > MAX_REFERENCE_CELLS:
        raise api_error(
            400,
            "REFERENCE_NOTEBOOK_TOO_MANY_CELLS",
            f"参考 Notebook 单元格数超过上限 {MAX_REFERENCE_CELLS}",
        )

    cells: list[dict] = []
    warnings: list[dict] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_cells):
        if not isinstance(raw, dict):
            raise api_error(
                400,
                "REFERENCE_NOTEBOOK_INVALID",
                f"第 {index + 1} 个单元格不是对象",
            )
        cell_type = str(raw.get("cell_type") or "")
        if cell_type not in SUPPORTED_CELL_TYPES:
            raise api_error(
                400,
                "REFERENCE_CELL_TYPE_UNSUPPORTED",
                f"第 {index + 1} 个单元格类型不受支持：{cell_type or '(空)'}",
            )
        source = _cell_source(raw)
        raw_id = raw.get("id")
        cell_id = raw_id.strip() if isinstance(raw_id, str) else ""
        if cell_id and not _VALID_CELL_ID_RE.match(cell_id):
            warnings.append(
                {
                    "code": WARNING_INVALID_CELL_ID,
                    "cell_id": cell_id,
                    "message": f"第 {index + 1} 个单元格 id 非法，已生成稳定替代 id",
                }
            )
            cell_id = _stable_reference_cell_id(index, cell_type, source)
        elif not cell_id:
            cell_id = _stable_reference_cell_id(index, cell_type, source)
            warnings.append(
                {
                    "code": WARNING_MISSING_CELL_ID,
                    "cell_id": cell_id,
                    "message": f"第 {index + 1} 个单元格缺少 id，已生成稳定 id",
                }
            )
        if cell_id in seen_ids:
            raise api_error(
                400,
                "REFERENCE_NOTEBOOK_DUPLICATE_CELL_ID",
                f"参考 Notebook 单元格 id 重复：{cell_id}",
            )
        seen_ids.add(cell_id)

        cell: dict = {
            "id": cell_id,
            "type": cell_type,
            "title": _extract_title(cell_type, source),
            "source": source,
            "index": index,
            "student_editable": cell_type == "code",
            "source_hidden": False,
        }
        attachments = raw.get("attachments")
        if isinstance(attachments, dict) and attachments:
            cell["attachments"] = copy.deepcopy(attachments)
        raw_metadata = raw.get("metadata")
        if isinstance(raw_metadata, dict) and raw_metadata:
            cell["metadata"] = copy.deepcopy(raw_metadata)
            dai_metadata = raw_metadata.get("dai")
            if isinstance(dai_metadata, dict):
                cell["student_editable"] = bool(
                    dai_metadata.get("student_editable", cell_type == "code")
                )
                cell["source_hidden"] = bool(dai_metadata.get("source_hidden", False))
        if cell_type == "code":
            cell["outputs"] = copy.deepcopy(raw.get("outputs") or [])
            cell["execution_count"] = raw.get("execution_count")

        suggestions: list[str] = []
        if _is_answer_candidate(cell_type, source):
            cell["answer_candidate"] = True
            suggestions.append(SUGGESTION_CONVERT_ANSWER_CELL)
            warnings.append(
                {
                    "code": WARNING_ANSWER_CELL,
                    "cell_id": cell_id,
                    "message": "“答：……”代码格建议转为可填写 Markdown，由教师确认",
                }
            )
        path_suggestions = (
            _relative_data_path_suggestions(source) if cell_type == "code" else []
        )
        if path_suggestions:
            cell["data_path_suggestions"] = path_suggestions
            suggestions.append(SUGGESTION_USE_COURSE_PATH)
            for item in path_suggestions:
                warnings.append(
                    {
                        "code": WARNING_RELATIVE_DATA_PATH,
                        "cell_id": cell_id,
                        "message": (
                            f"检测到旧相对路径 {item['original']}，"
                            f"建议改为 {item['suggested']}"
                        ),
                    }
                )
        if suggestions:
            cell["suggestions"] = suggestions
        if cell_type == "raw":
            warnings.append(
                {
                    "code": WARNING_RAW_CELL,
                    "cell_id": cell_id,
                    "message": "raw 单元格已保留，但不会出现在关卡映射中",
                }
            )
        cells.append(cell)

    raw_metadata = notebook.get("metadata")
    metadata = copy.deepcopy(raw_metadata) if isinstance(raw_metadata, dict) else {}
    return {
        "nbformat": 4,
        "nbformat_minor": int(notebook.get("nbformat_minor") or 4),
        "metadata": metadata,
        "cells": cells,
        "cell_count": len(cells),
        "code_cell_count": sum(cell["type"] == "code" for cell in cells),
        "markdown_cell_count": sum(cell["type"] == "markdown" for cell in cells),
        "warnings": warnings,
        "sha256": hashlib.sha256(data).hexdigest(),
        "byte_size": len(data),
    }


def export_reference_notebook(parsed: Any) -> bytes:
    """把 :func:`parse_reference_notebook` 结果导出为 nbformat 4.5 字节。

    只写回受支持字段（id/type/source/metadata/attachments/outputs），教师内容与
    图片附件在“导入 → 导出 → 再导入”之间不丢失。
    """
    if isinstance(parsed, dict):
        if "cells" not in parsed:
            raise api_error(
                422, "STAGE_CONFIGURATION_INVALID", "导出对象缺少 cells"
            )
        if int(parsed.get("nbformat") or 4) != 4:
            raise api_error(
                422, "STAGE_CONFIGURATION_INVALID", "仅支持导出 nbformat 4"
            )
        cells = _normalize_cells(parsed)
        metadata = copy.deepcopy(parsed.get("metadata") or {})
        nbformat_minor = int(parsed.get("nbformat_minor") or 5)
    else:
        cells = _normalize_cells(parsed)
        metadata = {}
        nbformat_minor = 5
    notebook: dict = {
        "nbformat": 4,
        "nbformat_minor": nbformat_minor,
        "metadata": metadata,
        "cells": [],
    }
    for cell in cells:
        cell_type = _cell_type(cell)
        entry: dict = {
            "cell_type": cell_type,
            "id": cell["id"],
            "source": _cell_source(cell),
        }
        if _cell_type(cell) == "markdown" and cell.get("attachments"):
            entry["attachments"] = copy.deepcopy(cell["attachments"])
        if cell.get("metadata"):
            entry["metadata"] = copy.deepcopy(cell["metadata"])
        if cell_type == "code":
            entry["outputs"] = copy.deepcopy(cell.get("outputs") or [])
            entry["execution_count"] = cell.get("execution_count")
        notebook["cells"].append(entry)
    return (json.dumps(notebook, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


# ── 参考 Notebook ↔ 关卡配对（§4.2） ──────────────────────────────────────


def _cell_similarity(left: dict, right: dict) -> float:
    """标题 40% + 代码/正文 60% 的保守相似度；类型不同减半。"""
    left_title = _normalized_text(left.get("title") or _extract_title(_cell_type(left), _cell_source(left)))
    right_title = _normalized_text(right.get("title") or _extract_title(_cell_type(right), _cell_source(right)))
    title_ratio = (
        SequenceMatcher(None, left_title, right_title).ratio()
        if left_title and right_title
        else 0.0
    )
    left_body = _normalized_text(_cell_source(left), drop_comments=_cell_type(left) == "code")
    right_body = _normalized_text(
        _cell_source(right), drop_comments=_cell_type(right) == "code"
    )
    code_ratio = (
        SequenceMatcher(None, left_body, right_body).ratio()
        if left_body and right_body
        else 0.0
    )
    score = 0.4 * title_ratio + 0.6 * code_ratio
    if _cell_type(left) != _cell_type(right):
        score *= 0.5
    return round(min(1.0, max(0.0, score)), 3)


def match_reference_to_stages(
    reference_cells: Any,
    stages: Any,
    student_cells: Any,
) -> dict:
    """按稳定 cell_id 自动配对参考 Notebook，未匹配项给出候选（§4.2）。

    返回 ``{status, cell_map, candidates, warnings, matched_cell_count,
    unmatched_cell_count, stage_count}``；``candidates`` 的 ``cell_id`` 是**参考版**
    未匹配单元格，``similarity`` 是它与最相近学生版单元格的相似度，仅供教师参考。
    函数**不自动决定**任何配对：``status`` 只有在覆盖率完整时才为 ``matched``。
    """
    reference = _normalize_cells(reference_cells, label="reference_cells")
    students = _normalize_cells(student_cells, label="student_cells")
    stage_views = _stage_views(stages)
    reference_by_id = {cell["id"]: cell for cell in reference}
    mapped_cells: set[str] = set()
    warnings: list[dict] = []
    cell_map: list[dict] = []
    for stage in stage_views:
        matched = [
            cell_id for cell_id in stage["cell_ids"] if cell_id in reference_by_id
        ]
        cell_map.append({"stage_id": stage["id"], "reference_cell_ids": matched})
        mapped_cells.update(matched)
        missing = [cell_id for cell_id in stage["cell_ids"] if cell_id not in reference_by_id]
        if missing:
            warnings.append(
                {
                    "code": "STAGE_WITHOUT_REFERENCE_MAPPING",
                    "stage_id": stage["id"],
                    "cell_id": None,
                    "message": f"关卡 {stage['id']} 的单元格在参考 Notebook 中无对应项：{missing}",
                }
            )
    unmatched_reference = [
        cell["id"] for cell in reference if cell["id"] not in mapped_cells
    ]
    candidates: list[dict] = []
    for reference_id in unmatched_reference:
        reference_cell = reference_by_id[reference_id]
        best_similarity = 0.0
        best_student: dict | None = None
        for student in students:
            similarity = _cell_similarity(reference_cell, student)
            if similarity > best_similarity:
                best_similarity, best_student = similarity, student
        candidates.append(
            {
                "cell_id": reference_id,
                "title": str(reference_cell.get("title") or ""),
                "similarity": round(best_similarity, 3),
            }
        )
        warnings.append(
            {
                "code": "UNMATCHED_REFERENCE_CELL",
                "stage_id": None,
                "cell_id": reference_id,
                "message": "参考单元格未匹配到任何关卡，需教师人工配对",
                "suggested_student_cell_id": (
                    best_student["id"] if best_student is not None else None
                ),
                "similarity": round(best_similarity, 3),
            }
        )
    status = (
        "matched"
        if not unmatched_reference
        and not any(
            warning["code"] == "STAGE_WITHOUT_REFERENCE_MAPPING" for warning in warnings
        )
        else "needs_review"
    )
    if len(candidates) > MAX_PAIRING_CANDIDATES:
        candidates = candidates[:MAX_PAIRING_CANDIDATES]
    return {
        "status": status,
        "cell_map": cell_map,
        "candidates": candidates,
        "warnings": warnings,
        "matched_cell_count": len(mapped_cells),
        "unmatched_cell_count": len(unmatched_reference),
        "stage_count": len(stage_views),
    }


# ── 检查草稿生成（§4.3，不调用 AI、不猜数值） ─────────────────────────────


def _stages_for_draft(progression: Any) -> list[LabStage]:
    """草稿生成允许“尚未通过完整 LabProgression 校验”的中间态：逐关校验。"""
    if isinstance(progression, LabProgression):
        return list(progression.stages)
    if isinstance(progression, (list, tuple)):
        raw_stages: Any = list(progression)
    elif isinstance(progression, dict):
        raw_stages = progression.get("stages")
    else:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "progression 结构无效")
    if not isinstance(raw_stages, list) or not raw_stages:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "progression 缺少 stages")
    stages: list[LabStage] = []
    for raw in raw_stages:
        try:
            stages.append(LabStage.model_validate(raw))
        except ValidationError as exc:
            raise api_error(
                422, "STAGE_CONFIGURATION_INVALID", f"关卡定义无效：{exc}"
            ) from exc
    if len({stage.id for stage in stages}) != len(stages):
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "关卡 id 不可重复")
    return stages


def _normalize_data_summary(data_summary: Any) -> dict:
    if data_summary is None:
        return {"columns": [], "data_rows": None, "dtypes": {}}
    if not isinstance(data_summary, dict):
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "data_summary 必须是对象")
    columns: list[str] = []
    for column in data_summary.get("columns") or []:
        text = str(column).strip()
        if text and text not in columns:
            columns.append(text)
    rows = data_summary.get("data_rows", data_summary.get("rows"))
    data_rows: int | None = None
    if isinstance(rows, int) and not isinstance(rows, bool) and rows >= 0:
        data_rows = rows
    dtypes: dict[str, str] = {}
    for column, dtype in (data_summary.get("dtypes") or {}).items():
        if isinstance(column, str) and isinstance(dtype, str) and column in columns and dtype.strip():
            dtypes[column] = dtype.strip()
    return {"columns": columns, "data_rows": data_rows, "dtypes": dtypes}


def _draft_rule_id(stage_id: str, kind: str, variable: str, cell_id: str) -> str:
    raw = f"{stage_id}\0{kind}\0{variable}\0{cell_id}".encode("utf-8")
    return "draft-" + hashlib.sha256(raw).hexdigest()[:12]


def _plot_annotations(source: str) -> list[str]:
    annotations: list[str] = []
    for match in _PLOT_TEXT_RE.finditer(source or ""):
        value = match.group(1).strip()
        if value and value not in annotations:
            annotations.append(value)
    return annotations[:3]


def _draft_rules_for_stage(
    stage: LabStage,
    stage_cells: list[dict],
    summary: dict,
    warnings: list[dict],
) -> list[dict]:
    """按参考代码静态结构生成保守规则；返回不含 id 的规则字典。"""
    rules: list[dict] = []
    pca_components: dict[str, int] = {}
    kmeans_clusters: dict[str, int] = {}
    emitted: set[tuple[str, str, str]] = set()

    def add_rule(cell: dict, rule: dict) -> None:
        key = (cell["id"], rule["kind"], str(rule.get("variable", "")))
        if key in emitted:
            return
        emitted.add(key)
        rules.append({"stage_id": stage.id, "cell_id": cell["id"], **rule})

    for cell in stage_cells:
        if not _is_executable_code(cell):
            continue
        source = _cell_source(cell)
        for match in _READ_TABLE_RE.finditer(source):
            variable = match.group(1)
            if summary["columns"]:
                rule: dict = {
                    "kind": "table",
                    "variable": variable,
                    "table_columns": list(summary["columns"]),
                    "message_pass": f"{variable} 表格结构正确",
                    "message_fail": f"{variable} 的列集合或数据不符合要求",
                }
                if summary["dtypes"]:
                    rule["expected_dtypes"] = dict(summary["dtypes"])
                add_rule(cell, rule)
            else:
                warnings.append(
                    {
                        "code": "TABLE_COLUMNS_UNKNOWN",
                        "stage_id": stage.id,
                        "cell_id": cell["id"],
                        "message": f"参考代码读取了表格 {variable}，但未提供数据列信息，未生成表格检查草稿",
                    }
                )
        for match in _DROP_RE.finditer(source):
            variable, dropped = match.group(1), match.group(3)
            if summary["columns"] and summary["data_rows"] is not None:
                if dropped not in summary["columns"]:
                    continue
                shape = [int(summary["data_rows"]), len(summary["columns"]) - 1]
                if shape[1] > 0:
                    add_rule(
                        cell,
                        {
                            "kind": "shape",
                            "variable": variable,
                            "shape": shape,
                            "message_pass": f"{variable} 形状为 {shape[0]}×{shape[1]}",
                            "message_fail": f"{variable} 的形状或标签列处理不符合要求",
                        },
                    )
        for match in _PCA_RE.finditer(source):
            variable = match.group(1)
            arguments = source[match.end():].split(")", 1)[0]
            components = re.search(r"n_components\s*=\s*(\d+)", arguments)
            if components:
                pca_components[variable] = int(components.group(1))
        for match in _FIT_TRANSFORM_RE.finditer(source):
            variable, pca_object = match.group(1), match.group(2)
            components = pca_components.get(pca_object)
            if components and summary["data_rows"] is not None:
                add_rule(
                    cell,
                    {
                        "kind": "shape",
                        "variable": variable,
                        "shape": [int(summary["data_rows"]), components],
                        "message_pass": f"{variable} 的降维结果形状正确",
                        "message_fail": f"{variable} 的主成分个数或样本数不符合要求",
                    },
                )
        for match in _KMEANS_RE.finditer(source):
            variable = match.group(1)
            arguments = source[match.end():].split(")", 1)[0]
            clusters = re.search(r"n_clusters\s*=\s*(\d+)", arguments)
            if clusters:
                kmeans_clusters[variable] = int(clusters.group(1))
        for match in _FIT_PREDICT_RE.finditer(source):
            variable, model = match.group(1), match.group(2)
            clusters = kmeans_clusters.get(model)
            if clusters is None:
                continue
            rule = {
                "kind": "array",
                "variable": variable,
                "array_kind": "labels",
                "expected_unique": clusters,
                "message_pass": f"{variable} 的聚类标签数量与簇数正确",
                "message_fail": f"{variable} 的标签长度或簇数不符合要求",
            }
            if summary["data_rows"] is not None:
                rule["expected_length"] = int(summary["data_rows"])
            add_rule(cell, rule)
        if _PLOT_CALL_RE.search(source):
            annotations = _plot_annotations(source)
            rule = {
                "kind": "plot",
                "plot_kind": "image",
                "message_pass": "图表已生成",
                "message_fail": "未检测到要求的图表输出",
            }
            if annotations:
                rule["expected_annotations"] = annotations
            add_rule(cell, rule)
        for match in _NUMERIC_METRIC_RE.finditer(source):
            warnings.append(
                {
                    "code": "NUMERIC_EXPECTATION_REQUIRES_TEACHER",
                    "stage_id": stage.id,
                    "cell_id": cell["id"],
                    "message": (
                        f"变量 {match.group(1)} 来自指标计算，草稿不猜测数值预期；"
                        "请在参考试跑后填写数值区间/近似检查"
                    ),
                }
            )
        if _PRINT_RE.search(source):
            warnings.append(
                {
                    "code": "STDOUT_CHECK_REQUIRES_TEACHER",
                    "stage_id": stage.id,
                    "cell_id": cell["id"],
                    "message": "检测到 print 输出，文本输出检查需教师确认期望内容",
                }
            )
    return rules


def generate_stage_checks_draft(
    progression: Any,
    reference_cells: Any,
    student_cells: Any,
    data_summary: Any = None,
) -> dict:
    """基于参考代码静态结构生成检查草稿（§4.3）。不调用 AI、不猜测数值。

    返回 ``{checks, warnings, stage_count, rule_count}``。``checks`` 中每一项都能
    通过 :class:`~app.schemas.lab_progression.LabStageCheckRule` 校验，但仍是草稿：
    教师确认前不得写入 ``progression.checks``。``student_cells`` 仅用于提示
    （当前草稿只依赖参考代码与数据摘要）。
    """
    stages = _stages_for_draft(progression)
    reference = _normalize_cells(reference_cells, label="reference_cells")
    _normalize_cells(student_cells, label="student_cells")  # 形状校验，暂不参与生成
    summary = _normalize_data_summary(data_summary)
    reference_by_id = {cell["id"]: cell for cell in reference}
    checks: list[dict] = []
    warnings: list[dict] = []
    used_ids: set[str] = set()
    for stage in stages:
        stage_cells = [
            reference_by_id[cell_id]
            for cell_id in stage.cell_ids
            if cell_id in reference_by_id
        ]
        executable = [cell for cell in stage_cells if _is_executable_code(cell)]
        if not executable:
            warnings.append(
                {
                    "code": "STAGE_WITHOUT_REFERENCE_CODE",
                    "stage_id": stage.id,
                    "cell_id": None,
                    "message": f"关卡 {stage.id} 在参考 Notebook 中没有可执行代码格，未生成检查草稿",
                }
            )
            continue
        for rule in _draft_rules_for_stage(stage, stage_cells, summary, warnings):
            rule_id = _draft_rule_id(
                stage.id, rule["kind"], str(rule.get("variable", "")), rule["cell_id"]
            )
            suffix = 1
            while rule_id in used_ids:
                suffix += 1
                rule_id = _draft_rule_id(
                    stage.id, rule["kind"], str(rule.get("variable", "")), f"{rule['cell_id']}#{suffix}"
                )
            rule["id"] = rule_id
            try:
                validated = LabStageCheckRule.model_validate(rule)
            except ValidationError as exc:
                warnings.append(
                    {
                        "code": "DRAFT_RULE_REJECTED",
                        "stage_id": stage.id,
                        "cell_id": rule.get("cell_id"),
                        "message": f"草稿规则未通过校验，已跳过：{exc}",
                    }
                )
                continue
            used_ids.add(rule_id)
            checks.append(validated.model_dump(mode="json"))
        if not any(check["stage_id"] == stage.id for check in checks):
            warnings.append(
                {
                    "code": "STAGE_WITHOUT_DRAFT_CHECK",
                    "stage_id": stage.id,
                    "cell_id": None,
                    "message": f"关卡 {stage.id} 未能静态推断出检查，需教师手工配置",
                }
            )
    return {
        "checks": checks,
        "warnings": warnings,
        "stage_count": len(stages),
        "rule_count": len(checks),
    }


# ── 保存/发布前的关卡映射校验（§6.1 / §7.5-1/2） ──────────────────────────


def _error_entry(
    code: str,
    message: str,
    *,
    stage_id: str | None = None,
    cell_id: str | None = None,
) -> dict:
    return {
        "code": code,
        "stage_id": stage_id,
        "cell_id": cell_id,
        "message": message,
    }


def _loose_progression_parts(progression: Any) -> tuple[
    list[LabStage],
    list[LabStageCheckRule],
    list[LabBonusCriterion],
    list[dict],
]:
    """把可能尚未完全合法的草稿拆成可用部件，返回 ``(parts, errors)``。

    逐项校验（而不是整体 ``LabProgression.model_validate``），这样保存草稿时能一次
    报告尽可能多的映射问题；结构错误项以 ``PROGRESSION_INVALID`` 返回。
    """
    errors: list[dict] = []
    if isinstance(progression, LabProgression):
        return (
            list(progression.stages),
            list(progression.checks),
            list(progression.bonus_criteria),
            errors,
        )
    if not isinstance(progression, dict):
        errors.append(_error_entry(ERROR_PROGRESSION_INVALID, "progression 结构无效"))
        return [], [], [], errors
    raw_stages = progression.get("stages")
    raw_checks = progression.get("checks") or []
    raw_bonus = progression.get("bonus_criteria") or []
    if not isinstance(raw_stages, list) or not raw_stages:
        errors.append(_error_entry(ERROR_PROGRESSION_INVALID, "progression 缺少 stages"))
        raw_stages = []
    if not isinstance(raw_checks, list):
        errors.append(_error_entry(ERROR_PROGRESSION_INVALID, "progression.checks 必须是数组"))
        raw_checks = []
    if not isinstance(raw_bonus, list):
        errors.append(
            _error_entry(ERROR_PROGRESSION_INVALID, "progression.bonus_criteria 必须是数组")
        )
        raw_bonus = []
    stages: list[LabStage] = []
    for raw in raw_stages:
        try:
            stages.append(LabStage.model_validate(raw))
        except ValidationError as exc:
            stage_id = raw.get("id") if isinstance(raw, dict) else None
            errors.append(
                _error_entry(
                    ERROR_PROGRESSION_INVALID,
                    f"关卡定义无效：{exc}",
                    stage_id=str(stage_id) if stage_id else None,
                )
            )
    checks: list[LabStageCheckRule] = []
    for raw in raw_checks:
        try:
            checks.append(LabStageCheckRule.model_validate(raw))
        except ValidationError as exc:
            check_id = raw.get("id") if isinstance(raw, dict) else None
            errors.append(
                _error_entry(
                    ERROR_PROGRESSION_INVALID,
                    f"检查定义无效：{exc}",
                    cell_id=str(check_id) if check_id else None,
                )
            )
    bonus: list[LabBonusCriterion] = []
    for raw in raw_bonus:
        try:
            bonus.append(LabBonusCriterion.model_validate(raw))
        except ValidationError as exc:
            criterion_id = raw.get("id") if isinstance(raw, dict) else None
            errors.append(
                _error_entry(
                    ERROR_PROGRESSION_INVALID,
                    f"选做加分项无效：{exc}",
                    cell_id=str(criterion_id) if criterion_id else None,
                )
            )
    return stages, checks, bonus, errors


def validate_progression_against_notebook(progression: Any, cells: Any) -> dict:
    """校验 ``progression`` 与 Notebook 单元格映射（保存草稿/发布共用）。

    返回 ``{valid, errors, warnings, checked_stage_count, checked_cell_count}``；
    ``errors`` 每项 ``{code, stage_id, cell_id, message}``。业务判定不抛异常，
    由 API 决定保存时放行、发布时阻断。
    """
    errors: list[dict] = []
    warnings: list[dict] = []
    if progression is None:
        errors.append(_error_entry(ERROR_PROGRESSION_MISSING, "未启用分关学习配置"))
        return {
            "valid": False,
            "errors": errors,
            "warnings": warnings,
            "checked_stage_count": 0,
            "checked_cell_count": 0,
        }
    stages, checks, bonus, structure_errors = _loose_progression_parts(progression)
    errors.extend(structure_errors)
    notebook_cells = _normalize_cells(cells, label="cells")
    by_id = {cell["id"]: cell for cell in notebook_cells}
    executable_ids = {
        cell["id"] for cell in notebook_cells if _is_executable_code(cell)
    }
    fillable_markdown_ids = {
        cell["id"]
        for cell in notebook_cells
        if _cell_type(cell) == "markdown" and cell.get("student_editable", True)
    }
    stage_by_id = {stage.id: stage for stage in stages}
    if len(stage_by_id) != len(stages):
        errors.append(_error_entry(ERROR_PROGRESSION_INVALID, "关卡 id 不可重复"))
    checks_by_stage: dict[str, list[LabStageCheckRule]] = {stage.id: [] for stage in stages}
    for check in checks:
        if check.stage_id not in stage_by_id:
            errors.append(
                _error_entry(
                    ERROR_CHECK_STAGE_UNKNOWN,
                    f"检查 {check.id} 引用的关卡 {check.stage_id} 不存在",
                    stage_id=check.stage_id,
                )
            )
            continue
        checks_by_stage[check.stage_id].append(check)

    cell_owner: dict[str, str] = {}
    for stage in stages:
        trigger_cell_id: str | None = None
        for cell_id in stage.cell_ids:
            if cell_id in cell_owner:
                errors.append(
                    _error_entry(
                        ERROR_CELL_IN_MULTIPLE_STAGES,
                        f"单元格 {cell_id} 同时属于关卡 {cell_owner[cell_id]} 与 {stage.id}",
                        stage_id=stage.id,
                        cell_id=cell_id,
                    )
                )
            else:
                cell_owner[cell_id] = stage.id
            cell = by_id.get(cell_id)
            if cell is None:
                errors.append(
                    _error_entry(
                        ERROR_STAGE_CELL_NOT_FOUND,
                        f"关卡 {stage.id} 引用的单元格 {cell_id} 不在当前 Notebook 中",
                        stage_id=stage.id,
                        cell_id=cell_id,
                    )
                )
                continue
            cell_type = _cell_type(cell)
            if cell_type not in {"markdown", "code"}:
                errors.append(
                    _error_entry(
                        ERROR_STAGE_CELL_TYPE,
                        f"关卡 {stage.id} 的单元格 {cell_id} 类型不受支持：{cell_type}",
                        stage_id=stage.id,
                        cell_id=cell_id,
                    )
                )
                continue
            if cell.get("source_hidden", False):
                errors.append(
                    _error_entry(
                        ERROR_STAGE_CELL_HIDDEN,
                        f"关卡 {stage.id} 引用的单元格 {cell_id} 为隐藏初始化代码，不可归入关卡",
                        stage_id=stage.id,
                        cell_id=cell_id,
                    )
                )
            if cell.get("answer_candidate") or _is_answer_candidate(
                cell_type, _cell_source(cell)
            ):
                warnings.append(
                    _error_entry(
                        WARNING_ANSWER_CELL_IN_STAGE,
                        "“答：……”代码格需先转为可填写 Markdown 才能作为可见作答格",
                        stage_id=stage.id,
                        cell_id=cell_id,
                    )
                )
        stage_code_ids = [cell_id for cell_id in stage.cell_ids if cell_id in executable_ids]
        if not stage_code_ids:
            errors.append(
                _error_entry(
                    ERROR_STAGE_WITHOUT_CODE_CELL,
                    f"关卡 {stage.id} 没有可见的可执行代码格",
                    stage_id=stage.id,
                )
            )
        else:
            trigger_cell_id = resolve_trigger_cell_id(stage, stage_code_ids)
            if trigger_cell_id is None:
                errors.append(
                    _error_entry(
                        ERROR_STAGE_TRIGGER_MISSING,
                        f"关卡 {stage.id} 无法推导检查触发块（最后一个可执行代码格）",
                        stage_id=stage.id,
                    )
                )
        for report_cell_id in stage.report_cell_ids:
            if report_cell_id not in by_id:
                errors.append(
                    _error_entry(
                        ERROR_REPORT_CELL_NOT_FOUND,
                        f"关卡 {stage.id} 的报告格 {report_cell_id} 不在当前 Notebook 中",
                        stage_id=stage.id,
                        cell_id=report_cell_id,
                    )
                )
            elif report_cell_id not in fillable_markdown_ids:
                errors.append(
                    _error_entry(
                        ERROR_REPORT_CELL_NOT_FILLABLE,
                        f"关卡 {stage.id} 的报告格 {report_cell_id} 必须是可填写 Markdown",
                        stage_id=stage.id,
                        cell_id=report_cell_id,
                    )
                )
        for check in checks_by_stage.get(stage.id, []):
            cell = by_id.get(check.cell_id)
            if cell is None:
                errors.append(
                    _error_entry(
                        ERROR_CHECK_CELL_NOT_FOUND,
                        f"检查 {check.id} 关联的单元格 {check.cell_id} 不在当前 Notebook 中",
                        stage_id=stage.id,
                        cell_id=check.cell_id,
                    )
                )
            elif check.cell_id not in executable_ids:
                errors.append(
                    _error_entry(
                        ERROR_CHECK_CELL_NOT_EXECUTABLE,
                        f"检查 {check.id} 必须关联可见的可执行代码格",
                        stage_id=stage.id,
                        cell_id=check.cell_id,
                    )
                )
            elif trigger_cell_id is not None and check.cell_id != trigger_cell_id:
                warnings.append(
                    _error_entry(
                        WARNING_CHECK_NOT_ON_TRIGGER,
                        f"检查 {check.id} 的证据格不是本关触发块 {trigger_cell_id}，"
                        "检查仍在该关最后一个代码格执行，请确认观察证据可用",
                        stage_id=stage.id,
                        cell_id=check.cell_id,
                    )
                )
        stage_checks = checks_by_stage.get(stage.id, [])
        if stage.required and not any(check.required for check in stage_checks):
            errors.append(
                _error_entry(
                    ERROR_STAGE_REQUIRED_CHECK_MISSING,
                    f"必做关 {stage.id} 至少需要一个必过程序检查",
                    stage_id=stage.id,
                )
            )
    for criterion in bonus:
        stage = stage_by_id.get(criterion.stage_id)
        if stage is None:
            errors.append(
                _error_entry(
                    ERROR_BONUS_STAGE_INVALID,
                    f"选做加分项 {criterion.id} 引用的关卡 {criterion.stage_id} 不存在",
                    stage_id=criterion.stage_id,
                )
            )
        elif stage.required:
            errors.append(
                _error_entry(
                    ERROR_BONUS_STAGE_BOUND_REQUIRED,
                    f"选做加分项 {criterion.id} 必须绑定选做关",
                    stage_id=stage.id,
                )
            )
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "checked_stage_count": len(stages),
        "checked_cell_count": len(notebook_cells),
    }


# ── 发布前离线校验（§7.5-1/2/3/7） ─────────────────────────────────────────


def _dataset_readiness(dataset_status: Any) -> tuple[bool | None, str | None]:
    """归一化数据版本状态：True/False/None(未知=人工确认)。"""
    if dataset_status is None:
        return None, None
    if isinstance(dataset_status, bool):
        return dataset_status, None
    if isinstance(dataset_status, dict):
        if dataset_status.get("ready") is True or dataset_status.get("valid") is True:
            return True, None
        status = str(dataset_status.get("status") or "").strip().lower()
        if status in {"ready", "valid", "validated", "passed", "ok"}:
            return True, None
        if status:
            return False, status
        error = dataset_status.get("error") or dataset_status.get("message")
        if error:
            return False, str(error)
        return False, None
    return None, None


def _blocker(
    item: int | None,
    code: str,
    message: str,
    *,
    stage_id: str | None = None,
    cell_id: str | None = None,
) -> dict:
    return {
        "item": item,
        "code": code,
        "stage_id": stage_id,
        "cell_id": cell_id,
        "message": message,
    }


def validate_publish_readiness(
    assessment_config: Any,
    cells: Any,
    dataset_status: Any = None,
) -> dict:
    """规格 §7.5 发布检查中可离线判定的项（1/2/3/7），其余标记人工确认。

    返回::

        {
          "valid": bool,
          "blockers": [{"item", "code", "stage_id", "cell_id", "message"}],
          "manual_required": [{"item", "code", "message"}],
          "checked_items": [1, 2, 7, 3?],
          "not_applicable_items": [1, 2, 3?],
        }

    ``assessment_config`` 接受 :class:`LabAssessmentConfig` 或可被其校验的 dict；
    ``dataset_status`` 接受 ``None`` / ``bool`` / ``{"status": "ready"}`` 等。
    """
    blockers: list[dict] = []
    manual_required: list[dict] = []
    checked_items: set[int] = set()
    not_applicable_items: set[int] = set()
    if isinstance(assessment_config, LabAssessmentConfig):
        config = assessment_config
    else:
        try:
            config = LabAssessmentConfig.model_validate(assessment_config or {})
        except ValidationError as exc:
            blockers.append(
                _blocker(
                    None,
                    BLOCKER_CONFIGURATION_INVALID,
                    f"评测配置无效：{exc}",
                )
            )
            return {
                "valid": False,
                "blockers": blockers,
                "manual_required": [
                    {"item": item, "code": code, "message": message}
                    for item, code, message in MANUAL_PUBLISH_ITEMS
                ],
                "checked_items": [],
                "not_applicable_items": [],
            }
    progression = config.progression
    if progression is not None:
        mapping = validate_progression_against_notebook(progression, cells)
        for error in mapping["errors"]:
            item = (
                ITEM_REQUIRED_CHECKS
                if error["code"]
                in {
                    ERROR_STAGE_REQUIRED_CHECK_MISSING,
                    ERROR_CHECK_CELL_NOT_FOUND,
                    ERROR_CHECK_CELL_NOT_EXECUTABLE,
                    ERROR_CHECK_STAGE_UNKNOWN,
                    ERROR_BONUS_STAGE_INVALID,
                    ERROR_BONUS_STAGE_BOUND_REQUIRED,
                }
                else ITEM_STAGE_MAPPING
            )
            blockers.append(
                _blocker(
                    item,
                    error["code"],
                    error["message"],
                    stage_id=error.get("stage_id"),
                    cell_id=error.get("cell_id"),
                )
            )
        checked_items.update({ITEM_STAGE_MAPPING, ITEM_REQUIRED_CHECKS})
        total_bonus = sum(criterion.max_score for criterion in progression.bonus_criteria)
        if total_bonus > 100 + 1e-9:
            blockers.append(
                _blocker(
                    ITEM_RUBRIC,
                    BLOCKER_BONUS_TOTAL_EXCEEDED,
                    f"选做加分总额 {total_bonus:.2f} 超过上限 100",
                )
            )
        for criterion in progression.bonus_criteria:
            stage = next(
                (stage for stage in progression.stages if stage.id == criterion.stage_id),
                None,
            )
            if stage is not None and stage.required:
                blockers.append(
                    _blocker(
                        ITEM_RUBRIC,
                        BLOCKER_BONUS_STAGE_INVALID,
                        f"选做加分项 {criterion.id} 绑定了必做关 {stage.id}",
                        stage_id=stage.id,
                    )
                )
    else:
        not_applicable_items.update({ITEM_STAGE_MAPPING, ITEM_REQUIRED_CHECKS})

    if not config.criteria:
        blockers.append(
            _blocker(ITEM_RUBRIC, BLOCKER_RUBRIC_REQUIRED, "请设置满分合计 100 分的评分量表")
        )
    checked_items.add(ITEM_RUBRIC)

    ready, status = _dataset_readiness(dataset_status)
    if ready is True:
        checked_items.add(ITEM_DATASET)
    elif ready is False:
        checked_items.add(ITEM_DATASET)
        blockers.append(
            _blocker(
                ITEM_DATASET,
                BLOCKER_DATASET_NOT_READY,
                f"数据版本尚未校验通过（状态：{status or 'unknown'}）",
            )
        )
    elif config.dataset_id is None:
        not_applicable_items.add(ITEM_DATASET)
    else:
        manual_required.append(
            {
                "item": ITEM_DATASET,
                "code": MANUAL_DATASET_VERIFICATION,
                "message": "未提供数据版本校验状态，需在数据页确认 ready 后重新校验",
            }
        )
    for item, code, message in MANUAL_PUBLISH_ITEMS:
        manual_required.append({"item": item, "code": code, "message": message})
    return {
        "valid": not blockers,
        "blockers": blockers,
        "manual_required": manual_required,
        "checked_items": sorted(checked_items),
        "not_applicable_items": sorted(not_applicable_items),
    }


__all__ = [
    "BLOCKER_BONUS_STAGE_INVALID",
    "BLOCKER_BONUS_TOTAL_EXCEEDED",
    "BLOCKER_CONFIGURATION_INVALID",
    "BLOCKER_DATASET_NOT_READY",
    "BLOCKER_RUBRIC_REQUIRED",
    "ERROR_BONUS_STAGE_BOUND_REQUIRED",
    "ERROR_BONUS_STAGE_INVALID",
    "ERROR_CHECK_CELL_NOT_EXECUTABLE",
    "ERROR_CHECK_CELL_NOT_FOUND",
    "ERROR_CHECK_STAGE_UNKNOWN",
    "ERROR_CELL_IN_MULTIPLE_STAGES",
    "ERROR_PROGRESSION_INVALID",
    "ERROR_PROGRESSION_MISSING",
    "ERROR_REPORT_CELL_NOT_FILLABLE",
    "ERROR_REPORT_CELL_NOT_FOUND",
    "ERROR_STAGE_CELL_HIDDEN",
    "ERROR_STAGE_CELL_NOT_FOUND",
    "ERROR_STAGE_CELL_TYPE",
    "ERROR_STAGE_REQUIRED_CHECK_MISSING",
    "ERROR_STAGE_TRIGGER_MISSING",
    "ERROR_STAGE_WITHOUT_CODE_CELL",
    "MANUAL_PUBLISH_ITEMS",
    "MAX_REFERENCE_CELLS",
    "MAX_REFERENCE_NOTEBOOK_BYTES",
    "SUGGESTION_CONVERT_ANSWER_CELL",
    "SUGGESTION_USE_COURSE_PATH",
    "WARNING_ANSWER_CELL",
    "WARNING_ANSWER_CELL_IN_STAGE",
    "WARNING_CHECK_NOT_ON_TRIGGER",
    "WARNING_INVALID_CELL_ID",
    "WARNING_MISSING_CELL_ID",
    "WARNING_RAW_CELL",
    "WARNING_RELATIVE_DATA_PATH",
    "export_reference_notebook",
    "generate_stage_checks_draft",
    "match_reference_to_stages",
    "parse_reference_notebook",
    "validate_progression_against_notebook",
    "validate_publish_readiness",
]
