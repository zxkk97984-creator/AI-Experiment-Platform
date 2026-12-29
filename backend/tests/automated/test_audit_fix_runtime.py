"""Regression tests for backend runtime, worker, and concurrency audit fixes.

Covers:
- RT-01: data_v1 student code errors (missing entry, sys.exit, wrong type/shape/dtype,
  custom exception, timeout, output cap, OOM, abnormal exit, missing frame) -> FAILED/0
- RT-03: KernelManager._launch_session chowns /work to 1000:1000 when running as root
- RT-05: KernelManager._latest_db_activity_at import fix & dai.dataset_digest label recovery
- RT-06: initialize_hidden_cells & studio_service.preview_run reject non-succeeded/state_lost dicts
- RT-07 / DB-11: _data_v1_judge_exam_answer finalizes exam in shadow mode
- RT-09: practice stale recovery MAX_ATTEMPTS, practice AI recovery/disabled-AI, pooled trial run
- RT-11: KernelManager reuses shared Redis client with bounded timeouts
- RT-15: studio_service.parse_import streams ZIP entries enforcing decompressed byte caps
- DB-01: admin_practice.delete_problem guards active setup/trial & cleans up FK children
- DB-03: LabRecord.active_recovery_id persisted on LabRecord across recovery lifecycle
- DB-06: practice_stats_service._write_scope_rows & set_opt_in upsert safely
- DB-08: kernel_worker._finalize locks ExperimentRecord FOR UPDATE before merge/context check
- DB-10: lab_recovery_service.cancel_recovery preserves active lock while execution running
- DB-12: judge_queue.requeue_stale_jobs over_max CAS checks attempt_count & bumps result_revision
- DB-14(1): ensure_record_for_lesson & ensure_record_for_module recover from IntegrityError race
- DB-17: lab_processing._process_stage_feedback checks finish_run lease fence & stale invalidation
- BIZ-06: experiments.get_module rejects cross-teacher access with 403
- BIZ-18: lab_progression_service._active_task_projection ignores dormant stage_check runs
- UI-11: lab_progression_service.progression_read factors read-only / window / deadline state
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import zipfile
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
from fastapi import HTTPException
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from app.models import (
    AcademicTerm,
    CodeGrade,
    Course,
    CourseOffering,
    ExamAnswer,
    ExamGrade,
    ExamQuestion,
    ExamSubmission,
    ExperimentModule,
    ExperimentRecord,
    JudgeGradingVersion,
    LabAssessment,
    LabRecord,
    LabRecovery,
    LabRun,
    LabStageFeedback,
    Lesson,
    NotebookTemplate,
    NotebookTemplateVersion,
    OfferingExperiment,
    QuestionRubric,
    Submission,
)
from app.models.ai_setup import AiGradingSetupJob, RubricTrialRun
from app.models.kernel_exec import KernelExecution
from app.models.practice import (
    PracticeBoardPreference,
    PracticeProblem,
    PracticeStudentStat,
    PracticeSubmission,
)
from app.services import (
    data_grading,
    grading_runner,
    judge_queue,
    lab_progression_service,
    lab_recovery_service,
    practice_queue,
    practice_stats_service,
    sandbox_ownership as sandbox,
    studio_service,
)
from app.services.grading_compare import FAILED, PASSED, PLATFORM_ERROR, compare_case
from app.services.grading_runner import RESULT_PREFIX, build_case_stream, parse_case_frames
from app.services.grading_values import encode_value
from app.services.kernel_manager import KernelManager, KernelSession
from app.services.lab_queue import LeaseLost
from app.services.lab_workspace import initialize_hidden_cells
from app.worker import judge_worker, kernel_worker, practice_worker

pytest_plugins = ["tests.automated.conftest"]


# ─────────────────────────────────────────────────────────────
# RT-01: grading_runner, grading_compare, data_grading, judge_worker, practice_worker
# ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("student_code", [
    "",
    "def wrong_name(x):\n    return x\n",
    "import sys\ndef solve(x):\n    sys.exit(0)\n",
    "import sys\ndef solve(x):\n    sys.exit(1)\n",
    "import sys\nsys.exit(0)\n",
])
def test_rt01_runner_emits_student_error_on_missing_entry_and_sys_exit(tmp_path, student_code):
    (tmp_path / "dai_case_runner.py").write_text(
        grading_runner.build_case_runner_source(), encoding="utf-8"
    )
    (tmp_path / "user_code.py").write_text(student_code, encoding="utf-8")
    (tmp_path / "dai_cases.json").write_text(
        json.dumps({"entry_function": "solve", "cases": [{"id": "F1-1", "input": encode_value((1,))}]}),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, "dai_case_runner.py"],
        cwd=tmp_path, capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    frames, errors = parse_case_frames(proc.stderr, ["F1-1"])
    assert errors == [], (errors, proc.stderr)
    assert frames["F1-1"]["status"] == "student_error"

    expectations_literal = [{
        "id": "F1-1", "group_id": "F1", "dimension": "F",
        "max_score": 60.0, "group_case_count": 1,
        "expected": encode_value(1), "compare": {"kind": "literal"},
    }]
    graded = data_grading.grade_output(proc.stderr, expectations_literal)
    assert graded["needs_review"] is False
    assert graded["f_score"] == 0.0
    assert graded["tests_passed"] == 0 and graded["tests_total"] == 1

    expectations_exc = [{
        "id": "F1-1", "group_id": "R1", "dimension": "R",
        "max_score": 10.0, "group_case_count": 1,
        "expected": encode_value(None), "compare": {"kind": "exception", "types": ["ValueError"]},
    }]
    graded_exc = data_grading.grade_output(proc.stderr, expectations_exc)
    assert graded_exc["needs_review"] is False
    assert graded_exc["r_score"] == 0.0


def test_rt01_compare_case_actual_mismatch_is_failed_and_bad_expected_is_platform_error():
    float_rule = {"kind": "float", "abs_tol": 1e-6, "rel_tol": 0.0}
    for bad_actual in (None, "abc", True, [1.0], {"a": 1}):
        assert compare_case(encode_value(bad_actual), encode_value(1.5), float_rule)["outcome"] == FAILED
    assert compare_case(encode_value(1.5), encode_value("not-float"), float_rule)["outcome"] == PLATFORM_ERROR

    array_rule = {"kind": "array", "shape": "exact", "abs_tol": 1e-6, "rel_tol": 0.0}
    expected_arr = {"t": "array", "dtype": "float64", "shape": [2], "data": [1.0, 2.0]}
    for bad_actual in (
        encode_value(None),
        encode_value("not-array"),
        encode_value([[1, 2], [3]]),  # ragged
        encode_value(["a", "b"]),  # non-numeric elements
        encode_value([True, 1]),  # mixed bool/int -> object dtype
        {"t": "array", "dtype": "bool", "shape": [2], "data": [True, False]},
    ):
        assert compare_case(bad_actual, expected_arr, array_rule)["outcome"] == FAILED
    assert compare_case(expected_arr, encode_value("not-array"), array_rule)["outcome"] == PLATFORM_ERROR

    exc_rule = {"kind": "exception", "types": ["ValueError"]}
    custom_exc = {"t": "exception", "type": "MyCustomError", "message": "oops"}
    assert compare_case(custom_exc, encode_value(None), exc_rule)["outcome"] == FAILED
    assert compare_case(custom_exc, encode_value(None), {"kind": "exception", "types": ["NoSuch"]})["outcome"] == PLATFORM_ERROR


def test_rt01_docker_data_runner_converts_student_failures_and_continues_cases(
    tmp_path, test_settings, monkeypatch
):
    cases = [
        {"id": f"F1-{i}", "input": encode_value((i,))} for i in range(1, 8)
    ]
    payload = {"entry_function": "solve", "cases": cases}
    data_grading.write_runner_files(
        tmp_path, entry_function="solve", container_payload=payload,
        student_code="def solve(x):\n    return x\n",
    )
    expectations = [{
        "id": f"F1-{i}", "group_id": "F1", "dimension": "F",
        "max_score": 70.0, "group_case_count": 7,
        "expected": encode_value(i), "compare": {"kind": "literal"},
    } for i in range(1, 8)]

    call_index = {"n": 0}

    class FakeProc:
        def __init__(self, cmd, **kwargs):
            call_index["n"] += 1
            idx = call_index["n"]
            self._idx = idx
            self.returncode = 0
            if idx == 1:
                frame = RESULT_PREFIX + json.dumps({"id": "F1-1", "status": "ok", "value": encode_value(1)}) + "\n"
                self.stdout, self.stderr = io.BytesIO(b""), io.BytesIO(frame.encode())
            elif idx == 2:
                # Timeout on case 2
                self.stdout, self.stderr = io.BytesIO(b""), io.BytesIO(b"")
            elif idx == 3:
                # Output flood on case 3 (> MAX_STDOUT_BYTES)
                self.stdout = io.BytesIO(b"A" * (grading_runner.MAX_STDOUT_BYTES + 8192))
                self.stderr = io.BytesIO(b"")
                self.returncode = -9
            elif idx == 4:
                # OOM killed (137)
                self.stdout, self.stderr = io.BytesIO(b""), io.BytesIO(b"")
                self.returncode = 137
            elif idx == 5:
                # Abnormal non-zero student exit (os._exit(1))
                self.stdout, self.stderr = io.BytesIO(b""), io.BytesIO(b"")
                self.returncode = 1
            elif idx == 6:
                # Exits 0 without emitting a frame (os._exit(0))
                self.stdout, self.stderr = io.BytesIO(b""), io.BytesIO(b"")
                self.returncode = 0
            else:
                frame = RESULT_PREFIX + json.dumps({"id": "F1-7", "status": "ok", "value": encode_value(7)}) + "\n"
                self.stdout, self.stderr = io.BytesIO(b""), io.BytesIO(frame.encode())

        def wait(self, timeout=None):
            if self._idx == 2 and timeout is not None and timeout != 5:
                raise subprocess.TimeoutExpired(cmd="docker", timeout=timeout)
            return self.returncode

        def kill(self):
            pass

    monkeypatch.setattr(judge_worker.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(judge_worker.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))

    stdout, stderr, rc, _ = judge_worker._run_docker_data_runner(
        tmp_path, test_settings, 5, cases=build_case_stream(payload)
    )
    assert rc == 0, stderr
    assert call_index["n"] == 7, "all cases must run without aborting on per-case student failures"
    graded = data_grading.grade_output(stderr, expectations, diagnostic_text=stdout)
    assert graded["needs_review"] is False, graded["platform_errors"]
    assert graded["tests_passed"] == 2 and graded["tests_total"] == 7
    assert graded["f_score"] == 20.0


def test_rt01_docker_data_runner_returns_infra_error_on_daemon_failure_and_lost_claim(
    tmp_path, test_settings, monkeypatch
):
    payload = {"entry_function": "solve", "cases": [
        {"id": "F1-1", "input": encode_value((1,))},
        {"id": "F1-2", "input": encode_value((2,))},
    ]}
    data_grading.write_runner_files(
        tmp_path, entry_function="solve", container_payload=payload,
        student_code="def solve(x):\n    return x\n",
    )

    class DaemonFailProc:
        returncode = 125

        def __init__(self, *a, **k):
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"docker: Cannot connect to the Docker daemon")

        def wait(self, timeout=None):
            return 125

    monkeypatch.setattr(judge_worker.subprocess, "Popen", DaemonFailProc)
    _, stderr, rc, _ = judge_worker._run_docker_data_runner(
        tmp_path, test_settings, 5, cases=build_case_stream(payload)
    )
    assert rc == 125
    assert "Docker daemon" in stderr

    class OkProc:
        returncode = 0

        def __init__(self, *a, **k):
            frame = RESULT_PREFIX + json.dumps({"id": "F1-1", "status": "ok", "value": encode_value(1)}) + "\n"
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(frame.encode())

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(judge_worker.subprocess, "Popen", OkProc)
    _, stderr2, rc2, _ = judge_worker._run_docker_data_runner(
        tmp_path, test_settings, 5, cases=build_case_stream(payload),
        heartbeat_callback=lambda: False,
    )
    assert rc2 == 125
    assert "claim lost" in stderr2


def test_rt01_practice_worker_scores_student_failure_as_zero_not_review_required(
    client, db_session_factory, test_settings, tmp_path, redis_client, monkeypatch
):
    from practice_test_support import as_admin, as_student, create_and_publish

    _, admin = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin)
    _, student = as_student(client, db_session_factory, "rt01-student")
    resp = client.post(
        f"/api/v1/practice/problems/{problem['id']}/submissions",
        json={"code": "def wrong(): pass\n", "client_request_id": "rt01-sub"},
        headers=student,
    )
    assert resp.status_code == 202
    sub_id = resp.json()["id"]

    class OomProc:
        returncode = 137

        def __init__(self, *a, **k):
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"")

        def wait(self, timeout=None):
            return 137

    settings = test_settings.model_copy(update={"judge_work_dir": str(tmp_path)})
    monkeypatch.setattr(judge_worker.subprocess, "Popen", OomProc)
    practice_worker.grade_submission(db_session_factory, sub_id, settings, redis_client)

    with db_session_factory() as db:
        sub = db.get(PracticeSubmission, sub_id)
        assert sub.grading_status == "completed", sub.last_error
        assert sub.score == 0.0
        assert sub.tests_passed == 0


# ─────────────────────────────────────────────────────────────
# RT-07 / DB-11: _data_v1_judge_exam_answer shadow mode finalizes exam
# ─────────────────────────────────────────────────────────────

def test_rt07_db11_exam_data_v1_shadow_mode_finalizes_exam(
    db_session_factory, redis_client, test_settings, monkeypatch
):
    from app.services import grading_version_service as versions
    from tests.automated.conftest import (
        make_exam,
        make_exam_answer,
        make_exam_question,
        make_exam_submission,
        make_rubric,
        make_student,
    )

    make_student(db_session_factory, username="shadow-student")
    exam_id = make_exam(db_session_factory)
    question_id = make_exam_question(
        db_session_factory, exam_id=exam_id, points=20, grading_mode="shadow"
    )
    rubric_id = make_rubric(db_session_factory, exam_question_id=question_id, status="locked")
    payload = {
        "schema_version": 2,
        "entry_function": "solve",
        "execution_model": "isolated_case_v2",
        "binary_cases": [{
            "id": "B1", "input": encode_value((2,)), "expected": encode_value(4),
            "compare": {"kind": "literal"},
        }],
        "groups": [
            {
                "id": "F1", "name": "功能", "dimension": "F", "max_score": 60.0,
                "cases": [{"id": "F1-1", "input": encode_value((2,)), "expected": encode_value(4),
                           "compare": {"kind": "literal"}}],
            },
            {
                "id": "R1", "name": "边界", "dimension": "R", "max_score": 10.0,
                "cases": [{"id": "R1-1", "input": encode_value((0,)), "expected": encode_value(0),
                           "compare": {"kind": "literal"}}],
            },
        ],
    }
    with db_session_factory() as db:
        version = versions.create_draft(
            db, question_kind="exam", question_id=question_id,
            payload=payload, entry_function="solve", rubric_id=rubric_id, actor_id=None,
        )
        versions.confirm_version(db, version, confirm_isolated_case_v2=True)
        versions.activate_version(db, version)
        versions.set_question_current_version(
            db, question_kind="exam", question_id=question_id, version_id=version.id
        )
        db.commit()

    sub_id = make_exam_submission(db_session_factory, exam_id=exam_id, status="grading")
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        versions.freeze_exam_versions(db, sub)
        db.commit()
    ans_id = make_exam_answer(
        db_session_factory, submission_id=sub_id, question_id=question_id,
        code_answer="def solve(x):\n    return x * 2\n",
    )
    with db_session_factory() as db:
        ans = db.get(ExamAnswer, ans_id)
        versions.bind_exam_answer_version(db, ans)
        ans.grading_status = "queued"
        db.commit()

    frames = "\n".join([
        RESULT_PREFIX + json.dumps({"id": "B1", "status": "ok", "value": encode_value(4)}),
        RESULT_PREFIX + json.dumps({"id": "F1-1", "status": "ok", "value": encode_value(4)}),
        RESULT_PREFIX + json.dumps({"id": "R1-1", "status": "ok", "value": encode_value(0)}),
    ])
    monkeypatch.setattr(judge_worker, "_run_docker_data_runner", lambda *a, **k: ("", frames, 0, 10))
    monkeypatch.setattr(judge_worker, "_enqueue_ai_after_commit", lambda db, r, cg: True)

    with db_session_factory() as db:
        judge_worker.process_exam_answer(db, redis_client, test_settings, ans_id)

    with db_session_factory() as db:
        sub = db.get(ExamSubmission, sub_id)
        ans = db.get(ExamAnswer, ans_id)
        grade = db.scalar(select(ExamGrade).where(
            ExamGrade.exam_id == exam_id, ExamGrade.student_id == sub.student_id
        ))
        cg = db.scalar(select(CodeGrade).where(CodeGrade.exam_answer_id == ans_id))
        assert ans.grading_status == "completed" and ans.score == 20.0
        assert sub.status == "graded", "shadow mode must finalize exam immediately"
        assert grade is not None and grade.score == 20.0
        assert cg is not None and cg.mode == "shadow"


# ─────────────────────────────────────────────────────────────
# DB-12: judge_queue.requeue_stale_jobs over_max CAS & revision bump
# ─────────────────────────────────────────────────────────────

def test_db12_requeue_stale_jobs_over_max_cas_and_bumps_revision(db_session_factory):
    from tests.automated.conftest import make_judge_question, make_student

    student = make_student(db_session_factory, username="db12-student")
    qid = make_judge_question(db_session_factory)
    with db_session_factory() as db:
        sub_over = Submission(
            question_id=qid, student_id=student.id, code="x=1",
            status="pending", grading_status="pending",
            attempt_count=judge_queue.MAX_ATTEMPTS, result_revision=3,
        )
        sub_raced = Submission(
            question_id=qid, student_id=student.id, code="x=2",
            status="pending", grading_status="pending",
            attempt_count=judge_queue.MAX_ATTEMPTS, result_revision=1,
        )
        db.add_all([sub_over, sub_raced])
        db.commit()
        over_id, raced_id = sub_over.id, sub_raced.id

    raced_once = {"done": False}
    with db_session_factory() as db:
        def intercept(conn, cursor, statement, parameters, context, executemany):
            if (not raced_once["done"] and "UPDATE submissions" in statement
                    and "system_error" in str(parameters)):
                # Simulate concurrent retry resetting sub_raced.attempt_count = 0 before CAS UPDATE
                raced_once["done"] = True
                with db_session_factory() as other:
                    row = other.get(Submission, raced_id)
                    row.attempt_count = 0
                    other.commit()

        event.listen(db.get_bind(), "before_cursor_execute", intercept)
        try:
            stats = judge_queue.requeue_stale_jobs(db, job_type="assignment")
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", intercept)

    assert stats["max_retries_reached"] == 1
    with db_session_factory() as db:
        s_over = db.get(Submission, over_id)
        s_raced = db.get(Submission, raced_id)
        assert s_over.grading_status == "system_error"
        assert s_over.result_revision == 4, "over_max must bump result_revision"
        assert s_raced.grading_status == "pending", "concurrent retry with attempt_count=0 must survive CAS"
        assert s_raced.attempt_count == 0


# ─────────────────────────────────────────────────────────────
# RT-09: practice_queue MAX_ATTEMPTS, practice AI recovery/disabled-AI, pooled trial
# ─────────────────────────────────────────────────────────────

def test_rt09_practice_recover_stale_enforces_max_attempts(
    client, db_session_factory, redis_client
):
    from practice_test_support import as_admin, as_student, create_and_publish

    _, admin = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin)
    _, student = as_student(client, db_session_factory, "rt09-student")
    with db_session_factory() as db:
        student_id = db.scalar(select(PracticeProblem.created_by_id).where(PracticeProblem.id == problem["id"]))
        old = datetime.now(timezone.utc) - timedelta(seconds=practice_queue.STALE_RUNNING_SECONDS + 120)
        exhausted = PracticeSubmission(
            problem_id=problem["id"], student_id=student_id, code="x=1",
            client_request_id="rt09-exhausted", request_digest="a" * 64,
            grading_status="running", attempt_count=practice_queue.MAX_ATTEMPTS,
            deterministic_score=55.0, started_at=old, claim_token="tok-exhausted",
            result_revision=2,
        )
        retryable = PracticeSubmission(
            problem_id=problem["id"], student_id=student_id, code="x=2",
            client_request_id="rt09-retryable", request_digest="b" * 64,
            grading_status="running", attempt_count=1,
            started_at=old, claim_token="tok-retryable",
        )
        db.add_all([exhausted, retryable])
        db.commit()
        ex_id, rt_id = exhausted.id, retryable.id

    with db_session_factory() as db:
        stats = practice_queue.recover_stale_submissions(db, redis_client)

    assert stats["running_reset"] == 1
    assert stats["max_retries_reached"] == 1
    with db_session_factory() as db:
        ex_row = db.get(PracticeSubmission, ex_id)
        rt_row = db.get(PracticeSubmission, rt_id)
        assert ex_row.grading_status == "review_required"
        assert ex_row.score == 55.0
        assert ex_row.result_revision == 3
        assert ex_row.claim_token is None
        assert rt_row.grading_status == "queued"


def test_rt09_practice_ai_stale_recovery_and_disabled_ai_settlement(
    client, db_session_factory, test_settings, redis_client
):
    from practice_test_support import as_admin, create_and_publish
    from tests.automated.conftest import make_judge_question, make_rubric, make_student

    _, admin = as_admin(client, db_session_factory)
    problem, _ = create_and_publish(client, admin)
    student = make_student(db_session_factory, username="rt09-ai-student")
    qid = make_judge_question(db_session_factory)
    formal_rubric_id = make_rubric(db_session_factory, judge_question_id=qid, status="locked")
    with db_session_factory() as db:
        pr = QuestionRubric(
            practice_problem_id=problem["id"], version=1, status="locked",
            source_hash="b" * 64, source_snapshot={}, rubric_json={}, model_name="test-model",
        )
        db.add(pr)
        db.commit()
        practice_rubric_id = pr.id

    old = datetime.now(timezone.utc) - timedelta(seconds=2400)
    with db_session_factory() as db:
        psub = PracticeSubmission(
            problem_id=problem["id"], student_id=student.id, code="def solution(a,b): return a+b",
            client_request_id="rt09-ai", request_digest="c" * 64,
            grading_mode="ai", grading_status="running",
            deterministic_score=65.0, ai_reserved_tokens=500, ai_price_per_1k=0.01,
        )
        fsub = Submission(question_id=qid, student_id=student.id, code="x=1", status="running")
        db.add_all([psub, fsub])
        db.flush()
        p_cg = CodeGrade(
            practice_submission_id=psub.id, rubric_id=practice_rubric_id, mode="active",
            status="queued", queued_at=old, functional_score=55.0, robustness_score=10.0,
        )
        f_cg = CodeGrade(
            submission_id=fsub.id, rubric_id=formal_rubric_id, mode="active",
            status="queued", queued_at=old, functional_score=55.0, robustness_score=10.0,
        )
        db.add_all([p_cg, f_cg])
        db.flush()
        psub.code_grade_id = p_cg.id
        db.commit()
        p_cg_id, f_cg_id, psub_id = p_cg.id, f_cg.id, psub.id

    with db_session_factory() as db:
        rec = practice_worker.recover_stale_practice_ai_grades(db, redis_client, test_settings)
    assert rec["queued"] == 1
    assert redis_client.llen(test_settings.practice_ai_queue_name) == 1
    assert redis_client.llen(test_settings.ai_queue_name) == 0

    disabled_settings = test_settings.model_copy(update={"ai_enabled": False})
    settled = practice_worker.settle_disabled_practice_ai_grades(
        db_session_factory, redis_client, disabled_settings
    )
    assert settled["settled"] >= 1
    with db_session_factory() as db:
        assert db.get(CodeGrade, p_cg_id).status == "review_required"
        assert db.get(CodeGrade, f_cg_id).status == "queued", "formal CodeGrade must stay untouched"
        psub_after = db.get(PracticeSubmission, psub_id)
        assert psub_after.grading_status == "review_required"
        assert psub_after.score == 65.0


def test_rt09_practice_worker_submits_trial_deterministic_to_pool(
    db_session_factory, test_settings, monkeypatch
):
    settings = test_settings.model_copy(update={"worker_role": "practice"})
    submitted_fns = []

    class RecordingPool:
        def __init__(self, **kwargs):
            pass

        def submit(self, fn, *args):
            submitted_fns.append((fn.__name__, args))
            fut = Future()
            fut.set_result(fn(*args))
            return fut

        def shutdown(self, **kwargs):
            pass

    class OneShotRedis(fakeredis.FakeRedis):
        def blpop(self, *args, **kwargs):
            if sum(self.llen(q) for q in practice_worker.worker_queue_names(settings)) == 0:
                raise KeyboardInterrupt
            return super().blpop(*args, **kwargs)

    fake_r = OneShotRedis(decode_responses=True)
    fake_r.rpush(settings.practice_judge_queue_name, json.dumps({"type": "trial_deterministic", "id": 42}))
    trial_calls = []

    from app.services import ai_grading_setup_service

    monkeypatch.setattr(practice_worker, "get_settings", lambda: settings)
    monkeypatch.setattr(practice_worker, "SessionLocal", db_session_factory)
    monkeypatch.setattr(practice_worker, "_get_redis", lambda: fake_r)
    monkeypatch.setattr(practice_worker, "ThreadPoolExecutor", RecordingPool)
    monkeypatch.setattr(ai_grading_setup_service, "recover_durable_setup_work", lambda *a, **k: {})
    monkeypatch.setattr(
        ai_grading_setup_service, "run_trial_deterministic",
        lambda db, r, cfg, tid: trial_calls.append(tid),
    )

    practice_worker.main()

    assert trial_calls == [42]
    assert any(name == "_run_trial_deterministic_message" for name, _ in submitted_fns)


# ─────────────────────────────────────────────────────────────
# DB-06: practice_stats_service upsert & set_opt_in
# ─────────────────────────────────────────────────────────────

def test_db06_practice_stats_upsert_and_opt_in_idempotent_under_preexisting_row(db_session_factory):
    from tests.automated.conftest import make_student

    student = make_student(db_session_factory, username="db06-student")
    snap1 = {
        "deterministic": {"solved_count": 1, "total_score": 80.0, "avg_score": 80.0, "accuracy": 1.0, "achieved_at": None},
        "ai": {"solved_count": 0, "total_score": 0.0, "avg_score": None, "accuracy": None, "achieved_at": None},
        "activity": {"streak_days": 1, "last_active_date": None},
    }
    snap2 = {
        "deterministic": {"solved_count": 2, "total_score": 180.0, "avg_score": 90.0, "accuracy": 1.0, "achieved_at": None},
        "ai": {"solved_count": 1, "total_score": 95.0, "avg_score": 95.0, "accuracy": 1.0, "achieved_at": None},
        "activity": {"streak_days": 2, "last_active_date": None},
    }

    with db_session_factory() as db:
        practice_stats_service._write_scope_rows(
            db, student_id=student.id, scope_kind="platform", scope_id=0,
            snapshot=snap1, existing={},
        )
        db.commit()

    # Pass empty `existing={}` simulating a concurrent transaction whose SELECT missed the new row
    with db_session_factory() as db:
        practice_stats_service._write_scope_rows(
            db, student_id=student.id, scope_kind="platform", scope_id=0,
            snapshot=snap2, existing={},
        )
        db.commit()

    with db_session_factory() as db:
        rows = db.scalars(select(PracticeStudentStat).where(PracticeStudentStat.student_id == student.id)).all()
        assert len(rows) == 2
        det = next(r for r in rows if r.board_kind == "deterministic")
        assert det.solved_count == 2 and det.total_score == 180.0

        res1 = practice_stats_service.set_opt_in(db, student_id=student.id, opt_in=True)
        res2 = practice_stats_service.set_opt_in(db, student_id=student.id, opt_in=False)
        assert res1["opt_in"] is True and res2["opt_in"] is False
        prefs = db.scalars(select(PracticeBoardPreference).where(
            PracticeBoardPreference.student_id == student.id
        )).all()
        assert len(prefs) == 1 and prefs[0].platform_opt_in is False


# ─────────────────────────────────────────────────────────────
# DB-01: admin_practice.delete_problem guards active jobs & cleans children
# ─────────────────────────────────────────────────────────────

def test_db01_admin_practice_delete_problem_guards_active_and_cleans_children(
    client, db_session_factory
):
    from practice_test_support import as_admin, problem_payload

    admin_user, admin_headers = as_admin(client, db_session_factory)
    created = client.post("/api/v1/admin/practice/problems", json=problem_payload(), headers=admin_headers)
    assert created.status_code == 201
    pid = created.json()["id"]

    with db_session_factory() as db:
        rubric = QuestionRubric(
            practice_problem_id=pid, version=1, status="draft",
            source_hash="e" * 64, source_snapshot={},
            rubric_json={"algorithm": [], "quality": []},
            model_name="test-model",
        )
        db.add(rubric)
        db.flush()
        version = JudgeGradingVersion(
            practice_problem_id=pid, version=1, status="draft",
            execution_mode="data_v1", grading_mode_snapshot="active",
            entry_function="solution", rubric_id=rubric.id,
            source_digest="f" * 64, spec_digest="f" * 64,
            payload={"schema_version": 2, "execution_model": "isolated_case_v2", "groups": []},
        )
        job = AiGradingSetupJob(
            question_kind="practice_problem", question_id=pid,
            teacher_id=admin_user.id, stage="generating_rubric",
            active_key=f"practice_problem:{pid}", draft_rubric_id=rubric.id,
        )
        db.add_all([version, job])
        db.flush()
        trial = RubricTrialRun(
            job_id=job.id, question_kind="practice_problem", question_id=pid,
            teacher_id=admin_user.id, draft_rubric_id=rubric.id,
            code="def solution(a,b): return a+b", status="completed",
        )
        db.add(trial)
        db.commit()
        job_id = job.id

    # Guard against active setup job
    blocked = client.delete(f"/api/v1/admin/practice/problems/{pid}", headers=admin_headers)
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "AI_SETUP_JOB_ACTIVE"

    # Once job finishes (draft_ready), delete cleans all children without FK IntegrityError
    with db_session_factory() as db:
        job = db.get(AiGradingSetupJob, job_id)
        job.stage = "draft_ready"
        job.active_key = None
        db.commit()

    deleted = client.delete(f"/api/v1/admin/practice/problems/{pid}", headers=admin_headers)
    assert deleted.status_code == 200, deleted.text
    with db_session_factory() as db:
        assert db.get(PracticeProblem, pid) is None
        assert db.scalars(select(QuestionRubric).where(QuestionRubric.practice_problem_id == pid)).all() == []
        assert db.scalars(select(JudgeGradingVersion).where(JudgeGradingVersion.practice_problem_id == pid)).all() == []
        assert db.scalars(select(AiGradingSetupJob).where(AiGradingSetupJob.question_id == pid)).all() == []
        assert db.scalars(select(RubricTrialRun).where(RubricTrialRun.question_id == pid)).all() == []


# ─────────────────────────────────────────────────────────────
# RT-03, RT-05, RT-11: KernelManager
# ─────────────────────────────────────────────────────────────

def test_rt03_launch_session_chowns_work_dir_when_root_posix(tmp_path, test_settings, monkeypatch):
    settings = test_settings.model_copy(update={"judge_work_dir": str(tmp_path)})
    km = KernelManager(settings)
    fake_redis = fakeredis.FakeStrictRedis()
    chown_calls = []
    chmod_calls = []

    monkeypatch.setattr("app.services.kernel_manager.os.name", "posix")
    monkeypatch.setattr("app.services.kernel_manager.os.geteuid", lambda: 0, raising=False)
    monkeypatch.setattr("app.services.kernel_manager.os.chown", lambda p, u, g: chown_calls.append((p, u, g)), raising=False)
    monkeypatch.setattr("app.services.kernel_manager.os.chmod", lambda p, m: chmod_calls.append((p, m)))
    monkeypatch.setattr("app.services.kernel_manager.time.sleep", lambda _: None)
    monkeypatch.setattr("app.services.kernel_manager._container_is_running", lambda _: True)
    monkeypatch.setattr(km, "_generate_conn_file", lambda rid: (str(tmp_path / "conn.json"), {"ip": "0.0.0.0"}))
    monkeypatch.setattr("app.services.lab_node.require_interactive_node", lambda s: None)

    with patch("redis.from_url", return_value=fake_redis), \
            patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="cid", stderr="")):
        km._launch_session(101, memory_mb=256, cpus=1.0, resource_token=None)

    assert len(chown_calls) == 1
    assert chown_calls[0][1:] == (1000, 1000)
    assert (chown_calls[0][0], 0o755) in chmod_calls


def test_rt05_latest_db_activity_import_and_dataset_digest_recovery(
    db_session_factory, tmp_path, test_settings, monkeypatch
):
    from tests.automated.conftest import make_student

    student = make_student(db_session_factory, username="rt05-student")
    expected_time = datetime.now(timezone.utc) - timedelta(seconds=30)
    with db_session_factory() as db:
        tpl = NotebookTemplate(name="t", owner_id=student.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="a" * 64,
            published_by_id=student.id, cells=[],
        )
        db.add(ver)
        db.flush()
        mod = ExperimentModule(name="rt05-mod", owner_id=student.id, status="published", template_id=tpl.id)
        db.add(mod)
        db.flush()
        rec = ExperimentRecord(
            student_id=student.id, module_id=mod.id, template_version_id=ver.id, status="started",
        )
        db.add(rec)
        db.flush()
        exec_row = KernelExecution(
            record_id=rec.id, cell_id="c1", code="1+1", status="succeeded",
            client_request_id="rt05-req", finished_at=expected_time,
        )
        db.add(exec_row)
        db.commit()
        rec_id = rec.id

    settings = test_settings.model_copy(update={"judge_work_dir": str(tmp_path)})
    km = KernelManager(settings)
    activity = km._latest_db_activity_at(rec_id, factory=db_session_factory)
    assert activity is not None
    assert abs(activity - expected_time.timestamp()) < 2.0

    # Verify _launch_session writes dai.dataset_digest label and recover_from_docker restores it
    docker_cmds = []
    fake_redis = fakeredis.FakeStrictRedis()
    digest = "abc123digest"
    monkeypatch.setattr("app.services.kernel_manager.time.sleep", lambda _: None)
    monkeypatch.setattr("app.services.kernel_manager._container_is_running", lambda _: True)
    monkeypatch.setattr(km, "_generate_conn_file", lambda rid: (str(tmp_path / "conn.json"), {"ip": "0.0.0.0"}))
    monkeypatch.setattr("app.services.lab_node.require_interactive_node", lambda s: None)

    def fake_run(cmd, **kwargs):
        docker_cmds.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    with patch("redis.from_url", return_value=fake_redis), patch("subprocess.run", side_effect=fake_run):
        km._launch_session(
            rec_id, memory_mb=256, cpus=1.0, resource_token=None,
            environment_version_id=7, image_ref="sha256:" + "a" * 64,
            dataset_dir=str(tmp_path), dataset_digest=digest,
        )
    run_cmd = next(c for c in docker_cmds if c[:2] == ["docker", "run"])
    assert f"dai.dataset_digest={digest}" in run_cmd

    # Now recover in a fresh KernelManager with empty Redis
    km2 = KernelManager(settings)
    labels = {
        sandbox.LABEL_RECORD_ID: str(rec_id),
        sandbox.LABEL_INSTANCE: sandbox.instance_id(settings),
        sandbox.LABEL_TASK_TYPE: sandbox.TASK_KERNEL,
        sandbox.LABEL_EXECUTION_ID: f"kernel-{rec_id}-1",
        sandbox.LABEL_GENERATION: "1",
        sandbox.LABEL_NODE_ID: km2._node_identity(),
        sandbox.LABEL_ENVIRONMENT_VERSION: "7",
        sandbox.LABEL_IMAGE_DIGEST: "sha256:" + "a" * 64,
        sandbox.LABEL_RESOURCE_TOKEN: "",
        "dai.memory_mb": "256",
        "dai.cpus": "1",
        "dai.course_dir": "",
        "dai.device": "cpu",
        "dai.gpu_device": "",
        "dai.dataset_dir": str(tmp_path),
        "dai.dataset_digest": digest,
    }
    inspect_payload = json.dumps({
        "Id": "cid1",
        "Name": f"/dai-kernel-rec-{rec_id}",
        "Config": {"Labels": labels},
        "State": {"Running": True, "StartedAt": "2026-12-26T10:00:00Z"},
    })

    def fake_recover_run(cmd, **kwargs):
        argv = list(cmd)
        if argv[:2] == ["docker", "ps"]:
            return SimpleNamespace(returncode=0, stdout="cid1\n", stderr="")
        if argv[:2] == ["docker", "inspect"]:
            return SimpleNamespace(returncode=0, stdout=inspect_payload, stderr="")
        if argv[:2] == ["docker", "exec"]:
            return SimpleNamespace(returncode=0, stdout=json.dumps({"ip": "0.0.0.0"}), stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with patch("redis.from_url", return_value=fakeredis.FakeStrictRedis()), \
            patch("subprocess.run", side_effect=fake_recover_run):
        km2.recover_from_docker(record_id=rec_id)

    assert rec_id in km2._sessions
    assert km2._sessions[rec_id].dataset_digest == digest


def test_rt11_kernel_manager_reuses_shared_redis_client_with_timeouts(test_settings):
    shared = fakeredis.FakeStrictRedis()
    calls = []

    def spy_from_url(url, **kwargs):
        calls.append((url, kwargs))
        return shared

    km = KernelManager(test_settings)
    session = KernelSession(77, "dai-kernel-rec-77", {"ip": "0.0.0.0"})
    km._sessions[77] = session

    with patch("redis.from_url", side_effect=spy_from_url):
        km._write_session_redis(77, session)
        assert km._read_session_redis(77) is not None
        km.mark_template_initialized(77, 12)
        assert km.is_template_initialized(77, 12) is True
        km._touch_session_activity(session)
        assert km._shared_activity_at(77) is not None
        km._clear_redis_keys(77)

    assert len(calls) == 1, f"Expected 1 shared Redis client, got {len(calls)}"
    _, kwargs = calls[0]
    assert kwargs.get("socket_connect_timeout") and kwargs.get("socket_timeout")


# ─────────────────────────────────────────────────────────────
# DB-08: kernel_worker._finalize locks ExperimentRecord FOR UPDATE
# ─────────────────────────────────────────────────────────────

def test_db08_kernel_worker_finalize_locks_record_and_detects_concurrent_revision(db_session_factory):
    from tests.automated.conftest import make_student

    student = make_student(db_session_factory, username="db08-student")
    with db_session_factory() as db:
        tpl = NotebookTemplate(name="db08", owner_id=student.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="b" * 64,
            published_by_id=student.id,
            cells=[{"id": "c1", "type": "code", "source": "x=1", "order": 0}],
        )
        db.add(ver)
        db.flush()
        mod = ExperimentModule(name="db08-mod", owner_id=student.id, status="published", template_id=tpl.id)
        db.add(mod)
        db.flush()
        rec = ExperimentRecord(
            student_id=student.id, module_id=mod.id, template_version_id=ver.id,
            status="started", record_revision=1, cells_outputs={"c1": {"outputs": ["old"]}},
        )
        db.add(rec)
        db.flush()
        exec_row = KernelExecution(
            record_id=rec.id, cell_id="c1", code="x=2", status="running",
            lease_token="tok-db08",
            lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
            client_request_id="db08-req",
            context={"record_revision": 1, "student_id": student.id, "offering_id": None,
                     "template_version_id": ver.id, "environment_version_id": None},
        )
        db.add(exec_row)
        db.commit()
        rec_id, exec_id = rec.id, exec_row.id

    # Preload stale record in db session identity map, then concurrently bump record_revision & clear outputs
    with db_session_factory() as db:
        stale_rec = db.get(ExperimentRecord, rec_id)
        assert stale_rec.record_revision == 1
        with db_session_factory() as other:
            fresh = other.get(ExperimentRecord, rec_id)
            fresh.record_revision = 2
            fresh.cells_outputs = {}
            other.commit()

        ok = kernel_worker._finalize(
            db, exec_id, "tok-db08",
            {"outputs": [{"msg_type": "stream", "content": {"text": "stale"}}], "execution_time_ms": 5},
            "succeeded", None,
        )
        assert ok is True

    with db_session_factory() as db:
        rec = db.get(ExperimentRecord, rec_id)
        ex = db.get(KernelExecution, exec_id)
        assert ex.status == "failed" and ex.error_code == "REVISION_CONFLICT"
        assert rec.cells_outputs == {}, "stale finalize must not overwrite cleared cells_outputs"


# ─────────────────────────────────────────────────────────────
# BIZ-06 & DB-14(1): experiments.py
# ─────────────────────────────────────────────────────────────

def test_biz06_teacher_cannot_get_other_teachers_module(client, db_session_factory):
    from conftest import auth_header, create_user, grant_teaching_fixture, login, make_course

    t1 = create_user(db_session_factory, "biz06-t1", "teacher")
    create_user(db_session_factory, "biz06-t2", "teacher")
    create_user(db_session_factory, "biz06-admin", "admin")
    c1_id = make_course(db_session_factory, teacher_username="biz06-t1")
    c2_id = make_course(db_session_factory, teacher_username="biz06-t2")
    with db_session_factory() as db:
        tpl = NotebookTemplate(name="biz06-tpl", owner_id=t1.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="b" * 64,
            published_by_id=t1.id, cells=[],
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        mod_draft = ExperimentModule(name="Private Draft", owner_id=t1.id, status="draft", template_id=tpl.id)
        mod_pub = ExperimentModule(name="Published Mod", owner_id=t1.id, status="published", template_id=tpl.id)
        db.add_all([mod_draft, mod_pub])
        db.commit()
        draft_id, pub_id, ver_id = mod_draft.id, mod_pub.id, ver.id

    h_t1 = auth_header(login(client, "biz06-t1")[0])
    h_t2 = auth_header(login(client, "biz06-t2")[0])
    h_admin = auth_header(login(client, "biz06-admin")[0])

    assert client.get(f"/api/v1/experiments/modules/{draft_id}", headers=h_t1).status_code == 200
    assert client.get(f"/api/v1/experiments/modules/{draft_id}", headers=h_admin).status_code == 200
    r_draft = client.get(f"/api/v1/experiments/modules/{draft_id}", headers=h_t2)
    assert r_draft.status_code == 403 and r_draft.json()["detail"]["code"] == "FORBIDDEN"
    r_pub = client.get(f"/api/v1/experiments/modules/{pub_id}", headers=h_t2)
    assert r_pub.status_code == 403 and r_pub.json()["detail"]["code"] == "FORBIDDEN"

    # Non-owner teacher who schedules the published module in their own offering gets 200
    # with only their own offering; scheduling a draft module still stays 403.
    with db_session_factory() as db:
        off1 = grant_teaching_fixture(db, db.get(Course, c1_id), [])
        off2 = grant_teaching_fixture(db, db.get(Course, c2_id), [])
        db.add_all([
            OfferingExperiment(
                offering_id=off1.id, entry_kind="module", entry_id=pub_id,
                status="published", template_version_id=ver_id,
            ),
            OfferingExperiment(
                offering_id=off2.id, entry_kind="module", entry_id=pub_id,
                status="published", template_version_id=ver_id,
            ),
            OfferingExperiment(
                offering_id=off2.id, entry_kind="module", entry_id=draft_id,
                status="draft", template_version_id=ver_id,
            ),
        ])
        db.commit()
        off2_id = off2.id

    r_pub_scheduled = client.get(f"/api/v1/experiments/modules/{pub_id}", headers=h_t2)
    assert r_pub_scheduled.status_code == 200, r_pub_scheduled.text
    assert [o["offering_id"] for o in r_pub_scheduled.json()["offerings"]] == [off2_id]

    r_draft_scheduled = client.get(f"/api/v1/experiments/modules/{draft_id}", headers=h_t2)
    assert r_draft_scheduled.status_code == 403 and r_draft_scheduled.json()["detail"]["code"] == "FORBIDDEN"


def test_db14_ensure_record_handles_integrity_error_race(client, db_session_factory, monkeypatch):
    from app.api import experiments as exp_api
    from conftest import auth_header, grant_teaching_fixture, login, make_course, make_student, make_teacher

    teacher = make_teacher(db_session_factory, username="db14-teacher")
    student = make_student(db_session_factory, username="db14-student")
    course_id = make_course(db_session_factory, teacher_username="db14-teacher")
    with db_session_factory() as db:
        course = db.get(Course, course_id)
        offering = grant_teaching_fixture(db, course, [student.id])
        tpl = NotebookTemplate(name="db14-tpl", owner_id=teacher.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="c" * 64,
            published_by_id=teacher.id,
            cells=[{"id": "c1", "type": "code", "source": "x=1", "order": 0}],
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        mod = ExperimentModule(name="db14-mod", owner_id=teacher.id, status="published", template_id=tpl.id)
        db.add(mod)
        db.flush()
        delivery = OfferingExperiment(
            offering_id=offering.id, entry_kind="module", entry_id=mod.id,
            status="published", template_version_id=ver.id,
        )
        db.add(delivery)
        db.commit()
        mod_id, off_id, ver_id = mod.id, offering.id, ver.id

    # Simulate another request inserting the ExperimentRecord right as bind_new_record runs
    from app.services import lab_assessment_service

    def race_insert(db, record):
        # Roll back our pending flush to release SQLite's write lock, commit the winning
        # concurrent record, then raise IntegrityError as the unique constraint would.
        db.rollback()
        with db_session_factory() as other:
            winner = ExperimentRecord(
                offering_id=off_id, scope_key=f"offering:{off_id}",
                module_id=mod_id, template_version_id=ver_id,
                student_id=student.id, status="started",
                started_at=datetime.now(timezone.utc), cells_sources={"c1": "x=1"},
            )
            other.add(winner)
            other.commit()
        raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))

    monkeypatch.setattr(lab_assessment_service, "bind_new_record", race_insert)
    resp = client.post(
        f"/api/v1/experiments/records/ensure-for-module/{mod_id}?offering_id={off_id}",
        headers=auth_header(login(client, "db14-student")[0]),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["module_id"] == mod_id
    assert resp.json()["offering_id"] == off_id
    assert exp_api is not None


# ─────────────────────────────────────────────────────────────
# RT-06: hidden cell init checks outcome & state_lost
# ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("bad_result", [
    {"outcome": "failed", "state_lost": False, "error_message": "ZeroDivisionError"},
    {"outcome": "timeout", "state_lost": False, "message": "timed out"},
    {"outcome": "cancelled", "state_lost": False, "message": "cancelled"},
    {"outcome": "succeeded", "state_lost": True, "message": "kernel lost"},
])
def test_rt06_hidden_init_destroys_kernel_on_failed_timeout_or_state_lost_dict(bad_result):
    class FakeMgr:
        def __init__(self):
            self.destroyed = []
            self.marked = []

        def get_or_create_session(self, *a, **k):
            return SimpleNamespace()

        def is_template_initialized(self, *a, **k):
            return False

        def execute(self, record_id, code, **kwargs):
            return dict(bad_result)

        def destroy(self, record_id):
            self.destroyed.append(record_id)

        def mark_template_initialized(self, record_id, version_id):
            self.marked.append((record_id, version_id))

    mgr = FakeMgr()
    record = SimpleNamespace(id=10, template_version_id=3)
    version = SimpleNamespace(cells=[{"id": "h1", "type": "code", "source": "1/0", "source_hidden": True, "order": 0}])

    with pytest.raises(RuntimeError, match="隐藏初始化 cell h1 执行失败"):
        initialize_hidden_cells(mgr, record, version, db=None)
    assert mgr.destroyed == [10]
    assert mgr.marked == []

    # Same check for studio_service.preview_run
    mgr2 = FakeMgr()
    tpl = SimpleNamespace(
        id=20, draft_revision=1, draft_environment_version_id=None,
        draft_cell_timeout_seconds=30,
        draft_cells=[
            {"id": "h1", "type": "code", "source": "1/0", "source_hidden": True, "order": 0},
            {"id": "c1", "type": "code", "source": "x=1", "source_hidden": False, "order": 1},
        ],
    )
    user = SimpleNamespace(id=99)
    with pytest.raises(HTTPException) as exc_info:
        studio_service.preview_run(tpl, user, "c1", mgr2, db=None)
    assert exc_info.value.status_code == 500
    assert exc_info.value.detail["code"] == "KERNEL_INIT_FAILED"
    assert len(mgr2.destroyed) == 1
    assert mgr2.marked == []


# ─────────────────────────────────────────────────────────────
# RT-15: studio_service.parse_import streams ZIP with spoofed file_size
# ─────────────────────────────────────────────────────────────

def _make_spoofed_zip(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    raw = bytearray(buf.getvalue())
    # Spoof uncompressed size fields in local & central headers to 1 byte
    # by monkeypatching ZipInfo.file_size in test (zipfile validates CRC only after full read).
    return bytes(raw)


def test_rt15_parse_import_streams_zip_enforcing_actual_entry_and_total_caps(monkeypatch):
    nb = json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": {}, "cells": []}).encode()
    raw_zip = _make_spoofed_zip([("lab.ipynb", nb), ("big.txt", b"x")])
    raw_zip2 = _make_spoofed_zip([("lab.ipynb", nb), ("a.txt", b"x"), ("b.txt", b"y")])

    orig_infolist = zipfile.ZipFile.infolist
    orig_open = zipfile.ZipFile.open

    def spoofed_infolist(self):
        infos = orig_infolist(self)
        for info in infos:
            if info.filename.endswith(".txt"):
                info.file_size = 1  # spoofed tiny central-directory header
        return infos

    class BoundedReadTracker(io.BytesIO):
        def __init__(self, data: bytes):
            super().__init__(data)
            self.max_read_arg = 0
            self.total_read = 0

        def read(self, size: int = -1) -> bytes:
            self.max_read_arg = max(self.max_read_arg, size)
            chunk = super().read(size)
            self.total_read += len(chunk)
            return chunk

    trackers: list[BoundedReadTracker] = []

    def streaming_open(self, info, mode="r", *args, **kwargs):
        if mode == "r" and info.filename == "big.txt":
            t = BoundedReadTracker(b"A" * 50000)
            trackers.append(t)
            return t
        if mode == "r" and info.filename in ("a.txt", "b.txt"):
            t = BoundedReadTracker(b"B" * 600)
            trackers.append(t)
            return t
        return orig_open(self, info, mode, *args, **kwargs)

    def forbid_read(self, *args, **kwargs):
        raise AssertionError("parse_import must stream via archive.open(), never archive.read()")

    monkeypatch.setattr(zipfile.ZipFile, "infolist", spoofed_infolist)
    monkeypatch.setattr(zipfile.ZipFile, "open", streaming_open)
    monkeypatch.setattr(zipfile.ZipFile, "read", forbid_read)
    monkeypatch.setattr(studio_service, "MAX_ZIP_ENTRY_BYTES", 1024)
    with pytest.raises(HTTPException) as exc:
        studio_service.parse_import("bomb.zip", raw_zip)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "ZIP_ENTRY_TOO_LARGE"
    assert trackers and trackers[0].total_read <= 1025, "must stop reading immediately past entry cap"

    # Also test cumulative MAX_IMPORT_BYTES across multiple spoofed-size entries
    monkeypatch.setattr(studio_service, "MAX_ZIP_ENTRY_BYTES", 1000)
    monkeypatch.setattr(studio_service, "MAX_IMPORT_BYTES", 1100)
    with pytest.raises(HTTPException) as exc2:
        studio_service.parse_import("multi.zip", raw_zip2)
    assert exc2.value.status_code == 400
    assert exc2.value.detail["code"] == "ZIP_TOO_LARGE"


# ─────────────────────────────────────────────────────────────
# DB-03, DB-10, BIZ-18, UI-11: lab recovery & progression
# ─────────────────────────────────────────────────────────────

def _make_staged_lab_record(db_session_factory, *, suffix="lab"):
    from tests.automated.conftest import (
        grant_teaching_fixture,
        make_course,
        make_student,
        make_teacher,
    )

    teacher = make_teacher(db_session_factory, username=f"t-{suffix}")
    student = make_student(db_session_factory, username=f"s-{suffix}")
    course_id = make_course(db_session_factory, teacher_username=f"t-{suffix}")
    cells = [
        {"id": "c1", "type": "code", "source": "x = 1", "order": 0, "student_editable": True},
        {"id": "c2", "type": "code", "source": "y = x + 1", "order": 1, "student_editable": True},
    ]
    progression_cfg = {
        "mode": "linear",
        "schema_version": 1,
        "runtime": {"timeout_seconds": 60, "device": "cpu"},
        "stages": [
            {"id": "s1", "title": "关1", "required": True, "cell_ids": ["c1"], "check_ids": ["chk1"], "report_cell_ids": []},
            {"id": "s2", "title": "关2", "required": True, "cell_ids": ["c2"], "check_ids": ["chk2"], "report_cell_ids": []},
        ],
        "checks": [
            {"id": "chk1", "stage_id": "s1", "cell_id": "c1", "kind": "numeric_close",
             "required": True, "variable": "x", "expected_value": 1.0},
            {"id": "chk2", "stage_id": "s2", "cell_id": "c2", "kind": "numeric_close",
             "required": True, "variable": "y", "expected_value": 2.0},
        ],
    }
    with db_session_factory() as db:
        course = db.get(Course, course_id)
        offering = grant_teaching_fixture(db, course, [student.id])
        tpl = NotebookTemplate(name=f"tpl-{suffix}", owner_id=teacher.id)
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id, version_number=1, sha256="d" * 64,
            published_by_id=teacher.id, cells=cells,
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        mod = ExperimentModule(name=f"mod-{suffix}", owner_id=teacher.id, status="published", template_id=tpl.id)
        db.add(mod)
        db.flush()
        assess = LabAssessment(
            entry_key=f"module:{mod.id}", owner_id=teacher.id, version=1, status="published",
            template_version_id=ver.id,
            config={"task_type": "notebook", "progression": progression_cfg},
        )
        db.add(assess)
        db.flush()
        delivery = OfferingExperiment(
            offering_id=offering.id, entry_kind="module", entry_id=mod.id,
            status="published", template_version_id=ver.id, assessment_id=assess.id,
        )
        db.add(delivery)
        rec = ExperimentRecord(
            offering_id=offering.id, scope_key=f"offering:{offering.id}",
            module_id=mod.id, template_version_id=ver.id,
            student_id=student.id, status="started",
            cells_sources={"c1": "x = 1", "c2": "y = x + 1"},
        )
        db.add(rec)
        db.flush()
        binding = LabRecord(record_id=rec.id, assessment_id=assess.id, runtime_state="restore_required")
        db.add(binding)
        db.commit()
        return rec.id, offering.id, delivery.id, mod.id, student.id


def test_db03_and_db10_lab_recovery_persists_active_recovery_id_and_guards_cancel(
    db_session_factory, monkeypatch
):
    rec_id, _, _, _, student_id = _make_staged_lab_record(db_session_factory, suffix="db03")
    payload = SimpleNamespace(
        client_request_id="rec-1", target_stage_id=None, force=True,
        expected_record_revision=None, expected_progression_revision=None,
    )
    with db_session_factory() as db:
        rec = db.get(ExperimentRecord, rec_id)
        created = lab_recovery_service.create_recovery(db, rec, SimpleNamespace(id=student_id), payload, None)
        recovery_id = created["id"]

    # DB-03: verify persisted on LabRecord in a brand-new session
    with db_session_factory() as db:
        binding = db.get(LabRecord, rec_id)
        assert binding.active_recovery_id == recovery_id

    # DB-10: simulate execution transitioning queued -> running when request_cancel runs
    from app.services import kernel_queue

    orig_request_cancel = kernel_queue.request_cancel

    def racing_cancel(db, exec_id):
        # Worker claims execution just before cancel runs -> becomes running + cancel_requested=True
        with db_session_factory() as other:
            ex = other.get(KernelExecution, exec_id)
            ex.status = "running"
            other.commit()
        return orig_request_cancel(db, exec_id)

    monkeypatch.setattr(kernel_queue, "request_cancel", racing_cancel)
    with db_session_factory() as db:
        rec = db.get(ExperimentRecord, rec_id)
        after = lab_recovery_service.cancel_recovery(db, rec, SimpleNamespace(id=student_id), recovery_id)
        assert after["status"] == "running"
        assert after["cancel_requested"] is True

    with db_session_factory() as db:
        r_row = db.get(LabRecovery, recovery_id)
        b_row = db.get(LabRecord, rec_id)
        assert r_row.active_record_id == rec_id, "must keep exclusivity while execution is still running"
        assert b_row.active_recovery_id == recovery_id

        # Once execution finishes cancelled, scan_recoveries finalizes and clears both pointers
        ex = db.get(KernelExecution, r_row.current_execution_id)
        ex.status = "cancelled"
        db.commit()

    with db_session_factory() as db:
        advanced = lab_recovery_service.scan_recoveries(db)
        assert advanced == 1

    with db_session_factory() as db:
        r_row = db.get(LabRecovery, recovery_id)
        b_row = db.get(LabRecord, rec_id)
        assert r_row.status == "cancelled"
        assert r_row.active_record_id is None
        assert b_row.active_recovery_id is None


def test_biz18_and_ui11_progression_read_dormant_check_and_readonly_states(db_session_factory):
    rec_id, offering_id, delivery_id, mod_id, student_id = _make_staged_lab_record(
        db_session_factory, suffix="biz18"
    )
    # BIZ-18: failed trigger execution + dormant queued stage_check run
    with db_session_factory() as db:
        binding = db.get(LabRecord, rec_id)
        binding.runtime_state = "ready"
        failed_exec = KernelExecution(
            record_id=rec_id, cell_id="c1", code="1/0", status="failed",
            client_request_id="biz18-exec",
        )
        db.add(failed_exec)
        db.flush()
        dormant_run = LabRun(
            kind="stage_check", owner_id=student_id, record_id=rec_id,
            assessment_id=binding.assessment_id, status="queued",
            snapshot={"stage_id": "s1", "trigger_cell_id": "c1", "execution_id": failed_exec.id},
        )
        db.add(dormant_run)
        db.commit()

    with db_session_factory() as db:
        proj = lab_progression_service.progression_read(db, db.get(ExperimentRecord, rec_id))
        assert proj["can_edit"] is True
        assert proj["can_execute"] is True
        assert proj["active_task"] is None, "dormant stage_check for failed trigger must not show active_task"

    # UI-11 (a): past delivery deadline disables writes
    with db_session_factory() as db:
        delivery = db.get(OfferingExperiment, delivery_id)
        delivery.deadline = datetime.now(timezone.utc) - timedelta(hours=1)
        db.commit()
        proj = lab_progression_service.progression_read(db, db.get(ExperimentRecord, rec_id))
        assert proj["can_edit"] is False
        assert proj["can_execute"] is False
        assert proj["can_submit"] is False

    # UI-11 (b): future opens_at (not_open window) disables writes
    with db_session_factory() as db:
        delivery = db.get(OfferingExperiment, delivery_id)
        delivery.deadline = None
        delivery.opens_at = datetime.now(timezone.utc) + timedelta(hours=2)
        db.commit()
        proj = lab_progression_service.progression_read(db, db.get(ExperimentRecord, rec_id))
        assert proj["can_edit"] is False and proj["can_execute"] is False and proj["can_submit"] is False

    # UI-11 (c): archived offering disables writes even when window is open
    with db_session_factory() as db:
        delivery = db.get(OfferingExperiment, delivery_id)
        delivery.opens_at = None
        offering = db.get(CourseOffering, offering_id)
        offering.status = "archived"
        db.commit()
        proj = lab_progression_service.progression_read(db, db.get(ExperimentRecord, rec_id))
        assert proj["can_edit"] is False and proj["can_execute"] is False and proj["can_submit"] is False

    # UI-11 (d): active offering + open window + past shared module.due_at disables writes
    with db_session_factory() as db:
        db.get(CourseOffering, offering_id).status = "active"
        db.get(ExperimentModule, mod_id).due_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()
        proj = lab_progression_service.progression_read(db, db.get(ExperimentRecord, rec_id))
        assert proj["can_edit"] is False and proj["can_execute"] is False and proj["can_submit"] is False


# ─────────────────────────────────────────────────────────────
# DB-17: lab_processing._process_stage_feedback lease fence & stale guard
# ─────────────────────────────────────────────────────────────

def test_db17_stage_feedback_respects_finish_run_lease_fence_and_stale_invalidation(
    db_session_factory, test_settings, monkeypatch
):
    from app.services import lab_processing

    rec_id, _, _, _, student_id = _make_staged_lab_record(db_session_factory, suffix="db17")
    with db_session_factory() as db:
        binding = db.get(LabRecord, rec_id)
        fb_lost = LabStageFeedback(
            record_id=rec_id, assessment_id=binding.assessment_id, stage_id="s1",
            status="queued", is_current=True, input_digest="a" * 64,
        )
        fb_stale = LabStageFeedback(
            record_id=rec_id, assessment_id=binding.assessment_id, stage_id="s1",
            status="queued", is_current=True, input_digest="b" * 64,
        )
        db.add_all([fb_lost, fb_stale])
        db.flush()
        run_lost = LabRun(
            kind="stage_feedback", owner_id=student_id, record_id=rec_id,
            assessment_id=binding.assessment_id, status="running",
            lease_token="tok-old",
            lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
            snapshot={"feedback_id": fb_lost.id, "stage_id": "s1"},
        )
        run_stale = LabRun(
            kind="stage_feedback", owner_id=student_id, record_id=rec_id,
            assessment_id=binding.assessment_id, status="running",
            lease_token="tok-stale",
            lease_until=datetime.now(timezone.utc) + timedelta(minutes=5),
            snapshot={"feedback_id": fb_stale.id, "stage_id": "s1"},
        )
        db.add_all([run_lost, run_stale])
        db.commit()
        fb_lost_id, fb_stale_id = fb_lost.id, fb_stale.id
        run_lost_snap = SimpleNamespace(
            id=run_lost.id, lease_token="tok-old", snapshot=dict(run_lost.snapshot)
        )
        run_stale_snap = SimpleNamespace(
            id=run_stale.id, lease_token="tok-stale", snapshot=dict(run_stale.snapshot)
        )

    class DummyGuard:
        def assert_owned(self):
            return True

    # Case 1: lease lost before _fail finishes -> must rollback fb & raise LeaseLost
    disabled = test_settings.model_copy(update={"ai_enabled": False})
    with db_session_factory() as db:
        r = db.get(LabRun, run_lost_snap.id)
        r.lease_token = "tok-new-owner"
        db.commit()

    with pytest.raises(LeaseLost):
        lab_processing._process_stage_feedback(db_session_factory, run_lost_snap, disabled, DummyGuard())

    with db_session_factory() as db:
        fb = db.get(LabStageFeedback, fb_lost_id)
        assert fb.status == "queued", "lost-lease worker must not commit failed status to LabStageFeedback"

    # Case 2: student edit invalidates fb (status='stale', is_current=False) during AI call
    enabled = test_settings.model_copy(update={"ai_enabled": True, "deepseek_api_key": "sk-test"})

    class FakeAI:
        def __init__(self, settings, **kwargs):
            pass

        def chat_json(self, messages, operation=None, **kwargs):
            # Simulate concurrent student edit invalidating the feedback while AI runs
            with db_session_factory() as other:
                f = other.get(LabStageFeedback, fb_stale_id)
                f.status = "stale"
                f.is_current = False
                other.commit()
            return {"summary": "不错", "strengths": ["清晰"], "suggestions": []}

        def close(self):
            pass

    monkeypatch.setattr("app.services.ai_client.DeepSeekClient", FakeAI)
    lab_processing._process_stage_feedback(db_session_factory, run_stale_snap, enabled, DummyGuard())

    with db_session_factory() as db:
        fb = db.get(LabStageFeedback, fb_stale_id)
        run = db.get(LabRun, run_stale_snap.id)
        assert fb.status == "stale" and fb.is_current is False
        assert run.status == "succeeded" and run.result.get("status") == "stale"
