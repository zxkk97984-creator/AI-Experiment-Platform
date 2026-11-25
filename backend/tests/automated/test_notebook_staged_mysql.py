"""分关学习 MySQL 并发验收（A05 / A09 / A14 / A16，规格 §9.1/§9.2）。

沿用 ``backend/tests/automated/test_lab_mysql_concurrency.py`` 的隔离库约定：

- 仅在显式设置 ``DAI_TEST_LAB_LOCK_MYSQL_URL`` 时运行；未设置 → skip。
- URL 必须是 MySQL 且库名恰为专用空库 ``dai_lab_lock_verify``；否则 pytest.fail，
  绝不复用应用数据库。
- 每个用例结束 drop_all，保留既有并发测试组可重复运行。

覆盖：

- A05：多标签页同时保存 → 一个操作取得资格，另一方收到明确版本/操作冲突。
- A14：执行期间跨标签页修改作答 → 操作锁冲突（``NOTEBOOK_OPERATION_ACTIVE``）。
- A16：Worker 租约丢失 → 旧 Worker 的迟到结果受租约栅栏约束（``LeaseLost``）。
- A09：旧检查在新修改后返回 → 历史可查，当前关卡状态不被旧结果覆盖
  （MySQL 侧重迟到写回；API 侧同名用例在 test_notebook_staged_acceptance.py）。
"""
from __future__ import annotations

import copy
import importlib
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import fakeredis
import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.engine import make_url

from app.database import Base, create_engine_from_url, sessionmaker_for_engine
from app.dependencies import get_db, get_redis_client, get_settings
from app.main import create_app
from app.models import (EnvironmentProfile, EnvironmentVersion, ExperimentRecord,
                        NotebookTemplateVersion, User)
from app.models.lab import LabAssessment, LabRecord, LabRun
from conftest import SynchronousASGIClient
from lab_test_support import headers, make_case, record

pytestmark = pytest.mark.no_auto_env_seed

SCHEMA = "dai_lab_lock_verify"
PROGRESSION_ROUTE = ("GET", "/api/v1/labs/records/{ident}/progression")
ATTEMPTS_ROUTE = ("GET", "/api/v1/labs/records/{ident}/stages/{stage_id}/attempts")


# ═══════════════════════════════════════════════════════════════
# 隔离 MySQL 环境 + 真实 API 客户端
# ═══════════════════════════════════════════════════════════════


@pytest.fixture()
def mysql_env(test_settings):
    raw = os.environ.get("DAI_TEST_LAB_LOCK_MYSQL_URL")
    if not raw:
        pytest.skip("Requires dedicated empty dai_lab_lock_verify MySQL schema "
                    "(DAI_TEST_LAB_LOCK_MYSQL_URL)")
    url = make_url(raw)
    if url.get_backend_name() != "mysql" or url.database != SCHEMA:
        pytest.fail("Refusing staged concurrency tests outside reserved disposable schema")
    engine = create_engine_from_url(raw).execution_options(
        isolation_level="REPEATABLE READ")
    if inspect(engine).get_table_names():
        engine.dispose()
        pytest.fail("Refusing to modify nonempty concurrency verification schema")
    Base.metadata.create_all(engine)
    factory = sessionmaker_for_engine(engine)
    with factory() as db:
        profile = EnvironmentProfile(slug="basic", display_name="Python 基础",
                                     status="active")
        db.add(profile)
        db.flush()
        db.add(EnvironmentVersion(
            profile_id=profile.id, version_number=1, status="available",
            base_image_ref="python:3.12-slim@sha256:" + "0" * 64,
            image_digest="sha256:" + "1" * 64, python_version="3.12",
            minimum_memory_mb=256, manifest_sha256="c" * 64))
        db.commit()
    settings = test_settings.model_copy(update={"database_url": raw})
    try:
        yield SimpleNamespace(engine=engine, factory=factory, settings=settings,
                              url=raw, redis=fakeredis.FakeRedis(decode_responses=True))
    finally:
        with engine.begin() as connection:
            connection.execute(text("UPDATE notebook_templates SET current_version_id = NULL"))
            connection.execute(text("UPDATE environment_profiles SET current_version_id = NULL"))
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture()
def mysql_api(mysql_env):
    settings = mysql_env.settings
    os.environ["DAI_SECRET_KEY"] = settings.secret_key
    app = create_app(settings)

    def override_db():
        db = mysql_env.factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_redis_client] = lambda: mysql_env.redis
    app.dependency_overrides[get_settings] = lambda: settings
    client = SynchronousASGIClient(app)
    try:
        yield SimpleNamespace(client=client, app=app)
    finally:
        client.close()


