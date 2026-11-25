"""Staged-learning progression API (teacher config + student progress).

端点（规格 §6.3）：

- ``GET  /labs/records/{id}/progression``                   公开进度读模型
- ``GET  /labs/records/{id}/stages/{stage_id}/attempts``    尝试历史（分页）
- ``POST /labs/records/{id}/stages/{stage_id}/checks``      使用有效证据重试检查
- ``POST /labs/records/{id}/stages/{stage_id}/decisions``   教师确认/撤销
- ``POST /labs/records/{id}/recoveries``                    创建前置状态恢复
- ``POST /labs/records/{id}/recoveries/{rid}/cancel``       取消恢复批次
- ``POST /labs/entries/{kind}/{id}/assessment/reference-notebook``   参考 Notebook 配对
- ``POST /labs/entries/{kind}/{id}/assessment/generate-stage-checks`` 检查规则草稿

错误包络与错误码严格按规格 §6.4；学生投影不包含任何私有判据。
"""
from __future__ import annotations

import copy
import json
from typing import Literal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_current_user, get_db, require_roles
from app.errors import api_error
from app.models import ExperimentRecord, NotebookTemplateVersion, User
from app.schemas.lab import LabAssessmentConfig
from app.schemas.lab_progression import LabProgression
from app.schemas.lab_stage_requests import (
    GenerateStageChecksRequest,
    RecoveryCancelRequest,
    RecoveryCreateRequest,
    StageCheckRetryRequest,
    StageDecisionRequest,
)
from app.services import lab_assessment_service as authoring
from app.services import lab_progression_service as progression
from app.services import lab_recovery_service as recoveries
from app.services import lab_reference_service as reference_service
from app.services import lab_stage_check_service as stage_checks

router = APIRouter(prefix="/labs", tags=["lab-progression"])

MAX_REFERENCE_NOTEBOOK_BYTES = 20 * 1024 * 1024


def _require_record(db: Session, record_id: int, user: User, *, write: bool = False):
    return authoring.require_record(db, record_id, user, write=write)


def _normalize_reference_cells(notebook: dict) -> list[dict]:
    """把上传的 ipynb 单元格规格化为平台稳定结构（保留原始 cell id 与图片输出）。"""
    if not isinstance(notebook, dict) or not isinstance(notebook.get("cells"), list):
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "参考 Notebook 结构无效")
    cells: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(notebook["cells"][:500]):
        if not isinstance(raw, dict):
            continue
        kind = raw.get("cell_type") or raw.get("type") or "code"
        if kind not in ("code", "markdown", "raw"):
            continue
        source = raw.get("source", "")
        if isinstance(source, list):
            source = "".join(str(part) for part in source)
        if not isinstance(source, str):
            source = str(source)
        if len(source) > 50000:
            raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                            f"参考 Notebook 第 {index + 1} 个单元格内容过长")
        cell_id = raw.get("id") or raw.get("cell_id") or f"reference-{index}"
        if not isinstance(cell_id, str) or not cell_id or cell_id in seen:
            raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                            "参考 Notebook 存在缺失或重复的单元格 ID")
        seen.add(cell_id)
        cell = {"id": cell_id, "type": kind, "source": source}
        student_editable = raw.get("student_editable")
        if isinstance(student_editable, bool):
            cell["student_editable"] = student_editable
        if raw.get("outputs"):
            cell["outputs"] = copy.deepcopy(raw["outputs"])[:200]
        cells.append(cell)
    if not cells:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "参考 Notebook 没有可用单元格")
    return cells


def _load_draft(db: Session, kind: str, ident: int, user: User):
    authoring.managed_entry(db, kind, ident, user)
    draft, _published = authoring.get_assessments(db, kind, ident)
    if draft is None:
        raise api_error(404, "LAB_DRAFT_NOT_FOUND", "请先保存实验配置")
    return draft


def _progression_from_draft(draft) -> LabProgression:
    raw = (draft.config or {}).get("progression")
    if not raw:
        raise api_error(409, "LAB_NOT_ENABLED", "请先在评测配置中启用分关学习")
    try:
        return LabProgression.model_validate(raw)
    except Exception as exc:  # noqa: BLE001
        raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                        "分关配置无效，请先修复关卡与检查规则") from exc


