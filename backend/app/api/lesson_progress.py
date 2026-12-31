"""TASK-018（F-06）：服务端学习进度——打开记录 in_progress，完成显式操作。

- 唯一键 (scope_key, lesson_id, student_id)；状态仅 in_progress/completed
- 幂等：start/complete/revert 重复调用结果一致；start 不会把 completed 降级
- 完成可撤回为 in_progress；课程进度聚合返回 total/completed/percent/next_lesson_id
- 不导入不可信 localStorage 历史，不记录视频播放位置/停留时长
"""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.courses import can_access_course_content, require_course
from app.dependencies import get_current_user, get_db
from app.errors import api_error
from app.models import Chapter, Lesson, LessonProgress, User
from app.schemas import CourseProgressRead, LessonProgressRead

router = APIRouter(tags=["lesson-progress"])

VALID_PROGRESS_STATUSES = {"in_progress", "completed"}


def _require_lesson(lesson_id: int, db: Session, current_user: User) -> Lesson:
    lesson = db.get(Lesson, lesson_id)
    if not lesson:
        raise api_error(404, "LESSON_NOT_FOUND", "课时不存在")
    if not can_access_course_content(lesson.chapter.course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限访问该课时")
    if current_user.role == "student" and lesson.status != "published":
        raise api_error(403, "LESSON_UNPUBLISHED", "课时尚未发布")
    return lesson


def _student_only(current_user: User) -> None:
    if current_user.role != "student":
        raise api_error(403, "STUDENT_ONLY", "仅学生可记录学习进度")


def _upsert_progress(
    db: Session, lesson: Lesson, student: User, target_status: str, *,
    offering_id: int | None = None, force: bool = False,
) -> LessonProgress:
    """幂等写入。

    - completed：显式升级（idempotent）
    - in_progress（start，force=False）：不降级已完成的课时，只更新访问时间
    - in_progress（revert，force=True）：completed → in_progress 撤回
    """
    from app.services.offering_service import resolve_student_offering

    offering = resolve_student_offering(db, lesson.chapter.course_id, student, offering_id)
    now = datetime.now(UTC)
    scope = (
        LessonProgress.lesson_id == lesson.id,
        LessonProgress.student_id == student.id,
        LessonProgress.offering_id == offering.id,
    )
    values = dict(lesson_id=lesson.id, student_id=student.id, offering_id=offering.id,
                  scope_key=f"offering:{offering.id}", status=target_status, last_accessed_at=now)
    # 打开只更新访问时间；不从早先读取的对象推导或覆盖另一设备的完成状态。
    changes = {"last_accessed_at": now, "updated_at": func.now()}
    if target_status == "completed" or force:
        changes["status"] = target_status

    query = select(LessonProgress).where(*scope)
    if db.get_bind().dialect.name == "mysql":
        # REPEATABLE READ 下即使已取得选课行锁，普通 SELECT 仍可能看不到
        # 另一设备刚提交的首条记录。直接按复合唯一键写入，不对空区间加锁。
        from sqlalchemy.dialects.mysql import insert

        # 已关联班级的旧数据可能保留默认 scope_key；不能另建一行。
        existing_key = db.scalar(select(LessonProgress.scope_key).where(*scope))
        if existing_key is not None:
            values["scope_key"] = existing_key
        db.execute(insert(LessonProgress).values(**values).on_duplicate_key_update(**changes))
        # 同秒重复打开可能是一次无变化写入，仍须用当前读返回实际状态。
        query = query.where(LessonProgress.scope_key == values["scope_key"]).with_for_update()
    else:
        # SQLite 的第一条 UPDATE 会取得写锁；同一事务内只有未命中才新建。
        result = db.execute(update(LessonProgress).where(*scope).values(**changes)
                            .execution_options(synchronize_session=False))
        if result.rowcount == 0:
            db.add(LessonProgress(**values))
            db.flush()
    row = db.scalars(query.execution_options(populate_existing=True)).one()
    db.commit()
    return row


@router.post("/lessons/{lesson_id}/progress/start", response_model=LessonProgressRead)
def start_lesson_progress(
    lesson_id: int,
    offering_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """打开课时：记录 in_progress 与最后访问时间；已完成的课时保持 completed。"""
    _student_only(current_user)
    lesson = _require_lesson(lesson_id, db, current_user)
    return _upsert_progress(db, lesson, current_user, "in_progress", offering_id=offering_id)


@router.post("/lessons/{lesson_id}/progress/complete", response_model=LessonProgressRead)
def complete_lesson_progress(
    lesson_id: int,
    offering_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """显式完成课时（幂等）。"""
    _student_only(current_user)
    lesson = _require_lesson(lesson_id, db, current_user)
    return _upsert_progress(db, lesson, current_user, "completed", offering_id=offering_id)


@router.post("/lessons/{lesson_id}/progress/revert", response_model=LessonProgressRead)
def revert_lesson_progress(
    lesson_id: int,
    offering_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """撤回完成：completed → in_progress（幂等）。"""
    _student_only(current_user)
    lesson = _require_lesson(lesson_id, db, current_user)
    return _upsert_progress(db, lesson, current_user, "in_progress", offering_id=offering_id, force=True)


@router.get("/courses/{course_id}/progress", response_model=CourseProgressRead)
def get_course_progress(
    course_id: int,
    offering_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """课程进度聚合：跨设备一致的服务端事实。"""
    _student_only(current_user)
    course = require_course(course_id, db)
    if not can_access_course_content(course, current_user, db):
        raise api_error(403, "FORBIDDEN", "没有权限查看该课程进度")

    from app.services.offering_service import resolve_student_offering
    offering = resolve_student_offering(db, course_id, current_user, offering_id, write=False)
    lessons = db.scalars(
        select(Lesson)
        .join(Chapter, Chapter.id == Lesson.chapter_id)
        .where(Chapter.course_id == course_id, Lesson.status == "published")
        .order_by(Chapter.order_index, Chapter.id, Lesson.order_index, Lesson.id)
    ).all()
    progress_rows = {
        row.lesson_id: row
        for row in db.scalars(
            select(LessonProgress).where(LessonProgress.student_id == current_user.id, LessonProgress.offering_id == offering.id)
        ).all()
    }
    total = len(lessons)
    completed = sum(
        1 for lesson in lessons
        if progress_rows.get(lesson.id) is not None
        and progress_rows[lesson.id].status == "completed"
    )
    next_lesson_id = next(
        (
            lesson.id
            for lesson in lessons
            if progress_rows.get(lesson.id) is None
            or progress_rows[lesson.id].status != "completed"
        ),
        None,
    )
    items = [
        LessonProgressRead(
            lesson_id=lesson.id,
            status=(
                progress_rows[lesson.id].status
                if lesson.id in progress_rows
                else "in_progress"
            ),
            last_accessed_at=(
                progress_rows[lesson.id].last_accessed_at if lesson.id in progress_rows else None
            ),
        )
        for lesson in lessons
    ]
    # An integer presentation must not report "not started" or "finished" for a
    # partially completed course (e.g. 1/201 and 200/201). Keep normal rounding
    # for interior values and leave the exact counts as the source of truth.
    percent = round(completed * 100 / total) if total else 0
    if 0 < completed < total:
        percent = max(1, min(99, percent))
    return CourseProgressRead(
        course_id=course_id,
        total=total,
        completed=completed,
        percent=percent,
        next_lesson_id=next_lesson_id,
        items=items,
    )
