# -*- coding: utf-8 -*-
"""批次登记、所有权 marks、外键安全检查与安全清理。

DDL（两份辅助表）在业务事务之前单独提交（MySQL DDL 隐式提交）；
业务行、marks 与批次状态在同一个事务内写入；失败整体回滚。
清理只按 marks 删除本批次拥有的行；若发现非本批次行通过外键引用，安全失败并列出引用关系。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

BATCH_TABLE = "realistic_seed_batches"
MARKS_TABLE = "realistic_seed_marks"

# 本生成器创建并拥有的业务表（按字符串主键/整数主键统一用 VARCHAR row_id 登记）。
OWNED_TABLES: tuple[str, ...] = (
    "users",
    "majors",
    "administrative_classes",
    "administrative_class_memberships",
    "academic_terms",
    "teaching_classes",
    "teaching_class_students",
    "courses",
    "chapters",
    "lessons",
    "storage_objects",
    "course_materials",
    "course_offerings",
    "course_enrollments",
    "offering_enrollments",
    "course_whitelist_students",
    "course_teaching_classes",
    "lesson_progress",
    "assignments",
    "assignment_audience_students",
    "assignment_audience_classes",
    "judge_questions",
    "question_rubrics",
    "judge_grading_versions",
    "submissions",
    "code_grades",
    "grade_overrides",
    "manual_score_audits",
    "exams",
    "exam_audience_students",
    "exam_audience_classes",
    "exam_questions",
    "exam_submissions",
    "exam_answers",
    "exam_grades",
    "exam_events",
    "notebook_templates",
    "notebook_template_versions",
    "experiment_modules",
    "experiment_records",
    "experiment_submissions",
    "experiment_review_histories",
    "offering_experiments",
    "lab_assessments",
    "lab_runs",
    "lab_submissions",
    "lab_grade_revisions",
    "lab_stage_progress",
    "lab_stage_attempts",
    "lab_stage_feedback",
    "lab_artifacts",
    "lab_dataset_versions",
    "lab_files",
    "lab_records",
    "gradebooks",
    "gradebook_categories",
    "gradebook_columns",
    "gradebook_entries",
    "gradebook_adjustments",
    "gradebook_snapshots",
    "announcements",
    "announcement_reads",
    "notifications",
    "notification_reads",
    "audit_events",
    "admin_batches",
    "admin_batch_items",
    "practice_settings",
    "practice_problems",
    "practice_submissions",
    "practice_student_stats",
    "practice_badge_awards",
    "practice_board_preferences",
    "practice_usage_logs",
    "grade_appeals",
)

_BATCH_DDL_MYSQL = """
CREATE TABLE IF NOT EXISTS realistic_seed_batches (
    batch_id VARCHAR(80) PRIMARY KEY,
    seed BIGINT NOT NULL,
    scale VARCHAR(20) NOT NULL,
    reference_date VARCHAR(20) NOT NULL,
    anchor_at VARCHAR(40) NOT NULL,
    status VARCHAR(20) NOT NULL,
    config_hash VARCHAR(64) NOT NULL,
    summary_json LONGTEXT NULL,
    created_at DATETIME(6) NOT NULL,
    updated_at DATETIME(6) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_BATCH_DDL_SQLITE = """
CREATE TABLE IF NOT EXISTS realistic_seed_batches (
    batch_id VARCHAR(80) PRIMARY KEY,
    seed BIGINT NOT NULL,
    scale VARCHAR(20) NOT NULL,
    reference_date VARCHAR(20) NOT NULL,
    anchor_at VARCHAR(40) NOT NULL,
    status VARCHAR(20) NOT NULL,
    config_hash VARCHAR(64) NOT NULL,
    summary_json TEXT NULL,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL
)
"""

_MARKS_DDL_MYSQL = """
CREATE TABLE IF NOT EXISTS realistic_seed_marks (
    batch_id VARCHAR(80) NOT NULL,
    table_name VARCHAR(100) NOT NULL,
    row_id VARCHAR(80) NOT NULL,
    PRIMARY KEY (batch_id, table_name, row_id),
    INDEX ix_realistic_marks_batch_table (batch_id, table_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_MARKS_DDL_SQLITE = """
CREATE TABLE IF NOT EXISTS realistic_seed_marks (
    batch_id VARCHAR(80) NOT NULL,
    table_name VARCHAR(100) NOT NULL,
    row_id VARCHAR(80) NOT NULL,
    PRIMARY KEY (batch_id, table_name, row_id)
)
"""


def _dialect(db: Session) -> str:
    return db.get_bind().dialect.name


def ensure_registry_tables(db: Session) -> None:
    """幂等创建登记表；独立提交，不混入业务事务。"""
    dialect = _dialect(db)
    batch_ddl = _BATCH_DDL_MYSQL if dialect == "mysql" else _BATCH_DDL_SQLITE
    marks_ddl = _MARKS_DDL_MYSQL if dialect == "mysql" else _MARKS_DDL_SQLITE
    db.execute(text(batch_ddl))
    db.execute(text(marks_ddl))
    db.commit()


def get_batch(db: Session, batch_id: str) -> dict | None:
    try:
        row = db.execute(
            text(f"SELECT batch_id, seed, scale, reference_date, anchor_at, status, config_hash, summary_json "
                 f"FROM {BATCH_TABLE} WHERE batch_id = :bid"),
            {"bid": batch_id},
        ).mappings().first()
    except Exception:
        return None
    return dict(row) if row else None


def list_batches(db: Session) -> list[dict]:
    try:
        rows = db.execute(text(
            f"SELECT batch_id, seed, scale, reference_date, anchor_at, status, config_hash "
            f"FROM {BATCH_TABLE} ORDER BY created_at"
        )).mappings().all()
    except Exception:
        return []
    return [dict(r) for r in rows]


def insert_batch(db: Session, *, cfg, status: str, summary: dict | None = None) -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    db.execute(text(
        f"INSERT INTO {BATCH_TABLE} (batch_id, seed, scale, reference_date, anchor_at, status, config_hash, summary_json, created_at, updated_at) "
        "VALUES (:bid, :seed, :scale, :ref, :anchor, :status, :hash, :summary, :created, :updated)"
    ), {
        "bid": cfg.batch_id, "seed": cfg.seed, "scale": cfg.scale, "ref": cfg.ref_code,
        "anchor": cfg.anchor.isoformat(), "status": status, "hash": cfg.config_hash,
        "summary": json.dumps(summary or {}, ensure_ascii=False, default=str) if summary is not None else None,
        "created": now, "updated": now,
    })


class MarkRegistry:
    """收集并批量写入行所有权；由生成器持有并最终 flush 到 marks 表。"""

    def __init__(self, db: Session, batch_id: str, chunk: int = 5000):
        self.db = db
        self.batch_id = batch_id
        self.chunk = chunk
        self._buffer: list[dict] = []
        self._seen: set[tuple[str, str]] = set()
        self.total = 0

    def add(self, table: str, row_id) -> None:
        key = (table, str(row_id))
        if key in self._seen:
            return
        self._seen.add(key)
        self._buffer.append({"bid": self.batch_id, "t": table, "r": str(row_id)})
        if len(self._buffer) >= self.chunk:
            self.flush()

    def add_many(self, table: str, row_ids) -> None:
        for rid in row_ids:
            self.add(table, rid)

    def flush(self) -> None:
        if not self._buffer:
            return
        dialect = _dialect(self.db)
        insert_sql = (
            f"INSERT IGNORE INTO {MARKS_TABLE} (batch_id, table_name, row_id) VALUES (:bid, :t, :r)"
            if dialect == "mysql"
            else f"INSERT OR IGNORE INTO {MARKS_TABLE} (batch_id, table_name, row_id) VALUES (:bid, :t, :r)"
        )
        self.db.execute(text(insert_sql), self._buffer)
        self.total += len(self._buffer)
        self._buffer.clear()

    def sweep_tables(self, tables: tuple[str, ...] = OWNED_TABLES) -> int:
        """扫描所有拥有表并登记当前全部行（用于服务自动创建的审计/派生行）。"""
        inspector = inspect(self.db.connection())
        existing = set(inspector.get_table_names())
        for table in tables:
            if table not in existing:
                continue
            pk_cols = [c["name"] for c in inspector.get_pk_columns(table).items()] if hasattr(inspector, "get_pk_columns") else []
            if not pk_cols:
                pk = inspector.get_pk_constraint(table).get("constrained_columns") or []
                pk_cols = pk
            if not pk_cols:
                continue
            if len(pk_cols) == 1:
                col = pk_cols[0]
                rows = self.db.execute(text(f"SELECT `{col}` FROM `{table}`")).scalars().all()
                for rid in rows:
                    self.add(table, rid)
            else:
                # 复合主键表（如 environment 关联表）不在拥有范围；防御性跳过
                continue
        self.flush()
        return self.total


# ── 数据库占用检查 ───────────────────────────────────────────────────────

def business_row_counts(db: Session) -> dict[str, int]:
    inspector = inspect(db.connection())
    existing = set(inspector.get_table_names())
    counts: dict[str, int] = {}
    for table in ("users", "courses", "academic_terms", "majors", "assignments", "practice_problems"):
        if table in existing:
            counts[table] = int(db.execute(text(f"SELECT COUNT(*) FROM `{table}`")).scalar() or 0)
    return counts


def reset_precheck(db: Session, batch_ids: list[str]) -> list[str]:
    """返回阻止重置的原因列表；空列表表示可安全删除。

    以 marks 为唯一所有权依据：检查所有未登记为本批次的行是否通过外键引用
    本批次行（包括 child 表完全没有 owned 行的情况），有则安全失败。
    """
    blockers: list[str] = []
    if not batch_ids:
        return blockers
    inspector = inspect(db.connection())
    existing = set(inspector.get_table_names())
    if MARKS_TABLE not in existing:
        return blockers
    placeholders = ",".join(f":b{i}" for i in range(len(batch_ids)))
    batch_params = {f"b{i}": b for i, b in enumerate(batch_ids)}
    marks: dict[str, set[str]] = {}
    rows = db.execute(
        text(f"SELECT table_name, row_id FROM {MARKS_TABLE} WHERE batch_id IN ({placeholders})"),
        batch_params,
    ).all()
    for table, rid in rows:
        marks.setdefault(table, set()).add(str(rid))
    if not marks:
        return blockers
    metadata_tables = {}
    try:
        from app.database import Base
        metadata_tables = Base.metadata.tables
    except Exception:
        metadata_tables = {}
    dialect = _dialect(db)
    def _cast_text(col: str) -> str:
        return f"CAST(`{col}` AS CHAR)" if dialect == "mysql" else f"CAST(`{col}` AS TEXT)"
    for parent_table, owned_ids in marks.items():
        if not owned_ids or parent_table not in existing:
            continue
        id_list = sorted(owned_ids, key=lambda x: (0, int(x), "") if x.lstrip("-").isdigit() else (1, 0, x))
        for child_table, child in metadata_tables.items():
            if child_table not in existing:
                continue
            fks = [fk for fk in child.foreign_keys if fk.column.table.name == parent_table]
            if not fks:
                continue
            total_child = int(db.execute(text(f"SELECT COUNT(*) FROM `{child_table}`")).scalar() or 0)
            if total_child == 0:
                continue
            child_owned = marks.get(child_table, set())
            if child_table in marks and len(child_owned) >= total_child:
                continue  # 子表全部属于本批次
            try:
                pk_cols = list(inspector.get_pk_columns(child_table).keys()) if hasattr(inspector, "get_pk_columns") else []
            except Exception:
                pk_cols = []
            if not pk_cols:
                pk_cols = inspector.get_pk_constraint(child_table).get("constrained_columns") or []
            for fk in fks:
                col = fk.parent.name
                blocked = False
                for start in range(0, len(id_list), 400):
                    chunk = id_list[start:start + 400]
                    ph = ",".join(f":i{i}" for i in range(len(chunk)))
                    params = {
                        f"i{i}": (int(v) if v.lstrip("-").isdigit() else v)
                        for i, v in enumerate(chunk)
                    }
                    if pk_cols:
                        pk = pk_cols[0]
                        sql = (
                            f"SELECT COUNT(*) FROM `{child_table}` WHERE `{col}` IN ({ph}) "
                            f"AND {_cast_text(pk)} NOT IN ("
                            f"SELECT row_id FROM {MARKS_TABLE} WHERE table_name=:ct AND batch_id IN ({placeholders}))"
                        )
                        params.update(batch_params)
                        params["ct"] = child_table
                    else:
                        sql = f"SELECT COUNT(*) FROM `{child_table}` WHERE `{col}` IN ({ph})"
                    cnt = int(db.execute(text(sql), params).scalar() or 0)
                    if cnt > 0:
                        blockers.append(
                            f"表 {child_table}.{col} 有 {cnt} 条非本批次数据引用 {parent_table}，拒绝级联删除"
                        )
                        blocked = True
                        break
                if blocked:
                    break
            if blockers and blockers[-1].startswith(f"表 {child_table}."):
                break
        if blockers and blockers[-1].startswith("表 "):
            # 该父表已发现问题；继续扫描其他父表可发现更多引用，但限制数量避免过长
            if len(blockers) >= 10:
                break
    return blockers[:20]


def cleanup_batches(db: Session, batch_ids: list[str], *, dry_run: bool = False) -> dict:
    """按 marks 删除指定批次拥有的行；先做外部引用检查。返回清理摘要。"""
    if not batch_ids:
        return {"deleted": 0, "tables": {}, "batches": []}
    blockers = reset_precheck(db, batch_ids)
    if blockers:
        raise RuntimeError("重置被阻止：" + "；".join(blockers[:10]))
    inspector = inspect(db.connection())
    existing = set(inspector.get_table_names())
    marks: dict[str, list[str]] = {}
    for bid in batch_ids:
        params = {f"b{i}": b for i, b in enumerate(batch_ids)}
        rows = db.execute(
            text(f"SELECT table_name, row_id FROM {MARKS_TABLE} WHERE batch_id IN ({','.join(':b' + str(i) for i in range(len(batch_ids)))})"),
            params,
        ).all()
        for table, rid in rows:
            marks.setdefault(table, []).append(str(rid))
    if dry_run:
        return {
            "dry_run": True,
            "batches": batch_ids,
            "rows": sum(len(v) for v in marks.values()),
            "tables": {k: len(v) for k, v in marks.items()},
        }
    # 删除顺序：子表先于父表
    try:
        from app.database import Base
        ordered = [t.name for t in reversed(Base.metadata.sorted_tables) if t.name in marks]
    except Exception:
        ordered = sorted(marks)
    for table in list(marks):
        if table not in ordered:
            ordered.append(table)
    dialect = _dialect(db)
    deleted: dict[str, int] = {}
    # 解除自引用/循环引用（仅限本批次 marks 行，且不触碰生成列）
    def _clear_owned_fk(table: str, column: str, *, int_pk: bool = True) -> None:
        if table not in marks or table not in existing:
            return
        raw_ids = marks.get(table) or []
        ids = [int(v) if int_pk and str(v).lstrip("-").isdigit() else v for v in raw_ids]
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            params = {f"i{i}": v for i, v in enumerate(chunk)}
            placeholders = ",".join(f":i{i}" for i in range(len(chunk)))
            db.execute(
                text(f"UPDATE `{table}` SET `{column}` = NULL WHERE `id` IN ({placeholders}) AND `{column}` IS NOT NULL"),
                params,
            )

    _clear_owned_fk("notebook_templates", "current_version_id")
    _clear_owned_fk("practice_problems", "source_judge_question_id")
    for table in ordered:
        ids = marks.get(table) or []
        if not ids or table not in existing:
            continue
        cols = {c["name"] for c in inspector.get_columns(table)}
        if "id" in cols:
            pk, pk_is_int = "id", True
        else:
            pk_info = inspector.get_pk_constraint(table).get("constrained_columns") or []
            if not pk_info:
                continue
            pk, pk_is_int = pk_info[0], False
        count = 0
        if table == "exams":
            # 自引用复合外键要求先删补考/重修行（makeup_for_id 非空），再删原考试；
            # 直接清空 makeup_for_id 会违反 CHECK ck_exam_makeup_rule_required。
            for pass_no in (1, 2):
                cond = "AND `makeup_for_id` IS NOT NULL" if pass_no == 1 else "AND `makeup_for_id` IS NULL"
                for start in range(0, len(ids), 500):
                    chunk = ids[start:start + 500]
                    params = {f"i{i}": (int(v) if pk_is_int and str(v).lstrip("-").isdigit() else v) for i, v in enumerate(chunk)}
                    placeholders = ",".join(f":i{i}" for i in range(len(chunk)))
                    res = db.execute(text(f"DELETE FROM `{table}` WHERE `{pk}` IN ({placeholders}) {cond}"), params)
                    count += int(res.rowcount or 0)
        else:
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                params = {f"i{i}": (int(v) if pk_is_int and str(v).lstrip("-").isdigit() else v) for i, v in enumerate(chunk)}
                placeholders = ",".join(f":i{i}" for i in range(len(chunk)))
                res = db.execute(text(f"DELETE FROM `{table}` WHERE `{pk}` IN ({placeholders})"), params)
                count += int(res.rowcount or 0)
        deleted[table] = count
    placeholders = ",".join(f":b{i}" for i in range(len(batch_ids)))
    params = {f"b{i}": b for i, b in enumerate(batch_ids)}
    db.execute(text(f"DELETE FROM {MARKS_TABLE} WHERE batch_id IN ({placeholders})"), params)
    db.execute(text(f"DELETE FROM {BATCH_TABLE} WHERE batch_id IN ({placeholders})"), params)
    db.flush()
    return {"deleted": sum(deleted.values()), "tables": deleted, "batches": batch_ids}
