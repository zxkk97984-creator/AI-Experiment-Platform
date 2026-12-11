"""Notebook raw teaching-dataset API (upload/validate/preview/download).

Only ``task_type='notebook'`` datasets are handled here; model-evaluation
datasets keep their existing split-based endpoints.  The router is registered
by ``app.api.__init__`` and shares the same error envelope as the existing lab
API.  Teaching data is teacher-owned; learners may only download files of a
dataset that is bound to a published assessment they currently have access to.

Response contract (frontend ``NotebookDatasetPanel`` / ``labProgressionAPI``):
- ``GET  /labs/notebook-datasets`` → ``{items:[dataset...], total, page, page_size}``
  where each item adds ``file_count``/``total_bytes``.
- ``POST /labs/notebook-datasets`` (multipart ``file``, ``name``, ``task_type``)
  → the dataset projection plus ``validation_run_id``; always contains
  ``id``/``status``.
- ``GET  /labs/notebook-datasets/{id}`` → dataset projection plus
  ``files:[{id,path,size_bytes,kind,sha256}]``, ``checksum``, ``error`` and
  read-example/path-hint extras.
- ``POST /labs/notebook-datasets/{id}/preview`` (JSON ``{file_id,row_limit}``)
  → ``{columns, rows, total_rows, truncated, ...format extras}``; ``total_rows``
  is ``None`` when the preview was bounded and the exact row count is unknown.
- ``GET  /labs/notebook-datasets/{id}/files/{file_id}`` → binary download.
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_current_user, get_db, require_roles
from app.errors import api_error
from app.models import ExperimentRecord, LabAssessment, LabDatasetVersion, LabRecord, User
from app.services import lab_assessment_service as authoring
from app.services import lab_data_service as data
from app.services.lab_archive import LabDataError
from app.storage import StorageArea, StorageLimitExceeded, StorageService

from .labs import require_enabled

router = APIRouter(prefix="/labs/notebook-datasets", tags=["lab-notebook-datasets"],
                   dependencies=[Depends(require_enabled)])


class NotebookDatasetPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: int = Field(gt=0)
    row_limit: int = Field(default=20, ge=1, le=100)


def _managed_notebook_dataset(db: Session, ident: int, user: User) -> LabDatasetVersion:
    row = db.get(LabDatasetVersion, ident)
    if (row is None or row.task_type != "notebook"
            or (user.role != "admin" and row.owner_id != user.id)):
        raise api_error(404, "LAB_DATASET_NOT_FOUND", "Notebook 数据集不存在")
    return row


def _file_projection(file: dict) -> dict:
    suffix = Path(file["path"]).suffix.lower()
    return {"id": file["id"], "path": file["path"], "size_bytes": file["size_bytes"],
            "kind": suffix.lstrip(".") or "file", "sha256": file["sha256"]}


def _student_dataset_access(db: Session, dataset: LabDatasetVersion, user: User) -> bool:
    """A student may read public data only through a bound, authorized record."""
    record_ids = db.scalars(select(ExperimentRecord.id)
        .join(LabRecord, LabRecord.record_id == ExperimentRecord.id)
        .join(LabAssessment, LabAssessment.id == LabRecord.assessment_id)
        .where(ExperimentRecord.student_id == user.id,
               LabAssessment.config["dataset_id"].as_integer() == dataset.id)).all()
    for record_id in record_ids:
        try:
            authoring.require_record(db, record_id, user)
        except HTTPException:
            continue
        return True
    return False


def _download_allowed(db: Session, dataset: LabDatasetVersion, user: User) -> bool:
    if user.role == "admin":
        return True
    if user.role == "teacher":
        return dataset.owner_id == user.id
    if user.role == "student":
        return dataset.status == "ready" and _student_dataset_access(db, dataset, user)
    return False


@router.post("", status_code=202)
def upload_notebook_dataset(file: UploadFile = File(), name: str = Form(""),
                            task_type: str = Form("notebook"), config_json: str = Form("{}"),
                            db: Session = Depends(get_db),
                            user: User = Depends(require_roles("teacher", "admin")),
                            settings: Settings = Depends(get_settings)):
    """Upload one raw teaching file or a ZIP preserving names and directories."""
    try:
        if task_type != "notebook":
            raise ValueError("此接口只接受 Notebook 原始教学数据")
        config = json.loads(config_json or "{}")
        if not isinstance(config, dict):
            raise ValueError("数据集配置必须是对象")
        if any(str(key).startswith("_") for key in config):
            raise ValueError("数据集配置包含保留字段")
        dataset_name = (name or Path(file.filename or "").stem).strip()
        row = data.register_dataset_upload(db, user.id, dataset_name, "notebook", config,
                                           file.filename or "", file.file, settings)
    except (ValueError, data.LabDataError) as exc:
        raise api_error(422, "LAB_INVALID_DATASET", str(exc)) from exc
    except StorageLimitExceeded as exc:
        raise api_error(422, "LAB_INVALID_DATASET", "上传文件超过单次上传限制（默认 500 MiB）") from exc
    run = authoring.create_run(db, owner_id=user.id, kind="dataset_validate", dataset_id=row.id)
    db.commit()
    db.refresh(row)
    return {**data.dataset_projection(row, teacher=True), "validation_run_id": run.id}


@router.get("")
def list_notebook_datasets(page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=100),
                           db: Session = Depends(get_db),
                           user: User = Depends(require_roles("teacher", "admin"))):
    query = select(LabDatasetVersion).where(LabDatasetVersion.task_type == "notebook")
    if user.role != "admin":
        query = query.where(LabDatasetVersion.owner_id == user.id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(LabDatasetVersion.id.desc())
                      .offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for row in rows:
        summary = row.summary if isinstance(row.summary, dict) else {}
        items.append({**data.dataset_projection(row, teacher=True),
                      "file_count": int(summary.get("file_count", 0)),
                      "total_bytes": int(summary.get("total_bytes", 0))})
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/{ident}")
def get_notebook_dataset(ident: int, page: int = Query(1, ge=1),
                         page_size: int = Query(1000, ge=1, le=5000),
                         db: Session = Depends(get_db),
                         user: User = Depends(require_roles("teacher", "admin"))):
    """Detail plus ready-file manifest, read snippets and path hints."""
    row = _managed_notebook_dataset(db, ident, user)
    summary = row.summary if isinstance(row.summary, dict) else {}
    result = {**data.dataset_projection(row, teacher=True),
              "checksum": row.sha256, "error": row.error,
              "file_count": int(summary.get("file_count", 0)),
              "total_bytes": int(summary.get("total_bytes", 0)),
              "read_path": "/course", "workspace_path": "/work"}
    if row.status != "ready":
        # A failed/queued upload still returns 200 so the teacher can see the
        # validation error and re-upload; there is no ready manifest yet.
        result.update(files=[], files_truncated=False, manifest=None, read_examples=[])
        return result
    try:
        manifest = data.notebook_manifest(db, ident, page=page, page_size=page_size)
    except LabDataError as exc:
        raise api_error(409, "LAB_DATASET_NOT_READY", str(exc)) from exc
    files = [_file_projection(item) for item in manifest["items"]]
    paths = [item["path"] for item in files]
    result.update(files=files, files_truncated=manifest["has_more"], manifest=manifest,
                  read_examples=data.notebook_read_examples(paths),
                  path_suggestions=data.notebook_path_suggestions(paths))
    return result


@router.get("/{ident}/files/{file_id}")
def download_notebook_file(ident: int, file_id: int, db: Session = Depends(get_db),
                           user: User = Depends(get_current_user),
                           settings: Settings = Depends(get_settings)):
    """Authorized download of one public notebook data file."""
    dataset = db.get(LabDatasetVersion, ident)
    if dataset is None or dataset.task_type != "notebook":
        raise api_error(404, "LAB_DATASET_NOT_FOUND", "Notebook 数据集不存在")
    if not _download_allowed(db, dataset, user):
        raise api_error(403, "FORBIDDEN", "无权下载此数据文件")
    try:
        _, file, obj = data.dataset_file_for_download(db, ident, file_id)
    except LabDataError as exc:
        raise api_error(404, "LAB_DATA_FILE_NOT_FOUND", str(exc)) from exc
    stream = StorageService.from_settings(settings).open_read(StorageArea.DATASETS, obj.object_key)

    def chunks():
        try:
            while block := stream.read(1024 * 1024):
                yield block
        finally:
            stream.close()

    from urllib.parse import quote
    return StreamingResponse(chunks(), media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(file.path.rsplit("/", 1)[-1]),
        "Content-Length": str(obj.size_bytes), "X-Content-Type-Options": "nosniff"})


@router.post("/{ident}/preview")
def preview_notebook_file(ident: int, payload: NotebookDatasetPreviewRequest,
                          db: Session = Depends(get_db),
                          user: User = Depends(require_roles("teacher", "admin")),
                          settings: Settings = Depends(get_settings)):
    """Bounded preview (no execution, no pixel decode, no pickle loading)."""
    _managed_notebook_dataset(db, ident, user)
    try:
        return data.preview_dataset_file(db, ident, payload.file_id, settings,
                                         rows=payload.row_limit)
    except LabDataError as exc:
        raise api_error(422, "LAB_DATASET_PREVIEW_FAILED", str(exc)) from exc
