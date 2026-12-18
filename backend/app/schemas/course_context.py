"""课程选择器上下文（追加字段）——同名课程辨识：负责人、学期与写权限。"""

from pydantic import BaseModel, Field

from app.schemas import CourseListSummary, CourseRead, PaginatedResponse


class CourseContextRead(CourseRead):
    teacher_name: str | None = None
    term_name: str | None = None
    term_status: str | None = None
    can_manage: bool = False
    can_write: bool = False
    read_only: bool = False


class CourseListContextRead(PaginatedResponse):
    items: list[CourseContextRead] = Field(default_factory=list)
    summary: CourseListSummary = Field(default_factory=CourseListSummary)
