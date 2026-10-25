"""AI 队列恢复：真实数据库会话下的提交顺序与幂等恢复。

这些用例不再使用 MagicMock 会话：恢复函数必须先把状态写入数据库，再推送
Redis。RecordingRedis 在 rpush 发生的瞬间用独立会话读取 CodeGrade，因此
如果提交顺序被改反，测试会直接看到旧状态而失败。
"""
import json
from datetime import datetime, timedelta, timezone

from app.models import CodeGrade
from app.services.ai_grading_queue import (
    STALE_RUNNING_SECONDS, enqueue_ai_grade, recover_stale_ai_grades,
)
from conftest import make_code_grade

NOW = datetime.now(timezone.utc)


class RecordingRedis:
    def __init__(self, inner, db_session_factory):
        self.inner = inner
        self.db_session_factory = db_session_factory
        self.pushed = []

    def rpush(self, key, value):
        message = json.loads(value)
        with self.db_session_factory() as db:
            grade = db.get(CodeGrade, message["id"])
            self.pushed.append({
                "key": key,
                "message": message,
                "status_at_push": grade.status,
                "claim_token_at_push": grade.claim_token,
            })
        return self.inner.rpush(key, value)


class FailingRedis:
    def __init__(self):
        self.calls = 0

    def rpush(self, key, value):
        self.calls += 1
        raise ConnectionError("Redis 不可用")


def make_grade(db_session_factory, **kwargs):
    return make_code_grade(
        db_session_factory,
        mode="active",
        status=kwargs.pop("status", "pending"),
        **kwargs,
    )


def read_grade(db_session_factory, grade_id):
    with db_session_factory() as db:
        return db.get(CodeGrade, grade_id)


def messages(redis_client):
    keys = redis_client.keys("*")
    if not keys:
        return []
    assert len(keys) == 1, keys
    return [json.loads(item) for item in redis_client.lrange(keys[0], 0, -1)]


def test_running_recovery_commits_before_rpush(db_session_factory, redis_client):
    grade_id = make_grade(
        db_session_factory,
        status="running",
        started_at=NOW - timedelta(seconds=STALE_RUNNING_SECONDS + 60),
        attempt_count=2,
    )
    recorder = RecordingRedis(redis_client, db_session_factory)

    with db_session_factory() as db:
        recovered = recover_stale_ai_grades(db, recorder)

    assert recovered == {"running": 1, "queued": 0, "pending": 0}
    assert len(recorder.pushed) == 1
    pushed = recorder.pushed[0]
    assert pushed["message"] == {"type": "ai_grade", "id": grade_id, "attempt": 2}
    # 推送瞬间另一个连接必须已经能读到 queued，且认领代次已释放。
    assert pushed["status_at_push"] == "queued"
    assert pushed["claim_token_at_push"] is None

    grade = read_grade(db_session_factory, grade_id)
    assert grade.status == "queued"
    assert grade.last_error == "Worker 超时未响应"
    assert grade.attempt_count == 2


def test_pending_recovery_commits_before_rpush(db_session_factory, redis_client):
    grade_id = make_grade(
        db_session_factory,
        status="pending",
        created_at=NOW - timedelta(minutes=5),
        attempt_count=1,
    )
    recorder = RecordingRedis(redis_client, db_session_factory)

    with db_session_factory() as db:
        recovered = recover_stale_ai_grades(db, recorder)

    assert recovered == {"running": 0, "queued": 0, "pending": 1}
    assert len(recorder.pushed) == 1
    assert recorder.pushed[0]["status_at_push"] == "queued"
    assert recorder.pushed[0]["message"] == {"type": "ai_grade", "id": grade_id, "attempt": 1}

    grade = read_grade(db_session_factory, grade_id)
    assert grade.status == "queued"
    assert grade.queued_at is not None


def test_queued_recovery_repushes_after_redis_failure(db_session_factory, redis_client):
    grade_id = make_grade(
        db_session_factory,
        status="queued",
        queued_at=NOW - timedelta(minutes=10),
        attempt_count=1,
    )
    failing = FailingRedis()
    with db_session_factory() as db:
        recovered = recover_stale_ai_grades(db, failing)
    assert recovered == {"running": 0, "queued": 1, "pending": 0}
    assert failing.calls == 1
    # Redis 失败不影响数据库状态：记录仍为 queued，等待下一轮恢复。
    grade = read_grade(db_session_factory, grade_id)
    assert grade.status == "queued"
    assert messages(redis_client) == []

    # 模拟下一次扫描：queued_at 再次超时后成功重推，消息只出现一次。
    with db_session_factory() as db:
        grade = db.get(CodeGrade, grade_id)
        grade.queued_at = NOW - timedelta(minutes=10)
        db.commit()
    recorder = RecordingRedis(redis_client, db_session_factory)
    with db_session_factory() as db:
        recovered = recover_stale_ai_grades(db, recorder)
    assert recovered["queued"] == 1
    assert messages(redis_client) == [
        {"type": "ai_grade", "id": grade_id, "attempt": 1}
    ]


def test_enqueue_redis_failure_leaves_queued(db_session_factory, redis_client):
    grade_id = make_grade(db_session_factory, status="pending", created_at=NOW)
    failing = FailingRedis()

    with db_session_factory() as db:
        assert enqueue_ai_grade(db, failing, grade_id) is True

    assert failing.calls == 1
    grade = read_grade(db_session_factory, grade_id)
    assert grade.status == "queued"
    assert grade.queued_at is not None
    assert messages(redis_client) == []


def test_enqueue_message_contains_type_and_id(db_session_factory, redis_client):
    grade_id = make_grade(db_session_factory, status="pending", created_at=NOW)
    recorder = RecordingRedis(redis_client, db_session_factory)

    with db_session_factory() as db:
        assert enqueue_ai_grade(db, recorder, grade_id) is True

    assert messages(redis_client) == [
        {"type": "ai_grade", "id": grade_id, "attempt": 0}
    ]


def test_enqueue_is_idempotent_for_non_pending_grade(db_session_factory, redis_client):
    grade_id = make_grade(db_session_factory, status="running", started_at=NOW)
    recorder = RecordingRedis(redis_client, db_session_factory)

    with db_session_factory() as db:
        assert enqueue_ai_grade(db, recorder, grade_id) is False

    assert recorder.pushed == []
    assert read_grade(db_session_factory, grade_id).status == "running"
