"""任务恢复安全不变量专项回归（UUID 主键、实验资源租约与学生独占、判题终态误判）。"""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from conftest import auth_header, create_user, login, make_exam_chain, make_submission

from app.models import (
    AdminBatch,
    AdminBatchItem,
    CredentialDelivery,
    EnvironmentBuildJob,
    EnvironmentDraft,
    EnvironmentProfile,
    EnvironmentVersion,
    ExamAnswer,
    ExamSubmission,
    ExperimentModule,
    ExperimentRecord,
    ExperimentSubmission,
    GradeAppeal,
    KernelExecution,
    LabAssessment,
    LabRecord,
    LabRegradeBatch,
    LabResourceLease,
    LabRun,
    LabSubmission,
    NotebookTemplate,
    NotebookTemplateVersion,
    OpsTaskRecoveryAudit,
    Submission,
)
from app.services.time_utils import utc_now

API = "/api/v1"


def _login_admin(client, factory, username="tr_admin"):
    user = create_user(factory, username, "admin")
    token, _ = login(client, username)
    return user, auth_header(token)


def _seed_lab_submission_chain(db, admin_id: int, student_id: int, *, old):
    env_ver = db.query(EnvironmentVersion).first()
    template = NotebookTemplate(
        name="恢复测试模板",
        owner_id=admin_id,
        status="published",
        draft_environment_version_id=env_ver.id,
        draft_cells=[{"id": "c1", "type": "code", "source": "x = 1", "order": 0}],
    )
    db.add(template)
    db.flush()
    tv = NotebookTemplateVersion(
        template_id=template.id,
        version_number=1,
        sha256="a" * 64,
        cells=[{"id": "c1", "type": "code", "source": "x = 1", "order": 0}],
        cell_order=["c1"],
        published_by_id=admin_id,
        environment_version_id=env_ver.id,
    )
    db.add(tv)
    db.flush()
    template.current_version_id = tv.id
    module = ExperimentModule(
        name="恢复测试模块",
        owner_id=admin_id,
        template_id=template.id,
        status="published",
    )
    db.add(module)
    db.flush()
    assessment = LabAssessment(
        entry_key=f"module:{module.id}",
        owner_id=admin_id,
        version=1,
        status="published",
        template_version_id=tv.id,
        config={"task_type": "notebook", "criteria": []},
        config_hash="b" * 64,
    )
    db.add(assessment)
    db.flush()
    record = ExperimentRecord(
        module_id=module.id,
        student_id=student_id,
        template_version_id=tv.id,
        environment_version_id=env_ver.id,
        status="submitted",
    )
    db.add(record)
    db.flush()
    db.add(LabRecord(record_id=record.id, assessment_id=assessment.id))
    exp_sub = ExperimentSubmission(
        record_id=record.id,
        attempt_number=1,
        submitted_at=old,
    )
    db.add(exp_sub)
    db.flush()
    batch = LabRegradeBatch(
        offering_id=None,
        assessment_id=assessment.id,
        owner_id=admin_id,
        status="running",
        reason="批量重评",
        submission_ids=[exp_sub.id],
    )
    db.add(batch)
    db.flush()
    run = LabRun(
        owner_id=admin_id,
        kind="evaluate",
        status="queued",
        assessment_id=assessment.id,
        record_id=record.id,
        submission_id=exp_sub.id,
        active_student_id=student_id,
        snapshot={"batch_id": batch.id},
        created_at=old,
    )
    db.add(run)
    db.flush()
    lab_sub = LabSubmission(
        submission_id=exp_sub.id,
        assessment_id=assessment.id,
        current_run_id=run.id,
        published_grade_id=None,
        submission_hash="c" * 64,
        quota_charged=True,
    )
    db.add(lab_sub)
    appeal = GradeAppeal(
        target_kind="lab_submission",
        target_id=exp_sub.id,
        student_id=student_id,
        result_revision_snapshot=1,
        score_before=70.0,
        score_max=100.0,
        regrade_run_id=run.id,
        reason="实验评分存在争议，申请重新复核并核对测试用例结果。",
        status="regrading",
        visible_at=old,
        dedupe_key=f"lab_submission:{exp_sub.id}:1",
    )
    db.add(appeal)
    db.flush()
    return run.id, exp_sub.id, appeal.id, batch.id, record.id


