from __future__ import annotations

import json
import logging
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import Response
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.dependencies import get_db, require_roles
from app.errors import api_error
from app.models import User
from app.schemas.studio import (
    StudioDraftUpdate,
    StudioImportCreate,
    StudioImportExisting,
    StudioPreviewRunRequest,
    StudioPreviewRunResponse,
    StudioTemplateBindRequest,
    StudioTemplateCreate,
    StudioTemplateMetadataUpdate,
    StudioTemplateRead,
    StudioVersionRead,
)
from app.services.kernel_manager import KernelManager, get_kernel_manager
from app.services import studio_service
from app.storage import StorageError, StorageNotFound


router = APIRouter(prefix="/studio", tags=["studio"])
studio_user = require_roles("admin", "teacher")
logger = logging.getLogger(__name__)


def _stop_preview(db: Session, session_id: int) -> None:
    manager = get_kernel_manager()
    if isinstance(manager, KernelManager):
        manager.destroy(session_id, resource_factory=sessionmaker(bind=db.get_bind()))
    else:
        manager.destroy(session_id)


def _invalidate_preview(db: Session, template_id: int, user_id: int) -> None:
    session_id = studio_service.preview_session_key(template_id, user_id)
    try:
        _stop_preview(db, session_id)
    except RuntimeError:
        # The draft is already committed. The next preview requires the new workspace.
        logger.warning("草稿预览内核暂未停止，session_id=%s", session_id, exc_info=True)


def _import_create_form(
    name: Annotated[str, Form()],
    description: Annotated[str | None, Form()] = None,
    lesson_id: Annotated[int | None, Form()] = None,
    module_id: Annotated[int | None, Form()] = None,
    environment_version_id: Annotated[int | None, Form()] = None,
    import_policy_mode: Annotated[str | None, Form()] = None,
    allowed_imports_json: Annotated[str | None, Form()] = None,
) -> StudioImportCreate:
    """导入创建表单——环境字段可选；allowed_imports 以 JSON 数组字符串传输。"""
    allowed_imports: list[str] = []
    if allowed_imports_json:
        try:
            parsed = json.loads(allowed_imports_json)
        except ValueError:
            raise api_error(422, "IMPORT_INVALID_ALLOWED_IMPORTS", "allowed_imports 必须是 JSON 数组")
        if not isinstance(parsed, list) or not all(isinstance(x, str) for x in parsed):
            raise api_error(422, "IMPORT_INVALID_ALLOWED_IMPORTS", "allowed_imports 必须是字符串数组")
        allowed_imports = parsed
    return StudioImportCreate(
        name=name,
        description=description,
        lesson_id=lesson_id,
        module_id=module_id,
        environment_version_id=environment_version_id,
        import_policy_mode=import_policy_mode or "unrestricted",
        allowed_imports=allowed_imports,
    )


def _import_existing_form(
    draft_revision: Annotated[int, Form()],
) -> StudioImportExisting:
    return StudioImportExisting(draft_revision=draft_revision)


