"""统一实验 API — 模块管理 + 记录管理 + Cell 操作 + 提交（v5 统一模型）"""
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_current_user, get_db, require_roles, PaginationParams, pagination
from app.errors import api_error
from app.models import (
    AcademicTerm,
    AuditEvent,
    Chapter,
    Course,
    ExperimentModule,
    ExperimentRecord,
    ExperimentReviewHistory,
    ExperimentSubmission,
    Lesson,
    LabAssessment, LabRecord, LabSubmission, LabRun,
    NotebookTemplate,
    NotebookTemplateVersion,
    TeachingClass,
    User,
)
from app.schemas import (
    ExperimentActiveExecutionRead,
    ExperimentCellExecuteRequest,
    ExperimentCellExecutionAccepted,
    ExperimentCellExecutionRead,
    ExperimentCellMetadata,
    ExperimentCellOut,
    ExperimentCellsSaveRequest,
    ExperimentModuleDetailRead,
    ExperimentModuleCreate,
    ExperimentModuleOfferingRead,
    ExperimentModuleRead,
    ExperimentModuleUpdate,
    ExperimentRecordDetailResponse,
    ExperimentRecordRead,
    ExperimentReviewHistoryRead,
    ExperimentReviewUpdate,
    ExperimentSubmissionDetailRead,
    ExperimentSubmissionEntryOption,
    ExperimentSubmissionFilterOption,
    ExperimentSubmissionFilterOptions,
    ExperimentSubmissionListRead,
    ExperimentSubmissionRead,
    ExperimentSubmissionSummary,
    ExperimentSubmitRequest,
    ExperimentTaskPromptCell,
    PaginatedResponse,
    StudentExperimentCatalogRead,
    StudentExperimentCatalogSummary,
    StudentExperimentModuleRead,
)
from app.schemas.studio import StudioTemplateCreate
from app.services.kernel_manager import get_kernel_manager
from app.services.time_utils import as_utc, utc_now
from app.services import studio_service

from app.models.teaching import CourseOffering, OfferingExperiment
from app.services import offering_service as offering_scope

router = APIRouter(prefix="/experiments", tags=["experiments"])
logger = logging.getLogger("dai.experiments")

# ── 工具函数 ──────────────────────────────────────────────────


def _normalize_output_item(item: Any) -> dict:
    """将单条单元格输出归一化为前端可渲染的 dict（兼容旧数据使用 type 键）。"""
    if isinstance(item, dict):
        normalized = dict(item)
        if (
            "msg_type" not in normalized
            and "output_type" not in normalized
            and isinstance(normalized.get("type"), str)
        ):
            normalized["msg_type"] = normalized["type"]
        return normalized
    return {"msg_type": "stream", "name": "stdout", "text": str(item)}


def _normalize_cell_outputs(raw_output: Any) -> dict | None:
    """兼容历史/种子数据：将 list 或单条 dict 形态的单元格输出统一为 {outputs: [...]} 字典。"""
    if raw_output is None:
        return None
    if isinstance(raw_output, list):
        return {
            "outputs": [_normalize_output_item(item) for item in raw_output],
            "execution_count": None,
            "execution_time_ms": None,
        }
    if isinstance(raw_output, dict):
        if isinstance(raw_output.get("outputs"), list):
            normalized = dict(raw_output)
            normalized["outputs"] = [_normalize_output_item(item) for item in raw_output["outputs"]]
            return normalized
        if any(key in raw_output for key in ("msg_type", "output_type", "type", "text", "data", "content")):
            return {
                "outputs": [_normalize_output_item(raw_output)],
                "execution_count": raw_output.get("execution_count"),
                "execution_time_ms": raw_output.get("execution_time_ms"),
            }
        return dict(raw_output)
    return {
        "outputs": [_normalize_output_item(raw_output)],
        "execution_count": None,
        "execution_time_ms": None,
    }


def _normalize_outputs_map(raw_map: Any) -> dict[str, dict]:
    if not isinstance(raw_map, dict):
        return {}
    result: dict[str, dict] = {}
    for cell_id, value in raw_map.items():
        normalized = _normalize_cell_outputs(value)
        if normalized is not None:
            result[str(cell_id)] = normalized
    return result


def _is_graded_record(db: Session, record: ExperimentRecord | None) -> bool:
    if record is None:
        return False
    if record.status in ("graded", "completed"):
        return True
    selected = db.scalar(
        select(LabRecord.selected_submission_id).where(LabRecord.record_id == record.id)
    )
    return selected is not None


def _extract_template_prompt_cells(version: NotebookTemplateVersion | None) -> list[ExperimentTaskPromptCell]:
    """仅提取冻结模板版本中教师编写的只读、非隐藏 Markdown 任务说明块（绝不含学生可编辑格）。"""
    if not version or not isinstance(version.cells, list):
        return []
    prompt_cells: list[ExperimentTaskPromptCell] = []
    for index, cell in enumerate(version.cells):
        if not isinstance(cell, dict):
            continue
        if cell.get("type") != "markdown":
            continue
        if cell.get("student_editable", False):
            continue
        if cell.get("source_hidden", False):
            continue
        source = str(cell.get("source") or "").strip()
        if not source:
            continue
        prompt_cells.append(ExperimentTaskPromptCell(
            id=str(cell.get("id") or f"prompt-{index}"),
            order=int(cell.get("order", index) or 0),
            source=source,
        ))
    prompt_cells.sort(key=lambda item: item.order)
    return prompt_cells


def _record_read(record: ExperimentRecord) -> ExperimentRecordRead:
    return ExperimentRecordRead(
        id=record.id,
        offering_id=record.offering_id,
        lesson_id=record.lesson_id,
        module_id=record.module_id,
        student_id=record.student_id,
        status=record.status,
        template_version_id=record.template_version_id,
        record_revision=record.record_revision,
        cells_sources=record.cells_sources,
        started_at=record.started_at,
        submitted_at=record.submitted_at,
    )


def _require_owner(record: ExperimentRecord, current_user: User) -> None:
    """确保当前用户是该实验记录的所有者"""
    if record.student_id != current_user.id:
        raise api_error(403, "FORBIDDEN", "无权操作此实验记录")


def _require_record_accessible(
    record: ExperimentRecord,
    current_user: User,
    db: Session,
    *,
    write: bool | None = None,
) -> None:
    _require_owner(record, current_user)
    writing = (db.info.get("teaching_request_method") not in ("GET", "HEAD")) if write is None else write
    # 退课后的只读访问与课时入口使用同一错误码。写操作仍按教学班、课时的顺序加锁。
    if record.lesson_id and not writing:
        _check_lesson_access(record.lesson_id, current_user.id, db)
    offering_scope.record_teaching_access(db, record, current_user, write=writing)
    offering_scope.require_delivery(db, record.offering_id, 'lesson' if record.lesson_id else 'module', record.lesson_id or record.module_id, current_user, write=writing)
    if record.lesson_id:
        if writing:
            _check_lesson_access(record.lesson_id, current_user.id, db)
    else:
        _check_module_access(record.module_id, db)


def _ensure_template_version(
    lesson_id: int | None,
    module_id: int | None,
    db: Session,
) -> NotebookTemplateVersion:
    if lesson_id:
        lesson = db.get(Lesson, lesson_id)
        if not lesson or not lesson.template_id:
            raise api_error(404, "TEMPLATE_NOT_FOUND", "该课时未关联 Notebook 模板")
        template = db.get(NotebookTemplate, lesson.template_id)
    elif module_id:
        module = db.get(ExperimentModule, module_id)
        if not module or not module.template_id:
            raise api_error(404, "TEMPLATE_NOT_FOUND", "该模块未关联 Notebook 模板")
        template = db.get(NotebookTemplate, module.template_id)
    else:
        raise api_error(400, "INVALID_ENTRY", "必须指定 lesson_id 或 module_id")

    if not template or not template.current_version_id:
        raise api_error(404, "VERSION_NOT_FOUND", "该模板尚未发布版本")

    version = db.get(NotebookTemplateVersion, template.current_version_id)
    if not version:
        raise api_error(404, "VERSION_NOT_FOUND", "模板版本不存在")
    if version.template_id != template.id:
        raise api_error(500, "VERSION_MISMATCH", "模板版本不匹配")
    return version


def _check_lesson_access(lesson_id: int, student_id: int, db: Session) -> Lesson:
    """校验学生有权限访问课时：课程 published + 选课 enrolled"""
    writing = db.info.get("teaching_request_method") not in ("GET", "HEAD")
    lesson = (db.scalar(select(Lesson).where(Lesson.id == lesson_id).with_for_update()
                        .execution_options(populate_existing=True)) if writing else db.get(Lesson, lesson_id))
    if not lesson:
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    chapter = lesson.chapter
    if not chapter:
        raise api_error(404, "CHAPTER_NOT_FOUND", "章节不存在")
    course = chapter.course
    if not course or course.status != "published":
        raise api_error(403, "COURSE_NOT_AVAILABLE", "课程未发布")
    from app.api.courses import can_access_course_content
    if lesson.status != "published" or not can_access_course_content(course, db.get(User, student_id), db):
        raise api_error(403, "LESSON_NOT_AVAILABLE", "课时未发布或无授课授权")
    return lesson


def _check_module_access(module_id: int, db: Session) -> ExperimentModule:
    writing = db.info.get("teaching_request_method") not in ("GET", "HEAD")
    module = (db.scalar(select(ExperimentModule).where(ExperimentModule.id == module_id).with_for_update()
                        .execution_options(populate_existing=True)) if writing else db.get(ExperimentModule, module_id))
    if not module:
        raise api_error(404, "EXPERIMENT_MODULE_NOT_FOUND", "实验模块不存在")
    if module.status != "published":
        raise api_error(403, "MODULE_NOT_PUBLISHED", "实验模块未发布")
    return module


# ── 实验模块 API（Notebook 风格 kernel 端点）───────────────────


def _managed_module_for_write(db, module_id, current_user):
    from app.services.teaching_query_policy import lock_current_actor
    actor = lock_current_actor(db, current_user)
    module = db.scalar(select(ExperimentModule).where(ExperimentModule.id == module_id)
                       .with_for_update().execution_options(populate_existing=True))
    if not module:
        raise api_error(404, "EXPERIMENT_MODULE_NOT_FOUND", "实验模块不存在")
    if actor.role not in ("teacher", "admin") or (actor.role == "teacher" and module.owner_id != actor.id):
        raise api_error(403, "FORBIDDEN", "无权管理其他用户创建的实验模块")
    return module


def _module_content_meta(db: Session, modules: list[ExperimentModule]) -> dict[int, dict]:
    """聚合模块最近内容更新时间及各来源。

    覆盖：模块自身元数据时间（created_at/updated_at）、Notebook 模板时间
    （created_at/updated_at；草稿保存会显式刷新模板 updated_at）以及该模板
    所有已发布版本的 published_at。返回的时间统一为 UTC-aware。
    """
    template_ids = sorted({m.template_id for m in modules if m.template_id is not None})
    templates: dict[int, NotebookTemplate] = {}
    latest_version_published: dict[int, datetime] = {}
    if template_ids:
        templates = {
            template.id: template
            for template in db.scalars(
                select(NotebookTemplate).where(NotebookTemplate.id.in_(template_ids))
            )
        }
        version_rows = db.execute(
            select(NotebookTemplateVersion.template_id, NotebookTemplateVersion.published_at)
            .where(NotebookTemplateVersion.template_id.in_(template_ids))
        ).all()
        for template_id, published_at in version_rows:
            if published_at is None:
                continue
            published = as_utc(published_at)
            previous = latest_version_published.get(template_id)
            if previous is None or published > previous:
                latest_version_published[template_id] = published

    meta: dict[int, dict] = {}
    for module in modules:
        template = templates.get(module.template_id) if module.template_id is not None else None
        latest_published = (
            latest_version_published.get(module.template_id)
            if module.template_id is not None else None
        )
        candidates = [module.created_at, module.updated_at]
        if template is not None:
            candidates.extend([template.created_at, template.updated_at])
        if latest_published is not None:
            candidates.append(latest_published)
        aware = [as_utc(value) for value in candidates if value is not None]
        meta[module.id] = {
            "effective": max(aware) if aware else None,
            "latest_version_published_at": latest_published,
        }
    return meta


