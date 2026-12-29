"""专项 06 成绩对账回归：空样本、漏考生、回执、分项、快照与导出一致性。

同时核对输出脱敏：收集记录与对账报告不得出现账号、姓名、学号或学生提交明文。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import verify_exam_gradebook_reconciliation as grade_reconcile  # noqa: E402


def _digest(kind: str, value: str) -> str:
    return grade_reconcile.identity_digest(kind, value)


def _record():
    return {
        "exam_id": 7,
        "question_ids": [11],
        "students": {
            "1": {
                "student_id": 1,
                "username_hash": _digest("username", "student-one"),
                "student_no_hash": _digest("student_no", "2025001"),
                "name_hash": _digest("name", "张三"),
                "submissions": [{
                    "submission_id": 10, "status": "graded",
                    "submission_reason": "manual", "score": 80.0,
                    "submitted_at": "2026-12-29T01:00:00+00:00",
                }],
                "answers": {"11": {
                    "digest": "d1", "version": 3, "score": 80.0,
                    "grading_status": "completed", "result_revision": 2,
                }},
            },
            "2": {
                "student_id": 2,
                "username_hash": _digest("username", "student-two"),
                "student_no_hash": _digest("student_no", "2025002"),
                "name_hash": _digest("name", "李四"),
                "submissions": [{
                    "submission_id": 11, "status": "graded",
                    "submission_reason": "time_expired", "score": 60.0,
                    "submitted_at": "2026-12-29T01:00:00+00:00",
                }],
                "answers": {"11": {
                    "digest": "d2", "version": 2, "score": 60.0,
                    "grading_status": "completed", "result_revision": 1,
                }},
            },
        },
        "exam_grades": [{"student_id": 1, "score": 80.0},
                        {"student_id": 2, "score": 60.0}],
        "snapshots": [{
            "id": "snap-1", "revision": 1, "kind": "published",
            "payload_hash": "h1", "hash_valid": True,
            "rows": {
                "1": {"final_score": "80.00", "calculated_score": "80.00", "cells_digest": "c1"},
                "2": {"final_score": "60.00", "calculated_score": "60.00", "cells_digest": "c2"},
            },
            "exam_raw_scores": {"1": "80.00", "2": "60.00"},
        }],
    }


def _json_copy(value):
    return json.loads(json.dumps(value))


def test_reconcile_empty_and_missing_students_never_pass():
    empty = grade_reconcile.reconcile({})
    assert empty["ok"] is False
    assert empty["issue_counts"]["empty_record"] == 1
    assert empty["verified_students"] == 0

    empty_compare = grade_reconcile.compare_records({"students": {}}, {"students": {}})
    assert empty_compare["ok"] is False
    assert empty_compare["issue_counts"]["empty_baseline"] == 1
    assert empty_compare["verified_students"] == 0

    record = _record()
    missing_expected = grade_reconcile.reconcile(record, expected_student_ids=[1, 2, 3])
    assert missing_expected["ok"] is False
    assert missing_expected["issue_counts"]["missing_student"] == 1
    assert missing_expected["unverified_students"] == 1

    empty_expected = grade_reconcile.reconcile(record, expected_student_ids=[])
    assert empty_expected["ok"] is False
    assert empty_expected["issue_counts"]["empty_expected_students"] == 1

    unexpected = grade_reconcile.reconcile(record, expected_student_ids=[1])
    assert unexpected["ok"] is False
    assert unexpected["issue_counts"]["unexpected_student"] == 1


def test_reconcile_healthy_record_and_full_coverage_pass():
    record = _record()
    report = grade_reconcile.reconcile(record, expected_student_ids=[1, 2])
    assert report["ok"] is True, report
    assert report["verified_students"] == 2
    assert report["unverified_students"] == 0
    assert report["issue_counts"] == {}


def test_reconcile_detects_receipt_duplicate_grading_and_score_issues():
    record = _record()
    record["students"]["1"]["submissions"] = []
    report = grade_reconcile.reconcile(record)
    assert report["ok"] is False
    assert report["issue_counts"]["missing_receipt"] == 1

    record = _record()
    record["students"]["1"]["submissions"][0]["status"] = "started"
    record["students"]["1"]["submissions"][0]["submission_reason"] = None
    report = grade_reconcile.reconcile(record)
    assert report["ok"] is False
    assert report["issue_counts"]["receipt_not_terminal"] == 1
    assert report["issue_counts"]["receipt_reason_invalid"] == 1

    record = _record()
    record["students"]["1"]["submissions"][0]["status"] = "grading"
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["submission_not_graded"] == 1

    record = _record()
    record["students"]["1"]["submissions"][0]["submitted_at"] = None
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["receipt_submitted_at_missing"] == 1

    record = _record()
    record["exam_grades"].append({"student_id": 1, "score": 80.0})
    report = grade_reconcile.reconcile(record)
    assert report["ok"] is False
    assert report["issue_counts"]["duplicate_scoring"] == 1

    record = _record()
    record["exam_grades"][0]["score"] = 79.99
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["score_mismatch"] == 1

    record = _record()
    record["students"]["1"]["answers"]["11"]["score"] = 70.0
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["score_sum_mismatch"] == 1

    record = _record()
    record["exam_grades"] = [{"student_id": 2, "score": 60.0}]
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["exam_grade_missing"] == 1

    record = _record()
    record["students"]["1"]["answers"]["11"]["grading_status"] = "system_error"
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["grading_failed"] == 1

    record = _record()
    record["question_ids"] = [11, 12]
    record["students"]["1"]["answers"]["12"] = {
        "digest": "d3", "version": 1, "score": 0.0,
        "grading_status": "completed", "result_revision": 0,
    }
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["answer_lost"] >= 1


def test_reconcile_detects_snapshot_tampering_and_score_mismatch():
    record = _record()
    record["snapshots"][0]["hash_valid"] = False
    report = grade_reconcile.reconcile(record)
    assert report["ok"] is False
    assert report["issue_counts"]["snapshot_hash_invalid"] == 1

    record = _record()
    record["snapshots"][0]["exam_raw_scores"]["1"] = "55.00"
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["snapshot_score_mismatch"] == 1

    record = _record()
    record["snapshots"][0]["duplicate_student_ids"] = [1]
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["duplicate_scoring"] >= 1

    record = _record()
    del record["snapshots"][0]["rows"]["2"]
    report = grade_reconcile.reconcile(record)
    assert report["issue_counts"]["snapshot_student_missing"] == 1


def test_compare_records_snapshot_and_answer_gates():
    baseline = _record()
    healthy = grade_reconcile.compare_records(baseline, _json_copy(baseline))
    assert healthy["ok"] is True, healthy
    assert healthy["verified_students"] == 2

    changed_snapshot = _json_copy(baseline)
    changed_snapshot["snapshots"][0]["payload_hash"] = "tampered"
    report = grade_reconcile.compare_records(baseline, changed_snapshot)
    assert report["ok"] is False
    assert report["issue_counts"]["snapshot_hash_mismatch"] == 1

    no_snapshot = _json_copy(baseline)
    no_snapshot["snapshots"] = []
    report = grade_reconcile.compare_records(no_snapshot, no_snapshot)
    assert report["ok"] is False
    assert report["issue_counts"]["snapshot_missing"] == 1

    missing_student = _json_copy(baseline)
    del missing_student["students"]["2"]
    report = grade_reconcile.compare_records(baseline, missing_student)
    assert report["ok"] is False
    assert report["issue_counts"]["missing_student"] == 1

    extra_student = _json_copy(baseline)
    extra_student["students"]["3"] = _json_copy(baseline["students"]["1"])
    extra_student["students"]["3"]["student_id"] = 3
    report = grade_reconcile.compare_records(baseline, extra_student)
    assert report["ok"] is False
    assert report["issue_counts"]["extra_student"] == 1

    score_drift = _json_copy(baseline)
    score_drift["students"]["1"]["answers"]["11"]["score"] = 70.0
    report = grade_reconcile.compare_records(baseline, score_drift)
    assert report["ok"] is False
    assert report["issue_counts"]["answer_score_changed_without_revision"] == 1


def test_exports_match_platform_csv_and_xlsx_by_hashed_identity(tmp_path, capsys):
    record = _record()
    record_path = tmp_path / "record.json"
    record_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    csv_path = tmp_path / "export.csv"
    csv_path.write_text(
        "学号,姓名,考试,计算总分,最终总分,调分原因,成绩版本\n"
        "2025001,张三,80.00,80.00,80.00,,1\n"
        "2025002,李四,60.00,60.00,60.00,,1\n",
        encoding="utf-8-sig",
    )
    roster_path = tmp_path / "roster.json"
    roster_path.write_text(json.dumps(["2025001", "2025002"], ensure_ascii=False), encoding="utf-8")
    report_path = tmp_path / "report.json"

    exit_code = grade_reconcile.main([
        "reconcile", "--baseline", str(record_path), "--exports", str(csv_path),
        "--expected-students", str(roster_path), "--out", str(report_path),
    ])
    assert exit_code == 0, report_path.read_text(encoding="utf-8")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["ok"] is True and report["verified_students"] == 2
    serialized = report_path.read_text(encoding="utf-8")
    assert "2025001" not in serialized and "张三" not in serialized

    xlsx_path = tmp_path / "export.xlsx"
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["学号", "姓名", "考试", "计算总分", "最终总分", "调分原因", "成绩版本"])
    sheet.append(["2025001", "张三", "80.00", "80.00", "80.00", "", "1"])
    sheet.append(["2025002", "李四", "60.00", "60.00", "60.00", "", "1"])
    workbook.save(xlsx_path)
    xlsx_rows = grade_reconcile.load_exports(xlsx_path)
    assert len(xlsx_rows) == 2
    xlsx_report = grade_reconcile.reconcile(record, exports=xlsx_rows)
    assert xlsx_report["ok"] is True, xlsx_report

    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text(
        "学号,姓名,计算总分,最终总分\n"
        "2025001,张三,80.00,79.00\n",
        encoding="utf-8-sig",
    )
    bad_report = grade_reconcile.reconcile(record, exports=grade_reconcile.load_exports(bad_csv))
    assert bad_report["ok"] is False
    assert bad_report["issue_counts"]["export_mismatch"] == 1
    assert bad_report["issue_counts"]["export_missing"] == 1

    unknown_csv = tmp_path / "unknown.csv"
    unknown_csv.write_text("学号,姓名,最终总分\n9999999,王五,80.00\n", encoding="utf-8-sig")
    unknown = grade_reconcile.reconcile(record, exports=grade_reconcile.load_exports(unknown_csv))
    assert unknown["ok"] is False
    assert unknown["issue_counts"]["export_unmatched"] == 1
    assert "9999999" not in json.dumps(unknown, ensure_ascii=False)
    assert "王五" not in json.dumps(unknown, ensure_ascii=False)


def test_exports_legacy_username_json_supported_and_redacted():
    baseline = {
        "students": {
            "1": {"student_id": 1, "username": "legacy-student",
                  "submissions": [{"submission_id": 10, "status": "graded",
                                   "submission_reason": "manual", "score": 80.0}],
                  "answers": {"1": {"digest": "d1", "version": 3, "result_revision": 2, "score": 80.0}}},
        },
        "exam_grades": [{"student_id": 1, "score": 80.0}],
        "snapshots": [{"id": "snap-1", "payload_hash": "h1"}],
    }
    ok = grade_reconcile.compare_records(
        baseline, baseline, exports=[{"username": "legacy-student", "score": 80.0}])
    assert ok["ok"] is True
    bad = grade_reconcile.compare_records(
        baseline, baseline, exports=[{"username": "legacy-student", "score": 70.0}])
    assert bad["ok"] is False
    assert bad["issue_counts"]["export_mismatch"] == 1
    serialized = json.dumps(bad, ensure_ascii=False)
    assert "legacy-student" not in serialized


def test_collect_exam_redacts_identity_and_answers_and_validates_snapshot(
        client, test_settings, db_session_factory, tmp_path, capsys):
    from app.models import (Course, Exam, ExamAnswer, ExamGrade, ExamQuestion,
                            ExamSubmission, User)
    from app.models.gradebook import Gradebook, GradebookSnapshot
    from conftest import create_course_db, create_user
    from teaching_test_support import grant_course_students

    teacher = create_user(db_session_factory, "recon_teacher", "teacher", real_name="教师")
    student = create_user(db_session_factory, "recon_student", "student", real_name="张三")
    student_no = "2025001"
    with db_session_factory() as db:
        row = db.get(User, student.id)
        row.student_no = student_no
        db.commit()
    course_id = create_course_db(
        db_session_factory, teacher_username="recon_teacher", title="Recon Course",
        status="published", visibility="public",
    )
    offering_id = grant_course_students(db_session_factory, course_id, ["recon_student"])
    now = datetime.now(timezone.utc)
    with db_session_factory() as db:
        exam = Exam(course_id=course_id, offering_id=offering_id, title="Recon Exam",
                    status="published", duration_minutes=60, start_at=now,
                    end_at=now, created_by_id=teacher.id)
        db.add(exam)
        db.flush()
        question = ExamQuestion(
            exam_id=exam.id, question_type="single_choice", prompt="2+2?",
            options={"A": "4", "B": "5"}, correct_answer={"correct": ["A"]},
            points=10, order_index=0,
        )
        db.add(question)
        db.flush()
        submission = ExamSubmission(
            exam_id=exam.id, student_id=student.id, status="graded",
            score=10.0, submission_reason="manual", started_at=now,
            submitted_at=now, graded_at=now, write_generation=2,
        )
        db.add(submission)
        db.flush()
        answer = ExamAnswer(
            submission_id=submission.id, question_id=question.id,
            selected_options=["A"], version=4, score=10.0,
            grading_status="completed", result_revision=3,
        )
        db.add(answer)
        db.add(ExamGrade(exam_id=exam.id, student_id=student.id, score=10.0))
        book = Gradebook(offering_id=offering_id, revision=1)
        db.add(book)
        db.flush()
        payload = {
            "offering_id": offering_id,
            "book_revision": 1,
            "config": [{
                "key": "exam_cat", "title": "考试", "weight": "100.0000",
                "weight_mode": "equal", "columns": [{
                    "key": "exam_col", "title": "期中考试", "weight": None,
                    "source_kind": "exam", "source_id": exam.id,
                    "selection": "highest", "allocation_status": "allocated",
                }],
            }],
            "rows": [{
                "student_id": student.id, "student_no": student_no,
                "student_name": "张三",
                "cells": {"exam_col": {
                    "state": "scored", "score": "100.00",
                    "source": {"kind": "exam", "id": exam.id,
                               "submission_id": submission.id,
                               "score": "10.0", "max_score": "10.0"},
                }},
                "calculated_score": "100.00", "final_score": "100.00",
                "adjustment": None,
            }],
            "blockers": [],
        }
        payload_hash = grade_reconcile._canonical_hash(payload)
        snapshot = GradebookSnapshot(
            id=str(uuid4()), gradebook_id=book.id, revision=1, kind="published",
            payload=payload, payload_hash=payload_hash, reason="test publish",
            actor_id=teacher.id,
        )
        db.add(snapshot)
        db.flush()
        book.published_snapshot_id = snapshot.id
        db.commit()
        exam_id = exam.id
        question_id = question.id
        student_id = student.id

    record = grade_reconcile.collect_exam(test_settings.database_url, exam_id)
    serialized = json.dumps(record, ensure_ascii=False, default=str)
    assert "recon_student" not in serialized
    assert "2025001" not in serialized
    assert "张三" not in serialized
    assert '"A"' not in serialized, "学生答案内容绝不能进入对账记录"
    assert record["question_ids"] == [question_id]
    assert record["students"][str(student_id)]["username_hash"] == _digest("username", "recon_student")
    snapshot_record = record["snapshots"][0]
    assert snapshot_record["hash_valid"] is True
    assert grade_reconcile.scores_equal(
        snapshot_record["exam_raw_scores"][str(student_id)], "10.0")
    report = grade_reconcile.reconcile(record, expected_student_ids=[student_id])
    assert report["ok"] is True, report

    csv_path = tmp_path / "platform-export.csv"
    csv_path.write_text(
        "学号,姓名,期中考试,计算总分,最终总分,调分原因,成绩版本\n"
        "2025001,张三,100.00,100.00,100.00,,1\n",
        encoding="utf-8-sig",
    )
    exported = grade_reconcile.reconcile(record, exports=grade_reconcile.load_exports(csv_path))
    assert exported["ok"] is True, exported
    compared = grade_reconcile.compare_records(
        record, record, exports=grade_reconcile.load_exports(csv_path))
    assert compared["ok"] is True, compared
    assert compared["verified_students"] == 1
    report_path = tmp_path / "cli-report.json"
    assert grade_reconcile.main([
        "reconcile", "--baseline", str(_write_json(tmp_path / "collected.json", record)),
        "--exports", str(csv_path), "--out", str(report_path),
    ]) == 0
    assert "recon_student" not in report_path.read_text(encoding="utf-8")
    assert "2025001" not in report_path.read_text(encoding="utf-8")


def _write_json(path: Path, value) -> Path:
    path.write_text(json.dumps(value, ensure_ascii=False, default=str), encoding="utf-8")
    return path