def test_account_batch_uuid_listing_preview_execute_audit_loop(
    client, db_session_factory, test_settings,
):
    admin, headers = _login_admin(client, db_session_factory, "tr_uuid_admin")
    now = utc_now()
    old = (now - timedelta(hours=1)).replace(tzinfo=None)
    future = (now + timedelta(hours=12)).replace(tzinfo=None)
    preview_id = str(uuid4())
    interrupted_id = str(uuid4())
    exhausted_id = str(uuid4())
    frozen_id = str(uuid4())
    sub_id = make_submission(db_session_factory)

    with db_session_factory() as db:
        sub = db.get(Submission, sub_id)
        sub.grading_status = "running"
        sub.status = "running"
        sub.claim_token = "sub-tok"
        sub.started_at = old
        sub.heartbeat_at = old
        sub.attempt_count = 1

        db.add(AdminBatch(
            id=preview_id, actor_id=admin.id, kind="students", status="preview",
            scope={}, summary={}, preview_digest="d1", policy_version=1,
            expires_at=future,
        ))
        db.add(AdminBatch(
            id=interrupted_id, actor_id=admin.id, kind="students", status="applying",
            scope={}, summary={}, preview_digest="d2", policy_version=1,
            expires_at=future, lease_token="batch-tok-1", lease_until=old, attempts=1,
        ))
        db.add(AdminBatch(
            id=exhausted_id, actor_id=admin.id, kind="password_reset", status="failed",
            scope={}, summary={}, preview_digest="d3", policy_version=1,
            password_ciphertext="enc-secret", expires_at=future, attempts=3,
            error_code="RETRY_EXHAUSTED",
        ))
        db.add(AdminBatch(
            id=frozen_id, actor_id=admin.id, kind="students", status="failed",
            scope={}, summary={}, preview_digest="d4", policy_version=1,
            expires_at=future, attempts=1, error_code="MANUAL_FREEZE",
        ))
        db.flush()
        db.add(AdminBatchItem(
            batch_id=exhausted_id, row_number=1, data={}, result={},
            status="pending", prepared_hash="hashed-temp",
        ))
        db.add(CredentialDelivery(
            id=str(uuid4()), actor_id=admin.id, batch_id=exhausted_id,
            recipient_key="user:1", ciphertext="cipher-temp", state="prepared",
        ))
        db.commit()

    # 无过滤默认列表不得因 AdminBatch UUID 崩溃 500
    listed = client.get(f"{API}/admin/task-recovery/tasks", headers=headers)
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    by_key = {(item["task_type"], item["task_id"]): item for item in items}
    assert ("judge_assignment", sub_id) in by_key
    assert ("account_batch", preview_id) not in by_key
    assert ("account_batch", frozen_id) not in by_key
    assert ("account_batch", interrupted_id) in by_key
    assert "requeue" in by_key[("account_batch", interrupted_id)]["allowed_actions"]
    assert ("account_batch", exhausted_id) in by_key
    # 已达重试上限（attempts >= 3）的批次不再允许 requeue
    assert "requeue" not in by_key[("account_batch", exhausted_id)]["allowed_actions"]

    # UUID 预览 -> 执行 -> 审计闭环
    preview = client.post(f"{API}/admin/task-recovery/preview", headers=headers, json={
        "task_type": "account_batch", "task_id": interrupted_id, "action": "requeue",
    })
    assert preview.status_code == 200, preview.text
    assert preview.json()["allowed"] is True
    assert preview.json()["task"]["task_id"] == interrupted_id

    executed = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "account_batch",
        "task_id": interrupted_id,
        "action": "requeue",
        "reason": "账号批处理租约过期重排",
        "idempotency_key": "ab-requeue-1",
        "expected_state": preview.json()["task"]["state_version"],
    })
    assert executed.status_code == 200, executed.text
    assert executed.json()["after"]["status"] == "queued"
    assert executed.json()["audit"]["task_id"] == interrupted_id

    audits = client.get(
        f"{API}/admin/task-recovery/audits?task_type=account_batch&task_id={interrupted_id}",
        headers=headers,
    )
    assert audits.status_code == 200, audits.text
    assert len(audits.json()["items"]) == 1
    assert audits.json()["items"][0]["task_id"] == interrupted_id

    # 冻结达到重试上限的失败批次：清理临时凭据，且后续列表不再反复刷出
    frozen = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "account_batch",
        "task_id": exhausted_id,
        "action": "freeze",
        "reason": "重试耗尽转人工核对",
        "idempotency_key": "ab-freeze-1",
    })
    assert frozen.status_code == 200, frozen.text
    with db_session_factory() as db:
        batch = db.get(AdminBatch, exhausted_id)
        assert batch.error_code == "MANUAL_FREEZE"
        assert batch.password_ciphertext is None
        item = db.query(AdminBatchItem).filter_by(batch_id=exhausted_id).one()
        assert item.prepared_hash is None
        delivery = db.query(CredentialDelivery).filter_by(batch_id=exhausted_id).one()
        assert delivery.state == "cleared" and delivery.ciphertext is None

    after_freeze = client.get(f"{API}/admin/task-recovery/tasks?task_type=account_batch", headers=headers)
    assert after_freeze.status_code == 200
    assert all(i["task_id"] != exhausted_id for i in after_freeze.json()["items"])

    # 非 UUID 任务仍拒绝非整型 task_id（返回 422 而非 500）
    for invalid_id in ("not-an-int", "²", "9" * 100, 2**64, True):
        bad_int = client.post(f"{API}/admin/task-recovery/preview", headers=headers, json={
            "task_type": "judge_assignment", "task_id": invalid_id, "action": "requeue",
        })
        assert bad_int.status_code == 422, bad_int.text


def test_cleared_credentials_cannot_be_requeued_even_under_attempt_limit(client, db_session_factory):
    admin, headers = _login_admin(client, db_session_factory)
    batch_id = str(uuid4())
    with db_session_factory.begin() as db:
        db.add(AdminBatch(id=batch_id, actor_id=admin.id, kind="password_reset", status="failed",
                          scope={}, summary={}, preview_digest="stale", policy_version=1,
                          expires_at=utc_now() + timedelta(hours=1), attempts=1))
        db.flush()
        db.add(CredentialDelivery(id=str(uuid4()), actor_id=admin.id, batch_id=batch_id,
                                  recipient_key="user:1", ciphertext=None, state="cleared"))
    base = f"{API}/admin/task-recovery"
    listed = client.get(f"{base}/tasks?task_type=account_batch", headers=headers)
    item = next(t for t in listed.json()["items"] if t["task_id"] == batch_id)
    assert "requeue" not in item["allowed_actions"]
    payload = {"task_type": "account_batch", "task_id": batch_id, "action": "requeue"}
    assert client.post(f"{base}/preview", headers=headers, json=payload).status_code == 409
    executed = client.post(f"{base}/execute", headers=headers, json={
        **payload, "reason": "恢复失败批次", "idempotency_key": "requeue-cleared",
    })
    assert executed.status_code == 409
    with db_session_factory() as db:
        assert db.get(AdminBatch, batch_id).status == "failed"