def _module_reads(
    db: Session, modules: list[ExperimentModule]
) -> dict[int, ExperimentModuleRead]:
    meta = _module_content_meta(db, modules)
    reads: dict[int, ExperimentModuleRead] = {}
    for module in modules:
        item = ExperimentModuleRead.model_validate(module)
        item.created_at = as_utc(module.created_at)
        item.updated_at = meta[module.id]["effective"]
        item.last_content_updated_at = meta[module.id]["effective"]
        item.latest_version_published_at = meta[module.id]["latest_version_published_at"]
        reads[module.id] = item
    return reads


def _module_offerings_for_detail(
    db: Session, module: ExperimentModule, current_user: User
) -> list[ExperimentModuleOfferingRead]:
    """返回已安排到班的课程/教学班背景，并按当前用户可见范围过滤。"""
    rows = db.execute(
        select(OfferingExperiment, CourseOffering.course_id, Course.title)
        .join(CourseOffering, CourseOffering.id == OfferingExperiment.offering_id)
        .join(Course, Course.id == CourseOffering.course_id)
        .where(
            OfferingExperiment.entry_kind == "module",
            OfferingExperiment.entry_id == module.id,
        )
        .order_by(OfferingExperiment.offering_id.asc(), OfferingExperiment.id.asc())
    ).all()
    if not rows:
        return []
    course_ids = sorted({row[1] for row in rows})
    summaries = offering_scope.course_offering_summaries(db, course_ids, current_user)
    by_offering = {
        summary["id"]: summary
        for entries in summaries.values()
        for summary in entries
    }
    items: list[ExperimentModuleOfferingRead] = []
    for release, course_id, course_title in rows:
        summary = by_offering.get(release.offering_id)
        if summary is None:
            continue
        if current_user.role == "student" and release.status != "published":
            continue
        items.append(ExperimentModuleOfferingRead(
            offering_id=release.offering_id,
            course_id=course_id,
            course_title=course_title,
            offering_name=summary["name"],
            class_name=summary["class_name"],
            term_name=summary["term_name"],
            term_status=summary["term_status"],
            offering_status=summary["status"],
            release_status=release.status,
            read_only=summary["read_only"],
            opens_at=release.opens_at,
            deadline=release.deadline,
            template_version_id=release.template_version_id,
            assessment_id=release.assessment_id,
        ))
    return items


@router.get("/modules", response_model=PaginatedResponse)
def list_modules(
    q: str | None = None,
    status_filter: Literal["draft", "published", "offline", "archived"] | None = Query(
        default=None, alias="status"
    ),
    sort: Literal["recent_desc", "name_asc", "id_asc"] = "recent_desc",
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """实验列表：默认按最近内容更新降序、同时间按 ID 降序。

    不传分页参数时保持历史契约返回全部；传 page/page_size 时按同一排序分页。
    """
    query = select(ExperimentModule)
    if current_user.role == "student":
        query = query.where(ExperimentModule.status == "published", ExperimentModule.id.in_(select(OfferingExperiment.entry_id).where(OfferingExperiment.entry_kind == "module", OfferingExperiment.status == "published", OfferingExperiment.offering_id.in_(offering_scope.student_offering_ids(db, current_user.id)))))
    elif current_user.role == "teacher":
        query = query.where(ExperimentModule.owner_id == current_user.id)
    normalized_q = (q or "").strip()
    if normalized_q:
        pattern = f"%{normalized_q}%"
        query = query.where(or_(
            ExperimentModule.name.ilike(pattern),
            ExperimentModule.description.ilike(pattern),
        ))
    if status_filter is not None:
        query = query.where(ExperimentModule.status == status_filter)
    modules = list(db.scalars(query))
    meta = _module_content_meta(db, modules)

    if sort == "name_asc":
        ordered = sorted(modules, key=lambda m: (m.name or "", m.id))
    elif sort == "id_asc":
        ordered = sorted(modules, key=lambda m: m.id)
    else:
        # 先按 ID 降序稳定排序，再按聚合时间降序；无时间的历史行沉底。
        ordered = sorted(modules, key=lambda m: m.id, reverse=True)
        ordered.sort(
            key=lambda m: meta[m.id]["effective"]
            or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )

    total = len(ordered)
    if page is None and page_size is None:
        # 兼容旧调用方：不带分页参数仍一次返回全部。
        response_page, response_page_size, paged = 1, max(total, 1), ordered
    else:
        response_page = page or 1
        response_page_size = page_size or 20
        start = (response_page - 1) * response_page_size
        paged = ordered[start:start + response_page_size]

    reads = _module_reads(db, modules)
    return PaginatedResponse(
        items=[reads[m.id] for m in paged],
        page=response_page, page_size=response_page_size, total=total,
    )


@router.get("/modules/student-catalog", response_model=StudentExperimentCatalogRead)
def list_student_module_catalog(
    q: str | None = None,
    course_id: int | None = None,
    academic_term_id: int | None = None,
    offering_id: int | None = None,
    status_filter: Literal["not_started", "started", "submitted", "graded"] | None = Query(
        default=None, alias="status"
    ),
    sort: Literal["default", "recent_desc", "name_asc"] = "default",
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    """学生实验目录：合并已发布模块与当前学生自己的实验状态。"""
    page, page_size = pagination.page, pagination.page_size
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)

    learning_status = case(
        (ExperimentRecord.id.is_(None), "not_started"),
        (select(LabRecord.record_id).where(LabRecord.record_id == ExperimentRecord.id, LabRecord.selected_submission_id.is_not(None)).exists(), "graded"),
        (ExperimentRecord.status.in_(("graded", "completed")), "graded"),
        (ExperimentRecord.status == "submitted", "submitted"),
        else_="started",
    ).label("learning_status")

    join_condition = and_(
        ExperimentRecord.module_id == ExperimentModule.id,
        ExperimentRecord.student_id == current_user.id,
        ExperimentRecord.offering_id == OfferingExperiment.offering_id,
    )
    base_query = (
        select(
            ExperimentModule.id,
            ExperimentModule.name,
            ExperimentModule.due_at.label("module_due_at"),
            OfferingExperiment.offering_id,
            OfferingExperiment.opens_at.label("opens_at"),
            OfferingExperiment.deadline.label("delivery_deadline"),
            CourseOffering.status.label("offering_status"),
            CourseOffering.academic_term_id.label("offering_term_id"),
            AcademicTerm.status.label("term_status"),
            TeachingClass.status.label("class_status"),
            TeachingClass.academic_term_id.label("class_term_id"),
            Course.title.label("course_title"),
            AcademicTerm.name.label("term_name"),
            func.coalesce(CourseOffering.name, TeachingClass.name).label("class_name"),
            learning_status,
            ExperimentRecord.updated_at.label("last_learning_at"),
        )
        .select_from(OfferingExperiment)
        .join(ExperimentModule, and_(OfferingExperiment.entry_kind == "module",
                                    OfferingExperiment.entry_id == ExperimentModule.id))
        .join(CourseOffering, CourseOffering.id == OfferingExperiment.offering_id)
        .join(Course, Course.id == CourseOffering.course_id)
        .join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .outerjoin(ExperimentRecord, join_condition)
        .where(ExperimentModule.status == "published",
               OfferingExperiment.status == "published",
               OfferingExperiment.offering_id.in_(offering_scope.student_offering_ids(db, current_user.id)))
    )
    if course_id is not None:
        base_query = base_query.where(CourseOffering.course_id == course_id)
    if academic_term_id is not None:
        base_query = base_query.where(CourseOffering.academic_term_id == academic_term_id)
    if offering_id is not None:
        base_query = base_query.where(OfferingExperiment.offering_id == offering_id)

    # Aggregate the scoped status projection rather than a correlated CASE.
    # MySQL ONLY_FULL_GROUP_BY otherwise rejects its LabRecord EXISTS branch.
    # This projection precedes search/filter/pagination, keeping totals stable.
    summary_source = base_query.subquery()
    summary_rows = db.execute(
        select(summary_source.c.learning_status, func.count(summary_source.c.id))
        .group_by(summary_source.c.learning_status)
    ).all()
    summary_counts = {key: value for key, value in summary_rows}
    summary = StudentExperimentCatalogSummary(
        total=sum(summary_counts.values()),
        not_started=summary_counts.get("not_started", 0),
        started=summary_counts.get("started", 0),
        submitted=summary_counts.get("submitted", 0),
        graded=summary_counts.get("graded", 0),
    )

    normalized_q = (q or "").strip()
    if normalized_q:
        base_query = base_query.where(ExperimentModule.name.ilike(f"%{normalized_q}%"))
    if status_filter:
        base_query = base_query.where(learning_status == status_filter)

    count_query = select(func.count()).select_from(base_query.order_by(None).subquery())
    total = db.scalar(count_query) or 0

    if sort == "recent_desc":
        # 跨方言排序：MySQL 8 不支持 NULLS LAST（1064），用 CASE 排序键实现同一语义——
        # 有学习记录的在前（键 0）、从未学过的（updated_at 为 NULL）沉底（键 1）。
        base_query = base_query.order_by(
            case((ExperimentRecord.updated_at.is_(None), 1), else_=0),
            ExperimentRecord.updated_at.desc(),
            ExperimentModule.id.asc(),
            OfferingExperiment.offering_id.asc(),
        )
    elif sort == "name_asc":
        base_query = base_query.order_by(ExperimentModule.name.asc(), ExperimentModule.id.asc(),
                                         OfferingExperiment.offering_id.asc())
    else:
        base_query = base_query.order_by(ExperimentModule.id.asc(), OfferingExperiment.offering_id.asc())

    rows = db.execute(
        base_query.offset((page - 1) * page_size).limit(page_size)
    ).all()
    now = utc_now()
    catalog_items: list[StudentExperimentModuleRead] = []
    for row in rows:
        window = offering_scope.experiment_window_info(
            opens_at=row.opens_at,
            deadline=row.delivery_deadline,
            now=now,
        )
        effective_deadline = window["deadline"] or (as_utc(row.module_due_at) if row.module_due_at else None)
        is_offering_ro = (
            row.offering_status != "active"
            or row.term_status == "closed"
            or (
                row.class_status is not None
                and (row.class_status == "archived" or row.class_term_id != row.offering_term_id)
            )
        )
        if row.learning_status == "graded":
            can_enter = True
            access_status = "read_only" if (is_offering_ro or not window["is_open"]) else "open"
            unavailable_reason = None
        elif is_offering_ro:
            can_enter = False
            access_status = "read_only"
            unavailable_reason = "当前学期或教学班已归档，不可继续作答"
        elif window["window_status"] == "not_open":
            can_enter = False
            access_status = "not_open"
            unavailable_reason = "尚未到达开放时间"
        elif window["window_status"] == "ended":
            can_enter = False
            access_status = "ended"
            unavailable_reason = "已过开放截止时间"
        else:
            can_enter = True
            access_status = "open"
            unavailable_reason = None
        catalog_items.append(StudentExperimentModuleRead(
            id=row.id,
            name=row.name,
            offering_id=row.offering_id,
            course_title=row.course_title,
            term_name=row.term_name,
            class_name=row.class_name,
            learning_status=row.learning_status,
            last_learning_at=row.last_learning_at,
            opens_at=window["opens_at"],
            open_at=window["opens_at"],
            deadline=effective_deadline,
            close_at=effective_deadline,
            window_status=window["window_status"],
            access_status=access_status,
            can_enter=can_enter,
            unavailable_reason=unavailable_reason,
        ))
    return StudentExperimentCatalogRead(
        items=catalog_items,
        page=page,
        page_size=page_size,
        total=total,
        summary=summary,
    )


@router.post("/modules", response_model=ExperimentModuleRead, status_code=status.HTTP_201_CREATED)
def create_module(
    payload: ExperimentModuleCreate,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher")),
):
    from app.services.teaching_query_policy import lock_current_actor
    current_user = lock_current_actor(db, current_user)
    if current_user.role == "teacher" and payload.template_id is not None:
        raise api_error(
            422,
            "MODULE_TEMPLATE_MANAGED",
            "教师实验的 Notebook 模板由系统自动创建",
        )

    try:
        module = ExperimentModule(
            **payload.model_dump(),
            owner_id=current_user.id,
        )
        db.add(module)
        db.flush()

        if current_user.role == "teacher":
            studio_service.create_template_record(
                db,
                StudioTemplateCreate(
                    name=module.name,
                    description=module.description,
                    module_id=module.id,
                ),
                current_user,
                settings,
            )

        db.commit()
        db.refresh(module)
        return module
    except Exception:
        db.rollback()
        raise


@router.post("/modules/{module_id}/template", response_model=ExperimentModuleRead)
def ensure_module_template(
    module_id: int,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(require_roles("teacher")),
):
    """为历史孤立模块幂等初始化空白 Notebook 草稿。"""
    module = _managed_module_for_write(db, module_id, current_user)
    if module.owner_id != current_user.id:
        raise api_error(403, "FORBIDDEN", "只能初始化自己创建的实验模块")

    studio_service.ensure_module_template(db, module, current_user, settings)
    db.refresh(module)
    return module


@router.get("/modules/{module_id}", response_model=ExperimentModuleDetailRead)
def get_module(
    module_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    module = db.get(ExperimentModule, module_id)
    if not module:
        raise api_error(404, "EXPERIMENT_MODULE_NOT_FOUND", "实验模块不存在")
    if current_user.role == "student":
        delivery = db.scalar(select(OfferingExperiment.id).where(OfferingExperiment.entry_kind == "module", OfferingExperiment.entry_id == module.id, OfferingExperiment.status == "published", OfferingExperiment.offering_id.in_(offering_scope.student_offering_ids(db, current_user.id))))
        if module.status != "published" or not delivery:
            raise api_error(403, "FORBIDDEN", "无权查看未分配本班的实验模块")
    elif current_user.role == "teacher" and module.owner_id != current_user.id:
        teacher_offerings = (
            offering_scope.teacher_offering_ids(db, current_user.id)
            if module.status == "published"
            else []
        )
        scheduled = (
            bool(teacher_offerings)
            and db.scalar(
                select(OfferingExperiment.id)
                .where(
                    OfferingExperiment.entry_kind == "module",
                    OfferingExperiment.entry_id == module.id,
                    OfferingExperiment.offering_id.in_(teacher_offerings),
                )
                .limit(1)
            )
            is not None
        )
        if not scheduled:
            raise api_error(403, "FORBIDDEN", "无权查看其他教师创建的实验模块")
    item = _module_reads(db, [module])[module.id]
    return ExperimentModuleDetailRead(
        **item.model_dump(),
        offerings=_module_offerings_for_detail(db, module, current_user),
    )


@router.patch("/modules/{module_id}", response_model=ExperimentModuleRead)
def patch_module(
    module_id: int,
    payload: ExperimentModuleUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "teacher")),
):
    """更新模块元数据：强类型 Schema，status 不可修改，未知字段拒绝。"""
    module = _managed_module_for_write(db, module_id, current_user)
    updates = payload.model_dump(exclude_unset=True)
    changing_template = "template_id" in updates and payload.template_id != module.template_id
    if changing_template and payload.template_id is not None:
        studio_service.get_managed_template(db, payload.template_id, current_user)
    for key, value in updates.items():
        setattr(module, key, value)
    if changing_template and module.status == "published":
        _ensure_module_publishable(module, db)
    db.commit()
    db.refresh(module)
    return module


