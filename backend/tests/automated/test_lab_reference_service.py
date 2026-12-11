"""P4 服务测试：参考 Notebook 解析/配对、检查草稿与发布前校验（规格 §4.2/§4.3/§7.5）。

真实夹具来自 ``backend/tests/fixtures/notebook_staged/``（QA 只读副本，规格 §8）：

- 学生版 Notebook：24 单元格（14 markdown + 10 code），含 ``答：`` 作答格与
  ``./iris.csv`` 旧相对路径；
- 参考版 Notebook：28 单元格，前 23 个保留稳定 8 位 cell id，拓展任务拆成 5 个新
  cell，首格含 PNG 图片附件；
- ``iris.csv``：150 行 × 5 列，用于数据摘要（列/行数），预期数值不在夹具内预置。

服务为纯计算层（不读写数据库、不调用 AI/容器）：本文件不需要 DB fixture。
"""
from __future__ import annotations

import copy
import csv
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.schemas.lab import LabAssessmentConfig
from app.schemas.lab_progression import (
    LabProgression,
    LabStageCheckRule,
    LabStageReference,
)
from app.services import lab_reference_service as refsvc

pytestmark = pytest.mark.no_auto_env_seed

BACKEND_DIR = Path(__file__).resolve().parents[2]
FIXTURES = BACKEND_DIR / "tests" / "fixtures" / "notebook_staged"
STUDENT_NOTEBOOK = FIXTURES / "实验二 数据降维与Kmeans聚类实践.ipynb"
REFERENCE_NOTEBOOK = FIXTURES / "实验二 数据降维与Kmeans聚类实践 - 代码参考.ipynb"
IRIS_CSV = FIXTURES / "iris.csv"
MANIFEST = FIXTURES / "manifest.json"