def test_running_lab_run_preserves_worker_recovery_and_resource_lease(
    client, db_session_factory, test_settings,
):
    admin, headers = _login_admin(client, db_session_factory, "tr_lab_admin")
    student = create_user(db_session_factory, "tr_lab_stu", "student")
    old = (utc_now() - timedelta(minutes=30)).replace(tzinfo=None)

    with db_session_factory() as db:
        running_run = LabRun(
            owner_id=student.id,
            kind="train",
            status="running",
            active_student_id=student.id,
            lease_token="lab-tok-1",
            lease_until=old,
            attempts=1,
            snapshot={},
            created_at=old,
            started_at=old,
        )
        recovering_run = LabRun(
            owner_id=admin.id,
            kind="evaluate",
            status="recovering",
            lease_token="lab-tok-2",
            lease_until=None,
            attempts=1,
            snapshot={"benchmark_node_id": "bench-node-a"},
            created_at=old,
            started_at=old,
        )
        queued_with_orphan_lease = LabRun(
            owner_id=admin.id,
            kind="evaluate",
            status="queued",
            snapshot={},
            created_at=old,
        )
        db.add_all([running_run, recovering_run, queued_with_orphan_lease])
        db.flush()
        running_id = running_run.id
        recovering_id = recovering_run.id
        orphan_queued_id = queued_with_orphan_lease.id
        db.add(LabResourceLease(
            key=f"run:{running_id}", token="lab-tok-1", kind="job",
            cpus=1.0, memory_mb=1024, gpu="gpu0", expires_at=old,
        ))
        db.add(LabResourceLease(
            key=f"benchmark:deadbeef:run:{recovering_id}", token="lab-tok-2", kind="benchmark",
            cpus=2.0, memory_mb=2048, gpu=None, expires_at=old,
        ))
        db.add(LabResourceLease(
            key=f"run:{orphan_queued_id}", token="stale-tok", kind="job",
            cpus=1.0, memory_mb=1024, gpu=None, expires_at=old,
        ))
        db.commit()

    listed = client.get(f"{API}/admin/task-recovery/tasks?task_type=lab_run", headers=headers)
    assert listed.status_code == 200, listed.text
    by_id = {item["task_id"]: item for item in listed.json()["items"]}
    assert running_id in by_id
    assert recovering_id in by_id
    assert orphan_queued_id in by_id
    for rid in (running_id, recovering_id, orphan_queued_id):
        assert by_id[rid]["allowed_actions"] == []
        assert by_id[rid]["state"]["worker_recovery_required"] is True
        assert by_id[rid]["state"]["has_resource_lease"] is True
        assert "recover_runs" in by_id[rid]["state"]["recovery_guidance"]

    for action in ("requeue", "to_review", "freeze"):
        preview = client.post(f"{API}/admin/task-recovery/preview", headers=headers, json={
            "task_type": "lab_run", "task_id": running_id, "action": action,
        })
        assert preview.status_code == 200, preview.text
        pbody = preview.json()
        assert pbody["allowed"] is False
        assert pbody["worker_recovery_required"] is True
        assert "Docker" in pbody["blocking_reason"] or "lab-worker" in pbody["blocking_reason"]

        executed = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
            "task_type": "lab_run",
            "task_id": running_id,
            "action": action,
            "reason": "尝试强制恢复运行中实验",
            "idempotency_key": f"lab-running-{action}",
        })
        assert executed.status_code == 409, executed.text
        assert executed.json()["detail"]["code"] == "LAB_WORKER_RECOVERY_REQUIRED"

    # 异常带残留租约的 queued 任务也拒绝剥离租约或假报成功
    orphan_exec = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "lab_run",
        "task_id": orphan_queued_id,
        "action": "freeze",
        "reason": "冻结带孤儿租约的排队任务",
        "idempotency_key": "lab-orphan-freeze",
    })
    assert orphan_exec.status_code == 409, orphan_exec.text
    assert orphan_exec.json()["detail"]["code"] == "LAB_WORKER_RECOVERY_REQUIRED"

    # 数据库中的 lease_token、status、active_student_id 与 LabResourceLease 均完整保留，无伪造成功审计
    with db_session_factory() as db:
        run = db.get(LabRun, running_id)
        assert run.status == "running"
        assert run.lease_token == "lab-tok-1"
        assert run.active_student_id == student.id
        lease = db.get(LabResourceLease, f"run:{running_id}")
        assert lease is not None and lease.token == "lab-tok-1" and lease.gpu == "gpu0"
        assert db.query(OpsTaskRecoveryAudit).count() == 0