def _ensure_module_publishable(module: ExperimentModule, db: Session) -> None:
    """发布前校验：绑定可用模板且模板存在已发布版本。"""
    if module.template_id is None:
        raise api_error(422, "MODULE_TEMPLATE_REQUIRED", "发布前必须绑定 Notebook 模板")
    template = db.get(NotebookTemplate, module.template_id)
    if not template or not template.current_version_id:
        raise api_error(422, "MODULE_TEMPLATE_NOT_READY", "模板不存在或尚未发布版本")


@router.post("/modules/{module_id}/publish", response_model=ExperimentModuleRead)
def publish_module(
    module_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "teacher")),
):
    """发布模块：要求模板就绪；状态变更只能通过本端点。"""
    module = _managed_module_for_write(db, module_id, current_user)
    _ensure_module_publishable(module, db)
    module.status = "published"
    db.commit()
    db.refresh(module)
    return module


@router.post("/modules/{module_id}/unpublish", response_model=ExperimentModuleRead)
def unpublish_module(
    module_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "teacher")),
):
    """取消发布：published → draft，学生端立即不可见。"""
    module = _managed_module_for_write(db, module_id, current_user)
    if module.status != "published":
        raise api_error(409, "MODULE_NOT_PUBLISHED", "仅已发布的模块可取消发布")
    module.status = "draft"
    db.commit()
    db.refresh(module)
    return module


# ── 记录管理 ──────────────────────────────────────────────────


@router.post("/records/ensure-for-lesson/{lesson_id}", response_model=ExperimentRecordRead)
def ensure_record_for_lesson(
    lesson_id: int,
    offering_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, current_user)
    lesson = _check_lesson_access(lesson_id, current_user.id, db)
    offering = offering_scope.resolve_student_offering(
        db, lesson.chapter.course_id, current_user, offering_id, write=False
    )

    existing = db.scalar(
        select(ExperimentRecord).where(
            ExperimentRecord.lesson_id == lesson_id,
            ExperimentRecord.student_id == current_user.id,
            ExperimentRecord.offering_id == offering.id,
        )
    )
    if existing and _is_graded_record(db, existing):
        offering_scope.require_delivery(db, offering.id, "lesson", lesson_id, current_user, write=False)
        return _record_read(existing)

    offering = offering_scope.require_offering(db, offering.id, current_user, write=True)
    _, delivery = offering_scope.require_delivery(db, offering.id, "lesson", lesson_id, current_user, write=True)
    if existing:
        return _record_read(existing)
    _, delivery = offering_scope.require_delivery(db, offering.id, "lesson", lesson_id, current_user, lock=True)
    existing = db.scalar(
        select(ExperimentRecord)
        .execution_options(populate_existing=True)
        .where(
            ExperimentRecord.lesson_id == lesson_id,
            ExperimentRecord.student_id == current_user.id,
            ExperimentRecord.offering_id == offering.id,
        )
    )
    if existing:
        return _record_read(existing)
    if delivery.pending_assessment_id:
        raise api_error(409, "ASSESSMENT_REGRADING_PENDING", "本班评分标准正在更新，请等待教师完成重评")

    version = db.get(NotebookTemplateVersion, delivery.template_version_id)
    record = ExperimentRecord(
        offering_id=offering.id, scope_key=f"offering:{offering.id}",
        lesson_id=lesson_id, module_id=None,
        template_version_id=version.id,
        # Phase 5（计划 9.2）：从模板版本复制环境版本——已存在记录不因模板发布 v2 自动升级
        environment_version_id=version.environment_version_id,
        student_id=current_user.id,
        status="started",
        started_at=datetime.now(timezone.utc),
        cells_sources={
            cell["id"]: cell["source"]
            for cell in version.cells
            if (cell.get("type") == "code" or cell.get("student_editable", False)) and not cell.get("source_hidden")
        },
    )
    try:
        db.add(record)
        db.flush()
        from app.services.lab_assessment_service import bind_new_record
        bind_new_record(db, record)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(ExperimentRecord)
            .execution_options(populate_existing=True)
            .where(
                ExperimentRecord.lesson_id == lesson_id,
                ExperimentRecord.student_id == current_user.id,
                ExperimentRecord.offering_id == offering.id,
            )
        )
        if existing is not None:
            return _record_read(existing)
        raise
    db.refresh(record)
    return _record_read(record)


@router.post("/records/ensure-for-module/{module_id}", response_model=ExperimentRecordRead)
def ensure_record_for_module(
    module_id: int,
    offering_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, current_user)
    _check_module_access(module_id, db)
    candidates = list(db.scalars(select(OfferingExperiment.offering_id).where(OfferingExperiment.entry_kind == "module", OfferingExperiment.entry_id == module_id, OfferingExperiment.status == "published", OfferingExperiment.offering_id.in_(offering_scope.student_offering_ids(db, current_user.id)))))
    if offering_id is None and len(candidates) == 1:
        offering_id = candidates[0]
    if offering_id not in candidates:
        raise api_error(409, "OFFERING_REQUIRED", "请选择已发布本实验的授课实例")

    existing = db.scalar(
        select(ExperimentRecord).where(
            ExperimentRecord.module_id == module_id,
            ExperimentRecord.student_id == current_user.id,
            ExperimentRecord.offering_id == offering_id,
        )
    )
    if existing and _is_graded_record(db, existing):
        offering_scope.require_offering(db, offering_id, current_user, write=False)
        offering_scope.require_delivery(db, offering_id, "module", module_id, current_user, write=False)
        return _record_read(existing)

    offering = offering_scope.require_offering(db, offering_id, current_user, write=True)
    _, delivery = offering_scope.require_delivery(db, offering.id, "module", module_id, current_user, write=True)
    if existing:
        return _record_read(existing)
    _, delivery = offering_scope.require_delivery(db, offering.id, "module", module_id, current_user, lock=True)
    existing = db.scalar(
        select(ExperimentRecord)
        .execution_options(populate_existing=True)
        .where(
            ExperimentRecord.module_id == module_id,
            ExperimentRecord.student_id == current_user.id,
            ExperimentRecord.offering_id == offering.id,
        )
    )
    if existing:
        return _record_read(existing)
    if delivery.pending_assessment_id:
        raise api_error(409, "ASSESSMENT_REGRADING_PENDING", "本班评分标准正在更新，请等待教师完成重评")

    version = db.get(NotebookTemplateVersion, delivery.template_version_id)
    record = ExperimentRecord(
        offering_id=offering.id, scope_key=f"offering:{offering.id}",
        lesson_id=None, module_id=module_id,
        template_version_id=version.id,
        # Phase 5（计划 9.2）：从模板版本复制环境版本——已存在记录不因模板发布 v2 自动升级
        environment_version_id=version.environment_version_id,
        student_id=current_user.id,
        status="started",
        started_at=datetime.now(timezone.utc),
        cells_sources={
            cell["id"]: cell["source"]
            for cell in version.cells
            if (cell.get("type") == "code" or cell.get("student_editable", False)) and not cell.get("source_hidden")
        },
    )
    try:
        db.add(record)
        db.flush()
        from app.services.lab_assessment_service import bind_new_record
        bind_new_record(db, record)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(ExperimentRecord)
            .execution_options(populate_existing=True)
            .where(
                ExperimentRecord.module_id == module_id,
                ExperimentRecord.student_id == current_user.id,
                ExperimentRecord.offering_id == offering.id,
            )
        )
        if existing is not None:
            return _record_read(existing)
        raise
    db.refresh(record)
    return _record_read(record)


# ── Notebook 风格实验 API ──────────────────────────────────────


