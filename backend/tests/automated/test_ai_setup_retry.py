"""教师重复点击和生成进度并发时，不能撤销另一会话已经提交的结果。"""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.models import AiGradingSetupJob
from app.services import ai_grading_setup_service as setup
from test_ai_setup_jobs import API, _create_job, _headers, _job, _patch_ai, _run_job, world  # noqa: F401


def test_repeated_retry_publishes_one_wakeup(
    client, db_session_factory, test_settings, redis_client, world, monkeypatch,  # noqa: F811
):
    _patch_ai(monkeypatch, fail_groups=True)
    headers = _headers(client)
    job_id = _create_job(client, headers, world)["id"]
    _run_job(db_session_factory, test_settings, redis_client, job_id)
    queue = setup._setup_queue_name()
    before = redis_client.llen(queue)
    with db_session_factory() as slow:
        stale = slow.get(AiGradingSetupJob, job_id)
        assert stale.stage == "failed"
        accepted = client.post(f"{API}/setup-jobs/{job_id}/retry", headers=headers)
        assert accepted.status_code == 202
        assert setup.retry_setup_job(slow, redis_client, stale).stage == "queued"
    assert redis_client.llen(queue) == before + 1


def test_retry_cannot_replace_ready_draft(
    client, db_session_factory, test_settings, redis_client, world, monkeypatch,  # noqa: F811
):
    _patch_ai(monkeypatch)
    headers = _headers(client)
    job_id = _create_job(client, headers, world)["id"]
    _run_job(db_session_factory, test_settings, redis_client, job_id)
    ready = _job(db_session_factory, job_id)
    assert ready.stage == "draft_ready"
    response = client.post(f"{API}/setup-jobs/{job_id}/retry", headers=headers)
    assert response.status_code == 409
    stored = _job(db_session_factory, job_id)
    assert stored.stage == "draft_ready"
    assert stored.draft_rubric_id == ready.draft_rubric_id
    assert stored.draft_revision == ready.draft_revision


@pytest.mark.parametrize("worker_fails_again", [False, True])
def test_delayed_retry_cannot_overwrite_a_new_attempt(
    client, db_session_factory, test_settings, redis_client, world, monkeypatch, worker_fails_again,  # noqa: F811
):
    _patch_ai(monkeypatch, fail_groups=True)
    headers = _headers(client)
    job_id = _create_job(client, headers, world)["id"]
    _run_job(db_session_factory, test_settings, redis_client, job_id)
    with db_session_factory() as slow:
        stale = slow.get(AiGradingSetupJob, job_id)
        assert stale.stage == "failed"
        accepted = client.post(f"{API}/setup-jobs/{job_id}/retry", headers=headers)
        assert accepted.status_code == 202
        with db_session_factory() as worker:
            token = setup.claim_setup_job(worker, job_id)
            assert token
            assert setup._update_job(worker, job_id, token, stage="generating_test_groups")
            if worker_fails_again:
                setup._fail_job(worker, job_id, token, stage="generating_test_groups",
                                code="SETUP_JOB_FAILED", message="second attempt")
        with pytest.raises(setup.SetupJobError):
            setup.retry_setup_job(slow, redis_client, stale)
    current = _job(db_session_factory, job_id)
    if worker_fails_again:
        assert current.stage == "failed"
        assert current.error_message == "second attempt"
    else:
        assert current.stage == "generating_test_groups"
        assert current.lease_token == token


@pytest.mark.parametrize("renewed", [False, True])
def test_late_expiry_check_rechecks_the_current_lease(
    client, db_session_factory, world, renewed,  # noqa: F811
):
    job_id = _create_job(client, _headers(client), world)["id"]
    with db_session_factory.begin() as db:
        job = db.get(AiGradingSetupJob, job_id)
        job.stage = "generating_rubric"
        job.lease_token = "worker"
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=10)
    with db_session_factory() as slow:
        stale = slow.get(AiGradingSetupJob, job_id)
        if renewed:
            with db_session_factory() as worker:
                assert setup._update_job(worker, job_id, "worker", progress=35)
        result = setup.expire_stale_job(slow, stale)
        if renewed:
            assert result.stage == "generating_rubric"
            assert result.progress == 35
            assert result.lease_token == "worker"
        else:
            assert result.stage == "failed"
            assert result.error_code == "SETUP_JOB_INTERRUPTED"
            assert result.finished_at is not None
            assert result.lease_token is None