def test_queued_lab_run_freeze_clears_active_student_and_settles_ancillary_state(
    client, db_session_factory, test_settings,
):
    admin, headers = _login_admin(client, db_session_factory, "tr_q_admin")
    student1 = create_user(db_session_factory, "tr_q_stu1", "student")
    student2 = create_user(db_session_factory, "tr_q_stu2", "student")
    old = (utc_now() - timedelta(minutes=10)).replace(tzinfo=None)

    with db_session_factory() as db:
        train_run = LabRun(
            owner_id=student1.id,
            kind="train",
            status="queued",
            active_student_id=student1.id,
            snapshot={},
            created_at=old,
        )
        db.add(train_run)
        db.flush()
        train_run_id = train_run.id
        eval_run_id, exp_sub_id, appeal_id, batch_id, _rec_id = _seed_lab_submission_chain(
            db, admin.id, student2.id, old=old,
        )
        db.commit()

    # 1) 冻结排队中的 train 任务：清空 active_student_id 互斥锁
    res1 = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "lab_run",
        "task_id": train_run_id,
        "action": "freeze",
        "reason": "长期未认领冻结",
        "idempotency_key": "q-lab-train-freeze",
    })
    assert res1.status_code == 200, res1.text
    with db_session_factory() as db:
        frozen_train = db.get(LabRun, train_run_id)
        assert frozen_train.status == "needs_review"
        assert frozen_train.active_student_id is None
        assert frozen_train.finished_at is not None
        # 学生可立刻再次发起新的独占训练任务，不撞 uq_lab_active_student
        next_run = LabRun(
            owner_id=student1.id, kind="train", status="queued",
            active_student_id=student1.id, snapshot={},
        )
        db.add(next_run)
        db.commit()

    # 2) 冻结排队中的 evaluate 重评任务：同时清互斥、退配额、收敛异议并刷新重评批次
    res2 = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "lab_run",
        "task_id": eval_run_id,
        "action": "freeze",
        "reason": "重评排队超时冻结",
        "idempotency_key": "q-lab-eval-freeze",
    })
    assert res2.status_code == 200, res2.text
    with db_session_factory() as db:
        frozen_eval = db.get(LabRun, eval_run_id)
        assert frozen_eval.status == "needs_review"
        assert frozen_eval.active_student_id is None
        lab_sub = db.get(LabSubmission, exp_sub_id)
        assert lab_sub.quota_charged is False
        appeal = db.get(GradeAppeal, appeal_id)
        assert appeal.status == "pending"
        assert "重评未能发布" in (appeal.handler_comment or "")
        batch = db.get(LabRegradeBatch, batch_id)
        assert batch.status == "needs_review"


def test_running_kernel_exec_preserves_worker_recovery_while_queued_freeze_works(
    client, db_session_factory, test_settings,
):
    admin, headers = _login_admin(client, db_session_factory, "tr_kern_admin")
    student = create_user(db_session_factory, "tr_kern_stu", "student")
    old = (utc_now() - timedelta(minutes=20)).replace(tzinfo=None)

    with db_session_factory() as db:
        env_ver = db.query(EnvironmentVersion).first()
        template = NotebookTemplate(
            name="内核恢复模板", owner_id=admin.id, status="published",
            draft_environment_version_id=env_ver.id, draft_cells=[],
        )
        db.add(template)
        db.flush()
        tv = NotebookTemplateVersion(
            template_id=template.id, version_number=1, sha256="d" * 64,
            cells=[], cell_order=[], published_by_id=admin.id,
            environment_version_id=env_ver.id,
        )
        db.add(tv)
        db.flush()
        module = ExperimentModule(
            name="内核测试模块", owner_id=admin.id, template_id=template.id, status="published",
        )
        db.add(module)
        db.flush()
        record = ExperimentRecord(
            module_id=module.id,
            student_id=student.id,
            template_version_id=tv.id,
            environment_version_id=env_ver.id,
        )
        db.add(record)
        db.flush()
        running_exec = KernelExecution(
            record_id=record.id, cell_id="c1", code="print(1)",
            status="running", lease_token="kern-tok-1", lease_until=old,
            attempts=1, created_at=old, started_at=old,
        )
        queued_exec = KernelExecution(
            record_id=record.id, cell_id="c2", code="print(2)",
            status="queued", created_at=old,
        )
        db.add_all([running_exec, queued_exec])
        db.commit()
        running_id, queued_id = running_exec.id, queued_exec.id

    listed = client.get(f"{API}/admin/task-recovery/tasks?task_type=kernel_exec", headers=headers)
    assert listed.status_code == 200, listed.text
    by_id = {item["task_id"]: item for item in listed.json()["items"]}
    assert by_id[running_id]["allowed_actions"] == []
    assert by_id[running_id]["state"]["worker_recovery_required"] is True

    preview = client.post(f"{API}/admin/task-recovery/preview", headers=headers, json={
        "task_type": "kernel_exec", "task_id": running_id, "action": "requeue",
    })
    assert preview.status_code == 200 and preview.json()["allowed"] is False

    blocked = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "kernel_exec", "task_id": running_id, "action": "requeue",
        "reason": "尝试重放运行中单元格", "idempotency_key": "kern-run-1",
    })
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "KERNEL_WORKER_RECOVERY_REQUIRED"
    with db_session_factory() as db:
        row = db.get(KernelExecution, running_id)
        assert row.status == "running" and row.lease_token == "kern-tok-1"

    # queued 内核执行无在途容器，仍可正常冻结
    frozen = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "kernel_exec", "task_id": queued_id, "action": "freeze",
        "reason": "排队超时冻结", "idempotency_key": "kern-q-freeze-1",
    })
    assert frozen.status_code == 200, frozen.text
    with db_session_factory() as db:
        assert db.get(KernelExecution, queued_id).status == "failed"