@router.get("/records/{record_id}", response_model=ExperimentRecordDetailResponse)
def get_record_detail(
    record_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db, write=False)

    version = db.get(NotebookTemplateVersion, record.template_version_id)
    if not version:
        raise api_error(500, "VERSION_MISSING", "模板版本丢失")

    cells_out = []
    from app.services import kernel_queue

    active = kernel_queue.active_execution(db, record.id)
    running_cell_id = active.cell_id if active else None
    raw_sources = record.cells_sources if isinstance(record.cells_sources, dict) else {}
    raw_outputs = record.cells_outputs if isinstance(record.cells_outputs, dict) else {}
    for cell in version.cells:
        if cell.get("source_hidden"):
            continue
        cell_id = cell["id"]
        outputs = _normalize_cell_outputs(raw_outputs.get(cell_id))
        cells_out.append(ExperimentCellOut(
            id=cell_id,
            type=cell.get("type", "code"),
            source=raw_sources.get(cell_id, cell.get("source", "")),
            order=cell.get("order", 0),
            student_editable=cell.get("student_editable", cell.get("type", "code") == "code"),
            outputs=outputs,
            is_running=(cell_id == running_cell_id),
            attachments=cell.get("attachments") if cell.get("type", "code") == "markdown" else None,
        ))

    entry_name = ""
    entry_description = None
    if record.lesson_id and record.lesson:
        entry_name = record.lesson.title
        entry_description = record.lesson.content
    elif record.module_id and record.module:
        entry_name = record.module.name
        entry_description = record.module.description

    visible_count = sum(
        1 for cell in cells_out
        if cell.id in raw_outputs
        and not any(c.get("id") == cell.id and c.get("source_hidden") for c in version.cells)
    )

    # Phase 5：学生可见环境摘要（模板版本绑定的环境 + 模板发布时冻结的 import 策略）
    from app.services.environment_service import public_environment_summary
    from app.services.import_policy import ImportPolicy

    env_summary = None
    if version.environment_version_id is not None:
        env_summary = public_environment_summary(
            db, version.environment_version_id,
            ImportPolicy.from_mode(version.import_policy_mode, list(version.allowed_imports or [])),
        )

    binding = db.get(LabRecord, record.id)
    assessment = db.get(LabAssessment, binding.assessment_id) if binding else None
    progression_enabled = bool(assessment and (assessment.config or {}).get("progression"))
    delivery = db.scalar(select(OfferingExperiment).where(
        OfferingExperiment.offering_id == record.offering_id,
        OfferingExperiment.entry_kind == ('lesson' if record.lesson_id else 'module'),
        OfferingExperiment.entry_id == (record.lesson_id or record.module_id)))
    deadline, source = offering_scope.submission_deadline(db, record, delivery)
    window = offering_scope.experiment_window_info(delivery)
    offering_obj = db.get(CourseOffering, record.offering_id) if record.offering_id else None
    term_obj = db.get(AcademicTerm, offering_obj.academic_term_id) if offering_obj else None
    klass_obj = db.get(TeachingClass, offering_obj.teaching_class_id) if (offering_obj and offering_obj.teaching_class_id) else None
    is_read_only = bool(
        (offering_obj is not None and offering_scope.offering_read_only(offering_obj, term_obj, klass_obj))
        or not window["is_open"]
    )
    return ExperimentRecordDetailResponse(
        opens_at=window["opens_at"],
        deadline=deadline, deadline_source=source,
        window_status=window["window_status"],
        read_only=is_read_only,
        id=record.id, offering_id=record.offering_id, lesson_id=record.lesson_id, module_id=record.module_id,
        lab_enabled=binding is not None, progression_enabled=progression_enabled,
        student_id=record.student_id, status=record.status,
        template_version_id=record.template_version_id,
        record_revision=record.record_revision,
        entry_name=entry_name, entry_description=entry_description,
        cells=cells_out, execution_count=visible_count,
        environment_summary=env_summary,
    )


@router.get("/records", response_model=PaginatedResponse)
def list_records(
    course_id: int | None = None,
    academic_term_id: int | None = None,
    offering_id: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = select(ExperimentRecord)
    if offering_id is not None:
        query = query.where(ExperimentRecord.offering_id == offering_id)
    if course_id is not None or academic_term_id is not None:
        scope_stmt = select(CourseOffering.id)
        if course_id is not None:
            scope_stmt = scope_stmt.where(CourseOffering.course_id == course_id)
        if academic_term_id is not None:
            scope_stmt = scope_stmt.where(CourseOffering.academic_term_id == academic_term_id)
        query = query.where(ExperimentRecord.offering_id.in_(scope_stmt))
    if current_user.role == "student":
        query = query.where(ExperimentRecord.student_id == current_user.id)
    records = db.scalars(query.order_by(ExperimentRecord.id)).all()

    # 过滤已无权访问的记录（退课/课程下架等）
    visible = []
    for r in records:
        try:
            _require_record_accessible(r, current_user, db)
        except HTTPException as exc:
            # Only missing / inaccessible records may be omitted. A failed lookup
            # must fail the response, not present a partial history as complete.
            if exc.status_code not in (403, 404):
                raise
            continue
        visible.append(r)

    return PaginatedResponse(
        items=[_record_read(r) for r in visible],
        page=1, page_size=max(len(visible), 1), total=len(visible),
    )


@router.put("/records/{record_id}/cells")
def save_cells(
    record_id: int,
    payload: ExperimentCellsSaveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """保存学生作答（分关实验：整份只读锁 + 内容摘要失效 + 进度版本递增）。

    未启用分关时保持原有行为；启用后（规格 §3.4 / §6.5）：

    - 执行、检查或恢复期间整份作答只读 → 409 ``NOTEBOOK_OPERATION_ACTIVE``；
    - 锁定关卡中的单元格不可修改 → 403 ``STAGE_LOCKED``；
    - 只有内容真实变化的代码会按其摘要精确失效本关及下游通过结果，
      相同内容保存保留有效结果；失效时同事务递增 ``progression_revision``。
    """
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db)

    from app.services import lab_progression_service as progression

    ctx = progression.load_context(db, record)
    if ctx is None:
        if payload.record_revision != record.record_revision:
            raise api_error(409, "REVISION_CONFLICT", "记录已被他人修改，请刷新后重试")
    else:
        operation = progression.active_operation(db, record.id)
        if operation is not None:
            raise api_error(409, "NOTEBOOK_OPERATION_ACTIVE",
                            "有执行、检查或恢复任务正在进行，请稍候")
        if payload.record_revision != record.record_revision:
            raise api_error(409, "RECORD_REVISION_CONFLICT",
                            "作答已在其他页面更新，请刷新页面后重试")

    version = db.get(NotebookTemplateVersion, record.template_version_id)
    if version:
        editable_ids = {
            cell["id"] for cell in version.cells
            if cell.get("type") in ("code", "markdown")
            and cell.get("student_editable", cell.get("type") == "code")
            and not cell.get("source_hidden")
        }
        for cell_id in payload.cells:
            if cell_id not in editable_ids:
                raise api_error(403, "CELL_NOT_EDITABLE", f"Cell {cell_id} 不允许修改")

    current_sources = dict(record.cells_sources or {})
    changed_cells = {
        cell_id: source for cell_id, source in payload.cells.items()
        if current_sources.get(cell_id) != source
    }
    if ctx is not None and changed_cells:
        states = progression.computed_states(db, record, ctx, current=True)
        for cell_id in changed_cells:
            stage_id = ctx.stage_for_cell.get(cell_id)
            if stage_id is None:
                cell_def = next((cell for cell in (version.cells if version else [])
                                 if cell["id"] == cell_id), None)
                if cell_def is not None and cell_def.get("type") == "code":
                    raise api_error(422, "STAGE_CONFIGURATION_INVALID",
                                    "该单元格未归属任何关卡，请教师修复关卡映射")
                continue
            stage_state = states.get(stage_id)
            if stage_state is None or not stage_state.unlocked or stage_state.status == "locked":
                raise api_error(403, "STAGE_LOCKED", "请先完成前置关卡，本关尚未解锁")

    merged = dict(current_sources)
    merged.update(payload.cells)
    bump = 0
    invalidated: list[str] = []
    if ctx is not None and changed_cells:
        info = progression.invalidate_for_sources(
            db, record, ctx, merged, set(changed_cells))
        bump = 1 if info["needs_revision_bump"] else 0
        invalidated = info["invalidated"]

    values: dict = {"cells_sources": merged,
                    "record_revision": payload.record_revision + 1}
    if bump:
        # 进度版本位于 LabRecord（与作答版本分离），同一事务内递增。
        db.execute(update(LabRecord).where(LabRecord.record_id == record_id)
                   .values(progression_revision=LabRecord.progression_revision + bump))
    changed = db.execute(update(ExperimentRecord).where(
        ExperimentRecord.id == record_id,
        ExperimentRecord.record_revision == payload.record_revision,
    ).values(**values)).rowcount
    if changed != 1:
        db.rollback()
        code = "RECORD_REVISION_CONFLICT" if ctx is not None else "REVISION_CONFLICT"
        raise api_error(409, code, "记录已被其他操作修改，请刷新后重试")
    progression_revision = None
    if ctx is not None:
        progression_revision = db.scalar(select(LabRecord.progression_revision).where(
            LabRecord.record_id == record_id))
    db.commit()
    response = {"record_id": record_id,
                "record_revision": payload.record_revision + 1}
    if ctx is not None:
        response["progression_revision"] = int(progression_revision or 0)
        response["invalidated_stage_ids"] = invalidated
    return response


def _visible_execution_count(record: ExperimentRecord, version) -> int:
    """计算可见 cell 的最大 execution_count（排除 hidden cells）"""
    if not version:
        return 0
    hidden_ids = {c["id"] for c in version.cells if c.get("source_hidden")}
    max_count = 0
    for cid, output in _normalize_outputs_map(record.cells_outputs).items():
        if cid not in hidden_ids and isinstance(output, dict):
            cnt = output.get("execution_count", 0)
            if isinstance(cnt, int) and cnt > max_count:
                max_count = cnt
    return max_count


@router.post(
    "/records/{record_id}/cells/{cell_id}/execute",
    response_model=ExperimentCellExecutionAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def execute_cell(
    record_id: int,
    cell_id: str,
    payload: ExperimentCellExecuteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
):
    """受理一次异步单元格执行（202 + execution_id），由 kernel worker 执行。

    准入校验、环境解析与隐藏初始化 cell 仍在请求内完成（失败要立即反馈）；
    真正执行落库为 kernel_executions 任务，页面轮询状态、支持中断与刷新恢复。
    """
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db)

    version = db.get(NotebookTemplateVersion, record.template_version_id)
    if version:
        cell_def = next((c for c in version.cells if c["id"] == cell_id), None)
        if cell_def is None:
            raise api_error(404, "CELL_NOT_FOUND", f"Cell {cell_id} 不存在")
        if cell_def.get("source_hidden"):
            raise api_error(403, "CELL_HIDDEN", f"Cell {cell_id} 不可直接执行")
        if cell_def.get("type") != "code":
            raise api_error(400, "CELL_NOT_CODE", f"Cell {cell_id} 不是代码 cell")
        if not cell_def.get("student_editable", True):
            expected = record.cells_sources.get(cell_id, cell_def.get("source", ""))
            if payload.code != expected:
                raise api_error(403, "CELL_READONLY", f"Cell {cell_id} 为只读，不允许修改源码")

    if len(payload.code) > 50000:
        raise api_error(400, "CODE_TOO_LONG", "代码过长，最多 50000 字符")

    # 分关准入（规格 §3.5 / §6.5）：任何入口统一关卡权限；触发格声明观察证据。
    from app.services import kernel_queue
    from app.services import lab_progression_service as progression

    ctx = progression.load_context(db, record)
    # 幂等重放优先（无副作用）：同一 (record_id, client_request_id) 重试直接返回原执行，
    # 不触发 NOTEBOOK_OPERATION_ACTIVE 409、不重复保存也不使下游通过结果失效。
    if payload.client_request_id:
        from app.models.kernel_exec import KernelExecution as _KernelExecution

        existing_execution = db.scalar(select(_KernelExecution).where(
            _KernelExecution.record_id == record_id,
            _KernelExecution.client_request_id == payload.client_request_id))
        if existing_execution is not None:
            if existing_execution.cell_id != cell_id or existing_execution.code != payload.code:
                raise api_error(
                    409, "IDEMPOTENCY_KEY_REUSED",
                    "该执行请求标识已用于其他单元格或代码，请重新运行以生成新的请求标识",
                )
            accepted = ExperimentCellExecutionAccepted(
                execution_id=existing_execution.id,
                cell_id=existing_execution.cell_id,
                status=existing_execution.status,
                timeout_seconds=existing_execution.timeout_seconds,
                queue_position=kernel_queue.queue_position(db, existing_execution),
            )
            if ctx is not None:
                accepted.record_revision = int(record.record_revision)
                runtime_binding = db.get(LabRecord, record.id)
                accepted.progression_revision = int(
                    getattr(runtime_binding, "progression_revision", 0) or 0)
            return accepted

    stage_id = None
    observations: list[dict] = []
    execution_input_digest = None
    if ctx is not None:
        stage_id = progression.assert_cell_executable(db, record, ctx, cell_id)
        # 执行的是编辑器当前内容：先按保存规则隐式落库（§3.3 第 1 步），
        # 保证自动检查的输入摘要与当前作答一致。
        progression.save_executed_cell(db, record, ctx, cell_id, payload.code)
        ctx = progression.load_context(db, record)
        observations = progression.validate_observations(
            progression.observations_for_execution(ctx, cell_id))
        executed_sources = dict(record.cells_sources or {})
        executed_sources[cell_id] = payload.code
        executed_ctx = progression.load_context(
            db, record, sources=executed_sources, assessment=ctx.assessment)
        if executed_ctx is not None:
            execution_input_digest = executed_ctx.digests.get(stage_id)

    # 单格超时：发布后锁定的模板版本配置优先，未绑定版本时用平台默认（10–1800s）
    timeout_seconds = (version.cell_timeout_seconds if version
                       else settings.kernel_cell_timeout_seconds)

    # Phase 5（计划 9.3/9.4）：解析实验运行环境（记录快照 digest + 模板版本 import 策略）
    env_id = getattr(record, "environment_version_id", None)
    image_ref = None
    installed: set[str] = set()
    if env_id is not None:
        from app.services.environment_service import (
            installed_imports_for_version,
            resolve_run_image_ref,
        )

        try:
            image_ref = resolve_run_image_ref(db, env_id)
        except Exception:
            raise api_error(503, "ENVIRONMENT_IMAGE_MISSING",
                            "运行环境暂不可用，请稍后重试")
        installed = installed_imports_for_version(db, env_id)

    from app.services.import_policy import ImportPolicy, classify_imports

    policy = ImportPolicy.from_mode(
        version.import_policy_mode if version else "unrestricted",
        list(version.allowed_imports or []) if version else [],
    )

    # import 预检（计划 9.4）：只分析学生代码；IMPORT_NOT_ALLOWED → 422，IMPORT_NOT_INSTALLED → 500
    if policy.restricted:
        diagnostics = classify_imports(payload.code, policy, installed)
        if diagnostics:
            diagnostic = diagnostics[0]
            if diagnostic.code == "IMPORT_NOT_ALLOWED":
                raise api_error(422, "IMPORT_NOT_ALLOWED", diagnostic.message)
            if diagnostic.code == "IMPORT_NOT_INSTALLED":
                raise api_error(500, "IMPORT_NOT_INSTALLED", diagnostic.message)

    # 重新执行前置代码 → 下游通过结果失效（§3.4）；触发格由自动检查重新验证。
    if ctx is not None:
        progression.invalidate_before_execution(db, record, ctx, stage_id, cell_id)
    execution_revision = record.record_revision
    execution_context = (record.offering_id, record.student_id, record.template_version_id,
                         record.environment_version_id)
    context = {"offering_id": execution_context[0], "student_id": execution_context[1],
               "template_version_id": execution_context[2],
               "environment_version_id": execution_context[3],
               "record_revision": execution_revision}
    if ctx is not None:
        context["stage_id"] = stage_id
        context["stage_input_digest"] = execution_input_digest
        _binding = db.get(LabRecord, record.id)
        context["progression_revision"] = int(
            getattr(_binding, "progression_revision", 0) or 0)
    # Admission metadata was checked with current locks. Release every policy,
    # account and teaching lock before workspace copying or Docker execution.
    db.commit()
    _init_hidden_cells_once(record, version, db, timeout_seconds=timeout_seconds)

    try:
        km = get_kernel_manager()
        from app.services.lab_workspace import ensure_record_kernel
        ensure_record_kernel(km, record, version, db, image_ref=image_ref,
                             environment_version_id=env_id)
    except RuntimeError as e:
        raise api_error(409, "KERNEL_BUSY", str(e))
    except Exception as e:
        raise api_error(500, "KERNEL_ERROR", f"执行失败：{e}")

    # Workspace preparation may have opened a read snapshot. Enqueue starts a new
    # short metadata transaction and rechecks account/class authority first.
    db.rollback()
    _require_record_accessible(record, current_user, db)
    if (record.record_revision != execution_revision
            or (record.offering_id, record.student_id, record.template_version_id,
                record.environment_version_id) != execution_context):
        raise api_error(409, "REVISION_CONFLICT", "作答或授课归属在运行期间发生变化，请刷新后重试")
    if ctx is not None:
        runtime_binding = db.get(LabRecord, record.id)
        if runtime_binding is not None and runtime_binding.runtime_state != "ready":
            progression.set_runtime_state(runtime_binding, "ready")

    from app.services import kernel_queue

    execution, created = kernel_queue.enqueue_execution(
        db,
        record_id=record_id,
        cell_id=cell_id,
        code=payload.code,
        timeout_seconds=timeout_seconds,
        client_request_id=payload.client_request_id,
        context=context,
        node_id=None,
        observations=observations or None,
        stage_id=stage_id,
    )
    if created:
        kernel_queue.publish_wakeup(settings, execution.id)
        # 自动检查任务前移到受理事务之后：claim 侧会等触发执行终态，
        # 因此页面立即关闭也不会丢失检查链路（§3.3 / A03）。
        if ctx is not None and stage_id is not None and observations:
            from app.services import lab_stage_check_service as stage_checks

            try:
                stage_checks.enqueue_for_execution(db, record, ctx, execution, settings,
                                               at_admission=True)
            except Exception:
                logger.exception("分关检查任务创建失败，将由数据库扫描兜底 record=%s", record_id)
                db.rollback()
    accepted = ExperimentCellExecutionAccepted(
        execution_id=execution.id,
        cell_id=execution.cell_id,
        status=execution.status,
        timeout_seconds=execution.timeout_seconds,
        queue_position=kernel_queue.queue_position(db, execution),
    )
    if ctx is not None:
        accepted.record_revision = int(record.record_revision)
        runtime_binding = db.get(LabRecord, record.id)
        accepted.progression_revision = int(
            getattr(runtime_binding, "progression_revision", 0) or 0)
    return accepted


@router.get("/records/{record_id}/executions/active", response_model=ExperimentActiveExecutionRead)
def get_active_execution(
    record_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """刷新恢复：返回该记录当前最新的一条在途执行（无则 execution=null）。"""
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db, write=False)

    from app.services import kernel_queue

    execution = kernel_queue.active_execution(db, record_id)
    return ExperimentActiveExecutionRead(
        execution=kernel_queue.execution_read(db, execution) if execution else None
    )


def _get_owned_execution(db: Session, record_id: int, execution_id: int):
    from app.models.kernel_exec import KernelExecution

    execution = db.get(KernelExecution, execution_id)
    if not execution or execution.record_id != record_id:
        raise api_error(404, "EXECUTION_NOT_FOUND", "执行任务不存在")
    return execution


@router.get("/records/{record_id}/executions/{execution_id}", response_model=ExperimentCellExecutionRead)
def get_execution(
    record_id: int,
    execution_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """轮询/刷新恢复：读取执行状态与输出。"""
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db, write=False)
    execution = _get_owned_execution(db, record_id, execution_id)

    from app.services import kernel_queue

    return kernel_queue.execution_read(db, execution)


@router.post("/records/{record_id}/executions/{execution_id}/cancel",
             response_model=ExperimentCellExecutionRead)
def cancel_execution(
    record_id: int,
    execution_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
):
    """中断一次执行：排队中直接取消；运行中标记后由 worker 中断当前执行。

    中断不承诺撤销代码已经产生的修改；已终态的任务原样返回（幂等）。
    """
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db)
    execution = _get_owned_execution(db, record_id, execution_id)

    from app.services import kernel_queue

    if execution.status in kernel_queue.TERMINAL_STATUSES:
        return kernel_queue.execution_read(db, execution)
    execution = kernel_queue.request_cancel(db, execution_id)
    if execution is not None and execution.status == "running":
        kernel_queue.publish_wakeup(settings, execution_id)
    return kernel_queue.execution_read(db, execution)


