"""Decimal weighted grades with explicit missing/exemption decisions and frozen publications."""
import base64
import binascii
from collections import Counter
from copy import deepcopy
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import hmac
from io import BytesIO, StringIO
import json
from uuid import uuid4

from openpyxl import Workbook
from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, update

from app.errors import api_error
from app.config import get_settings
from app.models import (AcademicTerm, Assignment, AuditEvent, CodeGrade, Course, Exam, ExamQuestion, ExamSubmission,
                        ExperimentModule, ExperimentRecord, ExperimentSubmission, JudgeQuestion,
                        LabGradeRevision, LabRecord, LabRun, LabSubmission, Lesson, Submission, TeachingClass, User)
from app.models.gradebook import (Gradebook, GradebookAdjustment, GradebookCategory,
                                 GradebookColumn, GradebookEntry, GradebookSnapshot)
from app.models.teaching import CourseOffering, OfferingEnrollment, OfferingExperiment
from app.schemas.gradebook import MAX_COLUMNS_PER_CATEGORY, ConfigUpdate
from app.services.account_service import audit
from app.services.offering_service import offering_read_only, require_offering
from app.services.time_utils import as_utc, utc_now
from app.services.gradebook_sources import preload_sources, unsettled_exam_ids
from app.services.submission_status import has_manual_final

HUNDRED = Decimal(100)
GRADEBOOK_CONFIRM_TTL_SECONDS = 15 * 60
MAX_PREFLIGHT_ENTRIES = 500

# 发布阻塞与分项状态使用独立词表：免修、未安排、已确认缺交是状态，不是阻塞，
# 不得为了凑一个「全部问题」总数而与缺交待确认/来源未就绪相加。
_BLOCKER_META = {
    'MISSING_CONFIRMATION_PENDING': ('missing_confirmation_pending', '缺交待确认'),
    'SOURCE_NOT_READY': ('source_not_ready', '来源未就绪'),
    'MANUAL_PENDING': ('manual_pending', '人工成绩待录入或待评分'),
    'UNALLOCATED_WEIGHTS': ('unallocated_weights', '分项比例待分配'),
    'CATEGORY_WEIGHTS_INCOMPLETE': ('category_weights_incomplete', '栏目内比例未合计100%'),
    'CATEGORY_UNALLOCATED': ('category_unallocated', '整栏分项比例待分配'),
    'CATEGORY_ALL_EXEMPT': ('category_all_exempt', '整栏均免修'),
    'CATEGORY_ALL_NOT_ASSIGNED': ('category_all_not_assigned', '整栏均未安排'),
    'CATEGORY_NO_SCORABLE_ITEMS': ('category_no_scorable_items', '整栏无可计分项'),
}
_STATUS_META = {
    'scored': ('已评分', False),
    'manual_pending': ('人工成绩待录入或待评分', True),
    'missing_confirmation_pending': ('缺交待确认', True),
    'source_not_ready': ('来源未就绪', True),
    'not_assigned': ('未安排', False),
    'missing': ('已确认缺交', False),
    'exempt': ('免修', False),
}


def decimal(value):
    result = Decimal(str(value))
    if not result.is_finite(): raise api_error(422, 'INVALID_SOURCE_SCORE', '成绩来源含非有限数值')
    return result