def test_judge_assignment_normal_terminal_statuses_not_false_positive_and_system_error_requeue(
    client, db_session_factory, test_settings,
):
    _admin, headers = _login_admin(client, db_session_factory, "tr_judge_admin")
    old = (utc_now() - timedelta(minutes=30)).replace(tzinfo=None)

    normal_cases = [
        ("graded", 100.0, "completed"),
        ("accepted", 100.0, "completed"),
        ("wrong_answer", 0.0, "completed"),
        ("time_limit_exceeded", 0.0, "completed"),
        ("runtime_error", 0.0, "completed"),
        ("passed", 85.0, "completed"),
        ("partial", 60.0, "completed"),
        ("failed", 0.0, "completed"),
        ("review_required", None, "completed"),
        # 学生禁用导入触发的确定性 0 分（judge_worker._handle_import_diagnostic）
        ("runtime_error", 0.0, "system_error"),
    ]
    normal_ids = []
    for display_status, score, gstatus in normal_cases:
        sid = make_submission(db_session_factory)
        with db_session_factory() as db:
            sub = db.get(Submission, sid)
            sub.grading_status = gstatus
            sub.status = display_status
            sub.score = score
            sub.finished_at = old
            if gstatus == "system_error" and display_status == "runtime_error":
                sub.result_details = {"diagnostic": {"code": "IMPORT_NOT_ALLOWED", "module": "os"}}
            db.commit()
        normal_ids.append(sid)

    # 真正缺回执：grading_status=completed 且已有分数，但展示状态仍停在 queued / running
    unsynced_queued = make_submission(db_session_factory)
    unsynced_running = make_submission(db_session_factory)
    infra_sys_err = make_submission(db_session_factory)
    with db_session_factory() as db:
        for sid, st, sc in ((unsynced_queued, "queued", 77.0), (unsynced_running, "running", 88.0)):
            sub = db.get(Submission, sid)
            sub.grading_status = "completed"
            sub.status = st
            sub.score = sc
            sub.finished_at = old
        err_sub = db.get(Submission, infra_sys_err)
        err_sub.grading_status = "system_error"
        err_sub.status = "system_error"
        err_sub.score = None
        err_sub.attempt_count = 1
        err_sub.last_error = "Docker 临时不可用"
        err_sub.finished_at = old
        db.commit()

    listed = client.get(f"{API}/admin/task-recovery/tasks?task_type=judge_assignment", headers=headers)
    assert listed.status_code == 200, listed.text
    by_id = {item["task_id"]: item for item in listed.json()["items"]}

    for sid in normal_ids:
        assert sid not in by_id, f"正常结束的提交 {sid} 不应被误判为待恢复"
    assert by_id[unsynced_queued]["category"] == "result_written_receipt_missing"
    assert by_id[unsynced_running]["category"] == "result_written_receipt_missing"
    assert by_id[infra_sys_err]["category"] == "interrupted"
    assert "requeue" in by_id[infra_sys_err]["allowed_actions"]

    # system_error（attempt_count < 3）预览允许且执行 requeue 应成功（原实现缺分支会 409）
    preview = client.post(f"{API}/admin/task-recovery/preview", headers=headers, json={
        "task_type": "judge_assignment", "task_id": infra_sys_err, "action": "requeue",
    })
    assert preview.status_code == 200 and preview.json()["allowed"] is True
    requeued = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "judge_assignment",
        "task_id": infra_sys_err,
        "action": "requeue",
        "reason": "修复基础设施后重排系统错误提交",
        "idempotency_key": "ja-syserr-requeue",
    })
    assert requeued.status_code == 200, requeued.text
    with db_session_factory() as db:
        sub = db.get(Submission, infra_sys_err)
        assert sub.grading_status == "queued"
        assert sub.status == "queued"
        assert sub.last_error is None