def _classify_kernel_module_not_found(outputs: list[dict], policy, installed: set[str]):
    """兼容旧调用点：实现见 services/kernel_result.py（worker 也使用同一实现）。"""
    from app.services.kernel_result import classify_kernel_module_not_found

    return classify_kernel_module_not_found(outputs, policy, installed)


def _replace_error_output(outputs: list[dict], message: str) -> list[dict]:
    """兼容旧调用点：实现见 services/kernel_result.py。"""
    from app.services.kernel_result import replace_error_output

    return replace_error_output(outputs, message)


def _init_hidden_cells_once(record: ExperimentRecord, version, db: Session,
                            *, timeout_seconds: int | None = None) -> None:
    """仅在 kernel 首次创建时按 order 执行 hidden cells；失败立即 KERNEL_INIT_FAILED。

    隐藏单元格只承载脚手架——答案、私有测试与评分逻辑留在独立评测环境。
    没有隐藏 cell 时不做任何数据库读取（保持「执行前已释放全部锁」的边界）。
    """
    if not version:
        return
    hidden_cells = [c for c in version.cells
                    if c.get("source_hidden") and c.get("type") == "code"]
    if not hidden_cells:
        return
    km = get_kernel_manager()
    env_id = getattr(record, "environment_version_id", None)
    image_ref = None
    if env_id is not None:
        from app.services.environment_service import resolve_run_image_ref

        try:
            image_ref = resolve_run_image_ref(db, env_id)
        except Exception:
            raise api_error(503, "ENVIRONMENT_IMAGE_MISSING", "运行环境暂不可用，请稍后重试")
    from app.services.lab_workspace import initialize_hidden_cells

    try:
        initialize_hidden_cells(km, record, version, db, image_ref=image_ref,
                                environment_version_id=env_id,
                                timeout_seconds=timeout_seconds)
    except Exception as e:
        raise api_error(500, "KERNEL_INIT_FAILED", str(e))


@router.post("/records/{record_id}/interrupt")
def interrupt_kernel(
    record_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db)

    db.commit()
    km = get_kernel_manager()
    from app.services.kernel_manager import KernelManager
    from sqlalchemy.orm import sessionmaker
    try:
        if isinstance(km, KernelManager):
            km.interrupt(record_id, resource_factory=sessionmaker(bind=db.get_bind(), expire_on_commit=False))
        else:
            km.interrupt(record_id)
    except RuntimeError as exc:
        raise api_error(409, "KERNEL_BUSY", str(exc))
    db.rollback()
    _require_record_accessible(record, current_user, db)
    db.commit()
    return {"status": "interrupted"}