@router.get("/templates", response_model=list[StudioTemplateRead])
def get_templates(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    return studio_service.list_templates(db, current_user, settings)


@router.post(
    "/templates",
    response_model=StudioTemplateRead,
    status_code=status.HTTP_201_CREATED,
)
def post_template(
    payload: StudioTemplateCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.create_template(db, payload, current_user, settings)
    return studio_service.template_read(db, template, settings)


# This static route is intentionally registered before /templates/{id}.
@router.post(
    "/templates/import",
    response_model=StudioTemplateRead,
    status_code=status.HTTP_201_CREATED,
)
def import_new_template(
    file: Annotated[UploadFile, File()],
    payload: StudioImportCreate = Depends(_import_create_form),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    data = file.file.read(studio_service.MAX_IMPORT_BYTES + 1)
    imported = studio_service.parse_import(file.filename or "", data)
    template = studio_service.create_imported_template(
        db,
        settings,
        current_user,
        name=payload.name,
        description=payload.description,
        lesson_id=payload.lesson_id,
        module_id=payload.module_id,
        environment_version_id=payload.environment_version_id,
        import_policy_mode=payload.import_policy_mode,
        allowed_imports=payload.allowed_imports,
        imported=imported,
    )
    return studio_service.template_read(db, template, settings)


@router.get("/templates/{template_id}", response_model=StudioTemplateRead)
def get_template(
    template_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    return studio_service.template_read(db, template, settings)


@router.patch("/templates/{template_id}", response_model=StudioTemplateRead)
def patch_template(
    template_id: int,
    payload: StudioTemplateMetadataUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    template = studio_service.update_metadata(db, template, payload)
    return studio_service.template_read(db, template, settings)


@router.post("/templates/{template_id}/bind", response_model=StudioTemplateRead)
def bind_template(
    template_id: int,
    payload: StudioTemplateBindRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    template = studio_service.bind_template(db, template, payload, current_user)
    return studio_service.template_read(db, template, settings)


@router.put("/templates/{template_id}/draft", response_model=StudioTemplateRead)
def put_draft(
    template_id: int,
    payload: StudioDraftUpdate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    template = studio_service.save_draft(db, template, payload, settings)
    _invalidate_preview(db, template.id, current_user.id)
    return studio_service.template_read(db, template, settings)


@router.post(
    "/templates/{template_id}/import",
    response_model=StudioTemplateRead,
)
def import_existing_template(
    template_id: int,
    file: Annotated[UploadFile, File()],
    payload: StudioImportExisting = Depends(_import_existing_form),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    data = file.file.read(studio_service.MAX_IMPORT_BYTES + 1)
    imported = studio_service.parse_import(file.filename or "", data)
    template = studio_service.import_into_template(
        db,
        settings,
        template,
        expected_revision=payload.draft_revision,
        imported=imported,
    )
    _invalidate_preview(db, template.id, current_user.id)
    return studio_service.template_read(db, template, settings)


@router.post(
    "/templates/{template_id}/publish",
    response_model=StudioVersionRead,
    status_code=status.HTTP_201_CREATED,
)
def publish_template(
    template_id: int,
    manual_base: int | None = None,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    version = studio_service.publish_template(
        db, settings, template_id, current_user, manual_base=manual_base
    )
    return studio_service.version_read(db, settings, version)


@router.get(
    "/templates/{template_id}/versions",
    response_model=list[StudioVersionRead],
)
def get_history(
    template_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    return studio_service.list_versions(db, template, settings)


@router.get(
    "/templates/{template_id}/versions/{version_id}",
    response_model=StudioVersionRead,
)
def get_history_version(
    template_id: int,
    version_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    version = studio_service.get_version(db, template, version_id)
    return studio_service.version_read(db, settings, version)


@router.get("/templates/{template_id}/export")
def export_template(
    template_id: int,
    scope: Literal["draft"] = Query(default="draft"),
    version_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    try:
        content, suffix = studio_service.export_template_zip(
            db,
            settings,
            template,
            version_id=version_id,
            scope=scope,
        )
    except StorageNotFound as exc:
        raise api_error(500, "ASSET_MISSING", "导出资源不存在") from exc
    except StorageError as exc:
        raise api_error(500, "ASSET_STORAGE_FAILED", "导出资源读取失败") from exc
    filename = f"template-{template.id}-{suffix}.zip"
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/templates/{template_id}/preview/run",
    response_model=StudioPreviewRunResponse,
)
def run_preview(
    template_id: int,
    payload: StudioPreviewRunRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    revision = template.draft_revision
    if payload.draft_revision is not None and payload.draft_revision != revision:
        raise api_error(409, "REVISION_CONFLICT", "草稿已在其他窗口更新，请刷新核对后再运行",
                        {"current_revision": revision})
    result = studio_service.preview_run(
        template, current_user, payload.cell_id, get_kernel_manager(), db
    )
    return StudioPreviewRunResponse(draft_revision=revision, **result)


@router.post("/templates/{template_id}/preview/interrupt")
def interrupt_preview(
    template_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    get_kernel_manager().interrupt(
        studio_service.preview_session_key(template.id, current_user.id)
    )
    return {"status": "interrupted"}


@router.post("/templates/{template_id}/preview/reset")
def reset_preview(
    template_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(studio_user),
):
    template = studio_service.get_managed_template(db, template_id, current_user)
    _stop_preview(db, studio_service.preview_session_key(template.id, current_user.id))
    return {"status": "reset"}