def _new_client(mysql_env, app):
    return SynchronousASGIClient(app)


def _normalize_route(path: str) -> str:
    import re

    return re.sub(r"\{[^}]+\}", "{}", path)


_OPENAPI_CACHE: dict[int, dict] = {}


def _openapi_paths(app) -> dict:
    """FastAPI 0.142 的 include_router 是延迟包装（_IncludedRouter），
    直查 app.routes 拿不到真实路径；统一用 openapi 路径表做能力探测。"""
    cached = _OPENAPI_CACHE.get(id(app))
    if cached is None:
        cached = app.openapi().get("paths", {})
        _OPENAPI_CACHE[id(app)] = cached
    return cached


def _registered(app, method: str, path: str) -> bool:
    normalized = _normalize_route(path)
    for registered_path, operations in _openapi_paths(app).items():
        if (_normalize_route(registered_path) == normalized
                and method.lower() in operations):
            return True
    return False


def _require_routes(app, *, scenario: str, routes) -> None:
    for method, path in routes:
        if not _registered(app, method, path):
            pytest.skip(f"{scenario} 待实施：未注册目标端点 {method.upper()} {path}")


# ═══════════════════════════════════════════════════════════════
# 分关上下文（真实模板版本 / 评测版本 / 选课 / 记录）
# ═══════════════════════════════════════════════════════════════

MYSQL_CELLS = [
    {"id": "code", "type": "code", "student_editable": True, "source": "n_rows = 150"},
    {"id": "code2", "type": "code", "student_editable": True, "source": "shape = [150, 2]"},
    {"id": "code3", "type": "code", "student_editable": True, "source": "ari = 0.62"},
    {"id": "report", "type": "markdown", "student_editable": True,
     "source": "回答问题：从图中可得到什么信息？"},
]

MYSQL_STAGES = [
    {"id": "stage-1", "title": "数据读取与探索", "required": True,
     "cell_ids": ["code", "report"], "check_ids": ["check-1"],
     "report_cell_ids": ["report"]},
    {"id": "stage-2", "title": "PCA 降维", "required": True,
     "cell_ids": ["code2"], "check_ids": ["check-2"]},
    {"id": "stage-3", "title": "降维后聚类", "required": True,
     "cell_ids": ["code3"], "check_ids": ["check-3"]},
]

MYSQL_CHECKS = [
    {"id": "check-1", "stage_id": "stage-1", "cell_id": "code",
     "kind": "numeric_range", "variable": "n_rows", "minimum": 150, "maximum": 150},
    {"id": "check-2", "stage_id": "stage-2", "cell_id": "code2",
     "kind": "shape", "variable": "shape", "shape": [150, 2]},
    {"id": "check-3", "stage_id": "stage-3", "cell_id": "code3",
     "kind": "numeric_range", "variable": "ari", "minimum": 0, "maximum": 1},
]


def _progression_payload():
    module = importlib.import_module("app.schemas.lab_progression")
    return module.LabProgression(
        stages=copy.deepcopy(MYSQL_STAGES),
        checks=copy.deepcopy(MYSQL_CHECKS),
    ).model_dump()


@pytest.fixture()
def staged_mysql(mysql_env, test_settings, mysql_api):
    try:
        importlib.import_module("app.schemas.lab_progression")
    except ImportError:
        pytest.skip("待实施：app/schemas/lab_progression.py（architect P0 契约）")
    case = make_case(mysql_env.factory, mysql_env.settings)
    with mysql_env.factory() as db:
        version = db.get(NotebookTemplateVersion, case.version_id)
        version.cells = copy.deepcopy(MYSQL_CELLS)
        version.cell_order = [cell["id"] for cell in MYSQL_CELLS]
        assessment = db.get(LabAssessment, case.assessment_id)
        config = copy.deepcopy(assessment.config)
        config.update({
            "cell_checks": [], "criteria": [], "check_script": "",
            "reference_cells": [], "progression": _progression_payload(),
        })
        assessment.config = config
        db.commit()
    return SimpleNamespace(case=case, config=config,
                           student_headers=headers(case.student, mysql_env.settings),
                           teacher_headers=headers(case.teacher, mysql_env.settings))