@router.post("/records/{record_id}/restart")
def restart_kernel(
    record_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
):
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_record_accessible(record, current_user, db)

    # 重启会销毁并重建内核：在途/排队执行必须先取消，否则排队任务会在新内核上重放
    from app.services import kernel_queue

    cancelled = kernel_queue.cancel_record_executions(db, record_id)
    if cancelled:
        kernel_queue.publish_wakeup(settings, None)

    record.cells_outputs = {}
    db.commit()

    km = get_kernel_manager()
    from app.services.environment_service import resolve_run_image_ref
    from app.services.lab_workspace import ensure_record_kernel
    env_id = record.environment_version_id
    version = db.get(NotebookTemplateVersion, record.template_version_id)
    try:
        image_ref = resolve_run_image_ref(db, env_id) if env_id is not None else None
        ensure_record_kernel(km, record, version, db, image_ref=image_ref,
                             environment_version_id=env_id, restart=True)
    except RuntimeError as exc:
        raise api_error(409, "KERNEL_BUSY", str(exc))
    db.rollback()
    _require_record_accessible(record, current_user, db)
    binding = db.scalar(
        select(LabRecord).where(LabRecord.record_id == record.id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if binding is not None:
        # 重建内核后变量已清空：推进内核代次使重启前的旧执行证据失效，
        # 同时保留学习历史并标记需要恢复（§3.4）。
        binding.kernel_generation = int(binding.kernel_generation or 0) + 1
        binding.runtime_state = "restore_required"
    db.commit()
    return {"status": "restarted"}


# ── 实验提交（快照）─────────────────────────────────────────────


def _submission_read(
    submission: ExperimentSubmission,
    record: ExperimentRecord | None,
    *,
    reviewer_name: str | None = None,
) -> ExperimentSubmissionRead:
    """学生转班后，历史提交的归属仍以原实验记录为准。"""
    item = ExperimentSubmissionRead.model_validate(submission)
    item.offering_id = record.offering_id if record else None
    item.review_revision = submission.review_revision or 1
    item.reviewed_by_name = reviewer_name
    item.reviewed_at = as_utc(submission.reviewed_at)
    return item


def _user_display_name(db: Session, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    user = db.get(User, user_id)
    if user is None:
        return None
    return user.real_name or user.username


def _submission_offering_context(
    db: Session, offering_ids: list[int | None]
) -> dict[int, dict]:
    """批量读取授课实例的课程/教学班背景（独立模板提交补齐“所属课程”）。"""
    ids = sorted({int(value) for value in offering_ids if value is not None})
    if not ids:
        return {}
    rows = db.execute(
        select(
            CourseOffering.id,
            CourseOffering.course_id,
            Course.title,
            CourseOffering.name,
            CourseOffering.teaching_class_id,
            AcademicTerm.name.label("term_name"),
            TeachingClass.name.label("teaching_class_name"),
        )
        .join(Course, Course.id == CourseOffering.course_id)
        .join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .where(CourseOffering.id.in_(ids))
    ).all()
    context: dict[int, dict] = {}
    for (
        offering_id,
        course_id,
        course_title,
        offering_label,
        teaching_class_id,
        term_name,
        teaching_class_name,
    ) in rows:
        display_name = offering_label or teaching_class_name or "课程教学班"
        context[offering_id] = {
            "course_id": course_id,
            "course_title": course_title,
            "term_name": term_name,
            "offering_name": display_name,
            "class_name": display_name,
            "teaching_class_id": teaching_class_id,
        }
    return context


@router.post("/records/{record_id}/submit", response_model=ExperimentSubmissionRead, status_code=status.HTTP_201_CREATED)
def submit_record(
    record_id: int,
    payload: ExperimentSubmitRequest,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("student")),
):
    """学生提交实验：保存 cells 不可变快照，更新记录状态。

    幂等：同一 client_request_id 多次请求返回已有提交。
    """
    from app.services.teaching_query_policy import lock_current_actor
    lock_current_actor(db, current_user)
    client_request_id = str(payload.client_request_id)  # UUID → str（兼容 SQLite）

    # 1. 加载 record 并验证本人归属（F10：幂等重放先核所有权，不因已过截止窗口拒绝返回原回执）
    record = db.get(ExperimentRecord, record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    _require_owner(record, current_user)

    # Keep the fast replay independent of today's delivery/deadline. A single
    # query also returns the run state from the same view as the receipt.
    receipt_query = (
        select(ExperimentSubmission, LabSubmission.submission_id, LabSubmission.review_requested, LabRun.status)
        .outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
        .outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id)
        .where(ExperimentSubmission.record_id == record_id,
               ExperimentSubmission.client_request_id == client_request_id)
    )
    receipt = db.execute(receipt_query).one_or_none()
    if receipt is None:
        revision = record.record_revision
        _require_record_accessible(record, current_user, db)
        # The write guard locks and refreshes this record. A concurrent submit
        # can advance its revision without becoming visible in MySQL's earlier
        # consistent read. Do not take gap locks on a normal new request.
        if record.record_revision != revision:
            receipt = db.execute(receipt_query.with_for_update(read=True)
                                 .execution_options(populate_existing=True)).one_or_none()

    if receipt is not None:
        existing, lab_id, review_requested, run_status = receipt
        response = _submission_read(existing, record)
        response.lab_enabled = lab_id is not None
        response.lab_status = "needs_review" if review_requested else run_status
        return response

    if db.get(LabRecord, record.id):
        from app.services.lab_submission_service import submit_lab
        _require_record_accessible(record, current_user, db)
        if not settings.lab_enabled:
            raise api_error(503, "LAB_DISABLED", "实验评测暂未启用")
        result = submit_lab(db, record, current_user, payload, settings)
        db.commit()
        response = _submission_read(result, record)
        response.lab_enabled = True
        response.lab_status = "queued"
        return response

    # 3. 仅终态（graded/completed）禁止重新提交
    if record.status not in ("started", "submitted"):
        raise api_error(400, "ALREADY_GRADED", "实验已评分，不能再次提交")

    # 4. 锁定 record 行，防止并发提交计算出相同 attempt_number
    record = db.scalar(
        select(ExperimentRecord)
        .where(ExperimentRecord.id == record_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    _require_record_accessible(record, current_user, db)
    _, delivery = offering_scope.require_delivery(db, record.offering_id,
        'lesson' if record.lesson_id else 'module', record.lesson_id or record.module_id,
        current_user, lock=True)
    if delivery.pending_assessment_id:
        raise api_error(409, 'ASSESSMENT_SWITCH_PENDING', '本班评测版本正在整批核对，请稍后正式提交')

    # 5. 锁内二次幂等检查（另一个请求可能在步骤2和步骤4之间插入了相同 client_request_id）
    existing_locked = db.scalar(
        select(ExperimentSubmission).where(
            ExperimentSubmission.record_id == record_id,
            ExperimentSubmission.client_request_id == client_request_id,
        )
    )
    if existing_locked:
        return _submission_read(existing_locked, record)

    def validate_new_attempt():
        if record.status not in ("started", "submitted"):
            raise api_error(400, "ALREADY_GRADED", "实验已评分，不能再次提交")
        if payload.expected_record_revision is not None:
            from app.services.lab_submission_service import ensure_revision
            ensure_revision(record, payload.expected_record_revision)
        offering_scope.check_submission_deadline(db, record, delivery)

    validate_new_attempt()
    # 6. 锁内计算下一个 attempt_number（避免幻读）
    max_attempt = db.scalar(
        select(ExperimentSubmission.attempt_number)
        .where(ExperimentSubmission.record_id == record_id)
        .order_by(ExperimentSubmission.attempt_number.desc())
    )
    attempt_number = (max_attempt or 0) + 1

    # 7. 深复制源码与输出快照（确保后续运行/保存不改变历史提交）
    import copy
    version = db.get(NotebookTemplateVersion, record.template_version_id)
    snapshot = copy.deepcopy(record.cells_sources)
    if version:
        snapshot = {
            cell["id"]: record.cells_sources.get(cell["id"], cell.get("source", ""))
            for cell in version.cells
            if not cell.get("source_hidden")
        }
    outputs_snapshot = copy.deepcopy(record.cells_outputs)

    now = datetime.now(timezone.utc)
    submission = ExperimentSubmission(
        record_id=record_id,
        attempt_number=attempt_number,
        client_request_id=client_request_id,
        cells_snapshot=snapshot,
        outputs_snapshot=outputs_snapshot,
        submitted_at=now,
    )

    db.add(submission)
    record.status = "submitted"
    record.submitted_at = now
    record.record_revision += 1

    try:
        db.commit()
    except Exception:
        db.rollback()
        _require_record_accessible(record, current_user, db)
        # 并发冲突（SQLite 无真正行锁）：另一个线程先插入了相同 attempt_number
        # 重新获取锁并计算 attempt_number 重试
        db.execute(
            select(ExperimentRecord)
            .where(ExperimentRecord.id == record_id)
            .with_for_update()
        )
        # 锁内重新计算
        max_attempt_retry = db.scalar(
            select(ExperimentSubmission.attempt_number)
            .where(ExperimentSubmission.record_id == record_id)
            .order_by(ExperimentSubmission.attempt_number.desc())
        )
        attempt_number = (max_attempt_retry or 0) + 1
        submission.attempt_number = attempt_number
        # 重新检查是否已有相同 client_request_id 的提交
        existing_retry = db.scalar(
            select(ExperimentSubmission).where(
                ExperimentSubmission.record_id == record_id,
                ExperimentSubmission.client_request_id == client_request_id,
            )
        )
        if existing_retry:
            return _submission_read(existing_retry, record)
        db.refresh(record)
        validate_new_attempt()
        db.add(submission)
        record.status = "submitted"
        record.submitted_at = now
        record.record_revision += 1
        db.commit()

    db.refresh(submission)
    return _submission_read(submission, record)


def _submission_records_query(*columns):
    """提交列表统一的记录上下文，供权限、筛选与筛选项复用。"""
    return (
        select(*columns)
        .select_from(ExperimentRecord)
        .join(User, ExperimentRecord.student_id == User.id)
        .outerjoin(Lesson, ExperimentRecord.lesson_id == Lesson.id)
        .outerjoin(Chapter, Lesson.chapter_id == Chapter.id)
        .outerjoin(Course, Course.id == func.coalesce(Chapter.course_id, select(CourseOffering.course_id).where(CourseOffering.id == ExperimentRecord.offering_id).correlate(ExperimentRecord).scalar_subquery()))
        .outerjoin(ExperimentModule, ExperimentRecord.module_id == ExperimentModule.id)
    )


def _apply_submission_visibility(query, current_user: User):
    if current_user.role == "student":
        return query.where(ExperimentRecord.student_id == current_user.id)
    if current_user.role == "teacher":
        # 教师可见两类提交：自己课程的课时实验（lesson→chapter→course 链路）、
        # 自己创建的实验模块（module 链路，owner_id 归属）。
        # 模块实验的 lesson_id 为 NULL，仅按 Course.teacher_id 过滤会被全部排除。
        return query.where(offering_scope.teacher_record_condition(current_user.id))
    if current_user.role == "admin":
        return query
    # get_current_user rejects unsupported persisted roles; keep this helper
    # fail-closed as an additional guard for direct/unit-level callers.
    return query.where(ExperimentRecord.id == -1)


@router.get("/submissions", response_model=ExperimentSubmissionListRead)
def list_submissions(
    record_id: int | None = None,
    offering_id: int | None = None,
    q: str | None = None,
    course_id: int | None = None,
    entry_id: int | None = None,
    entry_type: Literal["lesson", "module"] | None = None,
    review_status: Literal["pending", "graded"] | None = None,
    sort: Literal["submitted_desc", "submitted_asc"] = "submitted_desc",
    pagination: PaginationParams = Depends(pagination),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """查看实验提交列表。

    权限：
    - 学生：仅自己的提交
    - 教师：仅自己课程（通过 lesson→chapter→course）的提交
    - 管理员：全部
    """
    page, page_size = pagination.page, pagination.page_size
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)

    # 汇总、筛选项和列表共享权限及班级、记录范围；只有列表应用其余筛选条件。
    scope_ids = _apply_submission_visibility(
        _submission_records_query(ExperimentRecord.id), current_user
    )
    if offering_id is not None:
        offering_scope.require_offering(db, offering_id, current_user)
        scope_ids = scope_ids.where(ExperimentRecord.offering_id == offering_id)
    if record_id is not None:
        scope_ids = scope_ids.where(ExperimentRecord.id == record_id)

    summary_total = db.scalar(
        select(func.count()).select_from(ExperimentSubmission).where(
            ExperimentSubmission.record_id.in_(scope_ids)
        )
    ) or 0
    summary_pending = db.scalar(
        select(func.count()).select_from(ExperimentSubmission).where(
            ExperimentSubmission.record_id.in_(scope_ids),
            ExperimentSubmission.score.is_(None),
        )
    ) or 0
    summary_graded = summary_total - summary_pending

    option_query = scope_ids.with_only_columns(
        Course.id, Course.title, Lesson.id, Lesson.title, ExperimentModule.id, ExperimentModule.name,
    )
    option_rows = db.execute(option_query.distinct()).all()
    course_options = {}
    entry_options = {}
    for course_row_id, course_title, lesson_id, lesson_title, module_id, module_name in option_rows:
        if course_row_id is not None:
            course_options[course_row_id] = course_title
        if lesson_id is not None:
            entry_options[("lesson", lesson_id)] = lesson_title
        elif module_id is not None:
            entry_options[("module", module_id)] = module_name

    visible_ids = scope_ids
    if course_id is not None:
        visible_ids = visible_ids.where(Course.id == course_id)
    if entry_type == "lesson":
        visible_ids = visible_ids.where(ExperimentRecord.lesson_id.is_not(None))
    elif entry_type == "module":
        visible_ids = visible_ids.where(ExperimentRecord.module_id.is_not(None))
    if entry_id is not None:
        visible_ids = visible_ids.where(or_(
            ExperimentRecord.lesson_id == entry_id,
            ExperimentRecord.module_id == entry_id,
        ))
    normalized_q = (q or "").strip()
    if normalized_q:
        pattern = f"%{normalized_q}%"
        visible_ids = visible_ids.where(or_(
            User.real_name.ilike(pattern),
            User.username.ilike(pattern),
            Lesson.title.ilike(pattern),
            ExperimentModule.name.ilike(pattern),
        ))

    # 两个关联都按主键至多命中一行，保留手动提交和暂无运行的记录。
    # 只取状态，不逐条加载运行快照、产物及日志。
    query = (
        select(ExperimentSubmission, LabSubmission.submission_id, LabSubmission.review_requested, LabRun.status)
        .outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id)
        .outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id)
        .where(ExperimentSubmission.record_id.in_(visible_ids))
    )
    count_query = select(func.count()).select_from(ExperimentSubmission).where(
        ExperimentSubmission.record_id.in_(visible_ids)
    )

    if record_id is not None:
        query = query.where(ExperimentSubmission.record_id == record_id)
        count_query = count_query.where(ExperimentSubmission.record_id == record_id)
    if review_status == "pending":
        query = query.where(ExperimentSubmission.score.is_(None))
        count_query = count_query.where(ExperimentSubmission.score.is_(None))
    elif review_status == "graded":
        query = query.where(ExperimentSubmission.score.is_not(None))
        count_query = count_query.where(ExperimentSubmission.score.is_not(None))

    total = db.scalar(count_query) or 0
    order_by = (
        ExperimentSubmission.submitted_at.asc()
        if sort == "submitted_asc"
        else ExperimentSubmission.submitted_at.desc()
    )
    submissions = db.execute(
        query.order_by(order_by, ExperimentSubmission.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    # 批量填充学生姓名和入口名称
    record_ids = [s.record_id for s, *_ in submissions]
    records_map = {}
    if record_ids:
        records = db.scalars(
            select(ExperimentRecord).where(ExperimentRecord.id.in_(record_ids))
        ).all()
        records_map = {r.id: r for r in records}

    student_ids = list(set(r.student_id for r in records_map.values()))
    students_map = {}
    if student_ids:
        students = db.scalars(
            select(User).where(User.id.in_(student_ids))
        ).all()
        students_map = {u.id: u for u in students}

    reviewer_ids = {
        s.reviewed_by_id for s, *_ in submissions if s.reviewed_by_id is not None
    }
    reviewers_map = {}
    if reviewer_ids:
        reviewers = db.scalars(select(User).where(User.id.in_(reviewer_ids))).all()
        reviewers_map = {u.id: (u.real_name or u.username) for u in reviewers}
    offering_context = _submission_offering_context(
        db, [r.offering_id for r in records_map.values()]
    )

    lesson_ids = [r.lesson_id for r in records_map.values() if r.lesson_id]
    module_ids = [r.module_id for r in records_map.values() if r.module_id]
    lesson_map = {}
    module_map = {}
    chapter_map = {}
    course_map = {}
    if lesson_ids:
        lessons = db.scalars(
            select(Lesson).where(Lesson.id.in_(lesson_ids))
        ).all()
        lesson_map = {l.id: l for l in lessons}
        chapter_ids = list({lesson.chapter_id for lesson in lessons})
        chapters = db.scalars(select(Chapter).where(Chapter.id.in_(chapter_ids))).all()
        chapter_map = {chapter.id: chapter for chapter in chapters}
        course_ids = list({chapter.course_id for chapter in chapters})
        courses = db.scalars(select(Course).where(Course.id.in_(course_ids))).all()
        course_map = {course.id: course for course in courses}
    if module_ids:
        modules = db.scalars(
            select(ExperimentModule).where(ExperimentModule.id.in_(module_ids))
        ).all()
        module_map = {m.id: m for m in modules}

    items = []
    for submission, lab_id, review_requested, run_status in submissions:
        record = records_map.get(submission.record_id)
        item = _submission_read(
            submission, record,
            reviewer_name=reviewers_map.get(submission.reviewed_by_id),
        )
        item.lab_enabled = lab_id is not None
        item.lab_status = "needs_review" if review_requested else run_status
        if record:
            context = offering_context.get(record.offering_id) if record.offering_id else None
            if context:
                item.term_name = context["term_name"]
                item.offering_name = context["offering_name"]
                item.class_name = context["class_name"]
                item.teaching_class_id = context["teaching_class_id"]
            student = students_map.get(record.student_id)
            if student:
                item.student_name = student.real_name or student.username
                item.student_username = student.username
            if record.lesson_id and record.lesson_id in lesson_map:
                lesson = lesson_map[record.lesson_id]
                item.entry_name = lesson.title
                item.entry_id = lesson.id
                item.entry_type = "lesson"
                chapter = chapter_map.get(lesson.chapter_id)
                course = course_map.get(chapter.course_id) if chapter else None
                if course:
                    item.course_id = course.id
                    item.course_name = course.title
                elif context:
                    item.course_id = context["course_id"]
                    item.course_name = context["course_title"]
            elif record.module_id and record.module_id in module_map:
                module = module_map[record.module_id]
                item.entry_name = module.name
                item.entry_id = module.id
                item.entry_type = "module"
                # 已安排到班的独立模板/模块：补齐所属课程与授课班背景。
                if context:
                    item.course_id = context["course_id"]
                    item.course_name = context["course_title"]
        items.append(item)

    return ExperimentSubmissionListRead(
        items=items, page=page, page_size=page_size, total=total,
        summary=ExperimentSubmissionSummary(
            total=summary_total,
            pending=summary_pending,
            graded=summary_graded,
        ),
        filter_options=ExperimentSubmissionFilterOptions(
            courses=[
                ExperimentSubmissionFilterOption(id=option_id, name=name)
                for option_id, name in sorted(course_options.items(), key=lambda item: item[1])
            ],
            entries=[
                ExperimentSubmissionEntryOption(id=option_id, name=name, entry_type=kind)
                for (kind, option_id), name in sorted(entry_options.items(), key=lambda item: (item[1], item[0]))
            ],
        ),
    )


def _teacher_owns_record(db: Session, record: ExperimentRecord, user: User) -> bool:
    return bool(record.offering_id and record.offering_id in offering_scope.teacher_offering_ids(db, user.id))


@router.get("/submissions/{submission_id}", response_model=ExperimentSubmissionDetailRead)
def get_submission(
    submission_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """查看单次提交详情"""
    submission = db.get(ExperimentSubmission, submission_id)
    if not submission:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "提交记录不存在")

    record = db.get(ExperimentRecord, submission.record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")

    # 权限检查
    if current_user.role == "student":
        if record.student_id != current_user.id:
            raise api_error(403, "FORBIDDEN", "无权查看该提交")
    elif current_user.role == "teacher":
        if not _teacher_owns_record(db, record, current_user):
            raise api_error(403, "FORBIDDEN", "无权查看该提交")
    elif current_user.role == "admin":
        pass
    else:
        raise api_error(403, "FORBIDDEN", "无权查看该提交")

    # 快照结构归一化：历史种子数据曾存为 {"cells": {cell_id: source}}，
    # API 提交为扁平 {cell_id: source}；统一解包为扁平结构再下发。
    snapshot = submission.cells_snapshot or {}
    if isinstance(snapshot, dict) and "cells" in snapshot and isinstance(snapshot.get("cells"), dict):
        snapshot = snapshot["cells"]

    version = db.get(NotebookTemplateVersion, record.template_version_id)
    metadata = {}
    if version:
        metadata = {
            cell["id"]: ExperimentCellMetadata(
                type=cell.get("type", "code"),
                order=cell.get("order", index),
            )
            for index, cell in enumerate(version.cells)
            if cell["id"] in snapshot
        }

    detail = ExperimentSubmissionDetailRead.model_validate(submission)
    detail.offering_id = record.offering_id
    detail.review_revision = submission.review_revision or 1
    detail.reviewed_by_name = _user_display_name(db, submission.reviewed_by_id)
    detail.reviewed_at = as_utc(submission.reviewed_at)
    lab = db.get(LabSubmission, submission.id)
    detail.lab_enabled = lab is not None
    run = db.get(LabRun, lab.current_run_id) if lab and lab.current_run_id else None
    detail.lab_status = "needs_review" if lab and lab.review_requested else run.status if run else None
    detail.cells_snapshot = snapshot
    detail.outputs_snapshot = _normalize_outputs_map(submission.outputs_snapshot)
    detail.cell_metadata = metadata
    student = db.get(User, record.student_id)
    if student:
        detail.student_name = student.real_name or student.username
        detail.student_username = student.username
    context = (
        _submission_offering_context(db, [record.offering_id]).get(record.offering_id)
        if record.offering_id else None
    )
    if context:
        detail.term_name = context["term_name"]
        detail.offering_name = context["offering_name"]
        detail.class_name = context["class_name"]
        detail.teaching_class_id = context["teaching_class_id"]

    # T04：仅从原始课时/模块、评分配置与冻结模板只读讲解块提取任务要求（绝不混入学生作答单元格）
    entry_description: str | None = None
    entry_source: Literal["lesson", "module"] | None = None
    resolved_template_id: int | None = version.template_id if version else None

    if record.lesson_id:
        detail.entry_id = record.lesson_id
        detail.entry_type = "lesson"
        lesson = db.get(Lesson, record.lesson_id)
        if lesson:
            detail.entry_name = lesson.title
            if current_user.role != "student" and lesson.content and lesson.content.strip():
                entry_description = lesson.content.strip()
                entry_source = "lesson"
            chapter = db.get(Chapter, lesson.chapter_id)
            course = db.get(Course, chapter.course_id) if chapter else None
            if course:
                detail.course_id = course.id
                detail.course_name = course.title
            elif context:
                detail.course_id = context["course_id"]
                detail.course_name = context["course_title"]
            if current_user.role == "student":
                return detail
            resolved_template_id = resolved_template_id or lesson.template_id
            template = db.get(NotebookTemplate, resolved_template_id) if resolved_template_id else None
            detail.template_id = template.id if template else None
            if template and (current_user.role == "admin" or template.owner_id == current_user.id) and detail.course_id:
                detail.source_experiment_status = "available"
                detail.source_experiment_target = "studio"
            elif course and offering_scope.can_edit_course_content(db, course, current_user):
                detail.source_experiment_status = "available"
                detail.source_experiment_target = "course_manage"
            elif template is None and course is None:
                detail.source_experiment_status = "missing"
                detail.source_experiment_unavailable_reason = "原课时未关联可打开的课程或实验模板，可直接在上方核对冻结任务要求。"
            else:
                detail.source_experiment_status = "unauthorized"
                detail.source_experiment_unavailable_reason = "当前账号无权打开原实验编辑页（课程或模板归属其他教师），可直接在上方核对冻结任务要求。"
        else:
            if context:
                detail.course_id = context["course_id"]
                detail.course_name = context["course_title"]
            detail.source_experiment_status = "deleted"
            detail.source_experiment_unavailable_reason = "原课时实验已被删除，无法跳转查看原实验页面；如模板已冻结，上方仍保留原始任务说明。"
    elif record.module_id:
        detail.entry_id = record.module_id
        detail.entry_type = "module"
        if context:
            detail.course_id = context["course_id"]
            detail.course_name = context["course_title"]
        module = db.get(ExperimentModule, record.module_id)
        if module:
            detail.entry_name = module.name
            if current_user.role == "student":
                return detail
            if module.description and module.description.strip():
                entry_description = module.description.strip()
                entry_source = "module"
            resolved_template_id = resolved_template_id or module.template_id
            template = db.get(NotebookTemplate, resolved_template_id) if resolved_template_id else None
            detail.template_id = template.id if template else None
            if template and (current_user.role == "admin" or template.owner_id == current_user.id):
                detail.source_experiment_status = "available"
                detail.source_experiment_target = "module_studio"
            elif template is None:
                detail.source_experiment_status = "missing"
                detail.source_experiment_unavailable_reason = "原实验尚未关联 Notebook 模板，可在上方核对实验说明。"
            else:
                detail.source_experiment_status = "unauthorized"
                detail.source_experiment_unavailable_reason = "原实验模板归属其他教师，当前账号无权进入编辑页；可在上方直接核对任务要求。"
        else:
            detail.source_experiment_status = "deleted"
            detail.source_experiment_unavailable_reason = "原实验模块已被删除，无法跳转查看原实验；如模板已冻结，上方仍保留原始任务说明。"
    else:
        detail.source_experiment_status = "missing"
        detail.source_experiment_unavailable_reason = "该提交未关联具体实验入口。"

    if current_user.role == "student":
        return detail

    # 补充自动评测配置中的教师任务/评分要求（若已绑定）
    lab_record = db.get(LabRecord, record.id)
    assessment = db.get(LabAssessment, lab_record.assessment_id) if lab_record else None
    raw_assessment_req = (assessment.config or {}).get("requirements") if assessment else None
    assessment_req = raw_assessment_req.strip() if isinstance(raw_assessment_req, str) and raw_assessment_req.strip() else None

    prompt_cells = _extract_template_prompt_cells(version)
    detail.entry_description = entry_description
    detail.assessment_requirements = assessment_req
    detail.task_prompt_cells = prompt_cells
    if entry_description:
        detail.task_requirement = entry_description
        detail.task_requirement_source = entry_source
    elif assessment_req:
        detail.task_requirement = assessment_req
        detail.task_requirement_source = "assessment"
    elif prompt_cells:
        detail.task_requirement = "\n\n---\n\n".join(cell.source for cell in prompt_cells)
        detail.task_requirement_source = "template"
    else:
        detail.task_requirement = None
        detail.task_requirement_source = "none"
    return detail


def _review_replay(
    db: Session,
    submission: ExperimentSubmission,
    record: ExperimentRecord,
    history: ExperimentReviewHistory,
) -> ExperimentSubmissionRead:
    """重复 operation_id：返回首次操作的原回执，不重复追加历史。"""
    item = _submission_read(
        submission, record,
        reviewer_name=_user_display_name(db, history.reviewed_by_id),
    )
    item.score = history.score_after
    item.feedback = history.feedback_after
    item.reviewed_by_id = history.reviewed_by_id
    item.reviewed_at = as_utc(history.reviewed_at)
    item.review_revision = history.revision
    return item


@router.get(
    "/submissions/{submission_id}/review-history",
    response_model=list[ExperimentReviewHistoryRead],
)
def list_review_history(
    submission_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """普通实验评分追加式历史（首次给分/改分/仅反馈分开记录）。"""
    submission = db.get(ExperimentSubmission, submission_id)
    if not submission:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "提交记录不存在")
    record = db.get(ExperimentRecord, submission.record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")
    # 评分历史包含改分原因与审计信息，仅对可管理该记录的教师/管理员开放。
    if current_user.role == "teacher":
        if not _teacher_owns_record(db, record, current_user):
            raise api_error(403, "FORBIDDEN", "无权查看该提交")
    elif current_user.role != "admin":
        raise api_error(403, "FORBIDDEN", "无权查看该提交")
    rows = list(db.scalars(
        select(ExperimentReviewHistory)
        .where(ExperimentReviewHistory.submission_id == submission_id)
        .order_by(ExperimentReviewHistory.revision.desc(), ExperimentReviewHistory.id.desc())
    ))
    actor_ids = {row.actor_id for row in rows if row.actor_id is not None}
    actors = {}
    if actor_ids:
        actors = {
            user.id: (user.real_name or user.username)
            for user in db.scalars(select(User).where(User.id.in_(actor_ids)))
        }
    result: list[ExperimentReviewHistoryRead] = []
    for row in rows:
        item = ExperimentReviewHistoryRead.model_validate(row)
        item.actor_name = actors.get(row.actor_id)
        item.reviewed_at = as_utc(row.reviewed_at)
        item.created_at = as_utc(row.created_at)
        result.append(item)
    return result


@router.patch("/submissions/{submission_id}/review", response_model=ExperimentSubmissionRead)
def review_submission(
    submission_id: int,
    payload: ExperimentReviewUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """教师/管理员对普通实验提交评分和反馈（修订保护 + 幂等 + 追加历史）。

    与 LabSubmission 专用复核路径严格隔离：存在实验评测绑定时必须走
    ``/labs/submissions/{id}/review``，普通入口不放松。
    """
    score_provided = "score" in payload.model_fields_set
    feedback_provided = "feedback" in payload.model_fields_set
    # 0 分是合法分数：用 model_fields_set 严格区分“显式提供”与“未提供”。
    if not score_provided and not feedback_provided:
        raise api_error(422, "EMPTY_REVIEW", "至少需要提供评分或反馈")
    if score_provided and payload.score is None:
        raise api_error(422, "INVALID_SCORE", "评分不能为空值")
    if feedback_provided and payload.feedback is None:
        raise api_error(422, "INVALID_FEEDBACK", "评语不能为空值")
    operation_id = payload.operation_id.strip() if payload.operation_id is not None else None
    if operation_id is not None and not operation_id:
        raise api_error(422, "INVALID_OPERATION_ID", "操作 ID 不能为空")

    submission = db.get(ExperimentSubmission, submission_id)
    if not submission:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "提交记录不存在")
    record = db.get(ExperimentRecord, submission.record_id)
    if not record:
        raise api_error(404, "RECORD_NOT_FOUND", "实验记录不存在")

    # 权限：教师→自己课程的课时实验或自己创建的实验模块，管理员→全部
    if current_user.role == "teacher":
        if not _teacher_owns_record(db, record, current_user):
            raise api_error(403, "FORBIDDEN", "无权评分该提交")
    elif current_user.role not in ("admin",):
        raise api_error(403, "FORBIDDEN", "无权评分")

    # 角色 → 教学班可写状态（关闭学期/归档班级/非 active 授课实例在此拒绝）
    offering_scope.record_teaching_access(db, record, current_user, write=True)

    # 同一事务内锁定提交行后再核对幂等回执/修订号/应用变更。
    submission = db.scalar(
        select(ExperimentSubmission).where(ExperimentSubmission.id == submission_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if not submission:
        raise api_error(404, "SUBMISSION_NOT_FOUND", "提交记录不存在")

    # LabSubmission 必须继续走独立复核路径（在修订检查与幂等回放之前拒绝）。
    if db.get(LabSubmission, submission.id):
        raise api_error(409, "LAB_REVIEW_REQUIRED", "请使用实验评测复核入口并填写改分原因")

    if operation_id is not None:
        previous = db.scalar(
            select(ExperimentReviewHistory)
            .where(
                ExperimentReviewHistory.submission_id == submission.id,
                ExperimentReviewHistory.operation_id == operation_id,
            )
            .with_for_update().execution_options(populate_existing=True)
        )
        if previous is not None:
            return _review_replay(db, submission, record, previous)

    current_revision = submission.review_revision or 1
    if payload.expected_revision != current_revision:
        current_view = _submission_read(
            submission, record,
            reviewer_name=_user_display_name(db, submission.reviewed_by_id),
        )
        raise api_error(
            409,
            "REVIEW_CONFLICT",
            "提交评分已在其他页面更新，请刷新后重新提交",
            fields={
                "expected_revision": payload.expected_revision,
                "current_revision": current_revision,
                "current": current_view.model_dump(mode="json"),
            },
        )

    old_score = submission.score
    old_feedback = submission.feedback
    old_score_dec: Decimal | None = (
        Decimal(str(old_score)) if old_score is not None else None
    )
    score_changed = False
    new_score = old_score
    if score_provided:
        try:
            requested = Decimal(str(payload.score))
        except (InvalidOperation, ValueError):
            raise api_error(422, "INVALID_SCORE", "评分必须是有效数字")
        if not requested.is_finite():
            raise api_error(422, "INVALID_SCORE", "评分必须是有效数字")
        if old_score_dec is None or requested != old_score_dec:
            # 仅新填或改分时执行 0.5 步长与范围校验；历史 88.3 等原值不重算。
            if requested < 0 or requested > 100:
                raise api_error(422, "INVALID_SCORE", "评分必须在 0-100 之间")
            if (requested * 2) != (requested * 2).to_integral_value():
                raise api_error(422, "INVALID_SCORE", "评分必须以 0.5 为步长")
            score_changed = True
            new_score = float(requested)
        else:
            new_score = old_score

    feedback_changed = False
    new_feedback = old_feedback
    if feedback_provided:
        if (payload.feedback or "") != (old_feedback or ""):
            feedback_changed = True
            new_feedback = payload.feedback

    reason = payload.reason.strip() if payload.reason is not None else None
    reason = reason or None
    if score_changed and old_score is not None and not reason:
        raise api_error(422, "REASON_REQUIRED", "已有分数后改分必须填写改分原因")

    if not score_changed and not feedback_changed:
        # 无实际变化：不改修订、不写历史、不改评分人/时间/状态。
        return _submission_read(
            submission, record,
            reviewer_name=_user_display_name(db, submission.reviewed_by_id),
        )

    new_revision = current_revision + 1
    now = utc_now()
    # “最近评分人/时间”记录最近一次有效评审活动（给分、改分或仅反馈）；
    # 仅改评语时不修改 score 与 record.status 的语义。
    submission.reviewed_by_id = current_user.id
    submission.reviewed_at = now
    if score_changed:
        submission.score = new_score
        record.status = "graded"
    if feedback_changed:
        submission.feedback = new_feedback
    submission.review_revision = new_revision

    if score_changed:
        action = "first_score" if old_score is None else "score_changed"
    else:
        action = "feedback_only"
    history = ExperimentReviewHistory(
        submission_id=submission.id,
        revision=new_revision,
        action=action,
        score_before=old_score,
        score_after=submission.score,
        feedback_before=old_feedback,
        feedback_after=submission.feedback,
        reason=reason,
        actor_id=current_user.id,
        actor_role=current_user.role,
        reviewed_by_id=submission.reviewed_by_id,
        reviewed_at=submission.reviewed_at,
        operation_id=operation_id,
    )
    db.add(history)
    db.add(AuditEvent(
        actor_id=current_user.id,
        action=f"experiment.review.{action}",
        target_type="experiment_submission",
        target_id=str(submission.id),
        reason=reason,
        changes={
            "revision": new_revision,
            "action": action,
            "score_before": old_score,
            "score_after": submission.score,
            "feedback_changed": feedback_changed,
            "operation_id": operation_id,
        },
    ))

    db.commit()
    db.refresh(submission)
    return _submission_read(
        submission, record,
        reviewer_name=_user_display_name(db, submission.reviewed_by_id),
    )
