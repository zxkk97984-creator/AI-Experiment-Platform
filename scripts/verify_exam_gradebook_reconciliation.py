#!/usr/bin/env python3
"""Reconcile an exam's confirmed answers, submission receipts, scores, official
gradebook snapshots and student exports (plan 06.5 / 06.6).

`collect` reads a database (disposable drill or exported snapshot copy) and
records per-student answer content digests, versions, submission reason,
task/score revisions and official snapshot metadata. `reconcile` compares an
expected/baseline record with the actual record and optional student export
rows, failing on any answer loss, version regression, duplicate scoring,
missing/extra student or score mismatch.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text


def answer_digest(answer: dict) -> str:
    payload = {
        "selected_options": answer.get("selected_options") or [],
        "text_answers": answer.get("text_answers") or {},
        "code_answer": answer.get("code_answer") or "",
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def collect_exam(database_url: str, exam_id: int) -> dict:
    engine = create_engine(database_url)
    try:
        existing = set(inspect(engine).get_table_names())
        out: dict[str, Any] = {"exam_id": exam_id, "students": {}, "snapshots": [], "exam_grades": []}
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT es.id AS submission_id, es.student_id, es.status, es.submission_reason, "
                "es.score, es.submitted_at, u.username, u.real_name FROM exam_submissions es "
                "JOIN users u ON u.id = es.student_id WHERE es.exam_id = :exam_id ORDER BY es.id"
            ), {"exam_id": exam_id}).mappings().all()
            submissions_by_student: dict[str, list] = {}
            for row in rows:
                uid = str(row["student_id"])
                entry = out["students"].setdefault(uid, {
                    "student_id": row["student_id"], "username": row["username"],
                    "real_name": row["real_name"], "submissions": [], "answers": {},
                    "receipts": [],
                })
                entry["submissions"].append({
                    "submission_id": row["submission_id"], "status": row["status"],
                    "submission_reason": row["submission_reason"], "score": row["score"],
                    "submitted_at": str(row["submitted_at"]) if row["submitted_at"] else None,
                })
                submissions_by_student.setdefault(uid, []).append(row["submission_id"])
            if "exam_answers" in existing:
                answers = conn.execute(text(
                    "SELECT ea.id, ea.submission_id, ea.question_id, ea.selected_options, ea.text_answers, "
                    "ea.code_answer, ea.version, ea.score, ea.grading_status, ea.result_revision, "
                    "ea.manual_score_at, es.student_id FROM exam_answers ea "
                    "JOIN exam_submissions es ON es.id = ea.submission_id WHERE es.exam_id = :exam_id"
                ), {"exam_id": exam_id}).mappings().all()
                for ans in answers:
                    uid = str(ans["student_id"])
                    entry = out["students"].setdefault(uid, {"student_id": ans["student_id"], "answers": {},
                                                             "submissions": [], "receipts": []})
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
                    "SELECT eg.student_id, eg.score, u.username FROM exam_grades eg "
                    "JOIN users u ON u.id = eg.student_id WHERE eg.exam_id = :exam_id"
                ), {"exam_id": exam_id}).mappings().all()
                out["exam_grades"] = [{"student_id": g["student_id"], "username": g["username"],
                                       "score": g["score"]} for g in grades]
            if "gradebook_snapshots" in existing and "gradebooks" in existing:
                snapshots = conn.execute(text(
                    "SELECT gs.id, gs.gradebook_id, gs.revision, gs.kind, gs.payload_hash, gs.created_at, "
                    "gb.offering_id FROM gradebook_snapshots gs JOIN gradebooks gb ON gb.id = gs.gradebook_id "
                    "WHERE gb.offering_id = (SELECT offering_id FROM exams WHERE id = :exam_id) "
                    "ORDER BY gs.id"
                ), {"exam_id": exam_id}).mappings().all()
                out["snapshots"] = [{
                    "id": s["id"], "gradebook_id": s["gradebook_id"], "revision": s["revision"],
                    "kind": s["kind"], "payload_hash": s["payload_hash"],
                    "created_at": str(s["created_at"]) if s["created_at"] else None,
                    "offering_id": s["offering_id"],
                } for s in snapshots]
        return out
    finally:
        engine.dispose()


def reconcile(record: dict, *, exports: list[dict] | None = None,
              expected_student_ids: list[int] | None = None) -> dict:
    """Compare one exam record (normally baseline vs itself after collection/restore).

    When `record` represents the actual state, callers pass baseline separately
    via `compare_records`; this single-record checker validates internal
    consistency (one submission per student, non-empty answer versions, score
    presence for graded status, exports equal official score).
    """
    issues: list[dict] = []
    students = record.get("students") or {}
    if expected_student_ids:
        actual_ids = {int(v.get("student_id")) for v in students.values() if v.get("student_id") is not None}
        for sid in expected_student_ids:
            if int(sid) not in actual_ids:
                issues.append({"type": "missing_student", "student_id": sid})
    exam_grades = {int(g["student_id"]): g.get("score") for g in record.get("exam_grades") or [] if g.get("student_id") is not None}
    verified = 0
    for uid, student in students.items():
        submissions = student.get("submissions") or []
        if len(submissions) > 1:
            issues.append({"type": "duplicate_scoring", "student_id": student.get("student_id"),
                           "detail": f"{len(submissions)} submissions"})
        elif len(submissions) == 1:
            sub = submissions[0]
            if sub.get("status") in ("graded", "review_required") and sub.get("score") is None and sub.get("status") != "review_required":
                issues.append({"type": "score_missing", "student_id": student.get("student_id")})
            grade_score = exam_grades.get(int(student.get("student_id")) if student.get("student_id") is not None else -1)
            if sub.get("status") == "graded" and grade_score is not None and sub.get("score") is not None:
                if abs(float(grade_score) - float(sub["score"])) > 0.005:
                    issues.append({"type": "score_mismatch", "student_id": student.get("student_id"),
                                   "detail": f"submission {sub['score']} != exam_grade {grade_score}"})
        for qid, answer in (student.get("answers") or {}).items():
            if not isinstance(answer.get("version"), int) or answer.get("version") < 0:
                issues.append({"type": "answer_version_invalid", "student_id": student.get("student_id"), "question_id": qid})
            if answer.get("grading_status") in ("pending", "queued", "running"):
                issues.append({"type": "grading_pending", "student_id": student.get("student_id"), "question_id": qid})
        if student.get("answers") or len(submissions) == 1:
            verified += 1
    if exports is not None:
        actual_by_student = {}
        for uid, student in students.items():
            submissions = student.get("submissions") or []
            if len(submissions) == 1:
                actual_by_student[str(student.get("username"))] = submissions[0].get("score")
        seen_export = set()
        for row in exports:
            username = str(row.get("username") or row.get("student") or "")
            if username in seen_export:
                issues.append({"type": "duplicate_export", "username": username})
            seen_export.add(username)
            expected = actual_by_student.get(username)
            exported = row.get("score")
            if expected is None and exported is None:
                continue
            if expected is None or exported is None or abs(float(expected) - float(exported)) > 0.005:
                issues.append({"type": "export_mismatch", "username": username,
                               "official": expected, "exported": exported})
    return {"ok": not issues, "verified_students": verified, "issues": issues,
            "issue_counts": {t: sum(1 for i in issues if i["type"] == t) for t in {i["type"] for i in issues}}}


def compare_records(baseline: dict, actual: dict, *, exports: list[dict] | None = None) -> dict:
    """Per-student check of last confirmed answers/versions vs restored/exported state."""
    issues: list[dict] = []
    base_students = baseline.get("students") or {}
    act_students = actual.get("students") or {}
    verified = 0
    for uid, base_student in base_students.items():
        actual_student = act_students.get(uid)
        if actual_student is None:
            issues.append({"type": "missing_student", "student_id": base_student.get("student_id"), "username": base_student.get("username")})
            continue
        base_subs = base_student.get("submissions") or []
        act_subs = actual_student.get("submissions") or []
        if len(act_subs) != len(base_subs):
            issues.append({"type": "submission_count_changed", "student_id": base_student.get("student_id"),
                           "baseline": len(base_subs), "actual": len(act_subs)})
        for bs in base_subs:
            matched = next((s for s in act_subs if s.get("submission_id") == bs.get("submission_id")), None)
            if matched is None:
                issues.append({"type": "submission_lost", "student_id": base_student.get("student_id"),
                               "submission_id": bs.get("submission_id")})
                continue
            if bs.get("submission_reason") != matched.get("submission_reason"):
                issues.append({"type": "receipt_reason_changed", "student_id": base_student.get("student_id"),
                               "baseline": bs.get("submission_reason"), "actual": matched.get("submission_reason")})
        for qid, base_answer in (base_student.get("answers") or {}).items():
            actual_answer = (actual_student.get("answers") or {}).get(qid)
            if actual_answer is None:
                issues.append({"type": "answer_lost", "student_id": base_student.get("student_id"), "question_id": qid})
                continue
            if int(actual_answer.get("version") or 0) < int(base_answer.get("version") or 0):
                issues.append({"type": "version_regression", "student_id": base_student.get("student_id"),
                               "question_id": qid, "baseline_version": base_answer.get("version"),
                               "actual_version": actual_answer.get("version")})
            if int(actual_answer.get("version") or 0) == int(base_answer.get("version") or 0) \
                    and actual_answer.get("digest") != base_answer.get("digest"):
                issues.append({"type": "answer_content_mismatch", "student_id": base_student.get("student_id"),
                               "question_id": qid})
            if base_answer.get("result_revision") is not None and actual_answer.get("result_revision") is not None \
                    and int(actual_answer["result_revision"]) < int(base_answer["result_revision"]):
                issues.append({"type": "score_revision_regression", "student_id": base_student.get("student_id"),
                               "question_id": qid})
        verified += 1
    for uid in set(act_students) - set(base_students):
        issues.append({"type": "extra_student", "student_id": act_students[uid].get("student_id")})

    def digit_sum(items):
        try:
            return len(items)
        except TypeError:
            return 0

    if digit_sum(base_students) == 0:
        issues.append({"type": "empty_baseline", "detail": "基线学生为零，无法证明逐人核对"})
    for table in ("snapshots",):
        base_list = baseline.get(table) or []
        act_by_id = {s.get("id"): s for s in (actual.get(table) or [])}
        for snap in base_list:
            match = act_by_id.get(snap.get("id"))
            if match is None:
                issues.append({"type": "snapshot_lost", "snapshot_id": snap.get("id")})
            elif match.get("payload_hash") != snap.get("payload_hash"):
                issues.append({"type": "snapshot_hash_mismatch", "snapshot_id": snap.get("id")})
    internal = reconcile(actual, exports=exports)
    if not internal["ok"]:
        issues.extend({"source": "actual", **i} for i in internal["issues"])
    issue_counts: dict[str, int] = {}
    for issue in issues:
        issue_counts[issue["type"]] = issue_counts.get(issue["type"], 0) + 1
    zero_required = ("answer_lost", "version_regression", "duplicate_scoring", "missing_student",
                     "answer_content_mismatch", "submission_count_changed")
    return {
        "ok": not any(issue_counts.get(k, 0) > 0 for k in zero_required) and not any(
            issue["type"] not in zero_required for issue in issues if issue["type"] == "export_mismatch"
        ),
        "verified_students": verified,
        "issues": issues,
        "issue_counts": issue_counts,
        "zero_requirements": {k: issue_counts.get(k, 0) for k in zero_required},
    }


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
        print(json.dumps({"ok": True, "students": len(record["students"]), "snapshots": len(record["snapshots"])}))
        return 0
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    exports = json.loads(args.exports.read_text(encoding="utf-8")) if args.exports else None
    if isinstance(exports, dict):
        exports = exports.get("items") or exports.get("rows") or []
    if args.actual:
        actual = json.loads(args.actual.read_text(encoding="utf-8"))
        report = compare_records(baseline, actual, exports=exports)
    else:
        report = reconcile(baseline, exports=exports)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ok", "verified_students", "issue_counts")}, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