# ── 夹具与辅助 ─────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def notebooks() -> dict:
    # Match the bytes hashed in the fixture manifest even with core.autocrlf.
    student_bytes = STUDENT_NOTEBOOK.read_bytes().replace(b"\r\n", b"\n")
    reference_bytes = REFERENCE_NOTEBOOK.read_bytes().replace(b"\r\n", b"\n")
    with IRIS_CSV.open(encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    return {
        "manifest": json.loads(MANIFEST.read_text(encoding="utf-8")),
        "student": refsvc.parse_reference_notebook(
            student_bytes, filename=STUDENT_NOTEBOOK.name
        ),
        "reference": refsvc.parse_reference_notebook(
            reference_bytes, filename=REFERENCE_NOTEBOOK.name
        ),
        "raw_student": json.loads(student_bytes),
        "raw_reference": json.loads(reference_bytes),
        "iris_columns": [name.strip() for name in rows[0]],
        "iris_rows": len(rows) - 1,
    }


@pytest.fixture(scope="module")
def iris_summary(notebooks) -> dict:
    return {
        "columns": notebooks["iris_columns"],
        "data_rows": notebooks["iris_rows"],
        "dtypes": {"species": "int64"},
    }


def _cell_index(cells: list[dict], cell_id: str) -> int:
    for cell in cells:
        if cell["id"] == cell_id:
            return cell["index"]
    raise AssertionError(f"fixture 缺少单元格 {cell_id}")


def _stages_from_manifest(cells: list[dict], manifest: dict) -> list[dict]:
    """按 manifest 关键单元格推导连续区间，构造规格 §3.1 的关卡定义。"""
    stages = []
    for mapping in manifest["stage_mapping"]:
        indexes = [
            _cell_index(cells, cell_id)
            for cell_id in mapping["student_cell_ids"]
            if any(cell["id"] == cell_id for cell in cells)
        ]
        start, end = min(indexes), max(indexes)
        stages.append(
            {
                "id": mapping["id"],
                "title": mapping["title"],
                "cell_ids": [
                    cell["id"] for cell in cells if start <= cell["index"] <= end
                ],
                "required": mapping["required"],
                "check_ids": [],
                "report_cell_ids": [],
            }
        )
    return stages


def _converted_student_cells(cells: list[dict]) -> list[dict]:
    """教师把 ``答：`` 代码格转为可填写 Markdown 后的学生版单元格。"""
    converted = []
    for cell in cells:
        item = copy.deepcopy(cell)
        if item["id"] == "c069e1fd":
            item["type"] = "markdown"
            item["student_editable"] = True
            item.pop("answer_candidate", None)
        converted.append(item)
    return converted


def _first_executable_cell(cells: list[dict], stage: dict) -> str:
    by_id = {cell["id"]: cell for cell in cells}
    for cell_id in stage["cell_ids"]:
        cell = by_id.get(cell_id)
        if cell and cell["type"] == "code" and not cell.get("answer_candidate"):
            return cell_id
    raise AssertionError(f"关卡 {stage['id']} 没有可执行代码格")


@pytest.fixture(scope="module")
def authoring(notebooks, iris_summary) -> dict:
    stages = _stages_from_manifest(
        notebooks["student"]["cells"], notebooks["manifest"]
    )
    converted = _converted_student_cells(notebooks["student"]["cells"])
    drafts = refsvc.generate_stage_checks_draft(
        {"stages": stages},
        notebooks["reference"],
        notebooks["student"],
        iris_summary,
    )
    checks_by_stage: dict[str, list[dict]] = {}
    for stage in stages:
        stage_checks = [
            check for check in drafts["checks"] if check["stage_id"] == stage["id"]
        ]
        if not stage_checks:
            # 参考版没有对应单元格的关卡（拓展任务）由教师手工补一条检查
            stage_checks = [
                {
                    "id": f"manual-{stage['id']}",
                    "stage_id": stage["id"],
                    "cell_id": _first_executable_cell(converted, stage),
                    "kind": "plot",
                    "plot_kind": "image",
                    "message_pass": "图表已生成",
                    "message_fail": "未检测到要求的图表输出",
                }
            ]
        checks_by_stage[stage["id"]] = stage_checks
    stages_data = []
    for stage in stages:
        stage_data = {
            **stage,
            "check_ids": [check["id"] for check in checks_by_stage[stage["id"]]],
        }
        if stage["id"] == "stage-1":
            stages_data.append({**stage_data, "report_cell_ids": ["c069e1fd"]})
        else:
            stages_data.append(stage_data)
    checks = [
        check
        for stage in stages
        for check in checks_by_stage[stage["id"]]
    ]
    match = refsvc.match_reference_to_stages(
        notebooks["reference"], stages_data, notebooks["student"]
    )
    progression_data = {
        "stages": stages_data,
        "checks": checks,
        "reference": {
            key: match[key] for key in ("status", "cell_map", "candidates")
        },
        "bonus_criteria": [
            {
                "id": "bonus-k",
                "name": "K 值选择加分",
                "description": "比较惯性与轮廓系数的 K 值选择",
                "stage_id": "stage-5",
                "max_score": 5,
            }
        ],
    }
    return {
        "stages": stages,
        "checks": checks,
        "progression": LabProgression.model_validate(progression_data),
        "progression_data": progression_data,
        "reference": notebooks["reference"],
        "student": notebooks["student"],
        "converted_cells": converted,
        "drafts": drafts,
        "match": match,
    }


def _rubric_criteria() -> list[dict]:
    return [
        {
            "id": "analysis",
            "name": "分析回答",
            "description": "分析回答质量",
            "source": "ai",
            "max_score": 100,
            "levels": [
                {"id": "l0", "description": "未作答", "points": 0},
                {"id": "l1", "description": "完整回答", "points": 100},
            ],
        }
    ]


def _assessment_config(progression, **overrides) -> LabAssessmentConfig:
    data = {
        "task_type": "notebook",
        "progression": progression,
        "criteria": _rubric_criteria(),
    }
    data.update(overrides)
    return LabAssessmentConfig.model_validate(data)


def _assert_api_error(error: pytest.ExceptionInfo, code: str) -> None:
    assert isinstance(error.value, HTTPException), error.value
    assert error.value.detail["code"] == code, error.value.detail


# ── 1. 参考 Notebook 解析 ───────────────────────────────────────────────────


def test_parse_student_notebook_preserves_cell_ids_and_counts(notebooks):
    parsed = notebooks["student"]
    manifest = notebooks["manifest"]["notebooks"]["student"]
    assert parsed["cell_count"] == manifest["cell_count"] == 24
    assert [cell["id"] for cell in parsed["cells"]] == manifest["cell_ids"]
    assert parsed["code_cell_count"] == len(manifest["code_cell_ids"]) == 10
    assert parsed["markdown_cell_count"] == 24 - 10
    assert parsed["nbformat"] == 4 and parsed["nbformat_minor"] == 5
    expected_hash = next(
        item["sha256"]
        for item in notebooks["manifest"]["files"]
        if item["name"] == STUDENT_NOTEBOOK.name
    )
    assert parsed["sha256"] == expected_hash


def test_parse_reference_notebook_keeps_attachments_metadata_and_outputs(notebooks):
    parsed = notebooks["reference"]
    raw = notebooks["raw_reference"]
    manifest = notebooks["manifest"]["notebooks"]["reference"]
    assert parsed["cell_count"] == manifest["cell_count"] == 28
    assert [cell["id"] for cell in parsed["cells"]] == manifest["cell_ids"]
    # 图片附件原样保留（首格 markdown）
    first = parsed["cells"][0]
    raw_first = raw["cells"][0]
    assert first["attachments"] == raw_first["attachments"]
    assert list(first["attachments"]) == [
        "f3fd8e305e4cd42e8a22dfd09aa5a672_gAAAABJRU5ErkJggg==.png"
    ]
    assert "attachment:" in first["source"]
    # 参考代码输出保留给教师查看（§4.2）
    code_with_outputs = [
        cell
        for cell in parsed["cells"]
        if cell["type"] == "code" and cell.get("outputs")
    ]
    assert code_with_outputs, "参考版代码单元格应保留原始输出"
    for cell in code_with_outputs:
        assert "execution_count" in cell
    # 参考版比学生版多 5 个拓展任务单元格
    student_ids = {cell["id"] for cell in notebooks["student"]["cells"]}
    extra_ids = [cell["id"] for cell in parsed["cells"] if cell["id"] not in student_ids]
    assert len(extra_ids) == 5
    assert {"88f87058", "efa5bf8c", "c8f03f1c", "857df95f", "39233ca6"} == set(extra_ids)


def test_parse_flags_answer_cells_without_rewriting(notebooks):
    parsed = notebooks["student"]
    answer_cell = next(cell for cell in parsed["cells"] if cell["id"] == "c069e1fd")
    assert answer_cell["type"] == "code"
    assert answer_cell["source"].strip() == "答："
    assert answer_cell["answer_candidate"] is True
    assert refsvc.SUGGESTION_CONVERT_ANSWER_CELL in answer_cell["suggestions"]
    answer_warnings = [
        warning
        for warning in parsed["warnings"]
        if warning["code"] == refsvc.WARNING_ANSWER_CELL
    ]
    assert [warning["cell_id"] for warning in answer_warnings] == ["c069e1fd"]
    # 其它普通代码格不受影响
    normal = next(cell for cell in parsed["cells"] if cell["id"] == "d1776809")
    assert normal.get("answer_candidate") is not True


def test_parse_suggests_course_data_path(notebooks):
    parsed = notebooks["student"]
    cell = next(cell for cell in parsed["cells"] if cell["id"] == "d1776809")
    assert refsvc.SUGGESTION_USE_COURSE_PATH in cell["suggestions"]
    assert cell["data_path_suggestions"] == [
        {"original": "./iris.csv", "suggested": "/course/iris.csv"}
    ]
    warning = next(
        item
        for item in parsed["warnings"]
        if item["code"] == refsvc.WARNING_RELATIVE_DATA_PATH
    )
    assert warning["cell_id"] == "d1776809"
    assert "/course/iris.csv" in warning["message"]
    # 只提示，不改来源代码
    assert "./iris.csv" in cell["source"]


def test_export_round_trip_is_lossless(notebooks):
    original = notebooks["reference"]
    exported = refsvc.export_reference_notebook(original)
    reparsed = refsvc.parse_reference_notebook(exported)
    assert reparsed["nbformat"] == original["nbformat"]
    assert reparsed["nbformat_minor"] == original["nbformat_minor"]
    assert reparsed["metadata"] == original["metadata"]
    assert reparsed["cell_count"] == original["cell_count"]
    keys = (
        "id",
        "type",
        "source",
        "title",
        "attachments",
        "metadata",
        "outputs",
        "execution_count",
    )
    for before, after in zip(original["cells"], reparsed["cells"]):
        for key in keys:
            assert before.get(key) == after.get(key), (before["id"], key)
    # 往返不产生“缺 id/非法 id”告警
    assert {
        refsvc.WARNING_MISSING_CELL_ID,
        refsvc.WARNING_INVALID_CELL_ID,
    }.isdisjoint({warning["code"] for warning in reparsed["warnings"]})


def test_export_accepts_plain_cell_list(notebooks):
    exported = refsvc.export_reference_notebook(notebooks["student"]["cells"])
    reparsed = refsvc.parse_reference_notebook(exported)
    assert [cell["id"] for cell in reparsed["cells"]] == [
        cell["id"] for cell in notebooks["student"]["cells"]
    ]


@pytest.mark.parametrize(
    "payload,code",
    [
        (b"not json at all", "REFERENCE_NOTEBOOK_INVALID"),
        (b"[]", "REFERENCE_NOTEBOOK_INVALID"),
        (b'{"nbformat": 3, "cells": []}', "REFERENCE_NOTEBOOK_INVALID"),
        (b'{"nbformat": 4, "cells": "nope"}', "REFERENCE_NOTEBOOK_INVALID"),
        (
            b'{"nbformat": 4, "cells": [{"cell_type": "heading", "source": "## x"}]}',
            "REFERENCE_CELL_TYPE_UNSUPPORTED",
        ),
        (
            b'{"nbformat": 4, "cells": ['
            b'{"cell_type": "markdown", "id": "dup", "source": "a"},'
            b'{"cell_type": "markdown", "id": "dup", "source": "b"}]}',
            "REFERENCE_NOTEBOOK_DUPLICATE_CELL_ID",
        ),
    ],
)
def test_parse_rejects_invalid_notebooks(payload, code):
    with pytest.raises(HTTPException) as error:
        refsvc.parse_reference_notebook(payload)
    _assert_api_error(error, code)


def test_parse_rejects_non_bytes_and_oversized(notebooks, monkeypatch):
    with pytest.raises(HTTPException) as error:
        refsvc.parse_reference_notebook(json.dumps({"nbformat": 4, "cells": []}))
    _assert_api_error(error, "REFERENCE_NOTEBOOK_INVALID")
    monkeypatch.setattr(refsvc, "MAX_REFERENCE_NOTEBOOK_BYTES", 16)
    with pytest.raises(HTTPException) as error:
        refsvc.parse_reference_notebook(STUDENT_NOTEBOOK.read_bytes())
    _assert_api_error(error, "REFERENCE_NOTEBOOK_TOO_LARGE")


def test_parse_generates_stable_ids_when_missing_or_invalid():
    payload = json.dumps(
        {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {},
            "cells": [
                {"cell_type": "markdown", "source": "# 无 id"},
                {"cell_type": "code", "id": "非法 id 带空格", "source": "x = 1"},
            ],
        }
    ).encode()
    parsed = refsvc.parse_reference_notebook(payload)
    ids = [cell["id"] for cell in parsed["cells"]]
    assert all(ids)
    assert len(set(ids)) == 2
    assert ids[0].startswith("cell-")
    assert {warning["code"] for warning in parsed["warnings"]} >= {
        refsvc.WARNING_MISSING_CELL_ID,
        refsvc.WARNING_INVALID_CELL_ID,
    }


# ── 2. 参考 Notebook ↔ 关卡配对 ─────────────────────────────────────────────


def test_match_uses_stable_cell_ids_and_reports_candidates(notebooks, authoring):
    result = authoring["match"]
    assert result["status"] == "needs_review"
    assert result["stage_count"] == len(authoring["stages"])
    # 稳定 cell id 优先：学生版关卡单元格在参考版中的同 id 单元格全部自动配对
    for mapping in result["cell_map"]:
        stage = next(
            stage for stage in authoring["stages"] if stage["id"] == mapping["stage_id"]
        )
        reference_ids = {cell["id"] for cell in notebooks["reference"]["cells"]}
        assert mapping["reference_cell_ids"] == [
            cell_id for cell_id in stage["cell_ids"] if cell_id in reference_ids
        ]
    assert result["unmatched_cell_count"] == len(result["candidates"])
    reference_ids = {cell["id"] for cell in notebooks["reference"]["cells"]}
    mapped_ids = {
        cell_id
        for mapping in result["cell_map"]
        for cell_id in mapping["reference_cell_ids"]
    }
    assert {candidate["cell_id"] for candidate in result["candidates"]} == (
        reference_ids - mapped_ids
    )
    candidate_ids = {candidate["cell_id"] for candidate in result["candidates"]}
    assert {"88f87058", "efa5bf8c", "c8f03f1c", "857df95f", "39233ca6"} <= candidate_ids
    for candidate in result["candidates"]:
        assert candidate["title"] is not None
        assert 0 <= candidate["similarity"] <= 1
    warning_codes = {warning["code"] for warning in result["warnings"]}
    assert "UNMATCHED_REFERENCE_CELL" in warning_codes
    assert "STAGE_WITHOUT_REFERENCE_MAPPING" in warning_codes
    stage_five = next(
        warning
        for warning in result["warnings"]
        if warning["code"] == "STAGE_WITHOUT_REFERENCE_MAPPING"
    )
    assert stage_five["stage_id"] == "stage-5"
    # 人工配对建议带最相近学生单元格
    suggestions = [
        warning
        for warning in result["warnings"]
        if warning["code"] == "UNMATCHED_REFERENCE_CELL"
        and warning.get("suggested_student_cell_id")
    ]
    assert suggestions


def test_match_reports_matched_only_when_coverage_is_complete(notebooks):
    reference_ids = [cell["id"] for cell in notebooks["reference"]["cells"]]
    chunk = 6
    stages = [
        {
            "id": f"stage-{index + 1}",
            "cell_ids": reference_ids[index * chunk:(index + 1) * chunk],
            "required": True,
        }
        for index in range((len(reference_ids) + chunk - 1) // chunk)
    ]
    stages = [stage for stage in stages if stage["cell_ids"]]
    result = refsvc.match_reference_to_stages(
        notebooks["reference"], stages, notebooks["student"]
    )
    assert result["status"] == "matched"
    assert result["unmatched_cell_count"] == 0
    assert result["candidates"] == []
    assert result["matched_cell_count"] == len(reference_ids)


def test_match_accepts_labstage_models_and_schema_round_trips(notebooks, authoring):
    result = refsvc.match_reference_to_stages(
        notebooks["reference"],
        authoring["progression"].stages,
        notebooks["student"],
    )
    assert result["stage_count"] == len(authoring["progression"].stages)
    reference = LabStageReference.model_validate(
        {key: result[key] for key in ("status", "cell_map", "candidates")}
    )
    assert reference.status == "needs_review"
    assert len(reference.candidates) == len(result["candidates"])


def test_match_rejects_invalid_stage_input(notebooks):
    with pytest.raises(HTTPException) as error:
        refsvc.match_reference_to_stages(notebooks["reference"], [], notebooks["student"])
    _assert_api_error(error, "STAGE_CONFIGURATION_INVALID")
    with pytest.raises(HTTPException) as error:
        refsvc.match_reference_to_stages(
            notebooks["reference"],
            [{"id": "stage-1", "cell_ids": []}],
            notebooks["student"],
        )
    _assert_api_error(error, "STAGE_CONFIGURATION_INVALID")


# ── 3. 检查草稿生成 ────────────────────────────────────────────────────────


def test_generate_drafts_from_reference_code_is_conservative(
    notebooks, authoring, iris_summary
):
    drafts = authoring["drafts"]
    assert drafts["rule_count"] == len(drafts["checks"]) >= 8
    # 每条草稿都能被 LabStageCheckRule 校验
    validated = [LabStageCheckRule.model_validate(check) for check in drafts["checks"]]
    assert len({check.id for check in validated}) == len(validated)
    kinds = {check.kind for check in validated}
    assert kinds <= {"table", "shape", "array", "plot"}
    # 不猜测数值预期
    for check in validated:
        assert check.expected_value is None
        assert check.minimum is None and check.maximum is None
    checks_by_kind = {}
    for check in validated:
        checks_by_kind.setdefault(check.kind, []).append(check)
    table = checks_by_kind["table"][0]
    assert table.variable == "iris"
    assert table.table_columns == iris_summary["columns"]
    assert table.cell_id == "d1776809"
    shapes = {check.variable: check.shape for check in checks_by_kind["shape"]}
    assert shapes["X"] == [150, 4]
    assert shapes["X_pca"] == [150, 2]
    arrays = {check.variable: check for check in checks_by_kind["array"]}
    assert arrays["y_kmeans_pca"].array_kind == "labels"
    assert arrays["y_kmeans_pca"].expected_unique == 3
    assert arrays["y_kmeans_pca"].expected_length == 150
    assert arrays["y_kmeans"].expected_unique == 3
    plots = checks_by_kind["plot"]
    assert any("PCA of Iris Dataset" in check.expected_annotations for check in plots)
    # 规则绑定到产生观察值的代码格，且属于对应关卡
    stage_by_id = {stage["id"]: stage for stage in authoring["stages"]}
    for check in validated:
        assert check.cell_id in stage_by_id[check.stage_id]["cell_ids"]


def test_generate_drafts_marks_manual_items_and_stage_without_code(notebooks, authoring):
    drafts = authoring["drafts"]
    warning_codes = {warning["code"] for warning in drafts["warnings"]}
    assert "NUMERIC_EXPECTATION_REQUIRES_TEACHER" in warning_codes
    assert "STDOUT_CHECK_REQUIRES_TEACHER" in warning_codes
    stage_five = [
        warning
        for warning in drafts["warnings"]
        if warning.get("stage_id") == "stage-5"
    ]
    assert {warning["code"] for warning in stage_five} == {
        "STAGE_WITHOUT_REFERENCE_CODE"
    }
    assert not any(check["stage_id"] == "stage-5" for check in drafts["checks"])


def test_generate_drafts_without_data_summary_stays_structural(notebooks, authoring):
    drafts = refsvc.generate_stage_checks_draft(
        {"stages": authoring["stages"]},
        notebooks["reference"],
        notebooks["student"],
        None,
    )
    assert drafts["rule_count"] > 0
    for check in drafts["checks"]:
        LabStageCheckRule.model_validate(check)
        assert check["kind"] in {"array", "plot"}
        assert check.get("table_columns", []) == []
        assert check.get("shape", []) == []
        assert check.get("expected_length") is None
    warning_codes = {warning["code"] for warning in drafts["warnings"]}
    assert "TABLE_COLUMNS_UNKNOWN" in warning_codes


def test_generate_drafts_accepts_lab_progression_model(notebooks, authoring, iris_summary):
    drafts = refsvc.generate_stage_checks_draft(
        authoring["progression"],
        notebooks["reference"],
        notebooks["student"],
        iris_summary,
    )
    assert drafts["rule_count"] == len(drafts["checks"])
    assert {check["stage_id"] for check in drafts["checks"]} == {
        stage.id for stage in authoring["progression"].stages
    } - {"stage-5"}


@pytest.mark.parametrize(
    "progression",
    [
        {},
        {"stages": []},
        {"stages": [{"id": "stage-1", "cell_ids": []}]},
        {"stages": "not-a-list"},
    ],
)
def test_generate_drafts_rejects_invalid_stage_definitions(notebooks, progression):
    with pytest.raises(HTTPException) as error:
        refsvc.generate_stage_checks_draft(
            progression, notebooks["reference"], notebooks["student"], None
        )
    _assert_api_error(error, "STAGE_CONFIGURATION_INVALID")


# ── 4. 关卡映射校验 ────────────────────────────────────────────────────────


def test_validate_progression_accepts_converted_notebook(authoring):
    result = refsvc.validate_progression_against_notebook(
        authoring["progression"], authoring["converted_cells"]
    )
    assert result["valid"] is True
    assert result["errors"] == []
    assert result["checked_stage_count"] == len(authoring["stages"])
    assert result["checked_cell_count"] == len(authoring["converted_cells"])
    # 草稿规则绑定非触发代码格时给出提示（检查仍在关末触发块执行）
    assert {
        warning["code"] for warning in result["warnings"]
    } <= {refsvc.WARNING_CHECK_NOT_ON_TRIGGER, refsvc.WARNING_ANSWER_CELL_IN_STAGE}


def test_validate_accepts_progression_dict(authoring):
    result = refsvc.validate_progression_against_notebook(
        authoring["progression_data"], authoring["converted_cells"]
    )
    assert result["valid"] is True


def test_validate_warns_when_answer_cell_not_converted(authoring, notebooks):
    result = refsvc.validate_progression_against_notebook(
        authoring["progression"], notebooks["student"]["cells"]
    )
    # “答：……”仍是代码格：给出转换提示；报告格要求可填写 Markdown，因此同时阻断
    assert any(
        warning["code"] == refsvc.WARNING_ANSWER_CELL_IN_STAGE
        and warning["cell_id"] == "c069e1fd"
        for warning in result["warnings"]
    )
    assert any(
        error["code"] == refsvc.ERROR_REPORT_CELL_NOT_FILLABLE
        and error["cell_id"] == "c069e1fd"
        for error in result["errors"]
    )


def test_validate_reports_missing_and_hidden_cells(authoring, notebooks):
    progression_data = copy.deepcopy(authoring["progression_data"])
    progression_data["stages"][0]["cell_ids"].append("missing-cell")
    result = refsvc.validate_progression_against_notebook(
        progression_data, authoring["converted_cells"]
    )
    assert result["valid"] is False
    assert any(
        error["code"] == refsvc.ERROR_STAGE_CELL_NOT_FOUND
        and error["cell_id"] == "missing-cell"
        for error in result["errors"]
    )

    hidden_cells = copy.deepcopy(authoring["converted_cells"])
    hidden = next(cell for cell in hidden_cells if cell["id"] == "d1776809")
    hidden["source_hidden"] = True
    result = refsvc.validate_progression_against_notebook(
        authoring["progression"], hidden_cells
    )
    assert any(
        error["code"] == refsvc.ERROR_STAGE_CELL_HIDDEN for error in result["errors"]
    )


def test_validate_reports_report_cell_not_fillable(authoring):
    progression_data = copy.deepcopy(authoring["progression_data"])
    progression_data["stages"][0]["report_cell_ids"] = ["391df67e"]
    result = refsvc.validate_progression_against_notebook(
        progression_data, authoring["converted_cells"]
    )
    assert result["valid"] is False
    assert any(
        error["code"] == refsvc.ERROR_REPORT_CELL_NOT_FILLABLE
        and error["cell_id"] == "391df67e"
        for error in result["errors"]
    )


def test_validate_reports_stage_without_code_cell(authoring):
    progression_data = copy.deepcopy(authoring["progression_data"])
    progression_data["stages"][0].update(
        {"cell_ids": ["622424a5", "39d3dd4e"], "report_cell_ids": []}
    )
    result = refsvc.validate_progression_against_notebook(
        progression_data, authoring["converted_cells"]
    )
    assert any(
        error["code"] == refsvc.ERROR_STAGE_WITHOUT_CODE_CELL
        for error in result["errors"]
    )


def test_validate_reports_required_stage_without_required_check(authoring):
    progression_data = copy.deepcopy(authoring["progression_data"])
    for check in progression_data["checks"]:
        if check["stage_id"] == "stage-2":
            check["required"] = False
    result = refsvc.validate_progression_against_notebook(
        progression_data, authoring["converted_cells"]
    )
    assert any(
        error["code"] == refsvc.ERROR_STAGE_REQUIRED_CHECK_MISSING
        and error["stage_id"] == "stage-2"
        for error in result["errors"]
    )


def test_validate_reports_bonus_bound_to_required_stage(authoring):
    progression_data = copy.deepcopy(authoring["progression_data"])
    progression_data["bonus_criteria"][0]["stage_id"] = "stage-1"
    result = refsvc.validate_progression_against_notebook(
        progression_data, authoring["converted_cells"]
    )
    assert any(
        error["code"] == refsvc.ERROR_BONUS_STAGE_BOUND_REQUIRED
        and error["stage_id"] == "stage-1"
        for error in result["errors"]
    )


def test_validate_reports_unknown_check_stage_and_duplicate_cell_owner(authoring):
    progression_data = copy.deepcopy(authoring["progression_data"])
    progression_data["checks"].append(
        {
            "id": "orphan-check",
            "stage_id": "stage-unknown",
            "cell_id": "391df67e",
            "kind": "plot",
            "plot_kind": "image",
        }
    )
    result = refsvc.validate_progression_against_notebook(
        progression_data, authoring["converted_cells"]
    )
    assert any(
        error["code"] == refsvc.ERROR_CHECK_STAGE_UNKNOWN
        for error in result["errors"]
    )

    duplicated = copy.deepcopy(authoring["progression_data"])
    duplicated["stages"][1]["cell_ids"].append(duplicated["stages"][0]["cell_ids"][0])
    result = refsvc.validate_progression_against_notebook(
        duplicated, authoring["converted_cells"]
    )
    assert any(
        error["code"] == refsvc.ERROR_CELL_IN_MULTIPLE_STAGES
        for error in result["errors"]
    )


def test_validate_reports_missing_and_malformed_progression(authoring):
    result = refsvc.validate_progression_against_notebook(None, authoring["converted_cells"])
    assert result["valid"] is False
    assert [error["code"] for error in result["errors"]] == [
        refsvc.ERROR_PROGRESSION_MISSING
    ]

    result = refsvc.validate_progression_against_notebook(
        {"stages": [{"id": "stage-1"}]}, authoring["converted_cells"]
    )
    assert any(
        error["code"] == refsvc.ERROR_PROGRESSION_INVALID
        for error in result["errors"]
    )


# ── 5. 发布前离线校验（§7.5-1/2/3/7） ────────────────────────────────────


def test_publish_readiness_passes_with_ready_dataset(authoring):
    config = _assessment_config(authoring["progression"])
    result = refsvc.validate_publish_readiness(
        config, authoring["converted_cells"], {"status": "ready"}
    )
    assert result["valid"] is True
    assert result["blockers"] == []
    assert result["checked_items"] == [1, 2, 3, 7]
    assert [item["item"] for item in result["manual_required"]] == [4, 5, 6, 8, 9]
    assert result["not_applicable_items"] == []


def test_publish_readiness_blocks_mapping_errors(authoring):
    config = _assessment_config(authoring["progression"])
    cells = [
        cell for cell in authoring["converted_cells"] if cell["id"] != "391df67e"
    ]
    result = refsvc.validate_publish_readiness(cells=cells, assessment_config=config)
    assert result["valid"] is False
    codes = {blocker["code"] for blocker in result["blockers"]}
    assert refsvc.ERROR_STAGE_CELL_NOT_FOUND in codes
    assert any(blocker["item"] == 1 for blocker in result["blockers"])


def test_publish_readiness_blocks_required_check_targets(authoring):
    config = _assessment_config(authoring["progression"])
    cells = [
        cell for cell in authoring["converted_cells"] if cell["id"] != "1162be0e"
    ]
    result = refsvc.validate_publish_readiness(config, cells, dataset_status=True)
    codes = {blocker["code"] for blocker in result["blockers"]}
    assert refsvc.ERROR_STAGE_CELL_NOT_FOUND in codes
    assert refsvc.ERROR_CHECK_CELL_NOT_FOUND in codes
    assert any(blocker["item"] == 2 for blocker in result["blockers"])


def test_publish_readiness_blocks_dataset_not_ready(authoring):
    config = _assessment_config(authoring["progression"])
    result = refsvc.validate_publish_readiness(
        config, authoring["converted_cells"], {"status": "validating"}
    )
    blocker = next(
        blocker
        for blocker in result["blockers"]
        if blocker["code"] == refsvc.BLOCKER_DATASET_NOT_READY
    )
    assert blocker["item"] == 3
    assert "validating" in blocker["message"]


def test_publish_readiness_marks_dataset_manual_or_not_applicable(authoring):
    config = _assessment_config(authoring["progression"], dataset_id=7)
    result = refsvc.validate_publish_readiness(config, authoring["converted_cells"])
    assert any(
        item["item"] == 3 and item["code"] == refsvc.MANUAL_DATASET_VERIFICATION
        for item in result["manual_required"]
    )
    assert 3 not in result["checked_items"]

    legacy = _assessment_config(authoring["progression"])
    result = refsvc.validate_publish_readiness(legacy, authoring["converted_cells"])
    assert 3 in result["not_applicable_items"]


def test_publish_readiness_blocks_missing_rubric(authoring):
    config = _assessment_config(authoring["progression"], criteria=[])
    result = refsvc.validate_publish_readiness(
        config, authoring["converted_cells"], {"ready": True}
    )
    blocker = next(
        blocker
        for blocker in result["blockers"]
        if blocker["code"] == refsvc.BLOCKER_RUBRIC_REQUIRED
    )
    assert blocker["item"] == 7


def test_publish_readiness_reports_invalid_configuration():
    result = refsvc.validate_publish_readiness(
        {"task_type": "tabular_classification", "progression": {"stages": []}, "metric": "rmse"},
        [],
        None,
    )
    assert result["valid"] is False
    blocker = next(
        blocker
        for blocker in result["blockers"]
        if blocker["code"] == refsvc.BLOCKER_CONFIGURATION_INVALID
    )
    assert blocker["item"] is None
    assert len(result["manual_required"]) == len(refsvc.MANUAL_PUBLISH_ITEMS)


def test_publish_readiness_legacy_notebook_without_progression(authoring):
    config = _assessment_config(None)
    result = refsvc.validate_publish_readiness(
        config, authoring["converted_cells"], {"status": "ready"}
    )
    assert result["valid"] is True
    assert result["blockers"] == []
    assert result["checked_items"] == [3, 7]
    assert {1, 2} <= set(result["not_applicable_items"])