def test_environment_build_and_exam_retry_state_consistency(
    client, db_session_factory, test_settings,
):
    admin, headers = _login_admin(client, db_session_factory, "tr_env_admin")
    old = (utc_now() - timedelta(hours=1)).replace(tzinfo=None)

    with db_session_factory() as db:
        profile = EnvironmentProfile(slug="tr-test-env", display_name="测试环境", status="active")
        db.add(profile)
        db.flush()
        failed_ver = EnvironmentVersion(
            profile_id=profile.id, version_number=1, status="building",
            base_image_ref="python:3.12-slim", python_version="3.12",
            minimum_memory_mb=256, manifest_sha256="e" * 64,
        )
        avail_ver = EnvironmentVersion(
            profile_id=profile.id, version_number=2, status="available",
            base_image_ref="python:3.12-slim", image_digest="sha256:" + "9" * 64,
            python_version="3.12", minimum_memory_mb=256, manifest_sha256="f" * 64,
        )
        db.add_all([failed_ver, avail_ver])
        db.flush()
        building_job = EnvironmentBuildJob(
            environment_version_id=failed_ver.id, status="building", build_mode="v2",
            phase="building", attempt_number=1, worker_id="w1", lease_token="env-tok-1",
            lease_until=old, started_at=old, created_by_id=admin.id,
        )
        superseded_job = EnvironmentBuildJob(
            environment_version_id=avail_ver.id, status="failed", build_mode="v2",
            phase="done", attempt_number=1, error_code="OLD_FAIL", created_by_id=admin.id,
        )
        db.add_all([building_job, superseded_job])
        db.flush()
        db.add(EnvironmentDraft(
            profile_id=profile.id, candidate_version_id=failed_ver.id,
            active_build_job_id=building_job.id, state="building",
        ))
        db.commit()
        building_job_id = building_job.id
        superseded_job_id = superseded_job.id
        failed_ver_id = failed_ver.id
        profile_id = profile.id

    listed = client.get(f"{API}/admin/task-recovery/tasks?task_type=environment_build", headers=headers)
    assert listed.status_code == 200, listed.text
    ids = {item["task_id"] for item in listed.json()["items"]}
    assert building_job_id in ids
    # 已构建成功的可用版本对应的旧失败任务不再被当成待恢复任务重排
    assert superseded_job_id not in ids

    frozen = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "environment_build",
        "task_id": building_job_id,
        "action": "freeze",
        "reason": "镜像构建中断冻结转人工检查",
        "idempotency_key": "env-freeze-1",
    })
    assert frozen.status_code == 200, frozen.text
    with db_session_factory() as db:
        job = db.get(EnvironmentBuildJob, building_job_id)
        assert job.status == "failed" and job.error_code == "MANUAL_FREEZE"
        assert db.get(EnvironmentVersion, failed_ver_id).status == "failed"
        draft = db.get(EnvironmentDraft, profile_id)
        assert draft.state == "failed" and draft.active_build_job_id is None

    # 冻结后的构建任务不再重复出现在异常列表中
    after = client.get(f"{API}/admin/task-recovery/tasks?task_type=environment_build", headers=headers)
    assert after.status_code == 200
    assert building_job_id not in {item["task_id"] for item in after.json()["items"]}

    # judge_exam 从 system_error 重排时同步清空 system_error 字段
    chain = make_exam_chain(db_session_factory, student_username="tr_exam_stu")
    with db_session_factory() as db:
        sub = db.get(ExamSubmission, chain["submission_id"])
        sub.status = "grading"
        ans = db.get(ExamAnswer, chain["answer_id"])
        ans.grading_status = "system_error"
        ans.system_error = "旧系统错误"
        ans.last_error = "旧错误"
        ans.attempt_count = 1
        db.commit()
    exam_req = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "judge_exam",
        "task_id": chain["answer_id"],
        "action": "requeue",
        "reason": "恢复考试判题",
        "idempotency_key": "exam-syserr-req-1",
    })
    assert exam_req.status_code == 200, exam_req.text
    with db_session_factory() as db:
        ans = db.get(ExamAnswer, chain["answer_id"])
        assert ans.grading_status == "queued"
        assert ans.system_error is None
        assert ans.last_error is None