def score_text(value):
    return str(value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if value is not None else None


def _blocker(code, message, *, student_id=None, column=None, category=None, **extra):
    group, label = _BLOCKER_META[code]
    item = {'code': code, 'group': group, 'label': label, 'message': message}
    if student_id is not None:
        item['student_id'] = student_id
    if column is not None:
        item['column'] = column
        item['column_key'] = column
    if category is not None:
        item['category'] = category
        item['category_key'] = category
    item.update(extra)
    return item


def _summarize_blockers(blockers):
    by_code, by_group = Counter(), Counter()
    students_by_code, students_by_group = {}, {}
    columns_by_code = {}
    for item in blockers:
        code, group = item['code'], item['group']
        by_code[code] += 1
        by_group[group] += 1
        if item.get('student_id') is not None:
            students_by_code.setdefault(code, set()).add(item['student_id'])
            students_by_group.setdefault(group, set()).add(item['student_id'])
        if item.get('column') is not None:
            columns_by_code.setdefault(code, set()).add(item['column'])
    groups = []
    for code in sorted(by_code):
        group, label = _BLOCKER_META[code]
        groups.append({
            'code': code, 'group': group, 'label': label,
            'count': by_code[code],
            'student_count': len(students_by_code.get(code, ())),
            'column_count': len(columns_by_code.get(code, ())),
        })
    all_students = {item['student_id'] for item in blockers if item.get('student_id') is not None}
    all_columns = {item['column'] for item in blockers if item.get('column') is not None}
    return {
        'total': len(blockers),
        'student_count': len(all_students),
        'column_count': len(all_columns),
        'groups': groups,
        'by_code': {code: by_code[code] for code in sorted(by_code)},
        'by_group': {group: by_group[group] for group in sorted(by_group)},
    }


def _summarize_status(rows):
    by_code, students = Counter(), {}
    for row in rows:
        for cell in row['cells'].values():
            code = cell['status_code']
            by_code[code] += 1
            students.setdefault(code, set()).add(row['student_id'])
    groups = []
    for code in _STATUS_META:
        if not by_code[code]:
            continue
        label, may_block = _STATUS_META[code]
        groups.append({
            'code': code, 'label': label, 'count': by_code[code],
            'student_count': len(students.get(code, ())), 'may_block': may_block,
        })
    return {
        'total': sum(by_code.values()),
        'groups': groups,
        'by_code': {code: by_code[code] for code in _STATUS_META if by_code[code]},
        # 提示调用方：这是分项状态分布，不是可发布阻塞合计。
        'blocking_total': None,
        'note': '状态计数与发布阻塞分别统计；未安排、已确认缺交、免修本身不是发布阻塞，不能与 blocker_summary.total 相加。',
    }


def paginate_draft_blockers(draft, offset=0, limit=100):
    """Return a page of blockers without changing the full preview hash or summaries."""
    if draft is None:
        return draft
    blockers = draft.get('blockers') or []
    total = len(blockers)
    offset = max(0, int(offset))
    limit = max(1, min(500, int(limit)))
    draft['blockers'] = blockers[offset:offset + limit]
    draft['blocker_pagination'] = {
        'offset': offset, 'limit': limit, 'total': total,
        'returned': len(draft['blockers']),
        'has_more': offset + len(draft['blockers']) < total,
    }
    return draft


def _confirmation_secret():
    return get_settings().secret_key.encode('utf-8')


def _encode_token_body(payload):
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _issue_confirmation_token(payload):
    expires_at = utc_now() + timedelta(seconds=GRADEBOOK_CONFIRM_TTL_SECONDS)
    envelope = {'v': 1, 'exp': int(expires_at.timestamp()), **payload}
    body = _encode_token_body(envelope)
    signature = hmac.new(_confirmation_secret(), body.encode('ascii'), hashlib.sha256).hexdigest()
    return f'{body}.{signature}', expires_at.isoformat()


def _verify_confirmation_token(token, *, operation, offering_id, actor_id, expected_revision, fingerprint):
    if not isinstance(token, str) or '.' not in token or len(token) > 512:
        return False
    body, signature = token.rsplit('.', 1)
    expected_signature = hmac.new(_confirmation_secret(), body.encode('ascii'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected_signature):
        return False
    try:
        padded = body + '=' * (-len(body) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
    except (ValueError, UnicodeDecodeError, binascii.Error, json.JSONDecodeError):
        return False
    return (
        payload.get('v') == 1
        and payload.get('op') == operation
        and payload.get('offering_id') == offering_id
        and payload.get('actor_id') == actor_id
        and payload.get('expected_revision') == expected_revision
        and payload.get('fingerprint') == fingerprint
        and isinstance(payload.get('exp'), int)
        and payload['exp'] > int(utc_now().timestamp())
    )


def _configuration_fingerprint(offering_id, expected_revision, actor_id, categories_cfg):
    normalized = []
    for category in categories_cfg:
        normalized.append({
            'key': category.key, 'title': category.title, 'weight': str(category.weight),
            'weight_mode': category.weight_mode, 'columns': [
                {'key': col.key, 'title': col.title,
                 'weight': str(col.weight) if col.weight is not None else None,
                 'source_kind': col.source_kind, 'source_id': col.source_id,
                 'selection': col.selection, 'allocation_status': col.allocation_status}
                for col in category.columns
            ],
        })
    raw = json.dumps({
        'op': 'config', 'offering_id': offering_id, 'expected_revision': expected_revision,
        'actor_id': actor_id, 'categories': normalized,
    }, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _binding_fingerprint(offering_id, expected_revision, actor_id, column_id, kind, ident, enabled, dest_id):
    raw = json.dumps({
        'op': 'binding', 'offering_id': offering_id, 'expected_revision': expected_revision,
        'actor_id': actor_id, 'column_id': column_id, 'kind': kind, 'ident': ident,
        'enabled': bool(enabled), 'dest_id': dest_id,
    }, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _iso(value):
    return as_utc(value).isoformat() if value is not None else None


def _history_boundary(db, book, *, draft_revision=None):
    """Describe the immutable boundary without exposing any draft mutation as history."""
    if book is None:
        return {
            'draft_revision': draft_revision or 0,
            'published_snapshot_id': None, 'published_revision': None, 'published_at': None,
            'latest_snapshot_id': None, 'latest_snapshot_kind': None,
            'latest_snapshot_revision': None, 'history_count': 0,
            'frozen': True, 'preserved': True,
            'message': '当前尚无已发布历史快照；本次只影响草稿。',
        }
    snapshots = db.scalars(select(GradebookSnapshot).where(
        GradebookSnapshot.gradebook_id == book.id).order_by(GradebookSnapshot.revision.desc(),
                                                           GradebookSnapshot.created_at.desc())).all()
    published = next((row for row in snapshots if row.id == book.published_snapshot_id), None)
    latest = snapshots[0] if snapshots else None
    return {
        'draft_revision': book.revision if draft_revision is None else draft_revision,
        'published_snapshot_id': published.id if published else None,
        'published_revision': published.revision if published else None,
        'published_at': _iso(published.created_at) if published else None,
        'latest_snapshot_id': latest.id if latest else None,
        'latest_snapshot_kind': latest.kind if latest else None,
        'latest_snapshot_revision': latest.revision if latest else None,
        'latest_snapshot_at': _iso(latest.created_at) if latest else None,
        'history_count': len(snapshots),
        'frozen': True, 'preserved': True,
        'message': ('官方历史快照保持不变，本操作只影响未发布草稿与后续发布。'
                    if snapshots else '当前尚无已发布历史快照；本次只影响草稿。'),
    }


# 新课程四类模板：平时 20 / 实验 30 / 期中 20 / 期末 30，教师可调整。
DEFAULT_TEMPLATE = [{'key': 'regular', 'title': '平时成绩', 'weight': 20},
                    {'key': 'labs', 'title': '实验成绩', 'weight': 30},
                    {'key': 'midterm', 'title': '期中成绩', 'weight': 20},
                    {'key': 'final', 'title': '期末成绩', 'weight': 30}]

# 发布任务时的默认分类；exam_kind='other' 必须由教师显式选择分类。
TASK_CATEGORY_BY_KIND = {'assignment': 'regular', 'experiment': 'labs'}
EXAM_CATEGORY_BY_KIND = {'quiz': 'regular', 'midterm': 'midterm', 'final': 'final'}


def _template_column_key(category_key: str) -> str:
    """保留既有分项键；超长时按完整分类键生成 64 位、不会以 -main 结尾的标识。"""
    legacy = f"{category_key}-main"
    if len(legacy) <= 64:
        return legacy
    # 截断会让同前缀分类共用分项；顺序编号会在重排模板后错配已有成绩。
    return hashlib.sha256(category_key.encode()).hexdigest()


def expand_template(categories):
    """课程模板只存分类与规则、不含任务 ID；展开时每个分类带一个人工录入分项。"""
    return [{'key': item['key'], 'title': item['title'], 'weight': str(item['weight']),
             'weight_mode': item.get('weight_mode', 'equal'), 'columns': [
                 {'key': _template_column_key(item['key']), 'title': item['title'], 'weight': None, 'source_kind': 'manual',
                  'source_id': None, 'selection': 'highest', 'allocation_status': 'allocated'}]}
            for item in categories]


def default_config():
    return expand_template(DEFAULT_TEMPLATE)


def course_template(course):
    """课程模板只含分类与规则；未配置过模板时返回内置四类模板。"""
    if course.default_gradebook_config:
        return [{'key': item['key'], 'title': item['title'], 'weight': str(item['weight']),
                 'weight_mode': item.get('weight_mode', 'equal')} for item in course.default_gradebook_config]
    return [{'key': item['key'], 'title': item['title'], 'weight': str(item['weight']), 'weight_mode': 'equal'}
            for item in DEFAULT_TEMPLATE]


def book_config_for(db, offering_id):
    """教学班首次建册时优先使用开班冻结的模板快照（F06）；课程模板后续修改不回溯已开班。"""
    offering = db.get(CourseOffering, offering_id)
    if offering is not None and offering.initial_gradebook_config:
        return expand_template(offering.initial_gradebook_config)
    course = db.get(Course, offering.course_id) if offering else None
    template = course.default_gradebook_config if course else None
    return expand_template(template) if template else default_config()


def seed_book(db, book):
    for position, category_cfg in enumerate(book_config_for(db, book.offering_id)):
        category = GradebookCategory(gradebook_id=book.id, key=category_cfg['key'], title=category_cfg['title'],
                                     weight=category_cfg['weight'], weight_mode=category_cfg['weight_mode'],
                                     position=position)
        db.add(category); db.flush()
        for index, column_cfg in enumerate(category_cfg['columns']):
            db.add(GradebookColumn(gradebook_id=book.id, category_id=category.id, key=column_cfg['key'],
                                   title=column_cfg['title'], weight=column_cfg['weight'],
                                   source_kind=column_cfg['source_kind'], source_id=column_cfg['source_id'],
                                   selection=column_cfg['selection'], position=index,
                                   allocation_status=column_cfg['allocation_status']))
    db.flush()


def book_for(db, offering_id, *, lock=False):
    query = select(Gradebook).where(Gradebook.offering_id == offering_id)
    return db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)


def lock_authority(db, offering_id, actor, *, write=True):
    # The actor row is the authority fence; account mutations update it before
    # committing. Do not take the global policy row here: publishing must not
    # serialize unrelated teaching writes or wait behind account maintenance.
    authenticated_version = actor.session_version
    current = db.scalar(select(User).where(User.id == actor.id).with_for_update()
                        .execution_options(populate_existing=True))
    if (not current or current.status != 'active' or current.role not in ('teacher', 'admin')
            or current.session_version != authenticated_version):
        raise api_error(403, 'FORBIDDEN', '当前账号已失去成绩管理权限，请重新登录')
    return require_offering(db, offering_id, current, write=write)


def _claim_initial_book(db, offering_id):
    # The teaching-offering lock already protects this write. Don't lock
    # a missing InnoDB key: unrelated classes may share its index gap.
    if db.get_bind().dialect.name != 'mysql':
        return None
    if db.scalar(select(Gradebook.id).where(Gradebook.offering_id == offering_id)) is not None:
        return None

    from sqlalchemy.exc import IntegrityError
    try:
        with db.begin_nested():
            book = Gradebook(offering_id=offering_id, revision=1)
            db.add(book)
            db.flush()
    except IntegrityError as exc:
        # An older authentication snapshot may not see an existing book.
        # Fall through to the original locking read, including revision checks.
        if not db.is_active or exc.orig.args[:1] != (1062,) or 'uq_gradebook_offering' not in str(exc.orig):
            raise
        return None
    seed_book(db, book)
    return book


def lock_book(db, offering_id, actor, expected_revision, *, write=True, create=False):
    lock_authority(db, offering_id, actor, write=write)
    if create and expected_revision == 0:
        initial = _claim_initial_book(db, offering_id)
        if initial is not None:
            return initial
    book = book_for(db, offering_id, lock=True)
    if book is None:
        if not create or expected_revision != 0:
            raise api_error(409, 'GRADEBOOK_REVISION_CONFLICT', '成绩簿尚未配置或版本已变化，请刷新')
        book = Gradebook(offering_id=offering_id, revision=1)
        db.add(book); db.flush()
        seed_book(db, book)
    else:
        result = db.execute(update(Gradebook).where(Gradebook.id == book.id,
                            Gradebook.revision == expected_revision).values(revision=Gradebook.revision + 1))
        if result.rowcount != 1:
            raise api_error(409, 'GRADEBOOK_REVISION_CONFLICT', '成绩簿已被其他操作修改，请刷新后重试')
        book = book_for(db, offering_id, lock=True)
    return book


def categories(db, book, *, lock=False):
    rows = query_rows(db, select(GradebookCategory).where(GradebookCategory.gradebook_id == book.id)
                      .order_by(GradebookCategory.position, GradebookCategory.id), lock)
    columns = query_rows(db, select(GradebookColumn).where(GradebookColumn.gradebook_id == book.id, GradebookColumn.inactive.is_(False))
                         .order_by(GradebookColumn.position, GradebookColumn.id), lock)
    return rows, columns


def config_read(db, book, *, lock=False):
    groups, columns = categories(db, book, lock=lock)
    return [{'key': c.key, 'title': c.title, 'weight': str(c.weight), 'weight_mode': c.weight_mode, 'columns': [
        {'key': col.key, 'title': col.title, 'weight': str(col.weight) if col.weight is not None else None,
         'source_kind': col.source_kind, 'source_id': col.source_id, 'selection': col.selection,
         'allocation_status': col.allocation_status} for col in columns if col.category_id == c.id]} for c in groups]


def _entry_impact_rows(db, entries):
    """Serialize draft entries that a destructive configuration change would remove/reset."""
    ids = {entry.student_id for entry in entries}
    users = ({user.id: user for user in db.scalars(select(User).where(User.id.in_(ids)))}
             if ids else {})
    rows = []
    for entry in entries:
        student = users.get(entry.student_id)
        rows.append({
            'student_id': entry.student_id,
            'student_no': student.student_no if student else None,
            'student_name': student.real_name if student else None,
            'state': entry.state,
            'score': score_text(entry.score) if entry.score is not None else None,
            'reason': entry.reason,
            'unpublished': True,
        })
    return rows


def _config_impact_data(db, book, categories_cfg, *, old_categories, old_columns,
                        reported_revision=None, lock=False, initializing=False):
    keep_column_keys = {col.key for cat in categories_cfg for col in cat.columns}
    new_columns = {col.key: col for cat in categories_cfg for col in cat.columns}
    category_by_id = {cat.id: cat for cat in old_categories}
    removed = [col for col in old_columns if col.key not in keep_column_keys]
    reassigned = [
        col for col in old_columns
        if col.key in new_columns
        and (col.source_kind, col.source_id) != (new_columns[col.key].source_kind,
                                                 new_columns[col.key].source_id)
    ]
    affected = {col.id: ('delete', col) for col in removed}
    affected.update({col.id: ('reassign', col) for col in reassigned})
    entries_by_column = {}
    serialized_entries = []
    state_counts = Counter()
    student_ids = set()
    if affected:
        rows = db.execute(
            select(GradebookEntry, User)
            .join(User, User.id == GradebookEntry.student_id)
            # state='auto' 只是清除人工覆盖、回到自动取分的标记，不是待保护的
            # 手工成绩；重绑来源时它会自然归零，不计入受影响手工记录。
            .where(GradebookEntry.column_id.in_(list(affected)), GradebookEntry.state != 'auto')
            .order_by(GradebookEntry.column_id, User.student_no, GradebookEntry.student_id)
        ).all()
        for entry, student in rows:
            action, column = affected[entry.column_id]
            old_category = category_by_id.get(column.category_id)
            entries_by_column[column.id] = entries_by_column.get(column.id, 0) + 1
            state_counts[entry.state] += 1
            student_ids.add(entry.student_id)
            if len(serialized_entries) < MAX_PREFLIGHT_ENTRIES:
                serialized_entries.append({
                    'student_id': entry.student_id,
                    'student_no': student.student_no,
                    'student_name': student.real_name,
                    'column_key': column.key,
                    'column_title': column.title,
                    'category_key': old_category.key if old_category else None,
                    'state': entry.state,
                    'score': score_text(entry.score) if entry.score is not None else None,
                    'reason': entry.reason,
                    'action': 'delete' if action == 'delete' else 'reset',
                    'unpublished': True,
                })
    affected_columns = []
    for column in old_columns:
        if column.id not in affected:
            continue
        action, _ = affected[column.id]
        old_category = category_by_id.get(column.category_id)
        configured = new_columns.get(column.key)
        affected_columns.append({
            'key': column.key, 'column_key': column.key, 'title': column.title,
            'category_key': old_category.key if old_category else None,
            'source_kind': column.source_kind, 'source_id': column.source_id,
            'action': action,
            'new_source_kind': configured.source_kind if action == 'reassign' else None,
            'new_source_id': configured.source_id if action == 'reassign' else None,
            'entry_count': entries_by_column.get(column.id, 0),
        })
    history = _history_boundary(db, book, draft_revision=reported_revision)
    total_entries = sum(entries_by_column.values())
    return {
        'destructive': bool(affected),
        # 只有从未建册的首次配置（revision 0）无需确认；已有成绩册上的删栏/换来源
        # 即使当前记录已被清空也必须先预检确认，历史边界始终随预检返回。
        'requires_confirmation': bool(affected) and not initializing,
        'affected_columns': affected_columns,
        'affected_entries': serialized_entries,
        'affected_entries_total': total_entries,
        'affected_entries_truncated': total_entries > len(serialized_entries),
        'affected_entry_state_counts': {state: state_counts[state] for state in sorted(state_counts)},
        'affected_student_count': len(student_ids),
        'history_boundary': history,
    }


def _confirmation_payload(impact, *, offering_id, expected_revision):
    return {
        'offering_id': offering_id, 'expected_revision': expected_revision,
        **impact,
        # 完整影响始终保留；受影响条目明细在序列化层最多列出前 500 条。
        'affected_entries_truncated': impact['affected_entries_total'] > len(impact['affected_entries']),
    }


def preflight_config(db, offering_id, actor, payload):
    """Read-only impact preflight for a proposed configuration, with a stateless HMAC token."""
    lock_authority(db, offering_id, actor, write=True)
    book = book_for(db, offering_id)
    current_revision = book.revision if book else 0
    if current_revision != payload.expected_revision:
        raise api_error(409, 'GRADEBOOK_REVISION_CONFLICT', '成绩簿已被其他操作修改，请刷新后重试')
    old_categories, old_columns = categories(db, book) if book else ([], [])
    impact = _config_impact_data(
        db, book, payload.categories, old_categories=old_categories, old_columns=old_columns,
        reported_revision=payload.expected_revision, initializing=payload.expected_revision == 0,
    )
    token = expires_at = None
    if impact['requires_confirmation']:
        fingerprint = _configuration_fingerprint(
            offering_id, payload.expected_revision, actor.id, payload.categories,
        )
        token, expires_at = _issue_confirmation_token({
            'op': 'config', 'offering_id': offering_id, 'actor_id': actor.id,
            'expected_revision': payload.expected_revision, 'fingerprint': fingerprint,
        })
    result = {
        **_confirmation_payload(impact, offering_id=offering_id,
                                expected_revision=payload.expected_revision),
        'requires_confirmation': impact['requires_confirmation'],
        'confirmation_token': token,
        'confirmation_expires_at': expires_at,
    }
    result['impact'] = {key: deepcopy(value) for key, value in result.items()
                        if key not in ('impact', 'confirmation_token', 'confirmation_expires_at')}
    return result


def preflight_restore_default(db, offering_id, actor, payload):
    config = ConfigUpdate(expected_revision=payload.expected_revision,
                          categories=book_config_for(db, offering_id))
    return preflight_config(db, offering_id, actor, config)


def _binding_action(column, old, dest, enabled):
    if not enabled:
        return 'disable'
    actions = []
    if column.inactive:
        actions.append('reactivate')
    if dest.id != old.id:
        actions.append('move_category')
    return '_and_'.join(actions) or 'noop'


def _binding_impact_data(db, book, column, old, dest, *, kind, ident, enabled, draft, entries):
    history = _history_boundary(db, book)
    action = _binding_action(column, old, dest, enabled)
    serialized = _entry_impact_rows(db, entries)
    entry_action = 'deactivate' if not enabled else action
    for row in serialized:
        row.update({
            'column_key': column.key, 'column_title': column.title,
            'category_key': old.key, 'action': entry_action,
        })
    any_scores = any(cell.get('score') is not None
                     for row in draft['rows'] for cell in row['cells'].values())
    requires = bool(entries or book.published_snapshot_id or any_scores or column.inactive)
    return {
        'destructive': True,
        'requires_confirmation': requires,
        'action': action,
        'affected_columns': [{
            'key': column.key, 'column_key': column.key, 'title': column.title,
            'category_key': old.key, 'source_kind': column.source_kind,
            'source_id': column.source_id, 'action': action,
            'from_enabled': not column.inactive, 'to_enabled': enabled,
            'from_category': old.key, 'to_category': dest.key,
            'entry_count': len(entries),
        }],
        'affected_entries': serialized,
        'affected_entries_total': len(entries),
        'affected_entries_truncated': False,
        'affected_entry_state_counts': dict(Counter(entry.state for entry in entries)),
        'affected_student_count': len({entry.student_id for entry in entries}),
        'history_boundary': history,
    }


def preflight_binding(db, offering_id, actor, kind, ident, binding):
    lock_authority(db, offering_id, actor, write=True)
    if not binding:
        binding = None
    enabled = binding is None or binding.enabled
    key = binding.category_key if binding else None
    source_target(db, kind, ident, offering_id)
    book = book_for(db, offering_id)
    column = bound_column(db, offering_id, kind, ident) if book else None
    empty_history = _history_boundary(db, book)
    if column is None:
        return {
            'offering_id': offering_id, 'destructive': False, 'requires_confirmation': False,
            'requires_creation': bool(enabled), 'confirmation_token': None,
            'confirmation_expires_at': None, 'affected_columns': [], 'affected_entries': [],
            'affected_entries_total': 0, 'affected_entries_truncated': False,
            'affected_entry_state_counts': {}, 'affected_student_count': 0,
            'history_boundary': empty_history,
            'impact': {
                'destructive': False, 'requires_confirmation': False,
                'requires_creation': bool(enabled),
                'affected_columns': [], 'affected_entries': [], 'affected_entries_total': 0,
                'history_boundary': deepcopy(empty_history),
            },
        }
    old = db.get(GradebookCategory, column.category_id)
    dest = old
    if enabled and key:
        dest = db.scalar(select(GradebookCategory).where(
            GradebookCategory.gradebook_id == book.id, GradebookCategory.key == key))
        if dest is None:
            raise api_error(422, 'GRADEBOOK_CATEGORY_NOT_FOUND', '分类不存在，请刷新')
    if column.inactive == (not enabled) and dest.id == old.id:
        return {
            'offering_id': offering_id, 'destructive': False, 'requires_confirmation': False,
            'confirmation_token': None, 'confirmation_expires_at': None,
            'affected_columns': [], 'affected_entries': [], 'affected_entries_total': 0,
            'affected_entries_truncated': False, 'affected_entry_state_counts': {},
            'affected_student_count': 0, 'history_boundary': empty_history,
            'impact': {
                'destructive': False, 'requires_confirmation': False,
                'affected_columns': [], 'affected_entries': [], 'affected_entries_total': 0,
                'history_boundary': deepcopy(empty_history),
            },
        }
    if enabled:
        _require_category_space(db, dest.id, current=False)
    draft = calculate(db, book)
    entries = query_rows(db, select(GradebookEntry).where(GradebookEntry.column_id == column.id), False)
    impact = _binding_impact_data(
        db, book, column, old, dest, kind=kind, ident=ident, enabled=enabled,
        draft=draft, entries=entries,
    )
    token = expires_at = None
    if impact['requires_confirmation']:
        fingerprint = _binding_fingerprint(offering_id, book.revision, actor.id, column.id,
                                           kind, ident, enabled, dest.id)
        token, expires_at = _issue_confirmation_token({
            'op': 'binding', 'offering_id': offering_id, 'actor_id': actor.id,
            'expected_revision': book.revision, 'fingerprint': fingerprint,
        })
    result = {
        'offering_id': offering_id, **impact,
        'confirmation_token': token, 'confirmation_expires_at': expires_at,
    }
    result['impact'] = {key: deepcopy(value) for key, value in impact.items()}
    return result


_SOURCE_MODELS = {'assignment': Assignment, 'exam': Exam, 'experiment': OfferingExperiment}


def _draft_target_rows(db, columns, offering_id):
    # Only the non-locking preview uses this map. A publication still follows
    # the established ordering for acquiring each source and delivery lock.
    rows = {}
    for kind, model in _SOURCE_MODELS.items():
        ids = {col.source_id for col in columns if col.source_kind == kind}
        if ids:
            query = select(model).where(model.offering_id == offering_id, model.id.in_(ids))
            rows.update(((kind, task.id), task) for task in db.scalars(query))
    return rows


def source_target(db, kind, ident, offering_id, *, lock=False):
    model = _SOURCE_MODELS.get(kind)
    if not model: return None
    query = select(model).where(model.id == ident)
    if lock: query = query.with_for_update().execution_options(populate_existing=True)
    return _checked_source(db.scalar(query), kind, offering_id)


def _checked_source(source, kind, offering_id):
    if not source or source.offering_id != offering_id:
        raise api_error(422, 'GRADE_SOURCE_SCOPE', '成绩来源必须属于当前授课实例')
    if kind == 'exam' and source.makeup_for_id:
        raise api_error(422, 'GRADE_SOURCE_SCOPE', '补考只能合并至正考')
    if source.status != 'published':
        raise api_error(422, 'GRADE_SOURCE_UNPUBLISHED', '只能绑定已发布的班级教学活动')
    return source


def _has_makeup(db, original_ids):
    # The offering lock serializes these writers, but authentication can have
    # opened an older InnoDB snapshot. Check the indexed link with a current read.
    return db.scalar(select(Exam.id).where(Exam.makeup_for_id.in_(original_ids))
                     .limit(1).with_for_update(read=True)) is not None


def save_config(db, offering_id, actor, payload):
    book = lock_book(db, offering_id, actor, payload.expected_revision, create=True)
    for category in payload.categories:
        for column in category.columns:
            if column.source_kind != 'manual': source_target(db, column.source_kind, column.source_id, offering_id, lock=True)
    old_categories, old_columns = categories(db, book, lock=True)
    category_map = {row.key: row for row in old_categories}
    column_map = {row.key: row for row in old_columns}
    keep_category_keys = {cfg.key for cfg in payload.categories}
    keep_column_keys = {col.key for cfg in payload.categories for col in cfg.columns}
    for hidden in db.scalars(select(GradebookColumn).where(
            GradebookColumn.gradebook_id == book.id, GradebookColumn.inactive.is_(True))):
        if hidden.key in keep_column_keys or any((c.source_kind, c.source_id) == (hidden.source_kind, hidden.source_id)
                                                for group in payload.categories for c in group.columns):
            raise api_error(409, 'COLUMN_DISABLED', '该分项已停用，请从任务发布页重新启用')
        if db.get(GradebookCategory, hidden.category_id).key not in keep_category_keys:
            raise api_error(409, 'COLUMN_DISABLED', '此栏目含停用分项，请先恢复并移动该分项')
    retained = {c.source_id for group in payload.categories for c in group.columns if c.source_kind == 'exam'}
    removed = {c.source_id for c in old_columns if c.source_kind == 'exam'} - retained
    if removed and _has_makeup(db, removed):
        raise api_error(409, 'MAKEUP_BOUND', '不能移除已关联补考的正考')
    impact = _config_impact_data(
        db, book, payload.categories, old_categories=old_categories, old_columns=old_columns,
        reported_revision=payload.expected_revision,
        # expected_revision==0 只有在本次请求首次建册时才可能成功。
        initializing=payload.expected_revision == 0,
    )
    confirmed = not impact['requires_confirmation']
    if impact['requires_confirmation']:
        fingerprint = _configuration_fingerprint(
            offering_id, payload.expected_revision, actor.id, payload.categories,
        )
        confirmed = _verify_confirmation_token(
            payload.confirmation, operation='config', offering_id=offering_id, actor_id=actor.id,
            expected_revision=payload.expected_revision, fingerprint=fingerprint,
        )
        if not confirmed:
            token, expires_at = _issue_confirmation_token({
                'op': 'config', 'offering_id': offering_id, 'actor_id': actor.id,
                'expected_revision': payload.expected_revision, 'fingerprint': fingerprint,
            })
            message = (f'此配置将删除或换绑 {len(impact["affected_columns"])} 个分项，'
                       f'影响 {impact["affected_entries_total"]} 条未发布草稿记录。'
                       '官方历史快照保持不变；请核对影响后携带确认令牌重试。')
            fields = {
                'confirmation': [token], 'confirmation_expires_at': expires_at,
                'impact': _confirmation_payload(
                    impact, offering_id=offering_id, expected_revision=payload.expected_revision),
                'history_boundary': deepcopy(impact['history_boundary']),
            }
            raise api_error(409, 'GRADEBOOK_CONFIG_CONFIRM', message, fields=fields)
    removed_columns = [c for c in old_columns if c.key not in keep_column_keys]
    if removed_columns:
        # 先删被移除的分项：否则把它的来源改绑给别的分项时会撞 uq_gradebook_column_source。
        db.execute(delete(GradebookEntry).where(GradebookEntry.column_id.in_([c.id for c in removed_columns])))
        db.execute(delete(GradebookColumn).where(GradebookColumn.id.in_([c.id for c in removed_columns])))
        db.flush()
    reassigned = [column_map[col_cfg.key] for cfg in payload.categories for col_cfg in cfg.columns
                  if col_cfg.key in column_map
                  and (column_map[col_cfg.key].source_kind, column_map[col_cfg.key].source_id)
                  != (col_cfg.source_kind, col_cfg.source_id)]
    if reassigned:
        # 全部先置空再统一改绑：同一请求里交换两个分项的来源也不会中途撞唯一约束。
        db.execute(delete(GradebookEntry).where(GradebookEntry.column_id.in_([c.id for c in reassigned])))
        db.execute(update(GradebookColumn).where(GradebookColumn.id.in_([c.id for c in reassigned]))
                   .values(source_kind='manual', source_id=None))
        db.flush()
    for pos, cfg in enumerate(payload.categories):
        category = category_map.get(cfg.key)
        if not category:
            category = GradebookCategory(gradebook_id=book.id, key=cfg.key)
            db.add(category)
        category.title, category.weight, category.position = cfg.title, cfg.weight, pos
        category.weight_mode = cfg.weight_mode
        db.flush()
        for index, col_cfg in enumerate(cfg.columns):
            column = column_map.get(col_cfg.key)
            is_new = column is None
            if is_new:
                column = GradebookColumn(gradebook_id=book.id, key=col_cfg.key)
                db.add(column)
            column.category_id, column.title = category.id, col_cfg.title
            # Every save derives weight and status from the selected mode. Equal
            # mode ignores and clears stale custom ratios; custom mode marks each
            # missing ratio pending, including columns that existed before the save.
            column.weight = col_cfg.weight if cfg.weight_mode == 'custom' else None
            column.allocation_status = (
                'allocated' if cfg.weight_mode == 'equal' or col_cfg.weight is not None
                else 'pending'
            )
            column.source_kind, column.source_id = col_cfg.source_kind, col_cfg.source_id
            column.selection, column.position = col_cfg.selection, index
            db.flush()
    # Only delete locked categories from this book. A negative range DELETE
    # can scan and lock a concurrent teacher's newly seeded categories.
    for category in old_categories:
        if category.key not in keep_category_keys:
            db.delete(category)
    db.flush()
    audit(db, actor.id, 'gradebook.configure', 'offering', offering_id,
          changes={'revision': book.revision, 'categories': sorted(keep_category_keys),
                   'confirmation_used': bool(impact['requires_confirmation']),
                   'affected_entries': impact['affected_entries_total'],
                   'affected_columns': [item['key'] for item in impact['affected_columns']],
                   'history_boundary': impact['history_boundary']})
    return book


def free_column_key(db, gradebook_id, base):
    key, suffix = base[:60], 1
    while db.scalar(select(GradebookColumn.id).where(GradebookColumn.gradebook_id == gradebook_id,
                                                     GradebookColumn.key == key)) is not None:
        suffix += 1
        key = f'{base[:58]}-{suffix}'
    return key


def bound_column(db, offering_id, source_kind, source_id, *, current=False):
    # Read both sides together: the gradebook itself may also have been created
    # after this request's snapshot, before it acquired the offering lock.
    query = select(GradebookColumn).join(Gradebook, Gradebook.id == GradebookColumn.gradebook_id).where(
        Gradebook.offering_id == offering_id, GradebookColumn.source_kind == source_kind,
        GradebookColumn.source_id == source_id)
    if current:
        query = query.with_for_update(read=True).execution_options(populate_existing=True)
    return db.scalar(query)


def validate_makeup(db, exam, parent_id):
    if (not exam.offering_id or parent_id == exam.id
            or bound_column(db, exam.offering_id, 'exam', exam.id, current=True)):
        raise api_error(422, 'MAKEUP_INVALID', '请使用独立的班级试卷作为补考')
    parent = source_target(db, 'exam', parent_id, exam.offering_id, lock=True)
    column = bound_column(db, exam.offering_id, 'exam', parent_id, current=True)
    if not column or column.inactive or parent.makeup_for_id:
        raise api_error(422, 'MAKEUP_INVALID', '请选择同班已计入总评的正考')
    if db.scalar(select(Exam.id).where(Exam.makeup_for_id == parent_id, Exam.id != exam.id).with_for_update()):
        raise api_error(409, 'MAKEUP_EXISTS', '该正考已关联补考')


def _require_category_space(db, category_id, *, current=True):
    # 已有册须对第 30 个有效分项做当前读；仅本事务刚创建的册可直接读自己的写入。
    # 停用项不出现在可编辑配置中，不占名额。
    query = (select(GradebookColumn.id).where(
        GradebookColumn.category_id == category_id, GradebookColumn.inactive.is_(False))
        .order_by(GradebookColumn.id).offset(MAX_COLUMNS_PER_CATEGORY - 1).limit(1))
    last_slot = db.scalar(query.with_for_update() if current else query)
    if last_slot is not None:
        raise api_error(409, 'GRADEBOOK_CATEGORY_FULL',
                        f'该成绩分类最多计入 {MAX_COLUMNS_PER_CATEGORY} 个分项，请改选其他分类或取消计入总评')


def sync_binding(db, offering_id, actor_id, kind, ident, title, binding, default_key):
    enabled = binding is None or binding.enabled
    key = (binding and binding.category_key) or default_key
    if enabled and key:
        initial = _claim_initial_book(db, offering_id)
        if initial is not None:
            # Only the successful INSERT owns this uncommitted book. Its seed
            # contains manual columns only. Locking absent sources or scanning
            # the tail can lock index gaps shared with an unrelated first writer.
            return _append_task_column(db, initial, actor_id, kind, ident, title, key, fresh=True)
    book = book_for(db, offering_id, lock=True)
    # A concurrent first binding may have created the book, category and column
    # together. Resolve all three from the state protected by the offering lock.
    column = bound_column(db, offering_id, kind, ident, current=True)
    if not column:
        if not enabled:
            return
        if not key:
            raise api_error(422, 'GRADEBOOK_CATEGORY_REQUIRED', '请选择计入总评的分类')
        return bind_task_column(db, offering_id, actor_id, source_kind=kind,
                                source_id=ident, title=title, category_key=key)
    if binding is None:
        return
    old = db.get(GradebookCategory, column.category_id, with_for_update={'read': True},
                 populate_existing=True)
    dest = old
    if enabled and binding.category_key:
        dest = db.scalar(select(GradebookCategory).where(
            GradebookCategory.gradebook_id == book.id, GradebookCategory.key == key)
            .with_for_update(read=True).execution_options(populate_existing=True))
        if dest is None:
            raise api_error(422, 'GRADEBOOK_CATEGORY_NOT_FOUND', '分类不存在，请刷新')
    if column.inactive == (not enabled) and dest.id == old.id:
        return
    if enabled:
        _require_category_space(db, dest.id)
    if not enabled and kind == 'exam' and _has_makeup(db, [ident]):
        raise api_error(409, 'MAKEUP_BOUND', '正考已关联补考，不能取消计入')
    draft = calculate(db, book, lock=True)
    entries = query_rows(db, select(GradebookEntry).where(GradebookEntry.column_id == column.id), True)
    before = '不计入' if column.inactive else old.title
    after = dest.title if enabled else '不计入'
    impact = _binding_impact_data(
        db, book, column, old, dest, kind=kind, ident=ident, enabled=enabled,
        draft=draft, entries=entries,
    )
    confirmed = not impact['requires_confirmation']
    if impact['requires_confirmation']:
        fingerprint = _binding_fingerprint(offering_id, book.revision, actor_id, column.id,
                                           kind, ident, enabled, dest.id)
        confirmed = _verify_confirmation_token(
            binding.confirmation, operation='binding', offering_id=offering_id,
            actor_id=actor_id, expected_revision=book.revision, fingerprint=fingerprint,
        )
    if not confirmed:
        fingerprint = _binding_fingerprint(offering_id, book.revision, actor_id, column.id,
                                           kind, ident, enabled, dest.id)
        token, expires_at = _issue_confirmation_token({
            'op': 'binding', 'offering_id': offering_id, 'actor_id': actor_id,
            'expected_revision': book.revision, 'fingerprint': fingerprint,
        })
        message = (f'将「{title}」从「{before}」改为「{after}」，涉及 {len(draft["rows"])} 人、'
                   f'{len(entries)} 条人工记录。等权栏目会重新分配比例，自定义栏目需核对权重。'
                   '保留原始成绩与已发布版本，确认修改草稿？')
        fields = {
            'confirmation': [token], 'confirmation_expires_at': expires_at,
            'impact': {**impact, 'confirmation_token': token},
            'history_boundary': deepcopy(impact['history_boundary']),
        }
        raise api_error(409, 'GRADEBOOK_BINDING_CONFIRM', message, fields=fields)
    column.inactive = not enabled
    column.category_id = dest.id
    if enabled:
        column.weight = None
        column.allocation_status = 'pending' if dest.weight_mode == 'custom' else 'allocated'
    book.revision += 1
    audit(db, actor_id, 'gradebook.rebind', 'gradebook', book.id,
          changes={'column': column.key, 'from': before, 'to': after, 'revision': book.revision,
                   'confirmation_used': bool(impact['requires_confirmation']),
                   'affected_entries': impact['affected_entries_total'],
                   'history_boundary': impact['history_boundary']})
    db.flush()


def bind_task_column(db, offering_id, actor_id, *, source_kind, source_id, title, category_key):
    """把已发布任务登记为班级成绩册的自动分项；同一任务重复发布不会产生第二列。"""
    book = book_for(db, offering_id, lock=True)
    if book is None:
        book = Gradebook(offering_id=offering_id, revision=1)
        db.add(book); db.flush()
        seed_book(db, book)
    existing = db.scalar(select(GradebookColumn).where(GradebookColumn.gradebook_id == book.id,
        GradebookColumn.source_kind == source_kind, GradebookColumn.source_id == source_id))
    if existing: return existing
    return _append_task_column(db, book, actor_id, source_kind, source_id, title, category_key)


def _append_task_column(db, book, actor_id, source_kind, source_id, title, category_key, *, fresh=False):
    category_query = select(GradebookCategory).where(
        GradebookCategory.gradebook_id == book.id, GradebookCategory.key == category_key)
    tail = (select(GradebookColumn.position).where(GradebookColumn.gradebook_id == book.id)
            .order_by(GradebookColumn.position.desc()).limit(1))
    if not fresh:
        # A prior writer may have committed after this transaction's snapshot.
        # This includes losing the initial INSERT to the offering's unique key.
        category_query = category_query.with_for_update(read=True).execution_options(populate_existing=True)
        tail = tail.with_for_update(read=True)
    category = db.scalar(category_query)
    if category is None:
        raise api_error(422, 'GRADEBOOK_CATEGORY_NOT_FOUND', '成绩册没有该分类，请先在成绩册栏目中补充分类')
    _require_category_space(db, category.id, current=not fresh)
    position = db.scalar(tail) or 0
    column = GradebookColumn(gradebook_id=book.id, category_id=category.id,
        key=free_column_key(db, book.id, f'{source_kind}-{source_id}'), title=(title or '自动分项').strip()[:120],
        weight=None, source_kind=source_kind, source_id=source_id, selection='highest', position=position + 1,
        auto_bound=True, bound_at=utc_now(), bound_by_id=actor_id,
        allocation_status='pending' if category.weight_mode == 'custom' else 'allocated')
    db.add(column); db.flush()
    # 新分项改变了成绩单草稿：递增修订号，避免教师拿旧修订号保存栏目时把自动分项删掉。
    db.execute(update(Gradebook).where(Gradebook.id == book.id).values(revision=Gradebook.revision + 1))
    db.flush()
    audit(db, actor_id, 'gradebook.bind', 'gradebook', book.id,
          changes={'column': column.key, 'source_kind': source_kind, 'source_id': source_id,
                   'category': category_key, 'allocation_status': column.allocation_status})
    return column


def restore_course_default(db, offering_id, actor, payload):
    """按课程模板重建本班栏目：模板只含分类与规则，不含任务 ID。"""
    config = ConfigUpdate(expected_revision=payload.expected_revision,
                          categories=book_config_for(db, offering_id),
                          confirmation=payload.confirmation)
    book = save_config(db, offering_id, actor, config)
    audit(db, actor.id, 'gradebook.restore_course_default', 'offering', offering_id, reason=payload.reason,
          changes={'revision': book.revision, 'confirmation_used': bool(payload.confirmation)})
    return book


def roster(db, offering_id, *, lock=False):
    # Membership rows serialize roster changes; student identity rows stay
    # unlocked so administrative account writes never wait on grade reads.
    # F05：总评名单以本班有效 OfferingEnrollment 为事实源，不因账号角色变动静默丢失已入班学生。
    members = query_rows(db, select(OfferingEnrollment).where(OfferingEnrollment.offering_id == offering_id,
        OfferingEnrollment.status == 'active').order_by(OfferingEnrollment.student_id), lock)
    if not members:
        return []
    return list(db.scalars(select(User).where(User.id.in_([m.student_id for m in members]))
                           .order_by(User.student_no, User.id)))


def require_student(db, offering_id, student_id, *, lock=False):
    query = select(OfferingEnrollment.id).where(
        OfferingEnrollment.offering_id == offering_id, OfferingEnrollment.student_id == student_id,
        OfferingEnrollment.status == 'active')
    found = db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    if found is None: raise api_error(422, 'GRADEBOOK_STUDENT_SCOPE', '学生不在当前授课实例')


def _try_grade_insert(db, constraint, write, *args):
    # A repeatable-read snapshot can miss an already committed grade. Roll
    # back only this batch, then let the caller re-read the actual cells
    # under the original book lock. Never retry a different integrity error.
    from sqlalchemy.exc import IntegrityError
    try:
        with db.begin_nested():
            write(db, *args)
        return True
    except IntegrityError as exc:
        if not db.is_active or exc.orig.args[:1] != (1062,) or constraint not in str(exc.orig):
            raise
        return False


def update_entries(db, offering_id, actor, payload):
    book = lock_book(db, offering_id, actor, payload.expected_revision)
    columns = {c.key: c for c in categories(db, book, lock=True)[1]}
    from app.services.audience_service import effective_student_ids
    audiences, members, edits = {}, set(), []
    for change in payload.entries:
        if change.student_id not in members:
            require_student(db, offering_id, change.student_id, lock=True)
            members.add(change.student_id)
        column = columns.get(change.column_key)
        if not column: raise api_error(422, 'GRADEBOOK_COLUMN_NOT_FOUND', '成绩栏目不存在')
        if column.source_kind in ('exam', 'assignment') and change.state != 'auto':
            if column.id not in audiences:
                audiences[column.id] = effective_student_ids(db, task_type=column.source_kind,
                    task_id=column.source_id, course=None, current=True)
            assigned = change.student_id in audiences[column.id]
            if not assigned and column.source_kind == 'exam':
                target = source_target(db, 'exam', column.source_id, offering_id, lock=True)
                assigned = _assigned_makeup(db, target, change.student_id, None, True) is not None
            if not assigned:
                raise api_error(422, 'GRADE_NOT_ASSIGNED', '未安排此任务，不能录入成绩或确认缺交')
        if change.state == 'auto' and column.source_kind == 'manual':
            raise api_error(422, 'GRADEBOOK_SOURCE_REQUIRED', '人工栏目不能自动取分')
        if change.state == 'scored' and column.source_kind != 'manual' and not (change.reason and change.reason.strip()):
            raise api_error(422, 'GRADEBOOK_REASON_REQUIRED', '覆盖来源成绩必须填写调分原因')
        edits.append((column, change))

    # InnoDB locks gaps even for a point FOR UPDATE that found nothing.
    # On a new gradebook two unrelated classes can then block each other's
    # very first INSERT. Use a snapshot only to skip *absent* keys; existing
    # cells still need a current read for the before-value in the audit.
    if db.get_bind().dialect.name == 'mysql':
        students_by_column = {}
        for column, change in edits:
            students_by_column.setdefault(column.id, []).append(change.student_id)
        known = {(column_id, student_id) for column_id, students in students_by_column.items()
                 for student_id in db.scalars(select(GradebookEntry.student_id).where(
                     GradebookEntry.column_id == column_id, GradebookEntry.student_id.in_(students)))}
        if len(known) < len(edits) and _try_grade_insert(
                db, 'uq_gradebook_entry', _write_entries, book, actor, edits, known):
            return book
    _write_entries(db, book, actor, edits)
    return book


def _write_entries(db, book, actor, edits, known=None):
    for column, change in edits:
        entry = None
        if known is None or (column.id, change.student_id) in known:
            entry = db.scalar(select(GradebookEntry).where(GradebookEntry.column_id == column.id,
                                                           GradebookEntry.student_id == change.student_id)
                              .with_for_update().execution_options(populate_existing=True))
        if entry is None:
            entry = GradebookEntry(column_id=column.id, student_id=change.student_id)
            db.add(entry)
        before = {'state': entry.state, 'score': score_text(entry.score)}
        entry.state, entry.score, entry.reason = change.state, change.score, change.reason.strip() if change.reason else None
        entry.updated_by_id = actor.id
        audit(db, actor.id, 'gradebook.entry', 'gradebook', book.id, reason=entry.reason,
              changes={'student_id': change.student_id, 'column': column.key, 'before': before,
                       'state': change.state, 'score': score_text(change.score), 'revision': book.revision})
    db.flush()


def adjust(db, offering_id, actor, payload):
    book = lock_book(db, offering_id, actor, payload.expected_revision)
    require_student(db, offering_id, payload.student_id, lock=True)
    query = select(GradebookAdjustment).where(GradebookAdjustment.gradebook_id == book.id,
                                              GradebookAdjustment.student_id == payload.student_id)
    if (payload.score is not None and db.get_bind().dialect.name == 'mysql'
            and db.scalar(query.with_only_columns(GradebookAdjustment.id)) is None
            and _try_grade_insert(db, 'uq_gradebook_adjustment', _write_adjustment, book, actor, payload, None)):
        return book
    current = db.scalar(query.with_for_update().execution_options(populate_existing=True))
    _write_adjustment(db, book, actor, payload, current)
    return book


def _write_adjustment(db, book, actor, payload, current):
    previous = score_text(current.score) if current else None
    if payload.score is None:
        if current: db.delete(current)
    else:
        if current is None:
            current = GradebookAdjustment(gradebook_id=book.id, student_id=payload.student_id)
            db.add(current)
        current.score, current.reason, current.updated_by_id = payload.score, payload.reason, actor.id
    audit(db, actor.id, 'gradebook.adjust', 'gradebook', book.id, reason=payload.reason,
          changes={'student_id': payload.student_id, 'before': previous, 'after': score_text(payload.score), 'revision': book.revision})
    db.flush()


def pending(message, state='pending'):
    return {'state': state, 'score': None, 'message': message, 'source': None}


def source_result(score, evidence):
    value = decimal(score)
    if value < 0 or value > HUNDRED: raise api_error(422, 'INVALID_SOURCE_SCORE', '来源百分制成绩超出0至100范围')
    return {'state': 'scored', 'score': score_text(value), 'message': '', 'source': evidence}


def query_rows(db, query, lock):
    return db.scalars(query.with_for_update().execution_options(populate_existing=True) if lock else query).all()


def select_score(rows, selection):
    return max(rows, key=lambda row: (decimal(row.score), row.id)) if selection == 'highest' else max(rows, key=lambda row: row.id)


def _audience(db, kind, ident, source_rows, lock):
    if source_rows is not None:
        return source_rows['audience'][kind, ident]
    from app.services.audience_service import effective_student_ids
    return effective_student_ids(db, task_type=kind, task_id=ident, course=None, current=lock)


def _assigned_makeup(db, target, student_id, source_rows, lock):
    if source_rows is None:
        exams = query_rows(db, select(Exam).where(
            Exam.offering_id == target.offering_id, Exam.makeup_for_id == target.id,
            Exam.status == 'published'), lock)
        makeup = exams[0] if exams else None
    else:
        makeup = source_rows['makeup'].get(target.id)
    if makeup and student_id in _audience(db, 'exam', makeup.id, source_rows, lock):
        return makeup
    return None


def _source_assigned(db, kind, ident, target, student_id, source_rows, lock):
    """原考试或该原考试的补考安排包含该学生时，均视为已安排。"""
    if student_id in _audience(db, kind, ident, source_rows, lock):
        return True
    return kind == 'exam' and target is not None and _assigned_makeup(
        db, target, student_id, source_rows, lock) is not None


def source_score(db, column, offering_id, student_id, *, lock=False, missing_confirmed=False, target=None, source_rows=None):
    def fetch(bucket, key, query):
        return source_rows[bucket].get(key, []) if source_rows is not None else query_rows(db, query, lock)

    try:
        target = target or source_target(db, column.source_kind, column.source_id, offering_id, lock=lock)
    except HTTPException as exc:
        if exc.detail['code'] in ('GRADE_SOURCE_SCOPE', 'GRADE_SOURCE_UNPUBLISHED'):
            return pending('原成绩来源不可用，请重新确认分项；官方历史版本保留')
        raise
    if column.source_kind == 'assignment':
        questions = fetch('questions', target.id, select(JudgeQuestion).where(JudgeQuestion.assignment_id == target.id).order_by(JudgeQuestion.id))
        if not questions: return pending('作业尚无有效题目')
        earned, full, evidence = Decimal(0), Decimal(0), []
        for question in questions:
            maximum = decimal(getattr(question, 'max_score', 100))
            if maximum <= 0: return pending('题目满分必须大于0')
            rows = fetch('submissions', (question.id, student_id), select(Submission).where(Submission.question_id == question.id, Submission.student_id == student_id).order_by(Submission.id))
            if not rows:
                if not missing_confirmed: return pending('存在未提交题目，需要教师确认缺交', 'missing_pending')
                full += maximum
                evidence.append({'question_id': question.id, 'score': '0', 'max_score': str(maximum), 'confirmed_missing': True})
                continue
            if any(r.grading_status != 'completed' or r.score is None for r in rows): return pending('作业提交仍在评分或需要处理')
            valid, grades = [], {}
            for row in rows:
                grade_rows = fetch('code_grades', row.id, select(CodeGrade).where(CodeGrade.submission_id == row.id).order_by(CodeGrade.id))
                grade = grade_rows[0] if grade_rows else None
                if grade and grade.mode == 'active' and (grade.status in ('pending', 'queued', 'running')
                        or (not has_manual_final(row) and (grade.status != 'completed' or grade.needs_teacher_review))):
                    return pending('作业AI评分尚未公开完成')
                grades[row.id] = grade
                valid.append(row)
            chosen = select_score(valid, column.selection)
            if not Decimal(0) <= decimal(chosen.score) <= maximum:
                raise api_error(422, 'INVALID_SOURCE_SCORE', '题目来源分数超过该题满分')
            earned += decimal(chosen.score); full += maximum
            chosen_grade = grades[chosen.id]
            evidence.append({'question_id': question.id, 'submission_id': chosen.id, 'score': str(chosen.score),
                             'max_score': str(maximum), 'updated_at': str(chosen.updated_at),
                             'code_grade_id': chosen_grade.id if chosen_grade else None,
                             'rubric_id': chosen_grade.rubric_id if chosen_grade else None,
                             'result_revision': chosen.result_revision,
                             'manual_review': (chosen.result_details or {}).get('manual_review')})
        return source_result(earned / full * HUNDRED, {'kind': 'assignment', 'id': target.id, 'selection': column.selection,
                             'task_updated_at': str(target.updated_at), 'questions': evidence})
    if column.source_kind == 'exam':
        from app.services.exam_service import _frozen_exam_max_score

        def result_for(exam, submission):
            if not exam.show_score_after_grading:
                return pending('考试成绩尚未公开')
            if submission is None:
                if exam.end_at and as_utc(exam.end_at) > utc_now():
                    return pending('考试尚未结束')
                return (source_result(0, {'kind': 'exam', 'id': exam.id, 'confirmed_missing': True})
                        if missing_confirmed else pending('考试未参加，需要教师确认缺交', 'missing_pending'))
            if submission.status != 'graded' or submission.score is None:
                return pending('考试尚未评分完成')
            # Older regrades may have left the parent marked graded.
            unsettled = (source_rows['unsettled_exam_ids'] if source_rows is not None
                         else unsettled_exam_ids(db, [submission.id], lock=lock))
            if submission.id in unsettled:
                return pending('考试 AI 重评尚未完成或需要教师复核')
            full = _frozen_exam_max_score(submission)
            if not submission.grading_version_map:
                full = sum((decimal(q.points) for q in fetch('exam_questions', exam.id,
                           select(ExamQuestion).where(ExamQuestion.exam_id == exam.id))), Decimal(0))
            if not full or full <= 0:
                return pending('考试满分必须大于0')
            earned, maximum = decimal(submission.score), decimal(full)
            if not 0 <= earned <= maximum:
                # 保留原始成绩供教师复核，沿用来源未就绪的发布门禁。
                return pending(f'考试得分 {earned} 不在 0 至满分 {maximum} 范围内，请复核原答卷')
            return source_result(earned / maximum * HUNDRED, {
                'kind': 'exam', 'id': exam.id, 'submission_id': submission.id,
                'score': str(submission.score), 'max_score': str(full),
                'updated_at': str(submission.updated_at), 'graded_at': str(submission.graded_at)})

        original_assigned = student_id in _audience(db, 'exam', target.id, source_rows, lock)
        rows = fetch('exams', (target.id, student_id), select(ExamSubmission).where(
            ExamSubmission.exam_id == target.id, ExamSubmission.student_id == student_id)) if original_assigned else []
        original = result_for(target, rows[0] if rows else None) if original_assigned else {
            'state': 'pending', 'score': None, 'message': '', 'source': None}
        makeup = _assigned_makeup(db, target, student_id, source_rows, lock)
        if not makeup:
            if original_assigned:
                return original
            return pending('未安排，不计入本栏权重', 'not_assigned')
        attempts = fetch('exams', (makeup.id, student_id), select(ExamSubmission).where(
            ExamSubmission.exam_id == makeup.id, ExamSubmission.student_id == student_id))
        if not attempts:
            if not makeup.end_at or as_utc(makeup.end_at) > utc_now():
                return pending('等待补考')
            if not original_assigned:
                if not missing_confirmed:
                    return pending('补考未参加，需要教师确认缺交', 'missing_pending')
                return source_result(0, {'kind': 'exam', 'id': makeup.id,
                                         'submission_id': None, 'confirmed_missing': True,
                                         'makeup_for_id': target.id, 'original_assigned': False})
            if original['source']:
                original['source']['makeup'] = {'id': makeup.id, 'status': 'absent'}
                original['message'] = '补考缺考，保留正考成绩'
            return original
        retake = result_for(makeup, attempts[0])
        if retake['score'] is None:
            return retake
        if not original_assigned:
            retake_percent = decimal(retake['score'])
            score = Decimal(60) if makeup.makeup_rule == 'capped' and retake_percent >= 60 else retake_percent
            evidence = dict(retake['source'] or {'kind': 'exam', 'id': makeup.id})
            evidence.update(original_assigned=False, makeup_for_id=target.id,
                            rule=makeup.makeup_rule, makeup_percent=retake['score'])
            return source_result(score, evidence)
        if original['score'] is None:
            return original
        first, second = decimal(original['score']), decimal(retake['score'])
        if makeup.makeup_rule == 'replace':
            score = second
        elif makeup.makeup_rule == 'capped':
            score = max(first, min(second, Decimal(60)))
        else:
            score = max(first, second)
        evidence = original['source']
        evidence.update(makeup=retake['source'], rule=makeup.makeup_rule,
                        original_percent=original['score'], makeup_percent=retake['score'])
        return source_result(score, evidence)
    query = select(ExperimentRecord).where(ExperimentRecord.offering_id == offering_id, ExperimentRecord.student_id == student_id)
    query = query.where(ExperimentRecord.lesson_id == target.entry_id) if target.entry_kind == 'lesson' else query.where(ExperimentRecord.module_id == target.entry_id)
    records = fetch('records', (target.entry_kind, target.entry_id, student_id), query.order_by(ExperimentRecord.id))
    if len(records) != 1:
        if not records and missing_confirmed: return source_result(0, {'kind': 'experiment', 'id': target.id, 'confirmed_missing': True})
        return pending('实验尚未提交或归属不唯一，需要教师确认', 'missing_pending')
    record = records[0]
    bindings = fetch('bindings', record.id, select(LabRecord).where(LabRecord.record_id == record.id))
    binding = bindings[0] if bindings else None
    if binding:
        # A previous selected score is not a final course result while a newer
        # formal submission is still grading or awaiting infrastructure review.
        states = fetch('states', record.id, select(LabSubmission).join(ExperimentSubmission,
            ExperimentSubmission.id == LabSubmission.submission_id)
            .where(ExperimentSubmission.record_id == record.id).order_by(LabSubmission.submission_id))
        grade_ids = [state.published_grade_id for state in states if state.published_grade_id]
        grade_rows = ([grade for ident in sorted(set(grade_ids)) for grade in source_rows['lab_grades'].get(ident, [])]
                      if source_rows is not None else query_rows(db, select(LabGradeRevision)
                          .where(LabGradeRevision.id.in_(grade_ids)).order_by(LabGradeRevision.id), lock)) if grade_ids else []
        grades = {grade.id: grade for grade in grade_rows}
        for state in states:
            published = grades.get(state.published_grade_id)
            if (state.review_requested or not published or not published.published_at
                    or published.submission_id != state.submission_id):
                runs = fetch('runs', state.current_run_id, select(LabRun).where(LabRun.id == state.current_run_id)) if state.current_run_id else []
                run = runs[0] if runs else None
                if run and run.status in ('queued', 'running', 'recovering'):
                    return pending('实验新提交仍在评分，完成后再确认总评')
                return pending('正式实验成绩尚未公开完成或基础设施失败，请完成复核或明确调分')
        if not binding.selected_submission_id:
            if missing_confirmed and not fetch('experiment_submissions', record.id, select(ExperimentSubmission).where(ExperimentSubmission.record_id == record.id).limit(1)):
                return source_result(0, {'kind': 'experiment', 'id': target.id, 'record_id': record.id, 'confirmed_missing': True})
            return pending('实验尚无平台选定成绩')
        selected = fetch('selected', binding.selected_submission_id, select(ExperimentSubmission).where(ExperimentSubmission.id == binding.selected_submission_id))
        if not selected or selected[0].record_id != record.id: return pending('实验选定记录无效')
        state = next((state for state in states if state.submission_id == selected[0].id), None)
        grade = grades.get(state.published_grade_id) if state else None
        if not grade or not grade.published_at or grade.submission_id != selected[0].id or state.review_requested:
            return pending('实验选定成绩尚未发布或等待复核')
        return source_result(grade.total, {'kind': 'experiment', 'id': target.id, 'record_id': record.id,
                             'submission_id': selected[0].id, 'grade_revision_id': grade.id,
                             'assessment_id': grade.assessment_id, 'selection': 'platform_selected',
                             'published_at': str(grade.published_at), 'score': str(grade.total)})
    submissions = fetch('experiment_submissions', record.id, select(ExperimentSubmission).where(ExperimentSubmission.record_id == record.id).order_by(ExperimentSubmission.id))
    if not submissions:
        return source_result(0, {'kind': 'experiment', 'id': target.id, 'confirmed_missing': True}) if missing_confirmed else pending('实验未提交，需要教师确认缺交', 'missing_pending')
    if any(s.score is None or s.reviewed_at is None for s in submissions): return pending('实验尚未完成教师评分')
    chosen = select_score(submissions, column.selection)
    return source_result(chosen.score, {'kind': 'experiment', 'id': target.id, 'record_id': record.id,
                         'submission_id': chosen.id, 'reviewed_at': str(chosen.reviewed_at), 'selection': column.selection})


def effective_units(included):
    """没给栏目内比例的分项按同类均分：单位取已给比例分项的均值，全都没给则取 1。"""
    explicit = [column.weight for column in included if column.weight is not None and column.weight > 0]
    unit = sum(explicit, Decimal(0)) / len(explicit) if explicit else Decimal(1)
    return {column.key: (column.weight if column.weight is not None else unit) for column in included}


def gradebook_change_times(db, book):
    """One class-bounded audit query covers configuration and removed adjustments."""
    events = db.execute(select(AuditEvent.action, AuditEvent.changes, AuditEvent.created_at).where(or_(
        (AuditEvent.target_type == 'offering') & (AuditEvent.target_id == str(book.offering_id))
        & (AuditEvent.action == 'gradebook.configure'),
        (AuditEvent.target_type == 'gradebook') & (AuditEvent.target_id == str(book.id))
        & (AuditEvent.action.in_(['gradebook.bind', 'gradebook.adjust'])),
    )))
    whole_book, students = [], {}
    for action, changes, created_at in events:
        if action == 'gradebook.adjust':
            student_id = (changes or {}).get('student_id')
            if student_id is not None:
                students.setdefault(str(student_id), []).append(created_at)
        else:
            whole_book.append(created_at)
    return whole_book, students


def source_change_times(db, column, target, student_id, source_rows, *, lock=False):
    """Times of records that can affect this student's current source, including pending work."""
    if target is None or column.source_kind == 'manual':
        return []
    def fetch(bucket, key, query):
        return source_rows[bucket].get(key, []) if source_rows is not None else query_rows(db, query, lock)

    times = []
    if column.source_kind == 'assignment':
        for question in fetch('questions', target.id, select(JudgeQuestion).where(JudgeQuestion.assignment_id == target.id)):
            for submission in fetch('submissions', (question.id, student_id), select(Submission).where(
                    Submission.question_id == question.id, Submission.student_id == student_id)):
                times.append(submission.updated_at)
                times.extend(grade.updated_at for grade in fetch('code_grades', submission.id,
                             select(CodeGrade).where(CodeGrade.submission_id == submission.id)))
    elif column.source_kind == 'exam':
        for submission in fetch('exams', (target.id, student_id), select(ExamSubmission).where(
                ExamSubmission.exam_id == target.id, ExamSubmission.student_id == student_id)):
            times.extend((submission.updated_at, submission.graded_at))
        makeup = _assigned_makeup(db, target, student_id, source_rows, lock)
        if makeup:
            for attempt in fetch('exams', (makeup.id, student_id), select(ExamSubmission).where(
                    ExamSubmission.exam_id == makeup.id, ExamSubmission.student_id == student_id)):
                times.extend((attempt.updated_at, attempt.graded_at))
    else:
        key = (target.entry_kind, target.entry_id, student_id)
        records = select(ExperimentRecord).where(ExperimentRecord.student_id == student_id,
                                                  ExperimentRecord.offering_id == target.offering_id)
        records = records.where(ExperimentRecord.lesson_id == target.entry_id) if target.entry_kind == 'lesson' \
            else records.where(ExperimentRecord.module_id == target.entry_id)
        for record in fetch('records', key, records):
            times.extend(binding.updated_at for binding in fetch('bindings', record.id,
                         select(LabRecord).where(LabRecord.record_id == record.id)))
            for submission in fetch('experiment_submissions', record.id,
                                    select(ExperimentSubmission).where(ExperimentSubmission.record_id == record.id)):
                times.extend((submission.submitted_at, submission.reviewed_at, submission.updated_at))
            states = select(LabSubmission).join(ExperimentSubmission, ExperimentSubmission.id == LabSubmission.submission_id) \
                .where(ExperimentSubmission.record_id == record.id)
            for state in fetch('states', record.id, states):
                times.append(state.updated_at)
                if state.published_grade_id:
                    times.extend(grade.published_at for grade in fetch('lab_grades', state.published_grade_id,
                                 select(LabGradeRevision).where(LabGradeRevision.id == state.published_grade_id)))
                if state.current_run_id:
                    times.extend(run.updated_at for run in fetch('runs', state.current_run_id,
                                 select(LabRun).where(LabRun.id == state.current_run_id)))
    return times


def calculate(db, book, *, lock=False):
    groups, columns = categories(db, book, lock=lock)
    # Global lock order: membership first, then source tasks, experiment
    # records, deliveries and finally their child rows. Locking a delivery
    # before the record would deadlock with a student's formal submission.
    students = roster(db, book.offering_id, lock=lock)
    targets = {}
    loaded = None if lock else _draft_target_rows(db, columns, book.offering_id)
    for col in columns:
        if col.source_kind == 'manual': continue
        try:
            if loaded is None:
                targets[col.id] = source_target(db, col.source_kind, col.source_id, book.offering_id)
            else:
                task = loaded.get((col.source_kind, col.source_id))
                targets[col.id] = _checked_source(task, col.source_kind, book.offering_id)
        except HTTPException as exc:
            if exc.detail['code'] not in ('GRADE_SOURCE_SCOPE', 'GRADE_SOURCE_UNPUBLISHED'): raise
            targets[col.id] = None
    if lock:
        for kind in ('assignment', 'exam'):
            refreshed = {}
            for col in columns:
                if col.source_kind != kind or targets.get(col.id) is None: continue
                if col.source_id not in refreshed:
                    refreshed[col.source_id] = source_target(db, kind, col.source_id, book.offering_id, lock=True)
                targets[col.id] = refreshed[col.source_id]
        experiment_targets = {col.source_id: targets[col.id] for col in columns
                              if col.source_kind == 'experiment' and targets.get(col.id) is not None}
        if experiment_targets and students:
            lessons = [target.entry_id for target in experiment_targets.values() if target.entry_kind == 'lesson']
            modules = [target.entry_id for target in experiment_targets.values() if target.entry_kind == 'module']
            if lessons or modules:
                record_stmt = select(ExperimentRecord.id).where(
                    ExperimentRecord.offering_id == book.offering_id,
                    ExperimentRecord.student_id.in_([student.id for student in students]),
                    or_(ExperimentRecord.lesson_id.in_(lessons), ExperimentRecord.module_id.in_(modules)))
                # Lock records in ID order before any delivery row.
                list(db.scalars(record_stmt.order_by(ExperimentRecord.id).with_for_update()))
            refreshed = {target_id: source_target(db, 'experiment', target_id, book.offering_id, lock=True)
                         for target_id in sorted(experiment_targets)}
            for col in columns:
                if col.source_kind == 'experiment' and col.source_id in refreshed:
                    targets[col.id] = refreshed[col.source_id]
    entries = {(e.column_id, e.student_id): e for e in query_rows(db, select(GradebookEntry).where(
        GradebookEntry.column_id.in_([c.id for c in columns])), lock)}
    adjustments = {a.student_id: a for a in query_rows(db, select(GradebookAdjustment).where(GradebookAdjustment.gradebook_id == book.id), lock)}
    rows, blockers = [], []
    group_key_by_id = {group.id: group.key for group in groups}
    # 待分配比例的自动分项不参与草稿计算（不静默改动原比例），并由发布门禁拦住。
    for col in columns:
        if col.allocation_status == 'pending':
            blockers.append(_blocker(
                'UNALLOCATED_WEIGHTS',
                f'自动关联分项「{col.title}」尚未分配栏目内比例，确认分配后才能发布正式总评',
                column=col.key, category=group_key_by_id.get(col.category_id)))
    source_rows = preload_sources(db, columns, targets, book.offering_id, [s.id for s in students], lock=lock)
    for group in groups:
        active = [c for c in columns if c.category_id == group.id]
        if group.weight and group.weight_mode == 'custom' and sum(c.weight or 0 for c in active) != HUNDRED:
            blockers.append(_blocker('CATEGORY_WEIGHTS_INCOMPLETE', '请重新分配栏目内比例至100%',
                                     category=group.key))
    book_times, student_times = gradebook_change_times(db, book)
    for student in students:
        cells, results, total, valid = {}, [], Decimal(0), True
        changed_at = [*book_times, *student_times.get(str(student.id), [])]
        for group in groups:
            children = [c for c in columns if c.category_id == group.id]
            for col in children:
                entry = entries.get((col.id, student.id))
                if entry:
                    changed_at.append(entry.updated_at)
                changed_at.extend(source_change_times(db, col, targets.get(col.id), student.id, source_rows, lock=lock))
                # 自动分项的 cell.state 是「当前有效状态」，可能来自来源尚未就绪；
                # entry_state 才是教师真正保存的覆盖状态。前端据此判断默认值，
                # 避免把「考试成绩尚未公开」误保存成人工待评分。
                entry_state = entry.state if entry else None
                if col.source_kind != 'manual' and targets.get(col.id) is None:
                    item = pending('原成绩来源不可用，请重新确认分项；官方历史版本保留')
                elif (col.source_kind in ('assignment', 'exam') and
                      not _source_assigned(db, col.source_kind, col.source_id, targets.get(col.id),
                                           student.id, source_rows, lock)):
                    item = pending('未安排，不计入本栏权重', 'not_assigned')
                    item['source'] = {'kind': col.source_kind, 'id': col.source_id,
                                      'offering_id': book.offering_id, 'assigned': False}
                elif entry and entry.state == 'missing' and col.source_kind != 'manual':
                    item = source_score(db, col, book.offering_id, student.id, lock=lock, missing_confirmed=True, target=targets[col.id], source_rows=source_rows)
                    if item['source']: item['source']['missing_confirmation_reason'] = entry.reason
                elif entry and entry.state not in ('auto', 'pending'):
                    item = {'state': entry.state, 'score': score_text(entry.score) if entry.state == 'scored' else '0.00' if entry.state == 'missing' else None,
                            'message': entry.reason or '', 'source': {'kind': 'manual', 'entry_id': entry.id, 'updated_at': str(entry.updated_at), 'reason': entry.reason}}
                elif entry and entry.state == 'pending': item = pending('教师标记为待评分')
                elif col.source_kind == 'manual': item = pending('人工成绩待录入')
                else: item = source_score(db, col, book.offering_id, student.id, lock=lock, target=targets[col.id], source_rows=source_rows)
                if col.source_kind == 'exam' and entry_state == 'scored' and item['state'] == 'scored':
                    auto = source_score(db, col, book.offering_id, student.id, lock=lock,
                                        target=targets[col.id], source_rows=source_rows)
                    item['source'].update(automatic=auto, adjusted_by=entry.updated_by_id)
                    if auto['state'] == 'pending' and group.weight > 0:
                        item['_override_block_message'] = auto['message']
                item['entry_state'] = entry_state
                item['entry_score'] = score_text(entry.score) if entry and entry.state == 'scored' else None
                item['entry_reason'] = entry.reason if entry else None
                override_block_message = item.pop('_override_block_message', None)
                state = item['state']
                blocker_code = None
                if state == 'exempt':
                    status_code = 'exempt'
                elif state == 'not_assigned':
                    status_code = 'not_assigned'
                elif state == 'missing':
                    status_code = 'missing'
                elif state == 'missing_pending':
                    status_code = 'missing_confirmation_pending'
                    blocker_code = 'MISSING_CONFIRMATION_PENDING'
                elif state == 'pending':
                    if col.source_kind == 'manual' or entry_state == 'pending':
                        status_code, blocker_code = 'manual_pending', 'MANUAL_PENDING'
                    else:
                        status_code, blocker_code = 'source_not_ready', 'SOURCE_NOT_READY'
                else:
                    status_code = 'scored'
                    if override_block_message:
                        blocker_code = 'SOURCE_NOT_READY'
                if override_block_message:
                    item['blocker_message'] = override_block_message
                if group.weight == 0 and blocker_code:
                    blocker_code = None
                    item.pop('blocker_message', None)
                item['status_code'] = status_code
                item['blocker_code'] = blocker_code
                item['blocking'] = blocker_code is not None
                cells[col.key] = item
            if group.weight == 0:
                results.append({'key': group.key, 'score': None, 'weighted_points': '0.00', 'effective_weights': {}})
                continue
            included = [c for c in children if cells[c.key]['state'] not in ('exempt', 'not_assigned')
                        and c.allocation_status != 'pending' and (c.weight is None or c.weight > 0)]
            if not included:
                valid = False
                all_pending = bool(children) and all(c.allocation_status == 'pending' for c in children)
                states = [cells[c.key]['status_code'] for c in children]
                if all_pending:
                    code = 'CATEGORY_UNALLOCATED'
                    message = '整个一级栏目的分项都在待分配，必须确认分配后才能发布'
                    extra = {}
                elif children and all(state == 'exempt' for state in states):
                    code = 'CATEGORY_ALL_EXEMPT'
                    message = '本栏目全部免修，请添加可计分项或调整栏目配置后再发布'
                    extra = {}
                elif children and all(state == 'not_assigned' for state in states):
                    code = 'CATEGORY_ALL_NOT_ASSIGNED'
                    message = '本栏目全部未安排，请添加可计分项或调整栏目配置后再发布'
                    extra = {}
                else:
                    code = 'CATEGORY_NO_SCORABLE_ITEMS'
                    message = '本栏目全部免修或未安排，请添加可计分项或调整栏目配置后再发布'
                    extra = {'state_counts': dict(sorted(Counter(states).items()))}
                blockers.append(_blocker(code, message, student_id=student.id,
                                         category=group.key, **extra))
                results.append({'key': group.key, 'score': None, 'weighted_points': None, 'effective_weights': {}})
                continue
            units = effective_units(included)
            denominator = sum(units.values(), Decimal(0))
            category_score, category_valid = Decimal(0), True
            weights = {c.key: str((units[c.key] / denominator * HUNDRED).quantize(Decimal('0.0001'))) for c in included}
            for col in included:
                cell = cells[col.key]
                if cell['score'] is None:
                    category_valid = valid = False
                    code = cell.get('blocker_code')
                    if code is None:
                        code = 'MANUAL_PENDING' if col.source_kind == 'manual' else 'SOURCE_NOT_READY'
                    blockers.append(_blocker(
                        code, cell.get('blocker_message') or cell['message'] or '存在待处理成绩',
                        student_id=student.id, column=col.key, category=group.key))
                elif cell.get('blocker_code'):
                    valid = False
                    blockers.append(_blocker(
                        cell['blocker_code'], cell.get('blocker_message') or cell['message'] or '来源未就绪',
                        student_id=student.id, column=col.key, category=group.key))
                else:
                    category_score += decimal(cell['score']) * units[col.key] / denominator
            weighted = category_score * group.weight / HUNDRED if category_valid else None
            if weighted is not None: total += weighted
            results.append({'key': group.key, 'score': score_text(category_score) if category_valid else None,
                            'weighted_points': score_text(weighted), 'effective_weights': weights})
        adjustment = adjustments.get(student.id)
        if adjustment:
            changed_at.append(adjustment.updated_at)
        latest = max((as_utc(value) for value in changed_at if value is not None), default=None)
        rows.append({'student_id': student.id, 'student_no': student.student_no, 'student_name': student.real_name,
                      'cells': cells, 'categories': results, 'calculated_score': score_text(total) if valid else None,
                      'final_score': score_text(adjustment.score if adjustment else total) if valid else None,
                      'last_updated_at': latest.isoformat() if latest else None,
                      'adjustment': {'score': score_text(adjustment.score), 'reason': adjustment.reason} if adjustment else None})
    blocker_summary = _summarize_blockers(blockers)
    status_summary = _summarize_status(rows)
    result = {'offering_id': book.offering_id, 'book_revision': book.revision,
              'config': config_read(db, book, lock=lock), 'rows': rows, 'blockers': blockers,
              'blocker_summary': blocker_summary, 'blocker_groups': blocker_summary['groups'],
              'status_summary': status_summary, 'status_groups': status_summary['groups']}
    # 未决成绩异议只提示、不阻止发布（不进 blockers）：成绩册本身不提供异议入口，
    # 教师看到计数后到 AI 评分复核页处理。
    result['warnings'] = _appeal_warnings(db, book.offering_id)
    reviewed = {key: value for key, value in result.items() if key != 'book_revision'}
    result['preview_hash'] = hashlib.sha256(json.dumps(reviewed, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    return result


def _appeal_warnings(db, offering_id: int) -> list[dict]:
    from app.services.appeal_service import count_offering_pending_appeals

    pending = count_offering_pending_appeals(db, offering_id)
    if not pending:
        return []
    return [{
        'kind': 'PENDING_APPEALS',
        'count': pending,
        'message': f'有 {pending} 条成绩异议尚未处理，不影响总评发布，建议发布前先在 AI 评分复核页处理',
    }]


def snapshot_contains_student_clause(db, student_id: int):
    """Dialect-aware SQL predicate matching snapshots whose payload.rows include student_id."""
    from sqlalchemy import text
    dialect = db.get_bind().dialect.name
    sid = int(student_id)
    if dialect == 'mysql':
        return func.coalesce(
            func.json_overlaps(
                func.json_extract(GradebookSnapshot.payload, '$.rows[*].student_id'),
                func.json_array(sid),
            ),
            0,
        ) == 1
    if dialect == 'sqlite':
        return text(
            "EXISTS (SELECT 1 FROM json_each(gradebook_snapshots.payload, '$.rows') "
            "WHERE json_extract(value, '$.student_id') = :_gb_student_id)"
        ).bindparams(_gb_student_id=sid)
    return None


def snapshot_read(db, snapshot, actor):
    book = db.get(Gradebook, snapshot.gradebook_id)
    raw_payload = snapshot.payload
    if actor.role == 'student':
        own_rows = [deepcopy(r) for r in raw_payload['rows'] if r['student_id'] == actor.id]
        if not own_rows:
            raise api_error(403, 'FORBIDDEN', '只能查看自己的已发布成绩')
        own_blockers = [deepcopy(b) for b in raw_payload.get('blockers', [])
                        if b.get('student_id') == actor.id]
        status_summary = _summarize_status(own_rows)
        blocker_summary = _summarize_blockers(own_blockers)
        payload = {
            k: deepcopy(v)
            for k, v in raw_payload.items()
            if k not in {'rows', 'blockers', 'blocker_summary', 'blocker_groups',
                         'status_summary', 'status_groups', 'warnings'}
        }
        payload.update({
            'rows': own_rows,
            'blockers': own_blockers,
            'blocker_summary': blocker_summary,
            'blocker_groups': blocker_summary['groups'],
            'status_summary': status_summary,
            'status_groups': status_summary['groups'],
            # Class-wide pending appeal counts are teacher operational data.
            'warnings': [],
        })
    else:
        require_offering(db, book.offering_id, actor)
        payload = deepcopy(raw_payload)
    return {'id': snapshot.id, 'revision': snapshot.revision, 'kind': snapshot.kind, 'created_at': snapshot.created_at,
            'reason': snapshot.reason, 'payload_hash': snapshot.payload_hash, 'source_snapshot_id': snapshot.source_snapshot_id, 'payload': payload}


def _is_empty_never_published_gradebook_draft(db, book, offering_id) -> bool:
    """空壳草稿判定：零在籍学生、从未发布且没有任何学生成绩记录。

    发布实验等操作会自动为尚未建册的班级创建草稿成绩簿；若该班没有任何
    在籍学生（如刚创建的空教学班），这个草稿不承载任何学生成绩，不应阻塞
    教学班归档/学期关闭。只要存在在籍学生、已发布快照或任何人工分数/调分
    记录，仍按未发布成绩严格拦截。
    """
    if book.published_snapshot_id is not None:
        return False
    if db.scalar(select(GradebookSnapshot.id).where(
            GradebookSnapshot.gradebook_id == book.id).limit(1).with_for_update(read=True)) is not None:
        return False
    if db.scalar(select(OfferingEnrollment.id).where(
            OfferingEnrollment.offering_id == offering_id,
            OfferingEnrollment.status == 'active').limit(1).with_for_update(read=True)) is not None:
        return False
    if db.scalar(select(GradebookEntry.id)
                 .join(GradebookColumn, GradebookColumn.id == GradebookEntry.column_id)
                 .where(GradebookColumn.gradebook_id == book.id).limit(1).with_for_update(read=True)) is not None:
        return False
    if db.scalar(select(GradebookAdjustment.id).where(
            GradebookAdjustment.gradebook_id == book.id).limit(1).with_for_update(read=True)) is not None:
        return False
    return True


def unpublished_gradebook_changes(db, *, term_id=None, class_id=None, offering_id=None) -> list[dict]:
    """Gradebooks whose current draft revision has never been published (or has newer edits)."""
    # Authentication may already have opened a REPEATABLE READ snapshot.
    # Refresh the book under the closure lock. Lock only gradebooks here:
    # teaching writes acquire the offering *before* the term, never in reverse.
    query = (select(Gradebook, CourseOffering)
             .join(CourseOffering, CourseOffering.id == Gradebook.offering_id)
             .order_by(Gradebook.id)
             .with_for_update(of=Gradebook).execution_options(populate_existing=True))
    if term_id is not None:
        query = query.where(CourseOffering.academic_term_id == term_id)
    if class_id is not None:
        query = query.where(CourseOffering.teaching_class_id == class_id)
    if offering_id is not None:
        query = query.where(Gradebook.offering_id == offering_id)
    items = []
    for book, offering in db.execute(query).all():
        snapshot = db.get(GradebookSnapshot, book.published_snapshot_id, with_for_update={'read': True},
                          populate_existing=True) if book.published_snapshot_id else None
        published_revision = (snapshot.payload or {}).get('book_revision') if snapshot else None
        is_published_current = snapshot is not None and published_revision == book.revision
        if not is_published_current and snapshot is not None:
            latest_snapshot = db.scalar(
                select(GradebookSnapshot)
                .where(GradebookSnapshot.gradebook_id == book.id)
                .order_by(GradebookSnapshot.revision.desc())
                .limit(1).with_for_update(read=True).execution_options(populate_existing=True)
            )
            if (
                latest_snapshot is not None
                and latest_snapshot.kind == 'archive'
                and latest_snapshot.source_snapshot_id == snapshot.id
                and latest_snapshot.revision == book.revision
            ):
                is_published_current = True
        if not is_published_current:
            if _is_empty_never_published_gradebook_draft(db, book, offering.id):
                continue
            items.append({
                'gradebook_id': book.id,
                'offering_id': offering.id,
                'code': offering.code,
                'name': offering.name,
                'revision': book.revision,
                'published_revision': published_revision,
            })
    return items


def require_no_unpublished_gradebooks(db, *, term_id=None, class_id=None, offering_id=None) -> None:
    items = unpublished_gradebook_changes(
        db, term_id=term_id, class_id=class_id, offering_id=offering_id)
    if not items:
        return
    labels = '、'.join(str(item['name'] or item['code'] or item['offering_id']) for item in items[:8])
    more = f' 等 {len(items)} 个教学班' if len(items) > 8 else ''
    raise api_error(
        409, 'UNPUBLISHED_GRADEBOOKS',
        f'以下教学班存在未发布或未归档的成绩草稿，请先完成核对发布或明确恢复原配置后再操作：{labels}{more}',
        fields={'items': items, 'count': len(items)},
    )


def publish(db, offering_id, actor, payload):
    book = lock_book(db, offering_id, actor, payload.expected_revision)
    result = calculate(db, book, lock=True)
    if not payload.expected_preview_hash:
        raise api_error(422, 'GRADEBOOK_PREVIEW_REQUIRED', '请先加载并审核当前成绩草稿再发布')
    if result['preview_hash'] != payload.expected_preview_hash:
        raise api_error(409, 'GRADEBOOK_PREVIEW_CHANGED', '学生名单或来源成绩已变化，请刷新草稿并重新审核')
    if not result['rows']: raise api_error(409, 'GRADEBOOK_EMPTY_ROSTER', '授课实例暂无学生，不能发布成绩')
    if result['blockers']:
        shown = result['blockers'][:100]
        raise api_error(
            409, 'GRADEBOOK_INCOMPLETE',
            '存在缺交待确认、来源未就绪等待处理项或整栏不可计分，不能发布',
            fields={
                'blockers': shown,
                # 汇总必须基于完整阻塞列表计算，不能从下面截断的列表反推组数。
                'blockers_total': len(result['blockers']),
                'blockers_returned': len(shown),
                'blockers_truncated': len(result['blockers']) > len(shown),
                'blocker_summary': result['blocker_summary'],
                'status_summary': result['status_summary'],
                'blocker_pagination': {
                    'offset': 0, 'limit': 100, 'total': len(result['blockers']),
                    'returned': len(shown), 'has_more': len(result['blockers']) > len(shown),
                },
            })
    digest = hashlib.sha256(json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    snapshot = GradebookSnapshot(id=str(uuid4()), gradebook_id=book.id, revision=book.revision,
        kind='published', payload=result, payload_hash=digest, reason=payload.reason, actor_id=actor.id)
    db.add(snapshot); book.published_snapshot_id = snapshot.id; db.flush()
    audit(db, actor.id, 'gradebook.publish', 'gradebook', book.id, reason=payload.reason,
          changes={'snapshot_id': snapshot.id, 'revision': book.revision, 'count': len(result['rows']), 'payload_hash': digest})
    return snapshot


def archive(db, offering_id, actor, payload):
    book = lock_book(db, offering_id, actor, payload.expected_revision, write=False)
    sources = query_rows(db, select(GradebookSnapshot).where(GradebookSnapshot.id == book.published_snapshot_id), True) if book.published_snapshot_id else []
    source = sources[0] if sources else None
    if not source: raise api_error(409, 'GRADEBOOK_NOT_PUBLISHED', '请先发布一个完整成绩版本，再进行归档')
    if source.payload['book_revision'] != payload.expected_revision:
        last = db.scalar(select(GradebookSnapshot).where(GradebookSnapshot.gradebook_id == book.id)
                         .order_by(GradebookSnapshot.revision.desc()).limit(1).with_for_update()
                         .execution_options(populate_existing=True))
        if last and last.kind == 'archive' and last.source_snapshot_id == source.id and last.revision == payload.expected_revision:
            raise api_error(409, 'GRADEBOOK_ALREADY_ARCHIVED', '该官方成绩版本已归档，无需重复归档')
        # Archive only the latest publication; unpublished edits cannot be silently dropped.
        raise api_error(409, 'GRADEBOOK_UNPUBLISHED_CHANGES', '当前有未发布修改，请先发布或明确恢复原配置后再归档')
    snapshot = GradebookSnapshot(id=str(uuid4()), gradebook_id=book.id, revision=book.revision,
        kind='archive', payload=deepcopy(source.payload), payload_hash=source.payload_hash,
        source_snapshot_id=source.id, reason=payload.reason, actor_id=actor.id)
    db.add(snapshot); db.flush()
    audit(db, actor.id, 'gradebook.archive', 'gradebook', book.id, reason=payload.reason,
          changes={'snapshot_id': snapshot.id, 'source_snapshot_id': source.id, 'revision': book.revision})
    return snapshot


def source_options(db, offering_id):
    options = []
    for kind, model in [('assignment', Assignment), ('exam', Exam)]:
        options.extend({'kind': kind, 'id': r.id, 'title': r.title,
                        'created_at': str(r.created_at) if r.created_at else None}
                       for r in db.scalars(select(model).where(model.offering_id == offering_id, model.status == 'published')) if not getattr(r, 'makeup_for_id', None))
    # Lesson and module IDs can coincide. Keep the type in the join and
    # project only the title, not the entire lesson body for every option.
    delivery = OfferingExperiment
    lesson = delivery.entry_kind == 'lesson'
    query = (select(delivery.id, delivery.created_at, func.coalesce(Lesson.title, ExperimentModule.name))
             .select_from(delivery)
             .outerjoin(Lesson, lesson & (Lesson.id == delivery.entry_id))
             .outerjoin(ExperimentModule, ~lesson & (ExperimentModule.id == delivery.entry_id))
             .where(delivery.offering_id == offering_id, delivery.status == 'published'))
    for ident, created_at, title in db.execute(query):
        if title is not None:
            options.append({'kind': 'experiment', 'id': ident, 'title': title,
                            'created_at': str(created_at) if created_at else None})
    return options


def read_book(db, offering_id, actor, *, include_draft=False):
    book = book_for(db, offering_id)
    latest = db.get(GradebookSnapshot, book.published_snapshot_id) if book and book.published_snapshot_id else None
    if actor.role == 'student':
        if book and (not latest or not any(r['student_id'] == actor.id for r in latest.payload['rows'])):
            student_clause = snapshot_contains_student_clause(db, actor.id)
            if student_clause is not None:
                latest = db.scalar(
                    select(GradebookSnapshot)
                    .where(
                        GradebookSnapshot.gradebook_id == book.id,
                        GradebookSnapshot.kind == 'published',
                        student_clause,
                    )
                    .order_by(GradebookSnapshot.revision.desc())
                    .limit(1)
                )
            else:
                latest = next((snapshot for snapshot in db.scalars(select(GradebookSnapshot).where(
                    GradebookSnapshot.gradebook_id == book.id, GradebookSnapshot.kind == 'published')
                    .order_by(GradebookSnapshot.revision.desc()).execution_options(yield_per=1))
                    if any(r['student_id'] == actor.id for r in snapshot.payload['rows'])), None)
        if not latest: require_offering(db, offering_id, actor)
        return {'offering_id': offering_id, 'snapshot': snapshot_read(db, latest, actor) if latest else None}
    offering = require_offering(db, offering_id, actor)
    term = db.get(AcademicTerm, offering.academic_term_id)
    klass = db.get(TeachingClass, offering.teaching_class_id) if offering.teaching_class_id else None
    return {'offering_id': offering_id, 'revision': book.revision if book else 0,
            'config_saved': book is not None,
            'read_only': offering_read_only(offering, term, klass),
            'roster_count': db.scalar(select(func.count()).select_from(OfferingEnrollment).where(
                OfferingEnrollment.offering_id == offering_id,
                OfferingEnrollment.status == 'active')) or 0,
            'config': config_read(db, book) if book else book_config_for(db, offering_id),
            # 非活动授课实例的任务名单为空，重算会把已交考试/作业当作未安排，错误放大人工分。
            # 只返回已有的正式快照；重新激活后仍可按原条目加载草稿。
            'draft': calculate(db, book) if book and include_draft and offering.status == 'active' else None,
            'snapshot': snapshot_read(db, latest, actor) if latest else None,
            'sources': source_options(db, offering_id)}


def export_snapshot(db, snapshot, actor, format):
    data = snapshot_read(db, snapshot, actor)
    config = data['payload']['config']
    columns = [c for group in config for c in group['columns']]
    headers = ['学号', '姓名', *[c['title'] for c in columns], '计算总分', '最终总分', '调分原因', '成绩版本']
    values = [[row['student_no'] or '', row['student_name'], *[
        '免修' if row['cells'][c['key']]['state'] == 'exempt' else row['cells'][c['key']]['score'] for c in columns],
        row['calculated_score'], row['final_score'], row['adjustment']['reason'] if row['adjustment'] else '', str(data['revision'])]
        for row in data['payload']['rows']]
    audit(db, actor.id, 'gradebook.export', 'gradebook_snapshot', snapshot.id, changes={'count': len(values), 'format': format})
    if format == 'csv':
        stream = StringIO(); writer = csv.writer(stream)
        def safe(value):
            text = str(value if value is not None else '')
            return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text
        writer.writerow([safe(v) for v in headers]); writer.writerows([[safe(v) for v in row] for row in values])
        return ('\ufeff' + stream.getvalue()).encode('utf-8')
    book = Workbook(); sheet = book.active; sheet.title = '课程成绩'
    sheet.append(headers)
    for cell in sheet[1]: cell.data_type = 's'; cell.number_format = '@'
    for values_row in values:
        sheet.append([str(v if v is not None else '') for v in values_row])
        for cell in sheet[sheet.max_row]: cell.data_type = 's'; cell.number_format = '@'
    sheet.freeze_panes = 'C2'
    from openpyxl.utils import get_column_letter
    for col in range(1, len(headers) + 1): sheet.column_dimensions[get_column_letter(col)].width = 24
    out = BytesIO(); book.save(out)
    return out.getvalue()
