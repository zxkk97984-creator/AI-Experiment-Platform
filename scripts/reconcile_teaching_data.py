#!/usr/bin/env python3
"""Snapshot and reconcile teaching data between baseline and restored DB/files (plan 04.5).

Compares rosters, offerings/enrollments, answers/submissions with revisions,
manual grade events, official gradebook snapshots and file checksums. Missing,
duplicate, version-regressed and state-conflict records are classified against
an allowed loss window (records changed after the recovery point may be
legitimately absent).  Repairs are recorded through their own operational
audit paths; this tool never mutates business data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text

TABLE_SPECS: dict[str, dict] = {
    "majors": {"keys": ("id",), "fields": ("code", "name", "status", "updated_at")},
    "administrative_classes": {"keys": ("id",), "fields": ("major_id", "code", "name", "entry_year", "grade_year", "status", "updated_at")},
    "administrative_class_memberships": {"keys": ("id",), "fields": ("administrative_class_id", "class_id", "student_id", "active_student_id", "status", "joined_at", "left_at", "created_at")},
    "legacy_administrative_class_mappings": {"keys": ("legacy_class_id",), "fields": ("administrative_class_id", "confirmed_by_id", "reason", "updated_at")},
    "academic_terms": {"keys": ("id",), "fields": ("code", "name", "start_date", "end_date", "status", "updated_at")},
    "teaching_classes": {"keys": ("id",), "fields": ("academic_term_id", "code", "name", "status", "updated_at")},
    "teaching_class_students": {"keys": ("id",), "fields": ("teaching_class_id", "student_id", "status", "joined_at", "removed_at", "updated_at"), "unique": ("teaching_class_id", "student_id")},
    "course_offerings": {"keys": ("id",), "fields": ("course_id", "academic_term_id", "teaching_class_id", "code", "name", "teacher_id", "status", "updated_at")},
    "offering_enrollments": {"keys": ("id",), "fields": ("offering_id", "student_id", "status", "origin", "active_scope_key", "updated_at"), "unique": ("offering_id", "student_id")},
    "assignments": {"keys": ("id",), "fields": ("course_id", "offering_id", "title", "status", "updated_at")},
    "judge_questions": {"keys": ("id",), "fields": ("assignment_id", "title", "grading_mode", "updated_at")},
    "submissions": {"keys": ("id",), "fields": ("question_id", "student_id", "status", "grading_status", "score", "result_revision", "finished_at", "updated_at"), "revision": "result_revision", "state_order": {"pending": 0, "queued": 1, "running": 2, "completed": 3, "system_error": 3}},
    "exams": {"keys": ("id",), "fields": ("course_id", "offering_id", "title", "status", "updated_at")},
    "exam_questions": {"keys": ("id",), "fields": ("exam_id", "prompt", "points", "updated_at")},
    "exam_submissions": {"keys": ("id",), "fields": ("exam_id", "student_id", "status", "score", "submission_reason", "submitted_at", "last_saved_at", "updated_at"), "unique": ("exam_id", "student_id"), "state_order": {"started": 0, "submitted": 1, "grading": 2, "graded": 3, "review_required": 3}},
    "exam_answers": {"keys": ("id",), "fields": ("submission_id", "question_id", "version", "score", "grading_status", "result_revision", "manual_score_at", "updated_at"), "revision": "result_revision", "extra_revision": "version"},
    "manual_score_audits": {"keys": ("id",), "fields": ("target_kind", "target_id", "score", "result_revision", "actor_role", "source", "previous_score", "created_at")},
    "gradebooks": {"keys": ("id",), "fields": ("offering_id", "revision", "published_snapshot_id", "created_at")},
    "gradebook_adjustments": {"keys": ("id",), "fields": ("gradebook_id", "student_id", "score", "reason", "updated_by_id", "updated_at"), "unique": ("gradebook_id", "student_id")},
    "gradebook_snapshots": {"keys": ("id",), "fields": ("gradebook_id", "revision", "kind", "payload_hash", "source_snapshot_id", "created_at"), "unique": ("gradebook_id", "revision")},
    "grade_appeals": {"keys": ("id",), "fields": ("target_kind", "kind", "target_id", "student_id", "status", "result_revision_snapshot", "score_before", "score_after", "score_max", "visible_at", "resolved_at", "withdrawn_at", "updated_at")},
    "admin_batches": {"keys": ("id",), "fields": ("actor_id", "kind", "status", "summary", "preview_digest", "policy_version", "finished_at", "error_code", "updated_at")},
    "admin_batch_items": {"keys": ("id",), "fields": ("batch_id", "row_number", "status", "prepared_hash"), "unique": ("batch_id", "row_number")},
}


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _rows_to_records(rows, spec: dict) -> dict:
    records = {}
    keys = spec["keys"]
    fields = spec["fields"]
    for row in rows:
        mapping = dict(row)
        key = ":".join(str(mapping.get(k)) for k in keys)
        records[key] = {field: _iso(mapping.get(field)) for field in fields}
    return records


def snapshot_database(database_url: str, *, tables: dict | None = None) -> dict:
    engine = create_engine(database_url)
    specs = tables or TABLE_SPECS
    tables_out: dict[str, Any] = {}
    try:
        existing = set(inspect(engine).get_table_names())
        with engine.connect() as conn:
            for table, spec in specs.items():
                if table not in existing:
                    continue
                columns = {c["name"] for c in inspect(engine).get_columns(table)}
                fields = [f for f in spec["fields"] if f in columns]
                key_cols = [k for k in spec["keys"] if k in columns]
                if not key_cols:
                    continue
                select_cols = list(dict.fromkeys([*key_cols, *fields]))
                sql = f"SELECT {', '.join('`' + c + '`' for c in select_cols)} FROM `{table}` ORDER BY {', '.join('`' + c + '`' for c in key_cols)}"
                rows = conn.execute(text(sql)).mappings().all()
                records = _rows_to_records(rows, {"keys": key_cols, "fields": fields})
                unique_keys = [u for u in (spec.get("unique") or []) if u in columns]
                duplicate_groups = {}
                if unique_keys:
                    seen: dict[str, list[str]] = {}
                    for key, rec in records.items():
                        natural = "|".join(str(rec.get(u)) for u in unique_keys)
                        seen.setdefault(natural, []).append(key)
                    duplicate_groups = {k: v for k, v in seen.items() if len(v) > 1}
                tables_out[table] = {
                    "count": len(records), "records": records,
                    "duplicates": duplicate_groups,
                    "spec": {"keys": key_cols, "fields": fields, "unique": unique_keys,
                             "revision": spec.get("revision"), "extra_revision": spec.get("extra_revision"),
                             "state_order": spec.get("state_order")},
                }
            # session_version is part of auth state; include separately
            if "users" in existing:
                user_columns = {c["name"] for c in inspect(engine).get_columns("users")}
                wanted = [c for c in ("id", "username", "role", "status", "session_version") if c in user_columns]
                if "id" in wanted:
                    sql = f"SELECT {', '.join('`' + c + '`' for c in wanted)} FROM `users` ORDER BY `id`"
                    rows = conn.execute(text(sql)).mappings().all()
                    tables_out["users"] = {
                        "count": len(rows),
                        "records": {str(r["id"]): {k: _iso(v) for k, v in dict(r).items() if k != "id"} for r in rows},
                        "duplicates": {},
                        "spec": {"keys": ["id"], "fields": [c for c in wanted if c != "id"],
                                 "unique": [], "revision": None, "extra_revision": None,
                                 "state_order": None},
                    }
        missing_tables = sorted(table for table in specs if table not in tables_out)
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "tables": tables_out,
            "missing_tables": missing_tables,
        }
    finally:
        engine.dispose()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def snapshot_files(roots: list[tuple[str, Path]]) -> dict:
    files: dict[str, dict] = {}
    for area, root in roots:
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"文件目录不存在或不是目录: {root}")
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(root).as_posix()
            files[f"{area}/{rel}"] = {
                "sha256": _sha256(path), "size": path.stat().st_size,
                "mtime": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(),
            }
    return files


def snapshot(database_url: str, file_roots: list[tuple[str, Path]] | None = None) -> dict:
    data = snapshot_database(database_url)
    data["files"] = snapshot_files(file_roots or [])
    return data


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _record_time(record: dict) -> datetime | None:
    for key in ("updated_at", "finished_at", "created_at", "created_at", "submitted_at", "manual_score_at"):
        parsed = _parse_time(record.get(key))
        if parsed:
            return parsed
    return None


def compare_snapshots(baseline: dict, restored: dict, *, allow_loss_since: str | None = None) -> dict:
    """Compare snapshots; diffs before the allowed loss window are blocking."""
    loss_cutoff = _parse_time(allow_loss_since) if allow_loss_since else None
    diffs: list[dict] = []
    summary: dict[str, dict] = {}

    def within_loss_window(record: dict | None, fallback_time: Any = None) -> bool:
        if loss_cutoff is None:
            return False
        stamp = _record_time(record or {}) or _parse_time(fallback_time)
        return bool(stamp and stamp >= loss_cutoff)

    if not isinstance(baseline, dict) or not isinstance(restored, dict):
        diffs.append({"severity": "blocking", "category": "invalid_snapshot",
                      "table": "*", "detail": "基准或恢复快照不是 JSON 对象"})
        baseline = baseline if isinstance(baseline, dict) else {}
        restored = restored if isinstance(restored, dict) else {}

    raw_base_tables = baseline.get("tables")
    raw_rest_tables = restored.get("tables")
    if not isinstance(raw_base_tables, dict):
        diffs.append({"severity": "blocking", "category": "invalid_snapshot",
                      "table": "*", "detail": "基准快照缺少 tables 对象"})
        raw_base_tables = {}
    if not isinstance(raw_rest_tables, dict):
        diffs.append({"severity": "blocking", "category": "invalid_snapshot",
                      "table": "*", "detail": "恢复快照缺少 tables 对象"})
        raw_rest_tables = {}
    base_tables = {t: v for t, v in raw_base_tables.items() if isinstance(v, dict)}
    rest_tables = {t: v for t, v in raw_rest_tables.items() if isinstance(v, dict)}

    baseline_record_total = sum(
        len(t.get("records") or {}) for t in base_tables.values()
    )
    raw_base_files = baseline.get("files")
    if raw_base_files is not None and not isinstance(raw_base_files, dict):
        diffs.append({"severity": "blocking", "category": "invalid_snapshot",
                      "table": "files", "detail": "基准快照 files 字段格式无效"})
    base_files = raw_base_files if isinstance(raw_base_files, dict) else {}
    raw_rest_files = restored.get("files")
    if raw_rest_files is not None and not isinstance(raw_rest_files, dict):
        diffs.append({"severity": "blocking", "category": "invalid_snapshot",
                      "table": "files", "detail": "恢复快照 files 字段格式无效"})
    rest_files = raw_rest_files if isinstance(raw_rest_files, dict) else {}
    if baseline_record_total == 0 and not base_files:
        diffs.append({"severity": "blocking", "category": "empty_baseline",
                      "table": "*", "detail": "基准快照不包含任何受监控表记录或文件，无法证明恢复结果"})

    for table in sorted(set(base_tables) | set(rest_tables)):
        if table == "users":
            # session_version intentionally changes on restore; compare identity only.
            b_records = (base_tables.get(table) or {}).get("records", {})
            r_records = (rest_tables.get(table) or {}).get("records", {})
            if base_tables.get(table) and not rest_tables.get(table):
                diffs.append({"severity": "blocking", "category": "missing_table", "table": table,
                              "baseline_count": len(b_records), "restored_count": 0})
            for key in sorted(set(b_records) - set(r_records)):
                diffs.append({"severity": "blocking", "category": "missing_record", "table": table, "id": key})
            for key in sorted(set(r_records) - set(b_records)):
                diffs.append({"severity": "blocking", "category": "extra_record", "table": table, "id": key})
            for key in sorted(set(b_records) & set(r_records)):
                for field in ("username", "role", "status"):
                    if b_records[key].get(field) != r_records[key].get(field):
                        diffs.append({"severity": "blocking", "category": "field_conflict", "table": table, "id": key,
                                      "field": field, "baseline": b_records[key].get(field), "restored": r_records[key].get(field)})
            summary[table] = {"baseline": len(b_records), "restored": len(r_records)}
            continue
        if table not in base_tables:
            count = len((rest_tables.get(table) or {}).get("records", {}))
            if count:
                diffs.append({"severity": "info", "category": "extra_table", "table": table, "restored_count": count})
            continue
        if table not in rest_tables:
            b_records = base_tables[table].get("records", {})
            diffs.append({"severity": "blocking", "category": "missing_table", "table": table,
                          "baseline_count": len(b_records), "restored_count": 0})
            for key, rec in sorted(b_records.items()):
                within = within_loss_window(rec)
                diffs.append({"severity": "allowed_loss" if within else "blocking", "category": "missing_record",
                              "table": table, "id": key})
            summary[table] = {"baseline": len(b_records), "restored": 0}
            continue
        spec = (base_tables[table].get("spec") or rest_tables[table].get("spec") or {})
        b_records = base_tables[table].get("records", {})
        r_records = rest_tables[table].get("records", {})
        counts = {"baseline": len(b_records), "restored": len(r_records), "missing": 0,
                  "extra": 0, "changed": 0, "duplicates": 0}
        for key in sorted(set(b_records) - set(r_records)):
            within = within_loss_window(b_records[key])
            category = "missing_record"
            diffs.append({"severity": "allowed_loss" if within else "blocking", "category": category,
                          "table": table, "id": key, "baseline": b_records[key]})
            counts["missing"] += 1
        for key in sorted(set(r_records) - set(b_records)):
            diffs.append({"severity": "blocking", "category": "extra_record", "table": table, "id": key,
                          "restored": r_records[key]})
            counts["extra"] += 1
        for key in sorted(set(b_records) & set(r_records)):
            b, r = b_records[key], r_records[key]
            if b == r:
                continue
            counts["changed"] += 1
            within = within_loss_window(b) or within_loss_window(r)
            category = "field_conflict"
            severity = "allowed_loss" if within else "blocking"
            rev_field = spec.get("revision")
            extra_rev = spec.get("extra_revision")
            if rev_field:
                b_rev = b.get(rev_field) or 0
                r_rev = r.get(rev_field) or 0
                if r_rev < b_rev:
                    category = "version_regression"
                    severity = "blocking"
                elif r_rev > b_rev:
                    category = "version_conflict"
                    severity = "blocking"
                if extra_rev and (r.get(extra_rev) or 0) < (b.get(extra_rev) or 0):
                    category = "version_regression"
                    severity = "blocking"
                elif extra_rev and (r.get(extra_rev) or 0) > (b.get(extra_rev) or 0):
                    category = "version_conflict"
                    severity = "blocking"
            state_order = spec.get("state_order")
            if state_order and b.get("status") in state_order and r.get("status") in state_order:
                if state_order[r.get("status")] < state_order[b.get("status")]:
                    category = "state_conflict"
                    severity = "blocking"
            diffs.append({"severity": severity, "category": category, "table": table, "id": key,
                          "baseline": b, "restored": r, "changed_fields": sorted(
                              f for f in set(b) | set(r) if b.get(f) != r.get(f))})
        for natural, ids in sorted((base_tables[table].get("duplicates") or {}).items()):
            diffs.append({"severity": "blocking", "category": "duplicate_record", "table": table,
                          "natural_key": natural, "ids": ids, "origin": "baseline"})
            counts["duplicates"] += len(ids)
        for natural, ids in sorted((rest_tables[table].get("duplicates") or {}).items()):
            diffs.append({"severity": "blocking", "category": "duplicate_record", "table": table,
                          "natural_key": natural, "ids": ids})
            counts["duplicates"] += len(ids)
        summary[table] = counts

    file_summary = {"baseline": len(base_files), "restored": len(rest_files), "missing": 0, "extra": 0,
                    "changed": 0, "hash_mismatch": 0}
    for key in sorted(set(base_files) - set(rest_files)):
        within = within_loss_window(None, base_files[key].get("mtime") if isinstance(base_files[key], dict) else None)
        diffs.append({"severity": "allowed_loss" if within else "blocking", "category": "missing_file",
                      "table": "files", "id": key})
        file_summary["missing"] += 1
    for key in sorted(set(rest_files) - set(base_files)):
        diffs.append({"severity": "blocking", "category": "extra_file", "table": "files", "id": key})
        file_summary["extra"] += 1
    for key in sorted(set(base_files) & set(rest_files)):
        b, r = base_files[key], rest_files[key]
        if not isinstance(b, dict) or not isinstance(r, dict):
            diffs.append({"severity": "blocking", "category": "invalid_snapshot",
                          "table": "files", "id": key, "detail": "文件条目格式无效"})
            continue
        if not b.get("sha256") or not r.get("sha256"):
            diffs.append({"severity": "blocking", "category": "missing_file_hash",
                          "table": "files", "id": key})
            continue
        if b.get("sha256") != r.get("sha256"):
            within = within_loss_window(None, b.get("mtime")) or within_loss_window(None, r.get("mtime"))
            diffs.append({"severity": "allowed_loss" if within else "blocking", "category": "file_hash_mismatch",
                          "table": "files", "id": key, "baseline_sha256": b.get("sha256"),
                          "restored_sha256": r.get("sha256")})
            file_summary["changed"] += 1
            file_summary["hash_mismatch"] += 1
    summary["files"] = file_summary
    blocking = [d for d in diffs if d["severity"] == "blocking"]
    allowed = [d for d in diffs if d["severity"] == "allowed_loss"]
    return {
        "ok": not blocking,
        "allow_loss_since": allow_loss_since,
        "summary": summary,
        "counts": {"blocking": len(blocking), "allowed_loss": len(allowed), "total": len(diffs)},
        "blocking_diffs": blocking,
        "allowed_loss_diffs": allowed,
        "diffs": diffs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("--database-url", required=True)
    snap.add_argument("--files", action="append", default=[], metavar="AREA=DIR")
    snap.add_argument("--out", type=Path, required=True)
    rec = sub.add_parser("reconcile")
    rec.add_argument("--baseline", type=Path, required=True)
    rec.add_argument("--restored", type=Path, required=True)
    rec.add_argument("--allow-loss-since", default=None, help="该时间点之后的新增/变更允许丢失（RPO 窗口）")
    rec.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.command == "snapshot":
        try:
            roots = []
            for item in args.files:
                if "=" not in item:
                    raise ValueError(f"文件目录参数格式应为 AREA=DIR: {item!r}")
                area, path = item.split("=", 1)
                roots.append((area, Path(path)))
            data = snapshot(args.database_url, roots)
            if not data.get("tables"):
                print(json.dumps({"ok": False, "errors": ["未找到任何受监控业务表，拒绝生成空基准快照"]},
                                 ensure_ascii=False))
                return 1
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps({"ok": True, "tables": {k: v["count"] for k, v in data["tables"].items()},
                              "files": len(data["files"]), "out": str(args.out)}, ensure_ascii=False))
            return 0
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}, ensure_ascii=False))
            return 1
    try:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        restored = json.loads(args.restored.read_text(encoding="utf-8"))
        report = compare_snapshots(baseline, restored, allow_loss_since=args.allow_loss_since)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "errors": [f"{type(exc).__name__}: {exc}"]}, ensure_ascii=False))
        return 1
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ok", "counts", "summary")}, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