# ── 学生进度 ───────────────────────────────────────────────────────────────


@router.get("/records/{record_id}/progression")
def get_progression(
    record_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """公开关卡、进度、操作权限、活动任务与公开数据（不含私有判据）。"""
    record = _require_record(db, record_id, current_user)
    return progression.progression_read(db, record)


@router.get("/records/{record_id}/stages/{stage_id}/attempts")
def list_stage_attempts(
    record_id: int,
    stage_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """分页读取本关尝试历史（新→旧；学生可见筛选后的消息）。"""
    record = _require_record(db, record_id, current_user)
    return progression.attempts_read(db, record, stage_id,
                                     page=page, page_size=page_size)


@router.post("/records/{record_id}/stages/{stage_id}/checks", status_code=202)
def retry_stage_check(
    record_id: int,
    stage_id: str,
    payload: StageCheckRetryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
    settings: Settings = Depends(get_settings),
):
    """使用当前有效运行证据重试本关检查（幂等；旧证据 → 409 STAGE_EVIDENCE_STALE）。"""
    record = _require_record(db, record_id, current_user, write=True)
    result = stage_checks.retry_stage_check(db, record, current_user, stage_id, payload)
    db.commit()
    return result


# ── 教师人工放行 / 撤销 ────────────────────────────────────────────────────


@router.post("/records/{record_id}/stages/{stage_id}/decisions")
def stage_decision(
    record_id: int,
    stage_id: str,
    payload: StageDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """教师确认或撤销确认某关：必须填写原因、记录输入摘要并追加独立审计行。"""
    record = _require_record(db, record_id, current_user)
    result = stage_checks.teacher_decision(db, record, current_user, stage_id, payload)
    return result


# ── 前置状态恢复 ───────────────────────────────────────────────────────────


@router.post("/records/{record_id}/recoveries")
def create_recovery(
    record_id: int,
    payload: RecoveryCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
    settings: Settings = Depends(get_settings),
):
    """创建前置状态恢复批次：逐格重跑已保存代码，页面刷新后可接续。"""
    record = _require_record(db, record_id, current_user, write=True)
    return recoveries.create_recovery(db, record, current_user, payload, settings)


@router.post("/records/{record_id}/recoveries/{recovery_id}/cancel")
def cancel_recovery(
    record_id: int,
    recovery_id: int,
    payload: RecoveryCancelRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
    settings: Settings = Depends(get_settings),
):
    """取消恢复批次：排队任务原子结束，运行中先请求中断。"""
    record = _require_record(db, record_id, current_user, write=True)
    if payload is not None:
        expected_record = payload.expected_record_revision
        if expected_record is not None and expected_record != record.record_revision:
            raise api_error(409, "RECORD_REVISION_CONFLICT",
                            "作答已在其他页面更新，请刷新页面后重试")
        expected_progression = payload.expected_progression_revision
        if (expected_progression is not None
                and expected_progression != int(getattr(record, "progression_revision", 0) or 0)):
            raise api_error(409, "PROGRESSION_REVISION_CONFLICT",
                            "关卡进度已在其他页面更新，请刷新页面后重试")
    return recoveries.cancel_recovery(db, record, current_user, recovery_id, settings)


# ── 教师备课：参考 Notebook 配对 / 检查规则草稿 ────────────────────────────


@router.post("/entries/{kind}/{ident}/assessment/reference-notebook")
async def import_reference_notebook(
    kind: Literal["lesson", "module"],
    ident: int,
    file: UploadFile = File(),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
):
    """导入整份参考 Notebook：按稳定 cell_id 自动配对，未匹配项返回候选（§4.2）。

    解析/配对使用 ``lab_reference_service``（architect P4 契约），本端点只负责
    权限、事务与草稿落盘；教师确认前不写入正式检查规则。
    """
    draft = _load_draft(db, kind, ident, current_user)
    raw_bytes = await file.read(MAX_REFERENCE_NOTEBOOK_BYTES + 1)
    if len(raw_bytes) > MAX_REFERENCE_NOTEBOOK_BYTES:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID", "参考 Notebook 超过 20 MiB")
    parsed = reference_service.parse_reference_notebook(
        raw_bytes, filename=file.filename or "")
    progression_config = _progression_from_draft(draft)
    version = (db.get(NotebookTemplateVersion, draft.template_version_id)
               if draft.template_version_id else None)
    student_cells = copy.deepcopy(version.cells or []) if version else []
    try:
        matched = reference_service.match_reference_to_stages(
            parsed["cells"], progression_config.stages, student_cells)
    except Exception as exc:  # noqa: BLE001
        raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                        f"参考 Notebook 与关卡配置不兼容：{exc}") from exc
    config = copy.deepcopy(draft.config)
    config["reference_cells"] = parsed["cells"]
    config["progression"] = {
        **(config.get("progression") or {}),
        "reference": {
            "status": matched["status"],
            "cell_map": matched["cell_map"],
            "candidates": matched["candidates"],
        },
    }
    try:
        validated = LabAssessmentConfig.model_validate(config)
    except Exception as exc:  # noqa: BLE001
        raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                        f"参考 Notebook 与关卡配置不兼容：{exc}") from exc
    old_hash = draft.config_hash
    draft.config = validated.model_dump()
    draft.config_hash = authoring.digest({
        "config": draft.config, "template_version_id": draft.template_version_id})
    if draft.config_hash != old_hash:
        draft.validated_hash = None
        draft.validation_run_id = None
    db.commit()
    return {
        "saved": True,
        "cell_count": parsed["cell_count"],
        "code_cell_count": parsed["code_cell_count"],
        "warnings": parsed["warnings"],
        "matched_stage_count": sum(
            1 for mapping in matched["cell_map"] if mapping["reference_cell_ids"]),
        "matched_cell_count": matched["matched_cell_count"],
        "unmatched_cell_count": matched["unmatched_cell_count"],
        "reference": matched,
    }


@router.post("/entries/{kind}/{ident}/assessment/generate-stage-checks")
def generate_stage_checks(
    kind: Literal["lesson", "module"],
    ident: int,
    payload: GenerateStageChecksRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("teacher", "admin")),
    settings: Settings = Depends(get_settings),
):
    """生成待教师确认的检查规则草稿。

    首期实现为明确的禁用语义：AI 未启用时返回 503 ``AI_NOT_READY``，
    手工配置与程序检查不受影响（规格 §4.4）。草稿由教师手工编写或后续 AI 版本生成。
    """
    draft = _load_draft(db, kind, ident, current_user)
    if not getattr(settings, "ai_ready", False):
        raise api_error(503, "AI_NOT_READY",
                        "尚未启用 AI 服务，无法生成检查规则草稿；请手工配置检查规则")
    progression_config = _progression_from_draft(draft)
    reference_cells = list((draft.config or {}).get("reference_cells") or [])
    if not reference_cells:
        raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                        "请先导入参考 Notebook 再生成检查规则草稿")
    version = (db.get(NotebookTemplateVersion, draft.template_version_id)
               if draft.template_version_id else None)
    student_cells = copy.deepcopy(version.cells or []) if version else []
    data_summary = None
    dataset_id = (draft.config or {}).get("dataset_id")
    if dataset_id:
        from app.models import LabDatasetVersion

        dataset = db.get(LabDatasetVersion, dataset_id)
        data_summary = (dataset.summary if dataset is not None else None)
    try:
        draft_rules = reference_service.generate_stage_checks_draft(
            progression_config, reference_cells, student_cells, data_summary)
    except Exception as exc:  # noqa: BLE001
        raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                        f"检查草稿生成失败：{exc}") from exc
    return {
        **draft_rules,
        "saved": False,
        "requires_teacher_confirmation": True,
        # 首期使用静态结构推断，不调用 AI（AI 启用时也需教师确认后落盘）
        "ai_used": False,
    }