def test_v2_environment_build_terminal_requeue_guidance_and_invalidated_states(
    client, db_session_factory, test_settings,
):
    admin, headers = _login_admin(client, db_session_factory, "tr_env_v2_admin")
    old = (utc_now() - timedelta(hours=1)).replace(tzinfo=None)
    base_spec = {"schema_version": 1, "python_packages": [], "system_packages": []}
    edited_spec = {
        "schema_version": 1,
        "python_packages": [{"name": "numpy", "version": "1.26.4", "import_names": ["numpy"]}],
        "system_packages": [],
    }

    with db_session_factory() as db:
        # 1) 当前有效失败的 V2 候选版本：不可原地 requeue，必须引导去环境编辑器重试
        p_cur = EnvironmentProfile(slug="tr-v2-cur", display_name="V2当前失败", status="active")
        # 2) 已归档环境（含终态失败与过期 building 两种任务）
        p_arch = EnvironmentProfile(slug="tr-v2-arch", display_name="V2已归档", status="inactive")
        # 3) 草稿已弃用（无 EnvironmentDraft）的失败 V2 任务
        p_aban = EnvironmentProfile(slug="tr-v2-aban", display_name="V2已弃用", status="active")
        # 4) 草稿已编辑（清空 candidate / 规格漂移）的失败 V2 任务
        p_edit = EnvironmentProfile(slug="tr-v2-edit", display_name="V2已编辑", status="active")
        # 5) 仍在途的有效 V2 候选（租约过期可安全恢复，不破坏 draft.active_build_job_id）
        p_cand = EnvironmentProfile(slug="tr-v2-cand", display_name="V2有效候选", status="active")
        # 6) 草稿已切到更新构建任务的孤儿过期 building 任务（禁止 requeue，冻结不得误伤新草稿）
        p_orph = EnvironmentProfile(slug="tr-v2-orph", display_name="V2孤儿在途", status="active")
        # 7) 既有有效的 legacy 失败构建（非归档应保留 requeue）与已归档 legacy 失败构建（应拦截）
        p_leg = EnvironmentProfile(slug="tr-leg-ok", display_name="Legacy有效", status="active")
        p_leg_arch = EnvironmentProfile(slug="tr-leg-arch", display_name="Legacy已归档", status="inactive")
        db.add_all([p_cur, p_arch, p_aban, p_edit, p_cand, p_orph, p_leg, p_leg_arch])
        db.flush()

        def _ver(profile_id, num, status, mode="v2", spec=None, sha="1"):
            v = EnvironmentVersion(
                profile_id=profile_id, version_number=num, status=status, build_mode=mode,
                base_image_ref="python:3.12-slim", python_version="3.12",
                minimum_memory_mb=256, requested_spec=spec or base_spec,
                manifest_sha256=sha * 64,
            )
            db.add(v)
            db.flush()
            return v

        v_cur = _ver(p_cur.id, 1, "failed", "v2", sha="a")
        v_arch_fail = _ver(p_arch.id, 1, "failed", "v2", sha="b")
        v_arch_bld = _ver(p_arch.id, 2, "building", "v2", sha="c")
        v_aban = _ver(p_aban.id, 1, "failed", "v2", sha="d")
        v_edit = _ver(p_edit.id, 1, "failed", "v2", sha="e")
        v_cand = _ver(p_cand.id, 1, "building", "v2", sha="f")
        v_orph_old = _ver(p_orph.id, 1, "building", "v2", sha="2")
        v_orph_new = _ver(p_orph.id, 2, "building", "v2", sha="3")
        v_leg = _ver(p_leg.id, 1, "failed", "legacy", sha="4")
        v_leg_arch = _ver(p_leg_arch.id, 1, "failed", "legacy", sha="5")

        j_cur = EnvironmentBuildJob(
            environment_version_id=v_cur.id, status="failed", build_mode="v2",
            phase="done", attempt_number=1, error_code="BUILD_FAILED",
            error_detail={"phase": "building"}, finished_at=old, created_by_id=admin.id,
        )
        j_arch_fail = EnvironmentBuildJob(
            environment_version_id=v_arch_fail.id, status="failed", build_mode="v2",
            phase="done", attempt_number=1, error_code="BUILD_FAILED",
            finished_at=old, created_by_id=admin.id,
        )
        j_arch_bld = EnvironmentBuildJob(
            environment_version_id=v_arch_bld.id, status="building", build_mode="v2",
            phase="building", attempt_number=1, worker_id="w1", lease_token="tok-arch",
            lease_until=old, started_at=old, created_by_id=admin.id,
        )
        j_aban = EnvironmentBuildJob(
            environment_version_id=v_aban.id, status="timed_out", build_mode="v2",
            phase="done", attempt_number=1, error_code="BUILD_TIMEOUT",
            finished_at=old, created_by_id=admin.id,
        )
        j_edit = EnvironmentBuildJob(
            environment_version_id=v_edit.id, status="failed", build_mode="v2",
            phase="done", attempt_number=1, error_code="BUILD_FAILED",
            finished_at=old, created_by_id=admin.id,
        )
        j_cand = EnvironmentBuildJob(
            environment_version_id=v_cand.id, status="building", build_mode="v2",
            phase="building", attempt_number=1, worker_id="w1", lease_token="tok-cand",
            lease_until=old, started_at=old, created_by_id=admin.id,
        )
        j_orph_old = EnvironmentBuildJob(
            environment_version_id=v_orph_old.id, status="building", build_mode="v2",
            phase="building", attempt_number=1, worker_id="w1", lease_token="tok-orph",
            lease_until=old, started_at=old, created_by_id=admin.id,
        )
        j_orph_new = EnvironmentBuildJob(
            environment_version_id=v_orph_new.id, status="building", build_mode="v2",
            phase="building", attempt_number=1, worker_id="w2", lease_token="tok-new",
            lease_until=(utc_now() + timedelta(minutes=10)).replace(tzinfo=None),
            started_at=utc_now().replace(tzinfo=None), created_by_id=admin.id,
        )
        j_leg = EnvironmentBuildJob(
            environment_version_id=v_leg.id, status="failed", build_mode="legacy",
            phase="done", attempt_number=1, error_code="BUILD_FAILED",
            finished_at=old, created_by_id=admin.id,
        )
        j_leg_arch = EnvironmentBuildJob(
            environment_version_id=v_leg_arch.id, status="failed", build_mode="legacy",
            phase="done", attempt_number=1, error_code="BUILD_FAILED",
            finished_at=old, created_by_id=admin.id,
        )
        db.add_all([
            j_cur, j_arch_fail, j_arch_bld, j_aban, j_edit,
            j_cand, j_orph_old, j_orph_new, j_leg, j_leg_arch,
        ])
        db.flush()

        db.add_all([
            EnvironmentDraft(
                profile_id=p_cur.id, candidate_version_id=v_cur.id,
                active_build_job_id=None, state="failed", requested_spec=base_spec,
            ),
            EnvironmentDraft(
                profile_id=p_arch.id, candidate_version_id=v_arch_bld.id,
                active_build_job_id=j_arch_bld.id, state="building", requested_spec=base_spec,
            ),
            EnvironmentDraft(
                profile_id=p_edit.id, candidate_version_id=None,
                active_build_job_id=None, state="editing", requested_spec=edited_spec,
            ),
            EnvironmentDraft(
                profile_id=p_cand.id, candidate_version_id=v_cand.id,
                active_build_job_id=j_cand.id, state="building", requested_spec=base_spec,
            ),
            EnvironmentDraft(
                profile_id=p_orph.id, candidate_version_id=v_orph_new.id,
                active_build_job_id=j_orph_new.id, state="building", requested_spec=base_spec,
            ),
        ])
        db.commit()

        ids = {
            "cur": j_cur.id, "cur_ver": v_cur.id, "cur_prof": p_cur.id,
            "arch_fail": j_arch_fail.id, "arch_bld": j_arch_bld.id,
            "aban": j_aban.id, "edit": j_edit.id,
            "cand": j_cand.id, "cand_ver": v_cand.id, "cand_prof": p_cand.id,
            "orph_old": j_orph_old.id, "orph_new": j_orph_new.id, "orph_prof": p_orph.id,
            "leg": j_leg.id, "leg_ver": v_leg.id, "leg_arch": j_leg_arch.id,
        }

    listed = client.get(f"{API}/admin/task-recovery/tasks?task_type=environment_build", headers=headers)
    assert listed.status_code == 200, listed.text
    by_id = {item["task_id"]: item for item in listed.json()["items"]}

    # 已失效的终态失败任务（归档/弃用/已编辑/归档 legacy）不得出现在恢复列表
    for stale_key in ("arch_fail", "aban", "edit", "leg_arch"):
        assert ids[stale_key] not in by_id
        res = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
            "task_type": "environment_build",
            "task_id": ids[stale_key],
            "action": "requeue",
            "reason": "尝试复活已失效构建",
            "idempotency_key": f"env-stale-{stale_key}",
        })
        assert res.status_code == 409, res.text

    # 当前失败 V2 候选：展示在列表中用于转复核/冻结，禁止原地 requeue 并明确引导至环境编辑器
    cur_item = by_id[ids["cur"]]
    assert cur_item["category"] == "interrupted"
    assert "requeue" not in cur_item["allowed_actions"]
    assert set(cur_item["allowed_actions"]) == {"to_review", "freeze"}
    assert "环境编辑器" in cur_item["reason"]

    cur_prev = client.post(f"{API}/admin/task-recovery/preview", headers=headers, json={
        "task_type": "environment_build", "task_id": ids["cur"], "action": "requeue",
    })
    assert cur_prev.status_code == 409, cur_prev.text
    assert "环境编辑器" in cur_prev.json()["detail"]["message"]

    cur_exec = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "environment_build",
        "task_id": ids["cur"],
        "action": "requeue",
        "reason": "尝试原地重排终态 V2 构建",
        "idempotency_key": "env-v2-term-requeue",
    })
    assert cur_exec.status_code == 409, cur_exec.text
    assert "环境编辑器" in cur_exec.json()["detail"]["message"]
    with db_session_factory() as db:
        assert db.get(EnvironmentBuildJob, ids["cur"]).status == "failed"
        assert db.get(EnvironmentVersion, ids["cur_ver"]).status == "failed"
        draft = db.get(EnvironmentDraft, ids["cur_prof"])
        assert draft.state == "failed" and draft.active_build_job_id is None

    # 失效的在途 building（已归档 / 草稿已切到新任务）：禁止 requeue，允许冻结且不得误伤新草稿
    for orphan_key in ("arch_bld", "orph_old"):
        assert orphan_key and ids[orphan_key] in by_id
        assert "requeue" not in by_id[ids[orphan_key]]["allowed_actions"]
        blk = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
            "task_type": "environment_build",
            "task_id": ids[orphan_key],
            "action": "requeue",
            "reason": "尝试重排已失效在途构建",
            "idempotency_key": f"env-orph-req-{orphan_key}",
        })
        assert blk.status_code == 409, blk.text

    frz_orph = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "environment_build",
        "task_id": ids["orph_old"],
        "action": "freeze",
        "reason": "清理旧孤儿在途任务",
        "idempotency_key": "env-orph-freeze",
    })
    assert frz_orph.status_code == 200, frz_orph.text
    with db_session_factory() as db:
        assert db.get(EnvironmentBuildJob, ids["orph_old"]).error_code == "MANUAL_FREEZE"
        # 新草稿仍正常指向新的在途构建任务
        draft = db.get(EnvironmentDraft, ids["orph_prof"])
        assert draft.state == "building" and draft.active_build_job_id == ids["orph_new"]

    # 有效的在途 V2 候选（租约过期且草稿仍绑定该 job）：保留 requeue 且维持草稿绑定
    assert "requeue" in by_id[ids["cand"]]["allowed_actions"]
    cand_req = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "environment_build",
        "task_id": ids["cand"],
        "action": "requeue",
        "reason": "恢复租约过期的有效 V2 候选构建",
        "idempotency_key": "env-v2-cand-requeue",
    })
    assert cand_req.status_code == 200, cand_req.text
    with db_session_factory() as db:
        job = db.get(EnvironmentBuildJob, ids["cand"])
        assert job.status == "queued" and job.phase == "queued" and job.attempt_number == 2
        assert db.get(EnvironmentVersion, ids["cand_ver"]).status == "queued"
        draft = db.get(EnvironmentDraft, ids["cand_prof"])
        assert draft.state == "building" and draft.active_build_job_id == ids["cand"]

    # 有效的 legacy 失败构建（活跃环境、无更新尝试）：保留既有 requeue
    assert "requeue" in by_id[ids["leg"]]["allowed_actions"]
    leg_req = client.post(f"{API}/admin/task-recovery/execute", headers=headers, json={
        "task_type": "environment_build",
        "task_id": ids["leg"],
        "action": "requeue",
        "reason": "恢复有效的 legacy 失败构建",
        "idempotency_key": "env-leg-requeue",
    })
    assert leg_req.status_code == 200, leg_req.text
    with db_session_factory() as db:
        assert db.get(EnvironmentBuildJob, ids["leg"]).status == "queued"
        assert db.get(EnvironmentVersion, ids["leg_ver"]).status == "queued"
