#!/usr/bin/env python3
"""Reconcile an exam's confirmed answers, submission receipts, scores, official
gradebook snapshots and student exports (plan 06.5 / 06.6).

`collect` reads a database (disposable drill or exported snapshot copy) and
records per-student answer content digests, versions, submission reason,
task/score revisions and official snapshot metadata. `reconcile` compares an
expected/baseline record with the actual record and optional student export
rows, failing on any answer loss, version regression, duplicate scoring,
missing/extra student, missing receipt, unverified student or score mismatch.

Reports and collected records are redacted: they never contain student
usernames, real names, student numbers, plaintext answers, tokens or cookies.
Student identity matching uses one-way digests so CSV/XLSX exports can still
be reconciled by student number without printing it.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text

SCORE_TOLERANCE = Decimal("0.005")
COMPLETED_SUBMISSION_STATUSES = ("submitted", "grading", "graded", "review_required")
TERMINAL_GRADED_STATUSES = ("graded", "review_required")
VALID_SUBMISSION_REASONS = ("manual", "time_expired", "teacher_forced")
PENDING_GRADING_STATUSES = ("pending", "queued", "running")


def identity_digest(kind: str, value: Any) -> str:
    """One-way identity digest used for redacted matching against export rows."""
    normalized = str(value).strip()
    return hashlib.sha256(f"dai-reconcile:{kind}:{normalized}".encode("utf-8")).hexdigest()


def answer_digest(answer: dict) -> str:
    selected = answer.get("selected_options")
    if isinstance(selected, list):
        selected = sorted(str(item) for item in selected)
    elif selected is None:
        selected = []
    payload = {
        "selected_options": selected,
        "text_answers": answer.get("text_answers") or {},
        "code_answer": answer.get("code_answer") or "",
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _canonical_hash(payload: Any) -> str:
    serialized = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return number if number.is_finite() else None


def scores_equal(left: Any, right: Any, *, tolerance: Decimal = SCORE_TOLERANCE) -> bool:
    if left is None and right is None:
        return True
    a, b = _to_decimal(left), _to_decimal(right)
    if a is None or b is None:
        return left is None and right is None
    return abs(a - b) <= tolerance


def _score_text(value: Any) -> str | None:
    number = _to_decimal(value)
    return None if number is None else str(number)


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _snapshot_payload(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def _extract_snapshot_rows(payload: Any, exam_id: int) -> tuple[dict, dict, list[int]]:
    """Return (per-student summary, exam raw scores, duplicate student ids)."""
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        return {}, {}, []
    exam_column_keys: set[str] = set()
    config = payload.get("config")
    if isinstance(config, list):
        for group in config:
            if not isinstance(group, dict):
                continue
            for column in group.get("columns") or []:
                if (isinstance(column, dict) and column.get("source_kind") == "exam"
                        and str(column.get("source_id")) == str(exam_id)
                        and isinstance(column.get("key"), str)):
                    exam_column_keys.add(column["key"])
    rows_summary: dict[str, dict] = {}
    exam_raw_scores: dict[str, str | None] = {}
    counts: dict[int, int] = {}
    for row in payload["rows"]:
        if not isinstance(row, dict):
            continue
        student_id = _int_or_none(row.get("student_id"))
        if student_id is None:
            continue
        counts[student_id] = counts.get(student_id, 0) + 1
        key = str(student_id)
        cells = row.get("cells")
        cells_digest = (_canonical_hash(cells) if cells is not None else None)
        rows_summary.setdefault(key, {
            "final_score": _score_text(row.get("final_score")),
            "calculated_score": _score_text(row.get("calculated_score")),
            "cells_digest": cells_digest,
        })
        if exam_column_keys and isinstance(cells, dict):
            for column_key in sorted(exam_column_keys):
                cell = cells.get(column_key)
                if not isinstance(cell, dict):
                    continue
                source = cell.get("source")
                if (isinstance(source, dict) and source.get("kind") == "exam"
                        and str(source.get("id")) == str(exam_id)
                        and source.get("score") is not None):
                    exam_raw_scores.setdefault(key, _score_text(source.get("score")))
                    break
    duplicates = sorted(student_id for student_id, count in counts.items() if count > 1)
    return rows_summary, exam_raw_scores, duplicates


def collect_exam(database_url: str, exam_id: int) -> dict:
    engine = create_engine(database_url)
    try:
        existing = set(inspect(engine).get_table_names())
        out: dict[str, Any] = {"exam_id": exam_id, "students": {}, "snapshots": [], "exam_grades": []}
        with engine.connect() as conn:
            identity_rows = conn.execute(text(
                "SELECT u.id AS student_id, u.username, u.student_no, u.real_name FROM users u "
                "WHERE u.id IN (SELECT student_id FROM exam_submissions WHERE exam_id = :exam_id) "
                "ORDER BY u.id"
            ), {"exam_id": exam_id}).mappings().all()
            for row in identity_rows:
                uid = str(row["student_id"])
                out["students"][uid] = {
                    "student_id": row["student_id"],
                    "username_hash": (identity_digest("username", row["username"])
                                      if row["username"] else None),
                    "student_no_hash": (identity_digest("student_no", row["student_no"])
                                        if row["student_no"] else None),
                    "name_hash": (identity_digest("name", row["real_name"])
                                  if row["real_name"] else None),
                    "submissions": [], "answers": {}, "receipts": [],
                }
            rows = conn.execute(text(
                "SELECT es.id AS submission_id, es.student_id, es.status, es.submission_reason, "
                "es.score, es.submitted_at, es.graded_at FROM exam_submissions es "
                "WHERE es.exam_id = :exam_id ORDER BY es.id"
            ), {"exam_id": exam_id}).mappings().all()
            for row in rows:
                uid = str(row["student_id"])
                entry = out["students"].setdefault(uid, {
                    "student_id": row["student_id"], "username_hash": None,
                    "student_no_hash": None, "name_hash": None,
                    "submissions": [], "answers": {}, "receipts": [],
                })
                entry["submissions"].append({
                    "submission_id": row["submission_id"], "status": row["status"],
                    "submission_reason": row["submission_reason"], "score": row["score"],
                    "submitted_at": str(row["submitted_at"]) if row["submitted_at"] else None,
                    "graded_at": str(row["graded_at"]) if row["graded_at"] else None,
                })
            if "exam_questions" in existing:
                question_rows = conn.execute(text(
                    "SELECT id FROM exam_questions WHERE exam_id = :exam_id ORDER BY id"
                ), {"exam_id": exam_id}).mappings().all()
                out["question_ids"] = [int(row["id"]) for row in question_rows]
            if "exam_answers" in existing:
                answers = conn.execute(text(
                    "SELECT ea.id, ea.submission_id, ea.question_id, ea.selected_options, ea.text_answers, "
                    "ea.code_answer, ea.version, ea.score, ea.grading_status, ea.result_revision, "
                    "ea.manual_score_at, es.student_id FROM exam_answers ea "
                    "JOIN exam_submissions es ON es.id = ea.submission_id WHERE es.exam_id = :exam_id"
                ), {"exam_id": exam_id}).mappings().all()
                for ans in answers:
                    uid = str(ans["student_id"])
                    entry = out["students"].setdefault(uid, {
                        "student_id": ans["student_id"], "username_hash": None,
                        "student_no_hash": None, "name_hash": None,
                        "submissions": [], "answers": {}, "receipts": [],
                    })
                    entry["answers"][str(ans["question_id"])] = {
                        "digest": answer_digest(dict(ans)),
                        "version": int(ans["version"] or 0),
                        "score": ans["score"],
                        "grading_status": ans["grading_status"],
                        "result_revision": int(ans["result_revision"] or 0),
                        "manual_score_at": str(ans["manual_score_at"]) if ans["manual_score_at"] else None,
                    }
            if "exam_grades" in existing:
                grades = conn.execute(text(
                    "SELECT eg.student_id, eg.score FROM exam_grades eg "
                    "WHERE eg.exam_id = :exam_id ORDER BY eg.student_id"
                ), {"exam_id": exam_id}).mappings().all()
                out["exam_grades"] = [{"student_id": g["student_id"], "score": g["score"]}
                                      for g in grades]
            if "gradebook_snapshots" in existing and "gradebooks" in existing:
                snapshots = conn.execute(text(
                    "SELECT gs.id, gs.gradebook_id, gs.revision, gs.kind, gs.payload_hash, "
                    "gs.payload, gs.created_at, gb.offering_id FROM gradebook_snapshots gs "
                    "JOIN gradebooks gb ON gb.id = gs.gradebook_id "
                    "WHERE gb.offering_id = (SELECT offering_id FROM exams WHERE id = :exam_id) "
                    "ORDER BY gs.id"
                ), {"exam_id": exam_id}).mappings().all()
                collected_snapshots = []
                for snap in snapshots:
                    payload = _snapshot_payload(snap["payload"])
                    computed = _canonical_hash(payload) if isinstance(payload, (dict, list)) else None
                    rows_summary, exam_raw_scores, duplicate_ids = _extract_snapshot_rows(payload, exam_id)
                    entry = {
                        "id": snap["id"], "gradebook_id": snap["gradebook_id"],
                        "revision": snap["revision"], "kind": snap["kind"],
                        "payload_hash": snap["payload_hash"], "computed_hash": computed,
                        "hash_valid": bool(computed is not None and computed == snap["payload_hash"]),
                        "created_at": str(snap["created_at"]) if snap["created_at"] else None,
                        "offering_id": snap["offering_id"],
                    }
                    if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
                        entry["row_count"] = len(payload["rows"])
                    if rows_summary:
                        entry["rows"] = rows_summary
                    if exam_raw_scores:
                        entry["exam_raw_scores"] = exam_raw_scores
                    if duplicate_ids:
                        entry["duplicate_student_ids"] = duplicate_ids
                    collected_snapshots.append(entry)
                out["snapshots"] = collected_snapshots
        return out
    finally:
        engine.dispose()


def _build_student_index(students: dict) -> dict[str, dict[str, set[str]]]:
    index: dict[str, dict[str, set[str]]] = {
        "student_id": {}, "username": {}, "student_no": {}, "name": {},
    }
    for uid, student in students.items():
        if not isinstance(student, dict):
            continue
        student_id = student.get("student_id")
        if student_id is not None:
            index["student_id"].setdefault(str(student_id), set()).add(uid)
        for kind, plain_keys, hash_key in (
            ("username", ("username",), "username_hash"),
            ("student_no", ("student_no",), "student_no_hash"),
            ("name", ("name", "real_name"), "name_hash"),
        ):
            for plain_key in plain_keys:
                if student.get(plain_key) not in (None, ""):
                    index[kind].setdefault(identity_digest(kind, student[plain_key]), set()).add(uid)
            if student.get(hash_key):
                index[kind].setdefault(str(student[hash_key]), set()).add(uid)
    return index


def _normalize_export_row(row: Any) -> dict:
    if not isinstance(row, dict):
        return {"identity": {}, "scores": {}}
    normalized = {}
    for key, value in row.items():
        text_key = str(key).strip().lstrip("\ufeff")
        normalized[text_key] = value
    identity: dict[str, Any] = {}
    for key in ("student_id", "username", "student", "账号", "用户名",
                "student_no", "学号", "name", "real_name", "姓名"):
        if key in normalized and normalized[key] not in (None, ""):
            identity[key] = normalized[key]
    scores: dict[str, Any] = {}
    for key in ("score", "成绩", "考试得分", "final_score", "最终总分",
                "calculated_score", "计算总分"):
        if key in normalized and normalized[key] not in (None, ""):
            scores[key] = normalized[key]
    return {"identity": identity, "scores": scores}


def _export_ref(identity: dict) -> str:
    if not identity:
        return "unidentified"
    canonical = json.dumps({key: str(value) for key, value in sorted(identity.items())},
                           sort_keys=True, ensure_ascii=False)
    return identity_digest("export", canonical)[:16]


def _resolve_export_student(identity: dict, index: dict[str, dict[str, set[str]]]) -> tuple[str, str | None]:
    checks: list[tuple[str | None, set[str]]] = []
    if "student_id" in identity:
        checks.append((str(identity["student_id"]).strip(),
                       index["student_id"].get(str(identity["student_id"]).strip(), set())))
    for key in ("username", "student", "账号", "用户名"):
        if key in identity:
            digest = identity_digest("username", identity[key])
            checks.append((digest, index["username"].get(digest, set())))
    for key in ("student_no", "学号"):
        if key in identity:
            digest = identity_digest("student_no", identity[key])
            checks.append((digest, index["student_no"].get(digest, set())))
    for key in ("name", "real_name", "姓名"):
        if key in identity:
            digest = identity_digest("name", identity[key])
            checks.append((digest, index["name"].get(digest, set())))
    for _, candidates in checks:
        if len(candidates) == 1:
            return "matched", next(iter(candidates))
        if len(candidates) > 1:
            return "ambiguous", None
    return "unmatched", None


def _official_exam_score(student: dict, exam_grades: dict[int, Any]) -> Any:
    submissions = student.get("submissions") if isinstance(student.get("submissions"), list) else []
    if len(submissions) == 1 and isinstance(submissions[0], dict) \
            and submissions[0].get("score") is not None:
        return submissions[0].get("score")
    student_id = _int_or_none(student.get("student_id"))
    if student_id is not None:
        return exam_grades.get(student_id)
    return None


def _latest_snapshot_with_rows(record: dict) -> dict | None:
    snapshots = record.get("snapshots")
    if not isinstance(snapshots, list):
        return None
    candidates = []
    for snapshot in snapshots:
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("rows"), dict):
            continue
        if snapshot.get("kind") not in (None, "published", "archive"):
            continue
        revision = _int_or_none(snapshot.get("revision")) or 0
        candidates.append((revision, str(snapshot.get("id") or ""), snapshot))
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[0], item[1]))[2]


def _reconcile_exports(record: dict, students: dict, exports: list,
                       exam_grades: dict[int, Any]) -> list[dict]:
    issues: list[dict] = []
    index = _build_student_index(students)
    latest_snapshot = _latest_snapshot_with_rows(record)
    snapshot_rows = latest_snapshot.get("rows") if latest_snapshot else None
    seen_uids: set[str] = set()
    for raw_row in exports:
        info = _normalize_export_row(raw_row)
        identity, scores = info["identity"], info["scores"]
        if not identity:
            issues.append({"type": "export_missing_identity", "export_ref": "unidentified"})
            continue
        status, uid = _resolve_export_student(identity, index)
        ref = _export_ref(identity)
        if status == "ambiguous":
            issues.append({"type": "export_ambiguous", "export_ref": ref})
            continue
        if status == "unmatched" or uid is None:
            issues.append({"type": "export_unmatched", "export_ref": ref})
            continue
        student = students.get(uid)
        if not isinstance(student, dict):
            issues.append({"type": "export_unmatched", "export_ref": ref})
            continue
        student_id = _int_or_none(student.get("student_id"))
        if uid in seen_uids:
            issues.append({"type": "duplicate_export", "student_id": student_id,
                           "export_ref": ref})
            continue
        seen_uids.add(uid)
        if not scores:
            issues.append({"type": "export_score_missing", "student_id": student_id})
            continue
        legacy_score = scores.get("score", scores.get("成绩", scores.get("考试得分")))
        if legacy_score is not None:
            official = _official_exam_score(student, exam_grades)
            if not scores_equal(official, legacy_score):
                issues.append({
                    "type": "export_mismatch", "student_id": student_id,
                    "field": "score", "official": _score_text(official),
                    "exported": _score_text(legacy_score),
                })
        snapshot_row = None
        if isinstance(snapshot_rows, dict) and student_id is not None:
            snapshot_row = snapshot_rows.get(str(student_id))
        for field, aliases in (
            ("final_score", ("final_score", "最终总分")),
            ("calculated_score", ("calculated_score", "计算总分")),
        ):
            exported = next((scores[key] for key in aliases if key in scores), None)
            if exported is None:
                continue
            if not isinstance(snapshot_row, dict) or snapshot_row.get(field) is None:
                issues.append({"type": "export_reference_missing", "student_id": student_id,
                               "field": field})
                continue
            if not scores_equal(snapshot_row.get(field), exported):
                issues.append({
                    "type": "export_mismatch", "student_id": student_id,
                    "field": field, "official": _score_text(snapshot_row.get(field)),
                    "exported": _score_text(exported),
                })
    for uid, student in students.items():
        if uid not in seen_uids:
            student_id = _int_or_none(student.get("student_id")) if isinstance(student, dict) else None
            issues.append({"type": "export_missing", "student_id": student_id})
    return issues


def _reconcile_snapshots(record: dict, students: dict, issue_list: list[dict]) -> None:
    snapshots = record.get("snapshots")
    if not isinstance(snapshots, list):
        return
    seen_ids: set[Any] = set()
    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        snapshot_id = snapshot.get("id")
        if snapshot_id in seen_ids:
            issue_list.append({"type": "duplicate_snapshot", "snapshot_id": snapshot_id})
        seen_ids.add(snapshot_id)
        if snapshot.get("hash_valid") is False:
            issue_list.append({"type": "snapshot_hash_invalid", "snapshot_id": snapshot_id})
        for student_id in snapshot.get("duplicate_student_ids") or []:
            issue_list.append({"type": "duplicate_scoring", "student_id": _int_or_none(student_id),
                               "snapshot_id": snapshot_id,
                               "detail": "duplicate snapshot row"})
        raw_scores = snapshot.get("exam_raw_scores")
        if isinstance(raw_scores, dict):
            by_sid = {}
            for uid, student in students.items():
                if isinstance(student, dict):
                    sid = _int_or_none(student.get("student_id"))
                    if sid is not None:
                        by_sid[sid] = student
            for sid_key, snapshot_score in raw_scores.items():
                sid = _int_or_none(sid_key)
                student = by_sid.get(sid) if sid is not None else None
                if not student:
                    continue
                submissions = student.get("submissions") or []
                if len(submissions) != 1 or not isinstance(submissions[0], dict):
                    continue
                sub = submissions[0]
                if sub.get("status") != "graded" or sub.get("score") is None:
                    continue
                if not scores_equal(sub.get("score"), snapshot_score):
                    issue_list.append({
                        "type": "snapshot_score_mismatch", "student_id": sid,
                        "snapshot_id": snapshot_id,
                        "official": _score_text(sub.get("score")),
                        "snapshot": _score_text(snapshot_score),
                    })
    latest_snapshot = _latest_snapshot_with_rows(record)
    if latest_snapshot is not None:
        rows = latest_snapshot.get("rows") or {}
        present = {_int_or_none(key) for key in rows}
        for student in students.values():
            if not isinstance(student, dict):
                continue
            sid = _int_or_none(student.get("student_id"))
            if sid is not None and sid not in present:
                issue_list.append({
                    "type": "snapshot_student_missing", "student_id": sid,
                    "snapshot_id": latest_snapshot.get("id"),
                })


def reconcile(record: dict, *, exports: list[dict] | None = None,
              expected_student_ids: list[int] | None = None) -> dict:
    """Validate internal consistency and full per-student coverage of one exam.

    An empty record or empty expected roster never passes. Every student must
    have exactly one terminal manual receipt, matching official exam grade,
    valid answers/versions, consistent official snapshot and (when supplied)
    matching export rows.
    """
    issues: list[dict] = []
    record = record if isinstance(record, dict) else {}
    students = record.get("students")
    if not isinstance(students, dict):
        students = {}
    if not students:
        issues.append({"type": "empty_record", "detail": "记录中没有考生，无法证明逐人核对"})

    expected_ids: list[int] | None = None
    missing_expected_count = 0
    if expected_student_ids is not None:
        expected_ids = []
        for raw in expected_student_ids:
            sid = _int_or_none(raw)
            if sid is not None and sid not in expected_ids:
                expected_ids.append(sid)
        if not expected_ids:
            issues.append({"type": "empty_expected_students", "detail": "应交名单为空"})
        actual_ids = {_int_or_none(student.get("student_id"))
                      for student in students.values() if isinstance(student, dict)}
        actual_ids.discard(None)
        for sid in expected_ids:
            if sid not in actual_ids:
                missing_expected_count += 1
                issues.append({"type": "missing_student", "student_id": sid})
        for sid in sorted(actual_ids - set(expected_ids)):
            issues.append({"type": "unexpected_student", "student_id": sid})

    exam_grades_raw = record.get("exam_grades") or []
    exam_grades: dict[int, Any] = {}
    grade_counts: dict[int, int] = {}
    if isinstance(exam_grades_raw, list):
        for grade in exam_grades_raw:
            if not isinstance(grade, dict):
                continue
            sid = _int_or_none(grade.get("student_id"))
            if sid is None:
                continue
            grade_counts[sid] = grade_counts.get(sid, 0) + 1
            exam_grades[sid] = grade.get("score")
    for sid, count in sorted(grade_counts.items()):
        if count > 1:
            issues.append({"type": "duplicate_scoring", "student_id": sid,
                           "detail": f"{count} exam_grade rows"})

    question_ids = record.get("question_ids")
    expected_questions: set[int] | None = None
    if isinstance(question_ids, list) and question_ids:
        try:
            expected_questions = {int(item) for item in question_ids}
        except (TypeError, ValueError):
            expected_questions = None

    for uid, student in students.items():
        if not isinstance(student, dict):
            issues.append({"type": "student_record_invalid",
                           "student_ref": identity_digest("record_uid", uid)[:16]})
            continue
        sid = _int_or_none(student.get("student_id"))
        submissions = student.get("submissions")
        submissions = submissions if isinstance(submissions, list) else []
        single_submission = None
        if len(submissions) == 0:
            issues.append({"type": "missing_receipt", "student_id": sid})
        elif len(submissions) > 1:
            issues.append({"type": "duplicate_scoring", "student_id": sid,
                           "detail": f"{len(submissions)} submissions"})
        else:
            single_submission = submissions[0] if isinstance(submissions[0], dict) else {}
            status_value = single_submission.get("status")
            reason = single_submission.get("submission_reason")
            if status_value not in COMPLETED_SUBMISSION_STATUSES:
                issues.append({"type": "receipt_not_terminal", "student_id": sid,
                               "status": status_value})
            elif status_value != "graded":
                issues.append({"type": "submission_not_graded", "student_id": sid,
                               "status": status_value})
            if reason not in VALID_SUBMISSION_REASONS:
                issues.append({"type": "receipt_reason_invalid", "student_id": sid,
                               "reason": reason})
            if "submitted_at" in single_submission and single_submission.get("submitted_at") is None:
                issues.append({"type": "receipt_submitted_at_missing", "student_id": sid})
            if status_value == "graded" and single_submission.get("score") is None:
                issues.append({"type": "score_missing", "student_id": sid})
            if sid is not None:
                if sid not in exam_grades:
                    if status_value in TERMINAL_GRADED_STATUSES:
                        issues.append({"type": "exam_grade_missing", "student_id": sid})
                else:
                    grade_score = exam_grades.get(sid)
                    if status_value == "graded":
                        if grade_score is None:
                            issues.append({"type": "score_missing", "student_id": sid})
                        elif single_submission.get("score") is not None \
                                and not scores_equal(grade_score, single_submission.get("score")):
                            issues.append({
                                "type": "score_mismatch", "student_id": sid,
                                "submission": _score_text(single_submission.get("score")),
                                "exam_grade": _score_text(grade_score),
                            })
        answers = student.get("answers")
        answers = answers if isinstance(answers, dict) else {}
        for qid, answer in answers.items():
            if not isinstance(answer, dict):
                issues.append({"type": "answer_invalid", "student_id": sid,
                               "question_id": qid})
                continue
            version = answer.get("version")
            if (not isinstance(version, int) or isinstance(version, bool) or version < 0):
                issues.append({"type": "answer_version_invalid", "student_id": sid,
                               "question_id": qid})
            grading_status = answer.get("grading_status")
            if grading_status in PENDING_GRADING_STATUSES:
                issues.append({"type": "grading_pending", "student_id": sid,
                               "question_id": qid})
            elif grading_status == "system_error":
                issues.append({"type": "grading_failed", "student_id": sid,
                               "question_id": qid})
            elif grading_status is not None and grading_status != "completed":
                issues.append({"type": "grading_incomplete", "student_id": sid,
                               "question_id": qid})
        if (not answers and single_submission
                and single_submission.get("status") in TERMINAL_GRADED_STATUSES):
            issues.append({"type": "missing_answers", "student_id": sid})
        if expected_questions is not None:
            answer_qids = {_int_or_none(key) for key in answers}
            answer_qids.discard(None)
            for missing_qid in sorted(expected_questions - answer_qids):
                issues.append({"type": "answer_lost", "student_id": sid,
                               "question_id": missing_qid})
            for extra_qid in sorted(answer_qids - expected_questions):
                issues.append({"type": "unexpected_answer", "student_id": sid,
                               "question_id": extra_qid})
            if (single_submission and single_submission.get("status") == "graded"
                    and single_submission.get("score") is not None):
                answer_scores = []
                complete = True
                for question_id in sorted(expected_questions):
                    answer = (answers.get(str(question_id), answers.get(question_id))
                              if isinstance(answers, dict) else None)
                    if not isinstance(answer, dict):
                        complete = False
                        break
                    score_value = _to_decimal(answer.get("score"))
                    if score_value is None:
                        complete = False
                        break
                    answer_scores.append(score_value)
                if complete:
                    computed = sum(answer_scores, Decimal(0))
                    official = _to_decimal(single_submission.get("score"))
                    if official is not None and abs(computed - official) > SCORE_TOLERANCE:
                        issues.append({
                            "type": "score_sum_mismatch", "student_id": sid,
                            "submission": _score_text(official),
                            "computed": _score_text(computed),
                        })
    for sid in sorted(set(exam_grades) - {
            _int_or_none(student.get("student_id"))
            for student in students.values() if isinstance(student, dict)} - {None}):
        issues.append({"type": "unexpected_exam_grade", "student_id": sid})

    _reconcile_snapshots(record, students, issues)
    if exports is not None:
        issues.extend(_reconcile_exports(record, students, list(exports), exam_grades))

    problem_sids: set[int] = set()
    for issue in issues:
        sid = issue.get("student_id")
        if isinstance(sid, int) and not isinstance(sid, bool):
            problem_sids.add(sid)
    verified_students = 0
    unverified_students = 0
    for uid, student in students.items():
        sid = _int_or_none(student.get("student_id")) if isinstance(student, dict) else None
        if sid is not None and sid not in problem_sids:
            verified_students += 1
        else:
            unverified_students += 1
            issues.append({"type": "unverified_student",
                           "student_id": sid if sid is not None else None,
                           "student_ref": (identity_digest("record_uid", uid)[:16]
                                           if sid is None else None)})
    unverified_students += missing_expected_count
    expected_total = len(expected_ids) if expected_ids else len(students)
    issue_counts: dict[str, int] = {}
    for issue in issues:
        issue_type = issue["type"]
        issue_counts[issue_type] = issue_counts.get(issue_type, 0) + 1
    ok = bool(
        students and expected_total > 0 and not issues
        and verified_students == expected_total and unverified_students == 0
    )
    return {
        "ok": ok,
        "verified_students": verified_students,
        "unverified_students": unverified_students,
        "expected_students": expected_total,
        "issues": issues,
        "issue_counts": issue_counts,
    }


def compare_records(baseline: dict, actual: dict, *, exports: list[dict] | None = None,
                    expected_student_ids: list[int] | None = None) -> dict:
    """Per-student check of last confirmed answers/versions vs restored/exported state."""
    issues: list[dict] = []
    baseline = baseline if isinstance(baseline, dict) else {}
    actual = actual if isinstance(actual, dict) else {}
    base_students = baseline.get("students")
    base_students = base_students if isinstance(base_students, dict) else {}
    act_students = actual.get("students")
    act_students = act_students if isinstance(act_students, dict) else {}
    if not base_students:
        issues.append({"type": "empty_baseline", "detail": "基线学生为零，无法证明逐人核对"})
    for uid, base_student in base_students.items():
        if not isinstance(base_student, dict):
            issues.append({"type": "student_record_invalid",
                           "student_ref": identity_digest("record_uid", uid)[:16]})
            continue
        actual_student = act_students.get(uid)
        base_student_id = _int_or_none(base_student.get("student_id"))
        if not isinstance(actual_student, dict):
            issues.append({"type": "missing_student", "student_id": base_student_id,
                           "student_ref": (identity_digest("record_uid", uid)[:16]
                                           if base_student_id is None else None)})
            continue
        base_subs = base_student.get("submissions")
        base_subs = base_subs if isinstance(base_subs, list) else []
        act_subs = actual_student.get("submissions")
        act_subs = act_subs if isinstance(act_subs, list) else []
        if len(act_subs) != len(base_subs):
            issues.append({"type": "submission_count_changed", "student_id": base_student_id,
                           "baseline": len(base_subs), "actual": len(act_subs)})
        for bs in base_subs:
            if not isinstance(bs, dict):
                continue
            matched = next((item for item in act_subs if isinstance(item, dict)
                            and item.get("submission_id") == bs.get("submission_id")), None)
            if matched is None:
                issues.append({"type": "submission_lost", "student_id": base_student_id,
                               "submission_id": bs.get("submission_id")})
                continue
            if bs.get("submission_reason") != matched.get("submission_reason"):
                issues.append({"type": "receipt_reason_changed", "student_id": base_student_id,
                               "baseline": bs.get("submission_reason"),
                               "actual": matched.get("submission_reason")})
            if "status" in bs and "status" in matched and bs.get("status") != matched.get("status"):
                issues.append({"type": "receipt_status_changed", "student_id": base_student_id,
                               "baseline": bs.get("status"), "actual": matched.get("status")})
            if ("submitted_at" in bs and "submitted_at" in matched
                    and bs.get("submitted_at") != matched.get("submitted_at")):
                issues.append({"type": "receipt_time_changed", "student_id": base_student_id})
        base_answers = base_student.get("answers")
        base_answers = base_answers if isinstance(base_answers, dict) else {}
        actual_answers = actual_student.get("answers")
        actual_answers = actual_answers if isinstance(actual_answers, dict) else {}
        for qid, base_answer in base_answers.items():
            if not isinstance(base_answer, dict):
                continue
            actual_answer = actual_answers.get(qid)
            if not isinstance(actual_answer, dict):
                issues.append({"type": "answer_lost", "student_id": base_student_id,
                               "question_id": qid})
                continue
            base_version = _int_or_none(base_answer.get("version")) or 0
            actual_version = _int_or_none(actual_answer.get("version")) or 0
            if actual_version < base_version:
                issues.append({"type": "version_regression", "student_id": base_student_id,
                               "question_id": qid, "baseline_version": base_answer.get("version"),
                               "actual_version": actual_answer.get("version")})
            if actual_version == base_version \
                    and actual_answer.get("digest") != base_answer.get("digest"):
                issues.append({"type": "answer_content_mismatch", "student_id": base_student_id,
                               "question_id": qid})
            base_revision = _int_or_none(base_answer.get("result_revision"))
            actual_revision = _int_or_none(actual_answer.get("result_revision"))
            if base_revision is not None and actual_revision is not None:
                if actual_revision < base_revision:
                    issues.append({"type": "score_revision_regression",
                                   "student_id": base_student_id, "question_id": qid})
                elif (actual_revision == base_revision
                      and actual_version == base_version
                      and base_answer.get("score") is not None
                      and actual_answer.get("score") is not None
                      and not scores_equal(base_answer.get("score"), actual_answer.get("score"))):
                    issues.append({"type": "answer_score_changed_without_revision",
                                   "student_id": base_student_id, "question_id": qid})
    for uid in sorted(set(act_students) - set(base_students)):
        extra = act_students.get(uid)
        issues.append({"type": "extra_student",
                       "student_id": _int_or_none(extra.get("student_id"))
                       if isinstance(extra, dict) else None})

    base_snapshots = [item for item in baseline.get("snapshots") or [] if isinstance(item, dict)]
    actual_snapshots = [item for item in actual.get("snapshots") or [] if isinstance(item, dict)]
    if base_students and not base_snapshots:
        issues.append({"type": "snapshot_missing", "detail": "基线缺少官方成绩快照"})
    if base_students and not actual_snapshots and base_snapshots:
        issues.append({"type": "snapshot_missing", "detail": "实际记录缺少官方成绩快照"})
    act_by_id = {snap.get("id"): snap for snap in actual_snapshots}
    for snap in base_snapshots:
        snapshot_id = snap.get("id")
        match = act_by_id.get(snapshot_id)
        if match is None:
            issues.append({"type": "snapshot_lost", "snapshot_id": snapshot_id})
            continue
        if match.get("payload_hash") != snap.get("payload_hash"):
            issues.append({"type": "snapshot_hash_mismatch", "snapshot_id": snapshot_id})
        if match.get("hash_valid") is False or snap.get("hash_valid") is False:
            issues.append({"type": "snapshot_hash_invalid", "snapshot_id": snapshot_id})
        base_rows = snap.get("rows")
        actual_rows = match.get("rows")
        if isinstance(base_rows, dict):
            if not isinstance(actual_rows, dict):
                issues.append({"type": "snapshot_rows_missing", "snapshot_id": snapshot_id})
            else:
                for sid_key, base_row in base_rows.items():
                    if not isinstance(base_row, dict):
                        continue
                    sid = _int_or_none(sid_key)
                    if sid_key not in actual_rows:
                        issues.append({"type": "snapshot_row_lost", "snapshot_id": snapshot_id,
                                       "student_id": sid})
                        continue
                    actual_row = actual_rows.get(sid_key)
                    if not isinstance(actual_row, dict):
                        issues.append({"type": "snapshot_row_mismatch", "snapshot_id": snapshot_id,
                                       "student_id": sid})
                        continue
                    for field in ("final_score", "calculated_score"):
                        if not scores_equal(base_row.get(field), actual_row.get(field)):
                            issues.append({"type": "snapshot_row_mismatch", "snapshot_id": snapshot_id,
                                           "student_id": sid, "field": field})
                    if base_row.get("cells_digest") != actual_row.get("cells_digest"):
                        issues.append({"type": "snapshot_row_mismatch", "snapshot_id": snapshot_id,
                                       "student_id": sid, "field": "cells_digest"})

    internal = reconcile(actual, exports=exports, expected_student_ids=expected_student_ids)
    if not internal["ok"]:
        issues.extend({"source": "actual", **issue} for issue in internal["issues"])

    problem_sids = {issue.get("student_id") for issue in issues
                    if isinstance(issue.get("student_id"), int)
                    and not isinstance(issue.get("student_id"), bool)}
    missing_uids = set(base_students) - set(act_students)
    verified_students = 0
    for uid, base_student in base_students.items():
        if uid not in act_students or not isinstance(base_student, dict):
            continue
        sid = _int_or_none(base_student.get("student_id"))
        if sid is not None and sid in problem_sids:
            continue
        verified_students += 1
    issue_counts: dict[str, int] = {}
    for issue in issues:
        issue_type = issue["type"]
        issue_counts[issue_type] = issue_counts.get(issue_type, 0) + 1
    zero_required = (
        "answer_lost", "version_regression", "duplicate_scoring", "missing_student",
        "answer_content_mismatch", "submission_count_changed", "missing_receipt",
        "receipt_not_terminal", "submission_not_graded", "unverified_student",
        "export_mismatch", "export_missing", "snapshot_lost", "snapshot_hash_mismatch",
        "snapshot_hash_invalid", "empty_baseline", "empty_record", "score_mismatch",
        "score_sum_mismatch", "missing_answers",
    )
    expected_total = len(base_students)
    ok = bool(
        base_students and not issues and verified_students == expected_total
        and not missing_uids and expected_total > 0
    )
    return {
        "ok": ok,
        "verified_students": verified_students,
        "unverified_students": max(0, expected_total - verified_students),
        "expected_students": expected_total,
        "issues": issues,
        "issue_counts": issue_counts,
        "zero_requirements": {key: issue_counts.get(key, 0) for key in zero_required},
    }


def _resolve_expected_items(record: dict, items: list) -> tuple[list[int], list[str]]:
    """Resolve roster entries (DB ids or hashed account/student-no/name) redacted."""
    students = record.get("students") if isinstance(record.get("students"), dict) else {}
    index = _build_student_index(students)
    resolved: list[int] = []
    unresolved: list[str] = []
    for item in items:
        if isinstance(item, dict):
            identity = _normalize_export_row(item)["identity"]
            if not identity:
                unresolved.append(identity_digest("expected", json.dumps(item, sort_keys=True, ensure_ascii=False))[:16])
                continue
            status, uid = _resolve_export_student(identity, index)
            if status == "matched" and uid is not None:
                sid = _int_or_none(students[uid].get("student_id"))
                if sid is not None:
                    resolved.append(sid)
                    continue
            unresolved.append(_export_ref(identity))
            continue
        if isinstance(item, bool) or item is None:
            continue
        text = str(item).strip()
        if not text:
            continue
        sid = _int_or_none(text)
        if sid is not None and text in index["student_id"]:
            resolved.append(sid)
            continue
        candidates: set[str] = set()
        for kind in ("username", "student_no", "name"):
            candidates |= index[kind].get(identity_digest(kind, text), set())
        if len(candidates) == 1:
            uid = next(iter(candidates))
            resolved_sid = _int_or_none(students[uid].get("student_id"))
            if resolved_sid is not None:
                resolved.append(resolved_sid)
                continue
        unresolved.append(identity_digest("expected", text)[:16])
    return resolved, unresolved


def load_exports(path: Path) -> list[dict]:
    """Load legacy JSON exports or the platform's CSV/XLSX gradebook exports."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            data = data.get("items") or data.get("rows") or data.get("exports") or []
        return data if isinstance(data, list) else []
    if suffix == ".csv":
        reader = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
        return [dict(row) for row in reader]
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = workbook.active
            rows = list(sheet.iter_rows(values_only=True))
        finally:
            workbook.close()
        if not rows:
            return []
        headers = [str(value) if value is not None else "" for value in rows[0]]
        exported = []
        for values in rows[1:]:
            if all(value is None or str(value).strip() == "" for value in values):
                continue
            exported.append({
                headers[index]: values[index]
                for index in range(min(len(headers), len(values)))
            })
        return exported
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            data = data.get("items") or data.get("rows") or []
        if isinstance(data, list):
            return data
    except (ValueError, UnicodeDecodeError):
        pass
    return load_exports_csv(path)