def _ensure_record(mysql_api, mysql_env, staged_mysql, user=None):
    return record(mysql_api.client, staged_mysql.case, mysql_env.settings, user)


def _revision(mysql_env, record_id: int) -> int:
    with mysql_env.factory() as db:
        return db.get(ExperimentRecord, record_id).record_revision


# ═══════════════════════════════════════════════════════════════
# A05：并发保存只有一方成功
# ═══════════════════════════════════════════════════════════════


def test_a05_concurrent_tab_saves_only_one_wins(mysql_env, mysql_api, staged_mysql):
    """A05：多标签页同时保存 → 一个操作取得资格，另一方收到明确冲突。"""
    _require_routes(mysql_api.app, scenario="A05", routes=[PROGRESSION_ROUTE])
    row = _ensure_record(mysql_api, mysql_env, staged_mysql)
    revision = row["record_revision"]
    url = f"/api/v1/experiments/records/{row['id']}/cells"
    barrier = Event()

    def save_once(payload):
        client = _new_client(mysql_env, mysql_api.app)
        try:
            barrier.wait(timeout=5)
            return client.put(url, headers=staged_mysql.student_headers,
                              json={"record_revision": revision, "cells": payload})
        finally:
            client.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(save_once, {"code": "n_rows = 150"}),
                   pool.submit(save_once, {"code": "n_rows = 300"})]
        barrier.set()
        responses = [future.result(timeout=30) for future in futures]
    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 409], [response.text for response in responses]
    conflict = next(response for response in responses if response.status_code == 409)
    detail = conflict.json().get("detail")
    assert isinstance(detail, dict)
    assert detail.get("code") in {"RECORD_REVISION_CONFLICT", "REVISION_CONFLICT",
                                  "NOTEBOOK_OPERATION_ACTIVE"}
    # 版本只递增一次，失败方没有写入
    assert _revision(mysql_env, row["id"]) == revision + 1
    with mysql_env.factory() as db:
        source = db.get(ExperimentRecord, row["id"]).cells_sources["code"]
    assert source in {"n_rows = 150", "n_rows = 300"}


# ═══════════════════════════════════════════════════════════════
# A14：执行期间跨标签页修改作答被操作锁拒绝
# ═══════════════════════════════════════════════════════════════


def test_a14_edit_during_active_execution_is_rejected_by_operation_lock(
        mysql_env, mysql_api, staged_mysql):
    """A14：执行期间跨标签页修改作答 → 服务端返回操作锁冲突。"""
    _require_routes(mysql_api.app, scenario="A14", routes=[PROGRESSION_ROUTE])
    row = _ensure_record(mysql_api, mysql_env, staged_mysql)
    revision = _revision(mysql_env, row["id"])
    accepted = mysql_api.client.post(
        f"/api/v1/experiments/records/{row['id']}/cells/code/execute",
        headers=staged_mysql.student_headers,
        json={"code": "n_rows = 150", "client_request_id": str(uuid4()),
              "expected_record_revision": revision})
    assert accepted.status_code == 202, accepted.text
    blocked = mysql_api.client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=staged_mysql.student_headers,
        json={"record_revision": revision, "cells": {"code": "n_rows = 999"}})
    assert blocked.status_code == 409, blocked.text
    detail = blocked.json().get("detail")
    assert isinstance(detail, dict)
    assert detail.get("code") in {"NOTEBOOK_OPERATION_ACTIVE", "RECORD_REVISION_CONFLICT"}
    assert _revision(mysql_env, row["id"]) == revision


# ═══════════════════════════════════════════════════════════════
# A16：Worker 租约丢失后旧结果被栅栏拒绝
# ═══════════════════════════════════════════════════════════════


