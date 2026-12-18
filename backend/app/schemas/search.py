"""全局搜索响应契约。"""

from pydantic import BaseModel, Field


class SearchResultItem(BaseModel):
    id: int
    title: str
    subtitle: str | None = None
    route: str
    meta: str | None = None
    # 同名课程/班级与状态上下文（追加字段；旧客户端可忽略）
    kind: str | None = None
    status: str | None = None
    course_id: int | None = None
    course_title: str | None = None
    course_code: str | None = None
    offering_id: int | None = None
    offering_code: str | None = None
    offering_name: str | None = None
    class_name: str | None = None
    class_code: str | None = None
    term_name: str | None = None


class SearchResponse(BaseModel):
    courses: list[SearchResultItem] = Field(default_factory=list)
    assignments: list[SearchResultItem] = Field(default_factory=list)
    exams: list[SearchResultItem] = Field(default_factory=list)
    students: list[SearchResultItem] = Field(default_factory=list)
    submissions: list[SearchResultItem] = Field(default_factory=list)
