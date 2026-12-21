"""Administrator-owned long-lived majors and administrative rosters."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.dependencies import get_db, pagination, require_roles, PaginationParams
from app.errors import api_error
from app.models import AdministrativeClass, AdministrativeClassMembership, Major, User
from app.roles import ACCOUNT_MANAGER_ROLES
from app.services import administrative_service as service
from app.services.account_service import audit
from app.services.teaching_query_policy import lock_current_actor

router = APIRouter(tags=['administrative-classes'])
Admin = Depends(require_roles('admin'))
Text80 = Annotated[str, Field(min_length=1, max_length=80)]
Text160 = Annotated[str, Field(min_length=1, max_length=160)]
StudentId = Annotated[int, Field(gt=0)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


class Reason(Input):
    reason: str = Field(min_length=1, max_length=500)


class MajorCreate(Input):
    code: Text80
    name: Text160


class MajorUpdate(Reason):
    code: Text80 | None = None
    name: Text160 | None = None
    status: Literal['active', 'archived'] | None = None


class ClassCreate(MajorCreate):
    major_id: int = Field(gt=0)
    entry_year: int = Field(ge=1900, le=9999)
    reason: str | None = Field(default=None, max_length=500)


class ClassUpdate(MajorUpdate):
    major_id: int | None = Field(default=None, gt=0)
    entry_year: int | None = Field(default=None, ge=1900, le=9999)


class Members(Reason):
    student_ids: list[StudentId] = Field(min_length=1, max_length=5000)


class Transfer(Members):
    target_class_id: int = Field(gt=0)


def _actor(db, actor):
    actor = lock_current_actor(db, actor)
    if actor.role != 'admin':
        raise api_error(403, 'FORBIDDEN', '仅管理员可以维护行政班')
    return actor


def _class_creator(db, actor):
    """Teachers may create long-lived administrative classes; edits stay admin."""
    actor = lock_current_actor(db, actor)
    if actor.role not in ACCOUNT_MANAGER_ROLES:
        raise api_error(403, 'FORBIDDEN', '仅管理员或教师可以创建行政班')
    return actor


def _commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'ADMINISTRATIVE_CONFLICT', '编码已存在或学生归属已变化，请刷新核对')


def _major_read(row):
    return {'id': row.id, 'code': row.code, 'name': row.name, 'status': row.status}


def _page(db, model, filters, page, render):
    total = db.scalar(select(func.count()).select_from(model).where(*filters)) or 0
    rows = db.scalars(select(model).where(*filters).order_by(model.id)
                      .offset((page.page - 1) * page.page_size).limit(page.page_size)).all()
    return {'items': [render(row) for row in rows], 'total': total,
            'page': page.page, 'page_size': page.page_size}


@router.get('/majors')
def list_majors(q: str | None = None, status: Literal['active', 'archived'] | None = None,
                page: PaginationParams = Depends(pagination), db=Depends(get_db),
                actor: User = Depends(require_roles('admin', 'teacher'))):
    filters = []
    if q:
        filters.append(or_(Major.name.contains(q), Major.code.contains(q)))
    if status:
        filters.append(Major.status == status)
    return _page(db, Major, filters, page, _major_read)


@router.post('/majors', status_code=201)
def create_major(data: MajorCreate, db=Depends(get_db), actor: User = Admin):
    actor = _actor(db, actor)
    row = Major(**data.model_dump())
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'MAJOR_CODE_EXISTS', '专业编码已存在')
    audit(db, actor.id, 'major.create', 'major', row.id, changes=data.model_dump())
    _commit(db)
    return _major_read(row)


@router.patch('/majors/{ident}')
def update_major(ident: int, data: MajorUpdate, db=Depends(get_db), actor: User = Admin):
    actor = _actor(db, actor)
    row = service.require_major(db, ident)
    changes = data.model_dump(exclude_unset=True, exclude_none=True, exclude={'reason'})
    if changes.get('status') == 'archived' and db.scalar(select(AdministrativeClass.id).where(
            AdministrativeClass.major_id == ident, AdministrativeClass.status == 'active').limit(1)):
        raise api_error(409, 'MAJOR_HAS_ACTIVE_CLASSES', '请先归档该专业的有效行政班')
    for key, value in changes.items():
        setattr(row, key, value)
    audit(db, actor.id, 'major.update', 'major', ident, reason=data.reason, changes=changes)
    _commit(db)
    return _major_read(row)


@router.get('/administrative-classes')
def list_classes(q: str | None = None, major_id: int | None = None,
                 entry_year: int | None = None, status: Literal['active', 'archived'] | None = None,
                 page: PaginationParams = Depends(pagination), db=Depends(get_db),
                 actor: User = Depends(require_roles('admin', 'teacher'))):
    """Read-only administrative class directory: the enrolment source for course rosters.

    Teachers use it to pick students for their own offerings; every write and
    per-class roster endpoint below stays administrator-only.
    """
    filters = []
    if q:
        filters.append(or_(AdministrativeClass.code.contains(q), AdministrativeClass.name.contains(q)))
    for key, value in [('major_id', major_id), ('entry_year', entry_year), ('status', status)]:
        if value is not None:
            filters.append(getattr(AdministrativeClass, key) == value)
    total = db.scalar(select(func.count()).select_from(AdministrativeClass).where(*filters)) or 0
    rows = db.scalars(
        select(AdministrativeClass).where(*filters).order_by(AdministrativeClass.id)
        .offset((page.page - 1) * page.page_size).limit(page.page_size)
    ).all()
    return {
        'items': service.classes_read(db, rows),
        'total': total,
        'page': page.page,
        'page_size': page.page_size,
    }


@router.post('/administrative-classes', status_code=201)
def create_class(data: ClassCreate, db=Depends(get_db),
                 actor: User = Depends(require_roles(*ACCOUNT_MANAGER_ROLES))):
    actor = _class_creator(db, actor)
    service.require_major(db, data.major_id, active=True)
    row = AdministrativeClass(**data.model_dump(exclude={'reason'}))
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise api_error(409, 'ADMINISTRATIVE_CLASS_CODE_EXISTS', '行政班编码已存在')
    audit(db, actor.id, 'administrative_class.create', 'administrative_class', row.id,
          reason=data.reason, changes=data.model_dump(exclude={'reason'}))
    _commit(db)
    return service.class_read(db, row)


@router.patch('/administrative-classes/{ident}')
def update_class(ident: int, data: ClassUpdate, db=Depends(get_db), actor: User = Admin):
    actor = _actor(db, actor)
    row = service.require_class(db, ident)
    changes = data.model_dump(exclude_unset=True, exclude_none=True, exclude={'reason'})
    if changes.get('status') == 'archived' and db.scalar(select(AdministrativeClassMembership.id).where(
            AdministrativeClassMembership.administrative_class_id == ident,
            AdministrativeClassMembership.status == 'active').limit(1)):
        raise api_error(409, 'ADMINISTRATIVE_CLASS_HAS_MEMBERS', '请先办理有效行政成员离班或转班')
    if changes.get('status', row.status) == 'active':
        service.require_major(db, changes.get('major_id', row.major_id), active=True)
    for key, value in changes.items():
        setattr(row, key, value)
    audit(db, actor.id, 'administrative_class.update', 'administrative_class', ident,
          reason=data.reason, changes=changes)
    _commit(db)
    return service.class_read(db, row)


@router.get('/administrative-classes/{ident}/students')
def class_students(ident: int, q: str | None = None, history: bool = False,
                   page: PaginationParams = Depends(pagination), db=Depends(get_db), actor: User = Admin):
    if db.get(AdministrativeClass, ident) is None:
        raise api_error(404, 'ADMINISTRATIVE_CLASS_NOT_FOUND', '行政班不存在')
    query = select(AdministrativeClassMembership, User).join(
        User, User.id == AdministrativeClassMembership.student_id).where(
        AdministrativeClassMembership.administrative_class_id == ident)
    if not history:
        query = query.where(AdministrativeClassMembership.status == 'active')
    if q:
        query = query.where(or_(User.real_name.contains(q), User.student_no.contains(q), User.username.contains(q)))
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(query.order_by(AdministrativeClassMembership.id)
                      .offset((page.page - 1) * page.page_size).limit(page.page_size)).all()
    return {'items': [{'id': u.id, 'student_id': u.id, 'membership_id': m.id, 'real_name': u.real_name,
                       'student_no': u.student_no, 'username': u.username, 'account_status': u.status,
                       'status': m.status, 'joined_at': m.joined_at, 'left_at': m.left_at} for m, u in rows],
            'total': total, 'page': page.page, 'page_size': page.page_size}


@router.post('/administrative-classes/{ident}/students')
def add_students(ident: int, data: Members, db=Depends(get_db), actor: User = Admin):
    actor = _actor(db, actor)
    klass = service.require_class(db, ident, active=True)
    result = service.add_members(db, klass=klass, student_ids=data.student_ids, actor=actor, reason=data.reason)
    _commit(db)
    return result


@router.delete('/administrative-classes/{ident}/students/{student_id}')
def remove_student(ident: int, student_id: int, reason: str = Query(min_length=1, max_length=500),
                   db=Depends(get_db), actor: User = Admin):
    actor = _actor(db, actor)
    if not reason.strip():
        raise api_error(422, 'REASON_REQUIRED', '请填写操作原因')
    klass = service.require_class(db, ident, active=True)
    service.remove_member(db, klass=klass, student_id=student_id, actor=actor, reason=reason.strip())
    _commit(db)
    return {'ok': True}


@router.post('/administrative-classes/{ident}/transfer')
def transfer(ident: int, data: Transfer, db=Depends(get_db), actor: User = Admin):
    actor = _actor(db, actor)
    # Global policy lock precedes all class/student row locks, matching account/teaching writes.
    source = service.require_class(db, ident, active=True)
    target = service.require_class(db, data.target_class_id, active=True)
    result = service.transfer_members(db, source=source, target=target, student_ids=data.student_ids,
                                      actor=actor, reason=data.reason)
    _commit(db)
    return result


class MappingPair(Input):
    legacy_class_id: int = Field(gt=0)
    administrative_class_id: int = Field(gt=0)


class StudentAssignment(Input):
    student_id: int = Field(gt=0)
    administrative_class_id: int = Field(gt=0)


class MigrationSelection(Input):
    mappings: list[MappingPair] = Field(min_length=1, max_length=5000)
    assignments: list[StudentAssignment] = Field(default_factory=list, max_length=5000)

    @model_validator(mode='after')
    def no_duplicate_choices(self):
        if len({p.legacy_class_id for p in self.mappings}) != len(self.mappings):
            raise ValueError('同一旧班级只能选择一个目标行政班')
        if len({p.student_id for p in self.assignments}) != len(self.assignments):
            raise ValueError('同一学生只能确认一个当前行政班')
        return self


class MigrationConfirm(Reason):
    preview_id: str = Field(min_length=1, max_length=36)


@router.get('/administrative-class-migrations')
def migration_inventory(page: PaginationParams = Depends(pagination), db=Depends(get_db), actor: User = Admin):
    from app.services.administrative_migration_service import inventory
    return inventory(db, page=page.page, page_size=page.page_size)


@router.post('/administrative-class-migrations/preview')
def preview_migration(data: MigrationSelection, db=Depends(get_db), actor: User = Admin):
    from app.services.administrative_migration_service import preview
    actor = _actor(db, actor)
    selection = {'mappings': sorted([p.model_dump() for p in data.mappings], key=lambda p: p['legacy_class_id']),
                 'assignments': sorted([p.model_dump() for p in data.assignments], key=lambda p: p['student_id'])}
    result = preview(db, actor=actor, selection=selection)
    _commit(db)
    return result


@router.post('/administrative-class-migrations/confirm')
def confirm_migration(data: MigrationConfirm, db=Depends(get_db), actor: User = Admin):
    from app.services.administrative_migration_service import apply
    actor = _actor(db, actor)
    result = apply(db, actor=actor, preview_id=data.preview_id, reason=data.reason)
    _commit(db)
    return result