def test_a16_stale_worker_result_is_fenced_by_lease(mysql_env, staged_mysql):
    """A16：Worker 租约丢失 → 旧 Worker 的迟到结果受到租约约束（不落库）。"""
    from datetime import datetime, timedelta, timezone

    from app.services.lab_processing import process_run
    from app.services.lab_queue import LeaseLost
    # 直接建立一条“新 Worker 已接管”的 running 任务；旧 Worker token 已失效。
    with mysql_env.factory() as db:
        record_row = ExperimentRecord(
            offering_id=staged_mysql.case.offering_id,
            scope_key=f"offering:{staged_mysql.case.offering_id}",
            module_id=staged_mysql.case.module_id,
            template_version_id=staged_mysql.case.version_id,
            environment_version_id=staged_mysql.case.environment_id,
            student_id=staged_mysql.case.student.id, status="started",
            cells_sources={cell["id"]: cell["source"] for cell in MYSQL_CELLS})
        db.add(record_row)
        db.flush()
        db.add(LabRecord(record_id=record_row.id,
                         assessment_id=staged_mysql.case.assessment_id))
        now = datetime.now(timezone.utc)
        run = LabRun(kind="stage_check", owner_id=staged_mysql.case.teacher.id,
                     record_id=record_row.id,
                     assessment_id=staged_mysql.case.assessment_id,
                     status="running", lease_token="new-worker-token",
                     lease_until=now + timedelta(seconds=120),
                     snapshot={}, result={"guard": "untouched"},
                     request_key=f"stage-check:{uuid4()}")
        db.add(run)
        db.commit()
        run_id = run.id
    with pytest.raises(LeaseLost):
        process_run(mysql_env.factory, run_id, "stale-worker-token",
                    mysql_env.settings)
    with mysql_env.factory() as db:
        stored = db.get(LabRun, run_id)
        assert stored.status == "running"
        assert stored.lease_token == "new-worker-token"
        assert stored.result == {"guard": "untouched"}


# ═══════════════════════════════════════════════════════════════
# A09：旧检查迟到写回只进历史
# ═══════════════════════════════════════════════════════════════


def _stage_check_completion():
    """backend-core 的关卡检查完成/迟到写回入口（实施后自动发现）。"""
    try:
        module = importlib.import_module("app.services.lab_stage_check_service")
    except ImportError:
        return None
    for name in dir(module):
        if name.startswith("_") or "check" not in name:
            continue
        candidate = getattr(module, name)
        if callable(candidate) and any(token in name for token in
                                       ("complete", "apply", "record", "finish", "evaluate")):
            return candidate
    return None


def test_a09_late_check_result_after_new_modification_stays_history_only(
        mysql_env, mysql_api, staged_mysql):
    """A09：旧检查在新修改后返回 → 历史可查，当前关卡保持正确状态。"""
    _require_routes(mysql_api.app, scenario="A09",
                    routes=[PROGRESSION_ROUTE, ATTEMPTS_ROUTE])
    completion = _stage_check_completion()
    if completion is None:
        pytest.skip(
            "待实施：app.services.lab_stage_check_service 的检查完成/迟到写回入口"
            "（backend-core P2/P3，规格 §3.4/§6.2）")
    row = _ensure_record(mysql_api, mysql_env, staged_mysql)
    revision = _revision(mysql_env, row["id"])
    # 1) 记录一次旧输入摘要下的检查尝试（模拟旧执行证据）
    from app.models.lab import LabStageAttempt, LabStageProgress

    with mysql_env.factory() as db:
        old_attempt = LabStageAttempt(
            record_id=row["id"], assessment_id=staged_mysql.case.assessment_id,
            stage_id="stage-1", source="auto", status="pending",
            input_digest="old-input-digest",
            result={"checks": [{"id": "check-1", "passed": True, "message": "ok"}]})
        db.add(old_attempt)
        db.commit()
        old_attempt_id = old_attempt.id
    # 2) 学生修改代码 → 进度版本递增、该关进入待重新验证
    saved = mysql_api.client.put(
        f"/api/v1/experiments/records/{row['id']}/cells",
        headers=staged_mysql.student_headers,
        json={"record_revision": revision, "cells": {"code": "n_rows = 0"}})
    assert saved.status_code == 200, saved.text
    # 3) 旧检查结果此时才返回：只允许追加历史，不得把当前关写成 passed
    completion(mysql_env.factory, old_attempt_id, mysql_env.settings)
    with mysql_env.factory() as db:
        progress = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == row["id"],
            LabStageProgress.stage_id == "stage-1"))
        assert progress is None or progress.status != "passed", (
            "旧输入摘要的检查结果覆盖了当前关卡状态")
        stored = db.get(LabStageAttempt, old_attempt_id)
        assert stored.status in {"passed", "failed", "superseded", "error"}, stored.status
    history = mysql_api.client.get(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/attempts",
        headers=staged_mysql.student_headers)
    assert history.status_code == 200, history.text
    assert str(old_attempt_id) in history.text