def load_exports_csv(path: Path) -> list[dict]:
    reader = csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig")))
    return [dict(row) for row in reader]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    collect = sub.add_parser("collect")
    collect.add_argument("--database-url", required=True)
    collect.add_argument("--exam-id", type=int, required=True)
    collect.add_argument("--out", type=Path, required=True)
    rec = sub.add_parser("reconcile")
    rec.add_argument("--baseline", type=Path, required=True)
    rec.add_argument("--actual", type=Path, default=None, help="不传则对同一记录执行内部一致性核对")
    rec.add_argument("--exports", type=Path, default=None)
    rec.add_argument("--expected-students", type=Path, default=None, help="学号/账号 JSON 列表")
    rec.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.command == "collect":
        record = collect_exam(args.database_url, args.exam_id)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(record, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(json.dumps({"ok": True, "students": len(record["students"]),
                          "snapshots": len(record["snapshots"])}))
        return 0
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    exports = load_exports(args.exports) if args.exports else None
    resolved_ids: list[int] | None = None
    unresolved_refs: list[str] = []
    if args.expected_students:
        raw_expected = json.loads(args.expected_students.read_text(encoding="utf-8-sig"))
        if isinstance(raw_expected, dict):
            raw_expected = (raw_expected.get("students") or raw_expected.get("items")
                            or raw_expected.get("student_ids") or [])
        if not isinstance(raw_expected, list):
            raw_expected = []
        record_for_resolution = baseline
        if args.actual:
            try:
                record_for_resolution = json.loads(args.actual.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                record_for_resolution = baseline
        resolved_ids, unresolved_refs = _resolve_expected_items(record_for_resolution, raw_expected)
    if args.actual:
        actual = json.loads(args.actual.read_text(encoding="utf-8"))
        report = compare_records(baseline, actual, exports=exports,
                                 expected_student_ids=resolved_ids)
    else:
        report = reconcile(baseline, exports=exports, expected_student_ids=resolved_ids)
    if args.expected_students and unresolved_refs:
        for ref in unresolved_refs:
            report["issues"].append({"type": "missing_student", "student_ref": ref})
        report["issue_counts"]["missing_student"] = (
            report["issue_counts"].get("missing_student", 0) + len(unresolved_refs))
        if "unverified_students" in report:
            report["unverified_students"] += len(unresolved_refs)
        report["ok"] = False
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ok", "verified_students", "issue_counts")}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