@pytest.mark.parametrize("stage", ["generating_rubric", "generating_test_groups"])
def test_late_wakeup_does_not_restart_an_interrupted_ai_call(
    client, db_session_factory, test_settings, redis_client, world, monkeypatch, stage,  # noqa: F811
):
    _patch_ai(monkeypatch)
    headers = _headers(client)
    job_id = _create_job(client, headers, world)["id"]
    # A slow queue can contain another wake for the same job before its first claim.
    with db_session_factory.begin() as db:
        db.get(AiGradingSetupJob, job_id).wake_published_at = (
            datetime.now(timezone.utc) - timedelta(minutes=2)
        )
    with db_session_factory() as db:
        assert setup.recover_durable_setup_work(db, redis_client)["setup_jobs"] == 1
    queue = setup._setup_queue_name()
    initial = redis_client.lpop(queue)
    assert initial is not None

    class WorkerStopped(BaseException):
        """模拟进程在模型调用期间中断，不经过服务端业务异常处理。"""

    owner, method = ((setup.rubric_service, "generate_rubric") if stage == "generating_rubric"
                     else (setup, "generate_test_groups"))
    with patch.object(owner, method, side_effect=WorkerStopped), pytest.raises(WorkerStopped):
        _run_job(db_session_factory, test_settings, redis_client, job_id)
    with db_session_factory.begin() as db:
        job = db.get(AiGradingSetupJob, job_id)
        assert job.stage == stage
        draft_id = job.draft_rubric_id
        assert (draft_id is not None) == (stage == "generating_test_groups")
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)

    assert redis_client.lpop(queue) == initial
    with patch.object(owner, method, wraps=getattr(owner, method)) as generate:
        _run_job(db_session_factory, test_settings, redis_client, job_id)
        generate.assert_not_called()
    with db_session_factory() as db:
        assert setup.recover_durable_setup_work(db, redis_client)["expired_setup_jobs"] == 1
    interrupted = _job(db_session_factory, job_id)
    assert interrupted.stage == "failed" and interrupted.failed_stage == stage
    assert interrupted.error_code == "SETUP_JOB_INTERRUPTED"
    assert interrupted.attempts == 1 and interrupted.draft_rubric_id == draft_id

    assert client.post(f"{API}/setup-jobs/{job_id}/retry", headers=headers).status_code == 202
    _run_job(db_session_factory, test_settings, redis_client, job_id)
    resumed = _job(db_session_factory, job_id)
    assert resumed.stage == "draft_ready" and resumed.attempts == 2
    if draft_id is not None:
        assert resumed.draft_rubric_id == draft_id


def test_unstarted_claim_can_still_be_recovered(
    client, db_session_factory, test_settings, redis_client, world, monkeypatch,  # noqa: F811
):
    _patch_ai(monkeypatch)
    job_id = _create_job(client, _headers(client), world)["id"]
    with db_session_factory() as worker:
        assert setup.claim_setup_job(worker, job_id)
    with db_session_factory.begin() as db:
        job = db.get(AiGradingSetupJob, job_id)
        assert job.stage == "queued"
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    _run_job(db_session_factory, test_settings, redis_client, job_id)
    ready = _job(db_session_factory, job_id)
    assert ready.stage == "draft_ready" and ready.attempts == 2


def test_late_model_response_leaves_no_orphan_rubric(
    client, db_session_factory, test_settings, redis_client, world, monkeypatch,  # noqa: F811
):
    _patch_ai(monkeypatch)
    headers = _headers(client)
    job_id = _create_job(client, headers, world)["id"]
    rubrics = f"{API}/questions/assignment/{world.question_id}/rubrics"
    original = setup.DeepSeekClient.chat_json

    def slow_response(*args, **kwargs):
        # Recovery finishes in another transaction while the model call is still pending.
        with db_session_factory.begin() as db:
            job = db.get(AiGradingSetupJob, job_id)
            assert job.stage == "generating_rubric"
            job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        with db_session_factory() as scanner:
            assert setup.recover_durable_setup_work(scanner, redis_client)["expired_setup_jobs"] == 1
        return original(*args, **kwargs)

    with patch.object(setup.DeepSeekClient, "chat_json", slow_response):
        _run_job(db_session_factory, test_settings, redis_client, job_id)
    failed = _job(db_session_factory, job_id)
    assert failed.error_code == "SETUP_JOB_INTERRUPTED" and failed.draft_rubric_id is None
    assert client.get(rubrics, headers=headers).json()["items"] == []

    assert client.post(f"{API}/setup-jobs/{job_id}/retry", headers=headers).status_code == 202
    _run_job(db_session_factory, test_settings, redis_client, job_id)
    ready = _job(db_session_factory, job_id)
    assert ready.stage == "draft_ready"
    item, = client.get(rubrics, headers=headers).json()["items"]
    assert item["status"] == "draft" and item["id"] == ready.draft_rubric_id
    assert item["version"] == 1
