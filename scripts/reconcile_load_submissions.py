#!/usr/bin/env python3
"""Reconcile load-test submission receipts against task/grading terminal states (plan 05.6).

Links every accepted receipt (client_request_id / submission id / record id)
to its business task row, grading revision and final score.  Flags unlinked or
duplicate submissions, unknown results, cross-class ownership conflicts and
records still waiting for manual handling.  Pure JSON mode is usable without
database access; `--database-url` loads receipt-linked rows from a disposable
database.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text

TERMINAL_OK = {"graded", "completed", "succeeded"}
TERMINAL_REVIEW = {"needs_review", "review_required", "failed", "cancelled", "system_error"}


def normalize_receipts(raw: Any) -> list[dict]:
    if isinstance(raw, dict):
        raw = raw.get("receipts") or raw.get("students") or []
    receipts = []
    for index, item in enumerate(raw or []):
        if not isinstance(item, dict):
            continue
        receipts.append({
            "index": index,
            "client_request_id": item.get("client_request_id") or item.get("request_id"),
            "submission_id": item.get("submission_id"),
            "record_id": item.get("record_id"),
            "student_id": item.get("student_id") or item.get("student_username") or item.get("username"),
            "offering_id": item.get("offering_id") or item.get("expected_offering_id"),
            "interrupted": bool(item.get("interrupted")),
        })
    return receipts


def load_tasks_from_db(database_url: str) -> list[dict]:
    """Read experiment submissions and runs without touching answer content."""
    engine = create_engine(database_url)
    try:
        existing = set(inspect(engine).get_table_names())
        if "experiment_submissions" not in existing:
            return []
        tasks = []
        with engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT es.id, es.record_id, es.client_request_id, es.score, es.review_revision, "
                "er.student_id, er.offering_id, u.username FROM experiment_submissions es "
                "JOIN experiment_records er ON er.id = es.record_id "
                "JOIN users u ON u.id = er.student_id"
            )).mappings().all()
            run_map = {}
            if "lab_runs" in existing:
                for run in conn.execute(text(
                    "SELECT id, submission_id, kind, status, error_code, started_at, finished_at FROM lab_runs"
                )).mappings().all():
                    run_map.setdefault(run.get("submission_id"), []).append(dict(run))
            for row in rows:
                runs = run_map.get(row["id"], [])
                latest = max(runs, key=lambda r: r.get("id") or 0) if runs else None
                tasks.append({
                    "submission_id": row["id"], "record_id": row["record_id"],
                    "client_request_id": row["client_request_id"],
                    "student_id": row["student_id"], "student_username": row["username"],
                    "offering_id": row["offering_id"], "score": row["score"],
                    "review_revision": row["review_revision"],
                    "status": (latest or {}).get("status") or ("graded" if row["score"] is not None else "pending"),
                    "run_id": (latest or {}).get("id"),
                    "error_code": (latest or {}).get("error_code"),
                    "started_at": (latest or {}).get("started_at"),
                    "finished_at": (latest or {}).get("finished_at"),
                })
        return tasks
    finally:
        engine.dispose()


def reconcile(receipts: list[dict], tasks: list[dict], *,
              expected_students: int | None = None, mixed_load_sufficient: bool | None = None) -> dict:
    by_client: dict[str, list[dict]] = {}
    by_submission: dict[int, dict] = {}
    for task in tasks:
        if task.get("client_request_id"):
            by_client.setdefault(task["client_request_id"], []).append(task)
        if task.get("submission_id") is not None:
            by_submission[int(task["submission_id"])] = task
    issues: list[dict] = []
    linked = []
    seen_submissions: dict[int, int] = {}
    for receipt in receipts:
        matches = []
        if receipt.get("submission_id") is not None:
            task = by_submission.get(int(receipt["submission_id"]))
            if task:
                matches.append(task)
        if receipt.get("client_request_id"):
            matches.extend(by_client.get(receipt["client_request_id"], []))
        # Deduplicate matches preserving identity.
        unique = {id(m): m for m in matches}
        matches = list(unique.values())
        if not matches:
            issues.append({"type": "unlinked_receipt", "receipt": receipt,
                           "detail": "回执未找到对应业务任务"})
            continue
        if len(matches) > 1:
            issues.append({"type": "duplicate_submission", "receipt": receipt,
                           "submission_ids": [m.get("submission_id") for m in matches]})
            continue
        task = matches[0]
        sid = task.get("submission_id")
        if sid in seen_submissions:
            issues.append({"type": "duplicate_receipt_link", "receipt": receipt, "submission_id": sid,
                           "first_index": seen_submissions[sid]})
        else:
            seen_submissions[sid] = receipt["index"]
        if (receipt.get("record_id") is not None and task.get("record_id") is not None
                and int(receipt["record_id"]) != int(task["record_id"])):
            issues.append({"type": "cross_class_mismatch", "receipt": receipt,
                           "detail": f"record {receipt['record_id']} != task record {task['record_id']}"})
        if (receipt.get("offering_id") is not None and task.get("offering_id") is not None
                and int(receipt["offering_id"]) != int(task["offering_id"])):
            issues.append({"type": "cross_class_mismatch", "receipt": receipt,
                           "detail": f"offering {receipt['offering_id']} != task offering {task['offering_id']}"})
        status = str(task.get("status") or "")
        if status in TERMINAL_REVIEW:
            issues.append({"type": "manual_review_pending", "receipt": receipt,
                           "submission_id": sid, "status": status, "error_code": task.get("error_code")})
        elif status not in TERMINAL_OK:
            if receipt.get("interrupted"):
                issues.append({"type": "interrupted_or_unknown", "receipt": receipt,
                               "submission_id": sid, "status": status})
            else:
                issues.append({"type": "pending_or_unknown", "receipt": receipt,
                               "submission_id": sid, "status": status})
        if task.get("score") is None and status not in ("failed", "needs_review", "review_required"):
            issues.append({"type": "score_missing", "receipt": receipt, "submission_id": sid, "status": status})
        linked.append({"receipt_index": receipt["index"], "submission_id": sid,
                       "record_id": task.get("record_id"), "status": status,
                       "score": task.get("score"), "review_revision": task.get("review_revision"),
                       "error_code": task.get("error_code")})
    receipts_count = len(receipts)
    issue_counts: dict[str, int] = {}
    for issue in issues:
        issue_counts[issue["type"]] = issue_counts.get(issue["type"], 0) + 1
    unknown_count = sum(1 for issue in issues if issue["type"] in ("pending_or_unknown", "interrupted_or_unknown"))
    conditions = []
    if receipts_count == 0:
        conditions.append("zero_receipts")
    if expected_students is not None and len({r.get("student_id") for r in receipts if r.get("student_id")}) < expected_students:
        conditions.append("missing_students")
    if receipts_count and all(str(t.get("status")) not in TERMINAL_OK for t in tasks):
        conditions.append("all_failed")
    if any(r.get("interrupted") for r in receipts):
        conditions.append("interrupted")
    if unknown_count:
        conditions.append("unknown_submissions")
    if mixed_load_sufficient is False:
        conditions.append("mixed_load_insufficient")
    return {
        "ok": not issues and receipts_count > 0 and "missing_students" not in conditions,
        "receipts": receipts_count,
        "tasks": len(tasks),
        "linked_count": len(linked),
        "unresolved_count": len(issues),
        "issue_counts": issue_counts,
        "issues": issues,
        "linked": linked,
        "conditions": conditions,
        "manual_review_count": issue_counts.get("manual_review_pending", 0),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipts", type=Path, default=None)
    parser.add_argument("--tasks", type=Path, default=None)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--expected-students", type=int, default=None)
    parser.add_argument("--mixed-load-sufficient", choices=["true", "false"], default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    receipts = normalize_receipts(json.loads(args.receipts.read_text(encoding="utf-8"))) if args.receipts else []
    tasks = []
    if args.tasks:
        tasks = json.loads(args.tasks.read_text(encoding="utf-8"))
        if isinstance(tasks, dict):
            tasks = tasks.get("tasks") or tasks.get("items") or []
    elif args.database_url:
        tasks = load_tasks_from_db(args.database_url)
    mixed = None
    if args.mixed_load_sufficient is not None:
        mixed = args.mixed_load_sufficient == "true"
    report = reconcile(receipts, tasks, expected_students=args.expected_students, mixed_load_sufficient=mixed)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("ok", "receipts", "linked_count", "issue_counts", "conditions")},
                     ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
