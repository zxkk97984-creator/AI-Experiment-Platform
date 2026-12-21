"""Notebook 分关学习验收矩阵（规格 §9.1 A01–A32 中 QA 负责项）。

覆盖范围：A01–A14、A19、A21–A24、A26–A28、A31–A32。
A09/A14/A16 的数据库并发部分在 ``test_notebook_staged_mysql.py``（规格 §9.2 要求
MySQL 专项覆盖记录锁、并发保存、重复检查、旧结果写回与租约约束）。

原则：

- 断言全部走**真实 API 客户端 + 真实数据库**；只替换 Docker 执行边界（沿用
  ``kernel_test_support.kernel_runtime`` 的既有约定），不 mock 业务判断
  （检查规则判定、进度状态机、权限与并发控制都执行真实实现）。
- 实施尚未落地的接口/能力，用 ``pytest.skip`` 明确注明原因与目标端点/目标函数，
  实施合并后自动解除，不删除用例。
- 每个 ``test_aNN_*`` 的 docstring 注明场景编号与规格 §9.1 的验收结果，便于汇总
  验收矩阵。
- 验收夹具见 ``backend/tests/fixtures/notebook_staged/``（Iris 附件只读副本 + manifest）。

契约来源（实施中已落盘，测试按此断言）：

- ``app/schemas/lab_progression.py``：progression 配置与 ``resolve_trigger_cell_id``。
- ``app/models/lab.py``：``LabStageProgress``/``LabStageAttempt``/``LabRecovery``/
  ``LabStageFeedback``、``LabRecord.progression_revision``、状态常量。
- ``app/models/kernel_exec.py``：``KernelExecution.evidence`` 结构化证据契约。
- ``app/services/kernel_manager.py::execute``：runner 结果 JSON（outputs/observations/
  outcome/kernel_generation/truncated）。
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import (AcademicTerm, Course, EnvironmentVersion, ExperimentModule,
                        NotebookTemplate, NotebookTemplateVersion, TeachingClass, User)
from app.models.teaching import CourseOffering, OfferingEnrollment, OfferingExperiment
from lab_test_support import headers, make_case, record, save

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "notebook_staged"
STUDENT_NOTEBOOK = FIXTURE_DIR / "实验二 数据降维与Kmeans聚类实践.ipynb"
REFERENCE_NOTEBOOK = FIXTURE_DIR / "实验二 数据降维与Kmeans聚类实践 - 代码参考.ipynb"
IRIS_CSV = FIXTURE_DIR / "iris.csv"
MANIFEST = FIXTURE_DIR / "manifest.json"

PRIVATE_CHECK_SCRIPT_MARKER = "REFERENCE_CHECKER_PRIVATE_MARKER"
PRIVATE_REFERENCE_MARKER = "REFERENCE_CELL_PRIVATE_MARKER"

PROGRESSION_ROUTE = ("GET", "/api/v1/labs/records/{ident}/progression")
ATTEMPTS_ROUTE = ("GET", "/api/v1/labs/records/{ident}/stages/{stage_id}/attempts")
RETRY_CHECKS_ROUTE = ("POST", "/api/v1/labs/records/{ident}/stages/{stage_id}/checks")
DECISIONS_ROUTE = ("POST", "/api/v1/labs/records/{ident}/stages/{stage_id}/decisions")
RECOVERY_ROUTE = ("POST", "/api/v1/labs/records/{ident}/recoveries")
RECOVERY_CANCEL_ROUTE = ("POST", "/api/v1/labs/records/{ident}/recoveries/{recovery_id}/cancel")
DATASET_ROUTES = (
    ("POST", "/api/v1/labs/notebook-datasets"),
    ("GET", "/api/v1/labs/notebook-datasets"),
    ("GET", "/api/v1/labs/notebook-datasets/{ident}"),
)


# ═══════════════════════════════════════════════════════════════
# 夹具与能力探测（未实施 → skip；实施后自动启用）
# ═══════════════════════════════════════════════════════════════


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _fixture_bytes_for_manifest(path: Path, expected_bytes: int) -> bytes:
    raw = path.read_bytes()
    if path.suffix != ".ipynb" or len(raw) == expected_bytes:
        return raw
    # The immutable Notebook blobs are LF in Git; Windows can check them out
    # as CRLF. Accept only a uniform checkout conversion and hash every byte
    # of the canonical data. Other fixture types retain byte-exact checks.
    normalized = raw.replace(b"\r\n", b"\n")
    return normalized if normalized.replace(b"\n", b"\r\n") == raw else raw


def _normalize_route(path: str) -> str:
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
    """未注册路由 → skip（注明场景与目标端点；实施合并后自动解除）。"""
    missing = [f"{method.upper()} {path}" for method, path in routes
               if not _registered(app, method, path)]
    if missing:
        pytest.skip(f"{scenario} 待实施：未注册目标端点 {', '.join(missing)}")


def _progression_schema():
    try:
        return importlib.import_module("app.schemas.lab_progression")
    except ImportError:
        pytest.skip("待实施：app/schemas/lab_progression.py（architect P0 契约）")


def _require_progression_models() -> None:
    try:
        from app.models.lab import (  # noqa: F401
            LabRecovery,
            LabStageAttempt,
            LabStageFeedback,
            LabStageProgress,
        )
    except ImportError:
        pytest.skip("待实施：LabStageProgress/LabStageAttempt/LabRecovery 模型与迁移（P0）")


def _require_structured_evidence() -> None:
    try:
        from app.models.kernel_exec import KernelExecution

        columns = set(KernelExecution.__table__.columns.keys())
    except Exception:  # noqa: BLE001 - 未落地模型统一按待实施处理
        pytest.skip("待实施：KernelExecution 模型不可用")
    if "evidence" not in columns:
        pytest.skip("待实施：KernelExecution.evidence 结构化观察证据（P5，规格 §5.1/§5.2）")


def _module_source(module) -> str:
    try:
        return Path(module.__file__).read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001 - 只用于能力探测
        return ""


def _path_conflict_validation_landed() -> bool:
    """§4.5：Studio 附件与数据文件路径冲突的发布校验是否已实现。"""
    try:
        service = importlib.import_module("app.services.lab_assessment_service")
    except ImportError:
        return False
    source = _module_source(service)
    return any(token in source for token in ("路径冲突", "path_conflict", "conflicting_paths"))


# ═══════════════════════════════════════════════════════════════
# 分关夹具：Iris 五关（规格 §8.2），真实模板版本 / 评测版本 / 选课上下文
# ═══════════════════════════════════════════════════════════════

STAGED_CELLS = [
    {"id": "cell-read", "type": "code", "student_editable": True,
     "source": "import pandas as pd\niris = pd.read_csv('/course/iris.csv')\nn_rows = len(iris)"},
    {"id": "cell-report", "type": "markdown", "student_editable": True,
     "source": "回答问题：从 pairplot 中可得到什么信息？"},
    {"id": "cell-pca", "type": "code", "student_editable": True,
     "source": "X = iris.drop(columns=['species'])\nX_pca = X.iloc[:, :2]"},
    {"id": "cell-kmeans-pca", "type": "code", "student_editable": True,
     "source": "y_kmeans_pca = [0] * 150\nari_pca = 0.62"},
    {"id": "cell-kmeans-raw", "type": "code", "student_editable": True,
     "source": "y_kmeans = [0] * 150\nari_raw = 0.55"},
    {"id": "cell-k-select", "type": "code", "student_editable": True,
     "source": "inertia_list = list(range(9))"},
]

STAGED_STAGES = [
    {"id": "stage-1", "title": "数据读取与探索", "required": True,
     "cell_ids": ["cell-read", "cell-report"], "check_ids": ["check-read"],
     "report_cell_ids": ["cell-report"], "timeout_seconds": 120},
    {"id": "stage-2", "title": "PCA 降维", "required": True,
     "cell_ids": ["cell-pca"], "check_ids": ["check-pca"]},
    {"id": "stage-3", "title": "降维后聚类", "required": True,
     "cell_ids": ["cell-kmeans-pca"], "check_ids": ["check-ari-pca"]},
    {"id": "stage-4", "title": "原始特征聚类", "required": True,
     "cell_ids": ["cell-kmeans-raw"], "check_ids": ["check-ari-raw"]},
    {"id": "stage-5", "title": "K 值选择", "required": False,
     "cell_ids": ["cell-k-select"], "check_ids": ["check-k"]},
]

STAGED_CHECKS = [
    {"id": "check-read", "stage_id": "stage-1", "cell_id": "cell-read",
     "kind": "numeric_range", "variable": "n_rows", "minimum": 150, "maximum": 150,
     "message_pass": "数据集行数正确", "message_fail": "请确认读取的是完整 Iris 数据"},
    {"id": "check-pca", "stage_id": "stage-2", "cell_id": "cell-pca",
     "kind": "shape", "variable": "X_pca", "shape": [150, 2],
     "message_pass": "降维结果形状正确", "message_fail": "X_pca 应为 150×2"},
    {"id": "check-ari-pca", "stage_id": "stage-3", "cell_id": "cell-kmeans-pca",
     "kind": "numeric_range", "variable": "ari_pca", "minimum": 0, "maximum": 1,
     "message_pass": "ARI 已计算", "message_fail": "请用 adjusted_rand_score 重新计算 ARI"},
    {"id": "check-ari-raw", "stage_id": "stage-4", "cell_id": "cell-kmeans-raw",
     "kind": "numeric_range", "variable": "ari_raw", "minimum": 0, "maximum": 1,
     "message_pass": "原始特征聚类指标已计算", "message_fail": "请检查原始特征聚类与指标"},
    {"id": "check-k", "stage_id": "stage-5", "cell_id": "cell-k-select",
     "kind": "numeric_range", "variable": "n_k", "minimum": 9, "maximum": 9,
     "message_pass": "K=2…10 的结果数量正确", "message_fail": "请对 K=2…10 分别计算惯性值"},
]

STAGED_BONUS = [
    {"id": "bonus-k-selection", "name": "K 值选择加分", "stage_id": "stage-5", "max_score": 5,
     "description": "完成肘部法则与轮廓系数并给出 K 的选择依据"},
]


def _progression_payload(schema_module) -> dict:
    """按规格 §6.1 的规范化 JSON 构造五关配置（经真实 schema 校验）。"""
    progression = schema_module.LabProgression(
        stages=copy.deepcopy(STAGED_STAGES),
        checks=copy.deepcopy(STAGED_CHECKS),
        feedback={"enabled": False, "criteria": []},
        bonus_criteria=copy.deepcopy(STAGED_BONUS),
    )
    return progression.model_dump()


def _reference_cells() -> list[dict]:
    """从参考 Notebook 夹具取与模板 cell_id 对应的参考代码（教师侧私有）。"""
    reference = json.loads(REFERENCE_NOTEBOOK.read_text(encoding="utf-8"))
    sources = {cell.get("id"): "".join(cell.get("source", [])) for cell in reference["cells"]}
    cells = []
    for cell in STAGED_CELLS:
        if cell["type"] != "code":
            continue
        cells.append({
            "id": cell["id"], "type": "code", "student_editable": True,
            "source": f"# {PRIVATE_REFERENCE_MARKER}\n" + sources.get(cell["id"], cell["source"]),
        })
    return cells


def _build_staged_case(db_session_factory, test_settings, schema_module):
    config = {
        "task_type": "notebook",
        "requirements": "完成实验二：数据读取与探索、PCA 降维、降维后聚类、原始特征聚类与 K 值选择。",
        "criteria": [],
        "reference_cells": _reference_cells(),
        "check_script": f"raise RuntimeError('{PRIVATE_CHECK_SCRIPT_MARKER}')\n",
        "cell_checks": [],
        "progression": _progression_payload(schema_module),
        "confirmed": True,
    }
    from app.schemas.lab import LabAssessmentConfig

    config = LabAssessmentConfig(**config).model_dump()
    with db_session_factory() as db:
        users = {}
        for name, role in (("staged-teacher", "teacher"), ("staged-other-teacher", "teacher"),
                           ("staged-student", "student"), ("staged-other-student", "student"),
                           ("staged-admin", "admin")):
            user = User(username=name, real_name=name, role=role, status="active",
                        password_hash="test")
            db.add(user)
            users[name] = user
        db.flush()
        teacher = users["staged-teacher"]
        student = users["staged-student"]
        other_student = users["staged-other-student"]
        environment = db.query(EnvironmentVersion).filter_by(status="available").first()
        cells = copy.deepcopy(STAGED_CELLS)
        template = NotebookTemplate(name="Iris 分关实验", owner_id=teacher.id,
                                    status="published", draft_cells=copy.deepcopy(cells),
                                    draft_metadata={},
                                    draft_environment_version_id=environment.id)
        db.add(template)
        db.flush()
        version = NotebookTemplateVersion(
            template_id=template.id, version_number=1, sha256="d" * 64,
            cells=copy.deepcopy(cells), cell_order=[cell["id"] for cell in cells],
            published_by_id=teacher.id, environment_version_id=environment.id)
        db.add(version)
        db.flush()
        template.current_version_id = version.id
        module = ExperimentModule(name="Iris 分关实验", owner_id=teacher.id,
                                  template_id=template.id, status="published")
        db.add(module)
        db.flush()
        from app.models.lab import LabAssessment
        from app.services.lab_assessment_service import digest, template_hash

        assessment = LabAssessment(
            owner_id=teacher.id, entry_key=f"module:{module.id}", version=1,
            status="published", config=copy.deepcopy(config),
            template_version_id=version.id,
            template_draft_hash=template_hash(db, template),
            config_hash=digest({"config": config, "template_version_id": version.id}))
        db.add(assessment)
        db.flush()
        term = AcademicTerm(code="staged-term", name="Staged term",
                            start_date=date(2026, 9, 1), end_date=date(2027, 1, 31),
                            status="active")
        db.add(term)
        db.flush()
        course = Course(title="Iris 分关课程", teacher_id=teacher.id,
                        academic_term_id=term.id, status="published")
        db.add(course)
        db.flush()
        offerings = []
        for index, learner in enumerate((student, other_student), 1):
            klass = TeachingClass(code=f"staged-{index}", name=f"Staged class {index}",
                                  academic_term_id=term.id, status="active")
            db.add(klass)
            db.flush()
            offering = CourseOffering(course_id=course.id, academic_term_id=term.id,
                                      teaching_class_id=klass.id, teacher_id=teacher.id,
                                      status="active")
            db.add(offering)
            db.flush()
            db.add(OfferingEnrollment(
                offering_id=offering.id, student_id=learner.id, status="active",
                active_scope_key=f"{course.id}:{term.id}:{learner.id}"))
            db.add(OfferingExperiment(
                offering_id=offering.id, entry_kind="module", entry_id=module.id,
                template_version_id=version.id, assessment_id=assessment.id,
                status="published"))
            offerings.append(offering)
        db.commit()
        return SimpleNamespace(
            teacher=teacher, other_teacher=users["staged-other-teacher"], student=student,
            other_student=other_student, admin=users["staged-admin"],
            template_id=template.id, version_id=version.id, module_id=module.id,
            assessment_id=assessment.id, environment_id=environment.id,
            offering_id=offerings[0].id, other_offering_id=offerings[1].id,
            course_id=course.id, term_id=term.id, config=config,
            progression=config["progression"],
            cells=copy.deepcopy(STAGED_CELLS),
            cells_by_id={cell["id"]: cell for cell in STAGED_CELLS},
        )


@pytest.fixture()
def staged(db_session_factory, test_settings):
    """Iris 五关验收夹具；P0 契约缺失时跳过。"""
    schema_module = _progression_schema()
    _require_progression_models()
    return _build_staged_case(db_session_factory, test_settings, schema_module)


# ═══════════════════════════════════════════════════════════════
# 请求 / 执行 / 进度读取 helper
# ═══════════════════════════════════════════════════════════════


def _revision(session_factory, record_id: int) -> int:
    from app.models import ExperimentRecord

    with session_factory() as db:
        return db.get(ExperimentRecord, record_id).record_revision


def _put_cells(client, record_id, revision, cells, user, settings):
    return client.put(
        f"/api/v1/experiments/records/{record_id}/cells",
        json={"record_revision": revision, "cells": cells},
        headers=headers(user, settings),
    )


def _save_cells(client, record_id, revision, cells, user, settings) -> int:
    response = _put_cells(client, record_id, revision, cells, user, settings)
    assert response.status_code == 200, response.text
    return response.json()["record_revision"]


def _error_code(response) -> str | None:
    try:
        detail = response.json().get("detail")
    except Exception:  # noqa: BLE001 - 非 JSON 错误体按无错误码处理
        return None
    return detail.get("code") if isinstance(detail, dict) else None


def _progression(client, record_id, user, settings) -> dict:
    response = client.get(f"/api/v1/labs/records/{record_id}/progression",
                          headers=headers(user, settings))
    assert response.status_code == 200, response.text
    return response.json()


def _stages(payload: dict) -> list[dict]:
    """从进度响应中取公开关卡列表（兼容扁平/嵌套投影）。"""
    containers = [payload]
    for key in ("progression", "progress"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            containers.append(nested)
    for container in containers:
        for key in ("stages", "stage_states"):
            value = container.get(key)
            if isinstance(value, list) and value and isinstance(value[0], dict):
                return value
    raise AssertionError(f"进度响应缺少公开关卡列表，实际键：{sorted(payload)}")


def _stage_status(payload: dict, stage_id: str) -> str:
    for stage in _stages(payload):
        if stage.get("id") == stage_id:
            for key in ("status", "learning_status", "state"):
                if key in stage:
                    return str(stage[key])
    raise AssertionError(f"进度响应缺少关卡 {stage_id}")


def _progression_revision(payload: dict) -> int | None:
    for key in ("progression_revision", "progress_revision"):
        if key in payload:
            return payload[key]
    nested = payload.get("progression")
    if isinstance(nested, dict):
        for key in ("revision", "progression_revision"):
            if key in nested:
                return nested[key]
    return None


def _trigger_cell(case, stage_id: str) -> str:
    stage = next(stage for stage in case.progression["stages"] if stage["id"] == stage_id)
    for cell_id in reversed(stage["cell_ids"]):
        if case.cells_by_id[cell_id]["type"] == "code":
            return cell_id
    raise AssertionError(f"关卡 {stage_id} 没有可执行代码格")


def _observations_for(stage_id: str, *, override=None) -> dict:
    """按关卡规则声明的变量构造观察值（声明 id 由服务端按规则推导）。"""
    values = {
        "stage-1": {"n_rows": 150},
        "stage-2": {"X_pca": [150, 2]},
        "stage-3": {"ari_pca": 0.62},
        "stage-4": {"ari_raw": 0.55},
        "stage-5": {"n_k": 9},
    }[stage_id]
    if override:
        values = {**values, **override}
    return values


class FakeKernelManager:
    """Docker 执行边界替身（沿用 test_kernel_execution_api 约定）。

    ``execute`` 按 ``app/services/kernel_manager.py::execute`` 的真实返回契约构造：
    outputs/observations/execution_time_ms/outcome/kernel_generation/truncated/error_*。
    观察值按服务端传入的声明（id/variable/kind）生成 runner 证据格式
    ``{"id", "kind", "ok": True, "value"}``；检查判定与进度状态机全部真实执行。
    """

    def __init__(self, *, values_by_cell=None, outputs=None, outcome="succeeded"):
        self.values_by_cell = values_by_cell or {}
        self.outputs = outputs or [{"msg_type": "stream",
                                    "content": {"name": "stdout", "text": "ok"}}]
        self.outcome = outcome
        self.executed = []

    def get_or_create_session(self, record_id, lesson_storage_dir="", **kwargs):
        return SimpleNamespace(container_name="fake-kernel")

    def execute(self, record_id, code, *, timeout_seconds=None, interrupt_event=None,
                observations=None, cell_id=None, **kwargs):
        self.executed.append({"record_id": record_id, "code": code, "cell_id": cell_id,
                              "observations": observations})
        values = self.values_by_cell.get(cell_id, {})
        evidence = []
        declared = observations or []
        for declaration in declared:
            variable = declaration.get("variable") or declaration.get("id")
            kind = declaration.get("kind") or "numeric"
            if variable in values:
                value = values[variable]
                if kind == "array" and isinstance(value, int):
                    value = {"length": value}
                evidence.append({"id": declaration.get("id"), "kind": kind, "ok": True,
                                 "value": value})
            else:
                evidence.append({"id": declaration.get("id"), "kind": kind, "ok": False,
                                 "error": "观察到未声明的变量", "error_type": "observation"})
        if not declared:
            evidence = [{"id": variable, "kind": "numeric", "ok": True, "value": value}
                        for variable, value in values.items()]
        return {
            "outputs": copy.deepcopy(self.outputs),
            "observations": evidence,
            "execution_time_ms": 7,
            "outcome": self.outcome,
            "state_lost": False,
            "timeout_seconds": int(timeout_seconds or 120),
            "kernel_generation": 1,
            "truncated": False,
            "error_code": None,
            "error_message": None,
            "message": None,
        }

    def destroy(self, record_id):
        pass

    def interrupt(self, record_id):
        pass

    def restart(self, record_id, *args, **kwargs):
        return self.get_or_create_session(record_id)

    def is_template_initialized(self, record_id, version_id):
        return True

    def mark_template_initialized(self, record_id, version_id):
        pass


def _post_execute(client, record_id, cell_id, code, revision, user, settings):
    return client.post(
        f"/api/v1/experiments/records/{record_id}/cells/{cell_id}/execute",
        headers=headers(user, settings),
        json={"code": code, "client_request_id": str(uuid4()),
              "expected_record_revision": revision},
    )


def _drain_lab_runs(session_factory, settings, *, limit: int = 8) -> list[int]:
    """同步跑完排队中的 LabRun（检查/评分等），复用真实任务状态机。"""
    from app.services.lab_processing import process_run
    from app.services.lab_queue import claim_run

    processed = []
    for _ in range(limit):
        with session_factory() as db:
            claimed = claim_run(db, settings)
        if not claimed:
            break
        process_run(session_factory, *claimed, settings)
        processed.append(claimed[0])
    return processed


def _drain_stage_checks(session_factory, settings, *, limit: int = 8) -> list[int]:
    """只推进 stage_check 任务（AI 学习反馈等其它任务保持待处理）。"""
    from app.models.lab import LabRun
    from app.services.lab_processing import process_run
    from app.services.lab_queue import claim_run

    processed = []
    for _ in range(limit):
        with session_factory() as db:
            next_run = db.scalar(select(LabRun).where(LabRun.status == "queued")
                                 .order_by(LabRun.created_at, LabRun.id))
        if next_run is None or next_run.kind != "stage_check":
            break
        with session_factory() as db:
            claimed = claim_run(db, settings)
        if not claimed:
            break
        process_run(session_factory, *claimed, settings)
        processed.append(claimed[0])
    return processed


from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def _fake_kernel_environment(fake: "FakeKernelManager"):
    """替换 Docker 执行边界（POST 准入预热 + worker 执行两处）。

    ``app.api.experiments`` 在模块顶层导入 ``get_kernel_manager``，仅 patch 服务模块
    不够；这与既有 ``test_kernel_execution_api.py`` 的测试约定一致。
    """
    from kernel_test_support import kernel_runtime

    with kernel_runtime(fake), \
            patch("app.api.experiments.get_kernel_manager", lambda: fake):
        yield fake


def _run_cell(client, session_factory, settings, record_id, cell_id, code, revision,
              user, fake: FakeKernelManager):
    """POST 执行 + 同步跑完一次 KernelExecution（真实 worker 状态机）。"""
    from kernel_test_support import drain_execution

    with _fake_kernel_environment(fake):
        accepted = _post_execute(client, record_id, cell_id, code, revision, user, settings)
        assert accepted.status_code == 202, accepted.text
        payload_json = accepted.json()
        execution_id = payload_json.get("execution_id") or payload_json.get("id")
        assert execution_id, payload_json
        drain_execution(session_factory, settings, execution_id)
    return execution_id


def _finish_stage(client, case, session_factory, settings, record_id, stage_id: str,
                  *, values=None, user=None, fake: FakeKernelManager | None = None):
    """执行关卡触发格并推进自动检查（页面关闭语义 = 不轮询、仅服务端完成）。"""
    _require_structured_evidence()
    trigger = _trigger_cell(case, stage_id)
    revision = _revision(session_factory, record_id)
    fake = fake or FakeKernelManager(
        values_by_cell={trigger: values or _observations_for(stage_id)})
    _run_cell(client, session_factory, settings, record_id, trigger,
              case.cells_by_id[trigger]["source"], revision, user or case.student, fake)
    _drain_stage_checks(session_factory, settings)
    return fake


# ═══════════════════════════════════════════════════════════════
# 夹具完整性（验收材料本身）
# ═══════════════════════════════════════════════════════════════


def test_fixture_attachments_match_manifest_and_are_readable():
    """附件夹具完整性：中文文件名 + pathlib 读取 + SHA-256 与 manifest 一致。"""
    manifest = _manifest()
    assert manifest["read_only"] is True
    for entry in manifest["files"]:
        path = FIXTURE_DIR / entry["name"]
        assert path.exists(), entry["name"]
        content = _fixture_bytes_for_manifest(path, entry["bytes"])
        assert len(content) == entry["bytes"], entry["name"]
        assert hashlib.sha256(content).hexdigest() == entry["sha256"], entry["name"]
    iris_rows = IRIS_CSV.read_text(encoding="utf-8").strip().splitlines()
    assert len(iris_rows) == 151
    assert iris_rows[0].split(",") == manifest["iris"]["columns"]
    student = json.loads(STUDENT_NOTEBOOK.read_text(encoding="utf-8"))
    reference = json.loads(REFERENCE_NOTEBOOK.read_text(encoding="utf-8"))
    assert len(student["cells"]) == manifest["notebooks"]["student"]["cell_count"] == 24
    assert len(reference["cells"]) == manifest["notebooks"]["reference"]["cell_count"] == 28
    assert set(manifest["notebooks"]["student"]["code_cell_ids"]) == {
        cell["id"] for cell in student["cells"] if cell["cell_type"] == "code"}
    # 规格 §4.2：稳定 cell_id 可自动匹配，结构差异进入人工配对
    shared = set(manifest["notebooks"]["shared_cell_ids"])
    assert len(shared) == 23 and "c069e1fd" in shared
    assert manifest["notebooks"]["structure_differences"][
        "answer_cell_converted_to_filled"] == "c069e1fd"


# ═══════════════════════════════════════════════════════════════
# A01–A08：访问控制、自动检查、幂等、并发与失效
# ═══════════════════════════════════════════════════════════════


def test_a01_locked_stage_save_execute_and_check_are_rejected(
        client, app, db_session_factory, test_settings, staged):
    """A01：学生直接调用锁定关卡的保存、执行、检查接口 → 服务端拒绝。"""
    _require_routes(app, scenario="A01", routes=[PROGRESSION_ROUTE, RETRY_CHECKS_ROUTE])
    row = record(client, staged, test_settings)
    payload = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(payload, "stage-2") == "locked"
    revision = _revision(db_session_factory, row["id"])
    saved = _put_cells(client, row["id"], revision, {"cell-pca": "X_pca = None"},
                       staged.student, test_settings)
    assert saved.status_code == 403, saved.text
    assert _error_code(saved) == "STAGE_LOCKED"
    executed = _post_execute(client, row["id"], "cell-pca", "X_pca = None", revision,
                             staged.student, test_settings)
    assert executed.status_code == 403, executed.text
    assert _error_code(executed) == "STAGE_LOCKED"
    retried = client.post(
        f"/api/v1/labs/records/{row['id']}/stages/stage-2/checks",
        headers=headers(staged.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": revision,
              "expected_progression_revision": _progression_revision(payload)})
    assert retried.status_code == 403, retried.text
    assert _error_code(retried) == "STAGE_LOCKED"
    assert _revision(db_session_factory, row["id"]) == revision


def test_a02_legacy_cell_check_and_all_cells_entry_respect_stage_lock(
        client, app, db_session_factory, test_settings, staged):
    """A02：旧单元格检查 / 批量(all_cells)入口操作锁定内容 → 受同一关卡规则约束。"""
    _require_routes(app, scenario="A02", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    revision = _revision(db_session_factory, row["id"])
    legacy = client.post(
        f"/api/v1/labs/records/{row['id']}/cells/cell-kmeans-pca/check",
        headers=headers(staged.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": revision, "all_cells": False})
    assert legacy.status_code in (403, 409), legacy.text
    assert _error_code(legacy) == "STAGE_LOCKED"
    batch = client.post(
        f"/api/v1/labs/records/{row['id']}/cells/cell-read/check",
        headers=headers(staged.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": revision, "all_cells": True})
    assert batch.status_code == 403, batch.text
    assert _error_code(batch) == "STAGE_LOCKED"


def test_a03_auto_check_finishes_after_last_cell_without_polling(
        client, app, db_session_factory, test_settings, staged):
    """A03：运行关卡最后代码格后立即关闭页面 → 自动检查完成，重新进入可见结果。"""
    _require_routes(app, scenario="A03", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-1")
    refreshed = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(refreshed, "stage-1") in {"passed", "teacher_confirmed"}
    assert _stage_status(refreshed, "stage-2") != "locked"
    for stage_id in ("stage-3", "stage-4", "stage-5"):
        assert _stage_status(refreshed, stage_id) == "locked"


def test_a04_duplicate_requests_return_same_logical_task(
        client, app, db_session_factory, test_settings, staged):
    """A04：重复发送相同请求 → 返回同一逻辑任务和结果（client_request_id 幂等）。"""
    _require_routes(app, scenario="A04", routes=[PROGRESSION_ROUTE, RETRY_CHECKS_ROUTE])
    from app.models.lab import LabStageAttempt

    row = record(client, staged, test_settings)
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-1")
    payload = _progression(client, row["id"], staged.student, test_settings)
    request_id = str(uuid4())
    body = {"client_request_id": request_id,
            "expected_record_revision": _revision(db_session_factory, row["id"]),
            "expected_progression_revision": _progression_revision(payload)}
    url = f"/api/v1/labs/records/{row['id']}/stages/stage-1/checks"
    first = client.post(url, headers=headers(staged.student, test_settings), json=body)
    assert first.status_code in (200, 202), first.text
    second = client.post(url, headers=headers(staged.student, test_settings), json=body)
    assert second.status_code == first.status_code, second.text
    first_id = first.json().get("id") or first.json().get("attempt_id")
    second_id = second.json().get("id") or second.json().get("attempt_id")
    assert first_id and first_id == second_id
    with db_session_factory() as db:
        attempts = db.scalars(select(LabStageAttempt).where(
            LabStageAttempt.record_id == row["id"],
            LabStageAttempt.stage_id == "stage-1")).all()
        assert len([attempt for attempt in attempts
                    if attempt.client_request_id == request_id]) == 1


def test_a05_execution_active_then_other_tab_save_gets_clear_conflict(
        client, app, db_session_factory, test_settings, staged):
    """A05：多标签页同时运行/保存 → 一个操作取得资格，另一方收到明确冲突。"""
    _require_routes(app, scenario="A05", routes=[PROGRESSION_ROUTE])
    from app.models.kernel_exec import KernelExecution

    row = record(client, staged, test_settings)
    revision = _revision(db_session_factory, row["id"])
    with _fake_kernel_environment(FakeKernelManager()):
        accepted = _post_execute(client, row["id"], "cell-read",
                                 staged.cells_by_id["cell-read"]["source"], revision,
                                 staged.student, test_settings)
    assert accepted.status_code == 202, accepted.text
    conflict = _put_cells(client, row["id"], revision, {"cell-read": "print('tab-b')"},
                          staged.student, test_settings)
    assert conflict.status_code == 409, conflict.text
    assert _error_code(conflict) == "NOTEBOOK_OPERATION_ACTIVE"
    execution_id = accepted.json().get("execution_id") or accepted.json().get("id")
    with db_session_factory() as db:
        db.get(KernelExecution, execution_id).status = "cancelled"
        db.commit()
    resumed = _put_cells(client, row["id"], revision, {"cell-read": "print('tab-b')"},
                         staged.student, test_settings)
    assert resumed.status_code == 200, resumed.text


def test_a06_editing_passed_upstream_code_invalidates_downstream_but_keeps_answer(
        client, app, db_session_factory, test_settings, staged):
    """A06：修改已通过的前置代码 → 修改关与下游失效，作答保留。"""
    _require_routes(app, scenario="A06", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-1")
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-2")
    passed = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(passed, "stage-2") in {"passed", "teacher_confirmed"}
    revision = _revision(db_session_factory, row["id"])
    _save_cells(client, row["id"], revision, {"cell-read": "iris = None\nn_rows = 0"},
                staged.student, test_settings)
    invalidated = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(invalidated, "stage-1") in {"stale", "failed", "available"}
    assert _stage_status(invalidated, "stage-2") in {"locked", "stale"}
    detail = client.get(f"/api/v1/experiments/records/{row['id']}",
                        headers=headers(staged.student, test_settings))
    assert detail.status_code == 200, detail.text
    assert "iris = None" in json.dumps(detail.json(), ensure_ascii=False)


def test_a07_reexecuting_upstream_code_invalidates_downstream_evidence(
        client, app, db_session_factory, test_settings, staged):
    """A07：相同代码重新执行并产生新结果 → 下游旧证据失效。"""
    _require_routes(app, scenario="A07", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    for stage_id in ("stage-1", "stage-2", "stage-3"):
        _finish_stage(client, staged, db_session_factory, test_settings, row["id"], stage_id)
    revision = _revision(db_session_factory, row["id"])
    trigger = _trigger_cell(staged, "stage-1")
    fake = FakeKernelManager(values_by_cell={trigger: {"n_rows": 150}})
    _run_cell(client, db_session_factory, test_settings, row["id"], trigger,
              staged.cells_by_id[trigger]["source"], revision, staged.student, fake)
    _drain_stage_checks(db_session_factory, test_settings)
    after = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(after, "stage-2") in {"stale", "locked"}
    assert _stage_status(after, "stage-3") in {"stale", "locked"}


def test_a08_identical_save_keeps_results_and_answer_edit_is_scoped(
        client, app, db_session_factory, test_settings, staged):
    """A08：保存相同内容 / 修改分析回答 → 按内容依赖精确处理程序结果和 AI 反馈。"""
    _require_routes(app, scenario="A08", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-1")
    before = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(before, "stage-1") in {"passed", "teacher_confirmed"}
    revision = _revision(db_session_factory, row["id"])
    same = _save_cells(client, row["id"], revision,
                       {"cell-read": staged.cells_by_id["cell-read"]["source"]},
                       staged.student, test_settings)
    after_same = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(after_same, "stage-1") in {"passed", "teacher_confirmed"}
    answered = _save_cells(client, row["id"], same,
                           {"cell-report": "三类花的花瓣尺寸差异明显，setosa 与其他两类线性可分。"},
                           staged.student, test_settings)
    after_answer = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(after_answer, "stage-1") in {"passed", "teacher_confirmed"}
    assert _revision(db_session_factory, row["id"]) == answered


def test_a09_late_stage_check_result_is_history_only(
        client, app, db_session_factory, test_settings, staged):
    """A09：旧检查在新修改后返回 → 历史可查，当前关卡保持正确状态。

    数据库并发/迟到写回的强证据在 ``test_notebook_staged_mysql.py``（规格 §9.2）。
    """
    _require_routes(app, scenario="A09", routes=[PROGRESSION_ROUTE, ATTEMPTS_ROUTE])
    from app.models.lab import LabStageAttempt, LabStageProgress

    row = record(client, staged, test_settings)
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-1")
    revision = _revision(db_session_factory, row["id"])
    _save_cells(client, row["id"], revision, {"cell-read": "n_rows = 0"}, staged.student,
                test_settings)
    current = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(current, "stage-1") in {"stale", "failed", "available"}
    with db_session_factory() as db:
        attempt = LabStageAttempt(
            record_id=row["id"], assessment_id=staged.assessment_id, stage_id="stage-1",
            status="passed", source="auto", input_digest="late-digest",
            result={"checks": [{"id": "check-read", "passed": True, "message": "ok"}]})
        db.add(attempt)
        db.commit()
        late_attempt_id = attempt.id
    refreshed = _progression(client, row["id"], staged.student, test_settings)
    with db_session_factory() as db:
        progress = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == row["id"],
            LabStageProgress.stage_id == "stage-1"))
        assert progress is None or progress.status != "passed"
        assert db.get(LabStageAttempt, late_attempt_id) is not None
    assert _stage_status(refreshed, "stage-1") in {"stale", "failed", "available"}
    history = client.get(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/attempts",
        headers=headers(staged.student, test_settings))
    assert history.status_code == 200, history.text
    body = history.json()
    items = body.get("items", body if isinstance(body, list) else [])
    assert any(item.get("id") == late_attempt_id for item in items), body


def test_a10_other_requests_outputs_are_not_attributed_to_current_execution(
        client, app, db_session_factory, test_settings, staged):
    """A10：runner 收到其他请求的输出或 idle 消息 → 当前执行完成判断准确。

    runner 消息关联由 kernel-runtime 的 ``test_kernel_runner.py`` 单元覆盖；
    验收层断言每条 KernelExecution 只落自己的输出/证据，没有跨执行串写。
    """
    _require_routes(app, scenario="A10", routes=[PROGRESSION_ROUTE])
    _require_structured_evidence()
    from app.models.kernel_exec import KernelExecution

    row = record(client, staged, test_settings)
    revision = _revision(db_session_factory, row["id"])
    first = FakeKernelManager(
        outputs=[{"msg_type": "stream", "content": {"name": "stdout", "text": "first-cell"}}],
        values_by_cell={"cell-read": {"n_rows": 150}})
    second = FakeKernelManager(
        outputs=[{"msg_type": "stream", "content": {"name": "stdout", "text": "second-cell"}}],
        values_by_cell={"cell-pca": {"X_pca": [150, 2]}})
    first_id = _run_cell(client, db_session_factory, test_settings, row["id"], "cell-read",
                         "print('first-cell')", revision, staged.student, first)
    _drain_stage_checks(db_session_factory, test_settings)
    second_id = _run_cell(client, db_session_factory, test_settings, row["id"], "cell-pca",
                          "print('second-cell')", _revision(db_session_factory, row["id"]), staged.student, second)
    with db_session_factory() as db:
        executions = {execution_id: db.get(KernelExecution, execution_id)
                      for execution_id in (first_id, second_id)}
    first_text = json.dumps(executions[first_id].outputs, ensure_ascii=False) + \
        json.dumps(executions[first_id].evidence, ensure_ascii=False)
    second_text = json.dumps(executions[second_id].outputs, ensure_ascii=False) + \
        json.dumps(executions[second_id].evidence, ensure_ascii=False)
    assert "first-cell" in first_text and "second-cell" not in first_text
    assert "second-cell" in second_text and "first-cell" not in second_text


def test_a11_printed_fake_pass_json_never_controls_progress(
        client, app, db_session_factory, test_settings, staged):
    """A11：学生打印伪造的通过 JSON → 当前进度由正式检查结果决定。"""
    _require_routes(app, scenario="A11", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    forged = json.dumps({"passed": True, "stage-1": "passed",
                         "checks": [{"id": "check-read", "passed": True}]})
    fake = FakeKernelManager(
        outputs=[{"msg_type": "stream", "content": {"name": "stdout", "text": forged}}],
        values_by_cell={"cell-read": {"n_rows": 100}})
    trigger = _trigger_cell(staged, "stage-1")
    revision = _revision(db_session_factory, row["id"])
    _run_cell(client, db_session_factory, test_settings, row["id"], trigger,
              staged.cells_by_id[trigger]["source"], revision, staged.student, fake)
    _drain_stage_checks(db_session_factory, test_settings)
    payload = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(payload, "stage-1") not in {"passed", "teacher_confirmed"}
    assert _stage_status(payload, "stage-2") == "locked"


def test_a12_private_check_error_or_missing_evidence_is_visible_and_retryable(
        client, app, db_session_factory, test_settings, staged, monkeypatch):
    """A12：私有检查脚本报错或证据不完整 → 显示检查异常，提供恢复入口。"""
    _require_routes(app, scenario="A12", routes=[PROGRESSION_ROUTE, RETRY_CHECKS_ROUTE])
    from app.models.lab import LabAssessment
    from app.services.lab_runtime import RuntimeFailure

    def fail_checker(**_kwargs):
        raise RuntimeFailure("private checker exploded", "STUDENT_EXECUTION_FAILED")

    monkeypatch.setattr("app.services.lab_processing.execute_check", fail_checker)

    row = record(client, staged, test_settings)
    with db_session_factory() as db:
        assessment = db.get(LabAssessment, staged.assessment_id)
        config = copy.deepcopy(assessment.config)
        config["progression"]["checks"].append({
            "id": "check-broken", "stage_id": "stage-1", "cell_id": "cell-read",
            "kind": "python", "variable": "", "required": True,
            "script": "raise RuntimeError('private checker exploded')",
            "message_pass": "私有检查通过", "message_fail": "私有检查未通过",
        })
        stage = next(s for s in config["progression"]["stages"] if s["id"] == "stage-1")
        stage["check_ids"].append("check-broken")
        assessment.config = config
        db.commit()
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-1")
    payload = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(payload, "stage-1") not in {"passed", "teacher_confirmed"}
    attempts = client.get(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/attempts",
        headers=headers(staged.student, test_settings))
    assert attempts.status_code == 200, attempts.text
    history_text = json.dumps(attempts.json(), ensure_ascii=False)
    assert "private checker exploded" not in history_text  # 私有实现不得泄露给学生
    retried = client.post(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/checks",
        headers=headers(staged.student, test_settings),
        json={"client_request_id": str(uuid4()),
              "expected_record_revision": _revision(db_session_factory, row["id"]),
              "expected_progression_revision": _progression_revision(payload)})
    assert retried.status_code in (202, 409), retried.text


def test_a13_ai_feedback_failure_never_blocks_program_unlock(
        client, app, db_session_factory, test_settings, staged):
    """A13：AI 学习反馈超时 → 程序通过的关卡照常解锁。"""
    _require_routes(app, scenario="A13", routes=[PROGRESSION_ROUTE])
    from app.models.lab import LabAssessment, LabRun, LabStageFeedback

    row = record(client, staged, test_settings)
    with db_session_factory() as db:
        assessment = db.get(LabAssessment, staged.assessment_id)
        config = copy.deepcopy(assessment.config)
        config["progression"]["feedback"] = {"enabled": True, "criteria": [
            {"id": "explain-pca", "name": "解释 PCA",
             "description": "解释保留两个主成分的理由"}]}
        assessment.config = config
        db.commit()
    _finish_stage(client, staged, db_session_factory, test_settings, row["id"], "stage-1")
    # 模拟 AI 外部服务超时：只把反馈任务标记为失败，程序通过状态不受影响
    with db_session_factory() as db:
        for run in db.scalars(select(LabRun).where(
                LabRun.record_id == row["id"], LabRun.kind == "stage_feedback")).all():
            run.status = "failed"
            run.error_code = "AI_TIMEOUT"
            run.error_message = "AI 学习反馈超时"
        for feedback in db.scalars(select(LabStageFeedback).where(
                LabStageFeedback.record_id == row["id"])).all():
            feedback.status = "failed"
            feedback.error_code = "AI_TIMEOUT"
        db.commit()
    payload = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(payload, "stage-1") in {"passed", "teacher_confirmed"}
    assert _stage_status(payload, "stage-2") != "locked"


def test_a14_cross_tab_edit_during_execution_returns_operation_lock(
        client, app, db_session_factory, test_settings, staged):
    """A14：执行期间跨标签页修改作答 → 服务端返回操作锁冲突。"""
    _require_routes(app, scenario="A14", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    revision = _revision(db_session_factory, row["id"])
    with _fake_kernel_environment(FakeKernelManager()):
        accepted = _post_execute(client, row["id"], "cell-read",
                                 staged.cells_by_id["cell-read"]["source"], revision,
                                 staged.student, test_settings)
    assert accepted.status_code == 202, accepted.text
    blocked = _put_cells(client, row["id"], revision, {"cell-read": "print('other-tab')"},
                         staged.student, test_settings)
    assert blocked.status_code == 409, blocked.text
    assert _error_code(blocked) == "NOTEBOOK_OPERATION_ACTIVE"


# ═══════════════════════════════════════════════════════════════
# A19：刷新接续
# ═══════════════════════════════════════════════════════════════


def test_a19_refresh_resumes_active_task_and_execution_count_is_verifiable(
        client, app, db_session_factory, test_settings, staged):
    """A19：网页刷新 → 接续原任务，执行次数可核对。"""
    _require_routes(app, scenario="A19", routes=[PROGRESSION_ROUTE])
    from app.models.kernel_exec import KernelExecution

    row = record(client, staged, test_settings)
    revision = _revision(db_session_factory, row["id"])
    fake = FakeKernelManager(values_by_cell={"cell-read": _observations_for("stage-1")})
    with _fake_kernel_environment(fake):
        accepted = _post_execute(client, row["id"], "cell-read",
                                 staged.cells_by_id["cell-read"]["source"], revision,
                                 staged.student, test_settings)
    assert accepted.status_code == 202, accepted.text
    execution_id = accepted.json().get("execution_id") or accepted.json().get("id")
    first = client.get(f"/api/v1/labs/records/{row['id']}/progression",
                       headers=headers(staged.student, test_settings))
    second = client.get(f"/api/v1/labs/records/{row['id']}/progression",
                        headers=headers(staged.student, test_settings))
    assert first.status_code == second.status_code == 200, first.text
    # 刷新（重复读取）看到同一个在途任务，而不是新建执行
    assert str(execution_id) in first.text
    assert str(execution_id) in second.text
    with db_session_factory() as db:
        assert db.query(KernelExecution).filter_by(
            record_id=row["id"], status="queued").count() == 1
        total_before = db.query(KernelExecution).filter_by(record_id=row["id"]).count()
    from kernel_test_support import drain_execution

    with _fake_kernel_environment(fake):
        drain_execution(db_session_factory, test_settings, execution_id)
    _drain_stage_checks(db_session_factory, test_settings)
    resumed = _progression(client, row["id"], staged.student, test_settings)
    with db_session_factory() as db:
        total_after = db.query(KernelExecution).filter_by(record_id=row["id"]).count()
    assert total_after == total_before == 1
    assert _stage_status(resumed, "stage-1") in {"passed", "teacher_confirmed"}


# ═══════════════════════════════════════════════════════════════
# A21–A24：教师放行、授权回查、版本绑定、选做评分
# ═══════════════════════════════════════════════════════════════


def test_a21_teacher_manual_release_and_revoke_are_auditable(
        client, app, db_session_factory, test_settings, staged):
    """A21：教师人工放行及撤销 → 权限、原因、版本和下游状态正确。"""
    _require_routes(app, scenario="A21", routes=[PROGRESSION_ROUTE, DECISIONS_ROUTE,
                                                 ATTEMPTS_ROUTE])
    row = record(client, staged, test_settings)
    revision = _revision(db_session_factory, row["id"])
    payload = _progression(client, row["id"], staged.student, test_settings)
    body = {"client_request_id": str(uuid4()), "action": "confirm",
            "reason": "课堂口头确认，人工放行",
            "expected_record_revision": revision,
            "expected_progression_revision": _progression_revision(payload)}
    url = f"/api/v1/labs/records/{row['id']}/stages/stage-1/decisions"
    # 权限：学生与其他教师都不能放行
    assert client.post(url, headers=headers(staged.student, test_settings),
                       json=body).status_code in (403, 404)
    assert client.post(url, headers=headers(staged.other_teacher, test_settings),
                       json=body).status_code in (403, 404)
    # 缺少原因 → 422
    assert client.post(url, headers=headers(staged.teacher, test_settings),
                       json={**body, "reason": ""}).status_code == 422
    confirmed = client.post(url, headers=headers(staged.teacher, test_settings), json=body)
    assert confirmed.status_code in (200, 201), confirmed.text
    after = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(after, "stage-1") == "teacher_confirmed"
    assert _stage_status(after, "stage-2") != "locked"
    # 撤销确认：下游重新锁定，历史保留两条独立决定（含原因）
    revoke_body = {**body, "client_request_id": str(uuid4()), "action": "revoke",
                   "reason": "课堂确认有误，撤销放行",
                   "expected_record_revision": _revision(db_session_factory, row["id"]),
                   "expected_progression_revision": _progression_revision(after)}
    revoked = client.post(url, headers=headers(staged.teacher, test_settings),
                          json=revoke_body)
    assert revoked.status_code in (200, 201), revoked.text
    final = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(final, "stage-1") in {"stale", "available", "failed"}
    assert _stage_status(final, "stage-2") == "locked"
    history = client.get(
        f"/api/v1/labs/records/{row['id']}/stages/stage-1/attempts",
        headers=headers(staged.teacher, test_settings))
    assert history.status_code == 200, history.text
    text = json.dumps(history.json(), ensure_ascii=False)
    assert "课堂口头确认" in text and "课堂确认有误" in text


def test_a22_completion_after_offering_change_is_authorization_rechecked(
        client, app, db_session_factory, test_settings, staged):
    """A22：教师换任/学生退课/授课归档 → 完成回调重新检查当前授权。"""
    _require_routes(app, scenario="A22", routes=[PROGRESSION_ROUTE])
    from app.models.lab import LabStageAttempt, LabStageProgress

    row = record(client, staged, test_settings)
    revision = _revision(db_session_factory, row["id"])
    fake = FakeKernelManager(values_by_cell={"cell-read": _observations_for("stage-1")})
    with _fake_kernel_environment(fake):
        accepted = _post_execute(client, row["id"], "cell-read",
                                 staged.cells_by_id["cell-read"]["source"], revision,
                                 staged.student, test_settings)
    assert accepted.status_code == 202, accepted.text
    execution_id = accepted.json().get("execution_id") or accepted.json().get("id")
    with db_session_factory() as db:
        db.get(CourseOffering, staged.offering_id).status = "archived"
        db.commit()
    from kernel_test_support import drain_execution

    with _fake_kernel_environment(fake):
        drain_execution(db_session_factory, test_settings, execution_id)
    _drain_stage_checks(db_session_factory, test_settings)
    with db_session_factory() as db:
        progress = db.scalar(select(LabStageProgress).where(
            LabStageProgress.record_id == row["id"],
            LabStageProgress.stage_id == "stage-1"))
        assert progress is None or progress.status != "passed", (
            "授课归档后完成回调仍写入了当前通过状态")
        attempts = db.scalars(select(LabStageAttempt).where(
            LabStageAttempt.record_id == row["id"])).all()
        assert all(attempt.status != "passed" for attempt in attempts), (
            "授课归档后完成回调仍把检查写成 passed")


def test_a23_publishing_new_version_keeps_old_and_new_students_on_bound_versions(
        client, app, db_session_factory, test_settings, staged):
    """A23：发布新版本 → 新旧学生各自使用绑定版本（不自动迁移进行中的学生）。"""
    _require_routes(app, scenario="A23", routes=[PROGRESSION_ROUTE])
    from app.models.lab import LabAssessment, LabRecord

    old = record(client, staged, test_settings, staged.student)
    old_payload = _progression(client, old["id"], staged.student, test_settings)
    with db_session_factory() as db:
        source = db.get(LabAssessment, staged.assessment_id)
        version_two_config = copy.deepcopy(source.config)
        version_two_config["progression"]["stages"][0]["title"] = "数据读取与探索（新版）"
        target = LabAssessment(owner_id=source.owner_id, entry_key=source.entry_key,
                               version=2, status="published", config=version_two_config,
                               template_version_id=source.template_version_id,
                               config_hash="e" * 64)
        db.add(target)
        db.flush()
        # 发布到本实验的所有授课实例（每个 offering 有独立 delivery）；进行中的
        # 学生记录保持原绑定，新学生记录按新 delivery 绑定新版本。
        deliveries = db.query(OfferingExperiment).filter_by(
            entry_kind="module", entry_id=staged.module_id).all()
        assert {delivery.offering_id for delivery in deliveries} == {
            staged.offering_id, staged.other_offering_id}
        for delivery in deliveries:
            delivery.assessment_id = target.id
        db.commit()
        target_id = target.id
        assert db.get(LabRecord, old["id"]).assessment_id == staged.assessment_id
    new = record(client, staged, test_settings, staged.other_student)
    with db_session_factory() as db:
        assert db.get(LabRecord, new["id"]).assessment_id == target_id
        assert db.get(LabRecord, old["id"]).assessment_id == staged.assessment_id
    new_payload = _progression(client, new["id"], staged.other_student, test_settings)
    old_titles = {stage.get("title") for stage in _stages(old_payload)}
    new_titles = {stage.get("title") for stage in _stages(new_payload)}
    assert "数据读取与探索（新版）" in new_titles
    assert "数据读取与探索（新版）" not in old_titles


def test_a24_optional_stage_failure_does_not_reduce_required_score(
        client, app, db_session_factory, test_settings, staged):
    """A24：选做未完成、未勾选或代码失败 → 必做评分独立，按规则计算加分。"""
    _require_routes(app, scenario="A24", routes=[PROGRESSION_ROUTE])
    schema_module = importlib.import_module("app.schemas.lab_progression")
    progression = schema_module.LabProgression.model_validate(
        _progression_payload(schema_module))
    # 结构证据（规格 §7.2）：选做加分只绑定选做关，默认零分，总额不超过 100
    optional_ids = {stage.id for stage in progression.stages if not stage.required}
    assert optional_ids == {"stage-5"}
    assert progression.bonus_criteria
    assert {item.stage_id for item in progression.bonus_criteria} <= optional_ids
    assert sum(item.max_score for item in progression.bonus_criteria) <= 100
    try:
        from app.services.lab_grading import compose_grade_totals, evaluate_bonus_criteria
    except ImportError:
        pytest.skip("待实施：lab_grading.evaluate_bonus_criteria/compose_grade_totals（P7）")
    criteria = [item.model_dump() for item in progression.bonus_criteria]
    optional_id = progression.bonus_criteria[0].id
    # 选做未勾选：必做分独立，加分 0（规格 §7.2/§7.3）
    not_selected = evaluate_bonus_criteria(criteria, {}, optional_stage_ids=[])
    assert not_selected["bonus_score"] == 0
    assert not_selected["bonus_items"][0]["status"] == "not_selected"
    assert compose_grade_totals(88, not_selected) == {
        "required_score": 88.0, "bonus_items": not_selected["bonus_items"],
        "bonus_score": 0.0, "max_bonus": 5.0, "total_before_cap": 88.0,
        "final": 88.0, "cap_applied": False}
    # 选做代码失败：只影响加分，必做 88 分不变
    failed = evaluate_bonus_criteria(criteria, {optional_id: {"passed": False}},
                                     optional_stage_ids=["stage-5"])
    assert failed["bonus_items"][0]["status"] == "zero"
    assert compose_grade_totals(88, failed)["final"] == 88.0
    # 选做通过：加分 5，未封顶；必做 98 + 加分 5 → 封顶 100
    passed_bonus = evaluate_bonus_criteria(
        criteria, {optional_id: {"passed": True, "message": "K 值选择完成"}},
        optional_stage_ids=["stage-5"])
    assert passed_bonus["bonus_score"] == 5.0
    composed = compose_grade_totals(98, passed_bonus)
    assert composed["required_score"] == 98.0
    assert composed["total_before_cap"] == 103.0
    assert composed["final"] == 100.0 and composed["cap_applied"] is True
    # 选做未勾选/失败都不改变必做部分：三种情况下 required_score 恒为 88/98
    assert compose_grade_totals(88, failed)["required_score"] == 88.0
    # API 侧：选做未通过时仍锁定，且不影响必做解锁条件（score 计算与状态投影独立）
    row = record(client, staged, test_settings)
    payload = _progression(client, row["id"], staged.student, test_settings)
    assert _stage_status(payload, "stage-5") == "locked"
    assert progression.required_stage_ids() == ["stage-1", "stage-2", "stage-3", "stage-4"]


# ═══════════════════════════════════════════════════════════════
# A26–A28：数据/附件边界与权限
# ═══════════════════════════════════════════════════════════════


def test_a26_data_and_attachment_path_conflict_is_detected_at_publish(
        client, app, db_session_factory, test_settings, staged):
    """A26：原始数据与教学附件路径冲突 → 发布检查定位冲突。

    Setup 走真实链路：教师上传 Iris 数据集（真实校验 worker 转 ready）→ Studio
    教学附件写入同名 `iris.csv` → 保存带 dataset_id 的分关草稿 → 发布必须 422。
    """
    _require_routes(app, scenario="A26", routes=[
        ("PUT", "/api/v1/labs/entries/{kind}/{ident}/assessment"),
        ("POST", "/api/v1/labs/entries/{kind}/{ident}/assessment/publish"),
        ("POST", "/api/v1/labs/notebook-datasets")])
    from app.models import (LabDatasetVersion, StorageObject, StudioAssetManifest,
                            StudioAssetManifestEntry)

    teacher = headers(staged.teacher, test_settings)
    # 1) 真实上传 Iris 原始教学数据，并用真实 worker 完成结构校验
    uploaded = client.post(
        "/api/v1/labs/notebook-datasets", headers=teacher,
        files={"file": ("iris.csv", IRIS_CSV.read_bytes(), "text/csv")},
        data={"name": "Iris 原始教学数据", "task_type": "notebook"})
    assert uploaded.status_code == 202, uploaded.text
    dataset_id = uploaded.json()["id"]
    assert uploaded.json().get("validation_run_id")
    _drain_lab_runs(db_session_factory, test_settings)
    with db_session_factory() as db:
        dataset = db.get(LabDatasetVersion, dataset_id)
        assert dataset is not None, uploaded.text
        if dataset.status != "ready":
            pytest.skip(f"数据集校验 worker 未就绪（status={dataset.status}），"
                        "A26 前置依赖 data-pipeline 校验管线")
    # 2) Studio 教学附件：与数据文件同路径 iris.csv
    with db_session_factory() as db:
        storage_object = StorageObject(
            namespace="studio", object_key=f"conflict-fixture/{uuid4()}/iris.csv",
            backend="local", status="active", original_filename="iris.csv",
            size_bytes=IRIS_CSV.stat().st_size, metadata_json={})
        db.add(storage_object)
        db.flush()
        manifest = StudioAssetManifest(version_id=staged.version_id, revision=1)
        db.add(manifest)
        db.flush()
        db.add(StudioAssetManifestEntry(
            manifest_id=manifest.id, storage_object_id=storage_object.id,
            relative_path="iris.csv"))
        db.commit()
    # 3) 教师保存带 dataset_id 的分关草稿（真实 PUT）
    config = copy.deepcopy(staged.config)
    config["criteria"] = [{
        "id": "analysis", "name": "分析报告", "description": "完成 PCA 与聚类分析",
        "source": "ai", "max_score": 100,
        "levels": [{"id": "zero", "description": "未完成", "points": 0},
                   {"id": "full", "description": "完成", "points": 100}]}]
    config["dataset_id"] = dataset_id
    endpoint = f"/api/v1/labs/entries/module/{staged.module_id}/assessment"
    saved = client.put(endpoint, headers=teacher, json=config)
    assert saved.status_code == 200, saved.text
    assert saved.json()["config"]["dataset_id"] == dataset_id
    # 4) 发布检查必须定位路径冲突（冲突校验先于 baseline/确认门禁）
    published = client.post(endpoint + "/publish", headers=teacher)
    assert published.status_code == 422, published.text
    assert _error_code(published) == "STAGE_CONFIGURATION_INVALID"
    assert "路径冲突" in published.text or "iris.csv" in published.text


def test_a27_malicious_zip_and_object_numpy_are_rejected_in_validation(
        client, app, db_session_factory, test_settings, staged):
    """A27：恶意或超限 ZIP、对象 NumPy 数据 → 校验阶段拒绝。"""
    _require_routes(app, scenario="A27", routes=DATASET_ROUTES)
    teacher = headers(staged.teacher, test_settings)
    upload_url = "/api/v1/labs/notebook-datasets"

    def _zip_bytes(entries):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, payload in entries:
                archive.writestr(name, payload)
        return buffer.getvalue()

    traversal = _zip_bytes([("../evil.csv", "x"), ("iris.csv", IRIS_CSV.read_text())])
    response = client.post(upload_url, headers=teacher, files={
        "file": ("evil.zip", traversal, "application/zip")})
    assert response.status_code in (400, 422), response.text
    duplicate = _zip_bytes([("iris.csv", "a"), ("iris.csv", "b")])
    response = client.post(upload_url, headers=teacher, files={
        "file": ("duplicate.zip", duplicate, "application/zip")})
    assert response.status_code in (400, 422), response.text
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - 依赖缺失时只保留 ZIP 断言
        np = None
    if np is not None:
        payload = io.BytesIO()
        np.save(payload, np.array([{"a": 1}], dtype=object), allow_pickle=True)
        response = client.post(upload_url, headers=teacher, files={
            "file": ("object.npy", payload.getvalue(), "application/octet-stream")})
        assert response.status_code in (400, 422), response.text
        assert _error_code(response) == "LAB_INVALID_DATASET", response.text
        assert "pickle" in response.text.lower() or "object" in response.text.lower()


def test_a28a_student_projection_hides_private_checks_and_reference_answers(
        client, app, db_session_factory, test_settings, staged):
    """A28：学生读取进度时按公开数据与私有资源权限分别处理（不泄露参考/私有判据）。"""
    _require_routes(app, scenario="A28", routes=[PROGRESSION_ROUTE])
    row = record(client, staged, test_settings)
    student = headers(staged.student, test_settings)
    response = client.get(f"/api/v1/labs/records/{row['id']}/progression", headers=student)
    assert response.status_code == 200, response.text
    text = response.text
    assert PRIVATE_CHECK_SCRIPT_MARKER not in text
    assert PRIVATE_REFERENCE_MARKER not in text
    for private_field in ('"minimum"', '"maximum"', '"script"', '"expected_value"',
                          '"reference_cells"', '"check_script"'):
        assert private_field not in text, f"学生投影泄露私有字段 {private_field}"
    teacher_config = client.get(
        f"/api/v1/labs/entries/module/{staged.module_id}/assessment", headers=student)
    assert teacher_config.status_code in (403, 404), teacher_config.text
    teacher_view = client.get(f"/api/v1/labs/entries/module/{staged.module_id}/assessment",
                              headers=headers(staged.teacher, test_settings))
    assert teacher_view.status_code == 200, teacher_view.text


def test_a28b_dataset_download_permissions_follow_binding_and_ownership(
        client, app, db_session_factory, test_settings, staged):
    """A28：数据下载按已绑定实验版本与学生权限提供；无关学生/外班不可读。"""
    _require_routes(app, scenario="A28-数据下载", routes=DATASET_ROUTES)
    student = headers(staged.student, test_settings)
    listing = client.get("/api/v1/labs/notebook-datasets", headers=student)
    assert listing.status_code in (403, 404), listing.text
    stranger = client.get("/api/v1/labs/notebook-datasets/999999", headers=student)
    assert stranger.status_code in (403, 404), stranger.text
    own = client.get("/api/v1/labs/notebook-datasets",
                     headers=headers(staged.teacher, test_settings))
    assert own.status_code == 200, own.text


# ═══════════════════════════════════════════════════════════════
# A31–A32：迁移与旧实验兼容
# ═══════════════════════════════════════════════════════════════


def test_a31_migration_upgrade_from_current_head_has_no_metadata_drift(tmp_path):
    """A31：数据库从当前迁移 head 升级 → 新旧实验均可读取，模型与迁移无漂移。"""
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import create_engine, text

    from migration_stage_support import (assert_head_metadata, historical_schema,
                                         upgrade_to_current_head)

    backend = Path(__file__).resolve().parents[2]
    script = ScriptDirectory.from_config(Config(str(backend / "alembic.ini")))
    current_head = script.get_current_head()
    if current_head == "20261102_0001":
        pytest.skip("待实施：分关模型迁移（P0，当前 head 仍为接手基线 20261102_0001）")
    path = tmp_path / "staged-migration.db"
    historical_schema(path, "20261102_0001")
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO users (id,username,password_hash,role,real_name,status,"
            "session_version,credential_version,must_change_password) "
            "VALUES (999,'migration-legacy-user','unchanged','student','Migration Legacy',"
            "'active',1,1,0)"))
    engine.dispose()
    upgrade_to_current_head(path, stamped_at="20261102_0001")
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        assert_head_metadata(conn)
        assert conn.execute(text(
            "SELECT username FROM users WHERE id=999")).scalar() == "migration-legacy-user"
        tables = {row[0] for row in conn.execute(text(
            "SELECT name FROM sqlite_master WHERE type='table'"))}
        assert {"lab_stage_progress", "lab_stage_attempts", "lab_recoveries",
                "lab_stage_feedback"} <= tables
        assert conn.execute(text("SELECT count(*) FROM lab_assessments")).scalar() == 0
        assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
    engine.dispose()


def test_a32_existing_non_progression_lab_paths_keep_working(
        client, db_session_factory, test_settings, monkeypatch):
    """A32：现有非分关实验 → 既有保存、执行、评分路径通过回归。"""
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        from app.models.lab import LabAssessment

        assessment = db.get(LabAssessment, case.assessment_id)
        assessment.config = {**assessment.config, "check_script": "",
            "reference_cells": [],
            "criteria": [{"id": "point", "source": "cell", "name": "numeric answer",
                          "description": "calculate result", "max_score": 100, "levels": []}],
            "cell_checks": [{"id": "point", "cell_id": "code", "kind": "numeric_close",
                             "variable": "result", "expected_value": 918273,
                             "tolerance": 0.001}]}
        db.commit()
        assert assessment.config.get("progression") is None
    row = record(client, case, test_settings)
    user = headers(case.student, test_settings)
    revision = save(client, row["id"], row["record_revision"], case.student, test_settings,
                    "result=918273")
    checked = client.post(
        f"/api/v1/labs/records/{row['id']}/cells/code/check", headers=user,
        json={"client_request_id": str(uuid4()), "expected_record_revision": revision})
    assert checked.status_code == 202, checked.text
    run_id = checked.json()["id"]
    from app.services.lab_processing import process_run
    from app.services.lab_queue import claim_run

    with db_session_factory() as db:
        claimed = claim_run(db, test_settings)

    def training(**kwargs):
        output = kwargs["work_dir"]
        output.mkdir(parents=True)
        (output / ".platform-cell-evidence.json").write_text(json.dumps({
            "code": {"completed": True, "stdout": "ok",
                     "values": {"point": {"value": 918273}}}}))
        from app.services.lab_runtime import RuntimeResult

        return RuntimeResult(0, "", 1, output, 0.5)

    monkeypatch.setattr("app.services.lab_processing.execute_training", training)
    process_run(db_session_factory, *claimed, test_settings)
    fetched = client.get(f"/api/v1/labs/runs/{run_id}", headers=user)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["result"]["cell_checks"]["point"]["passed"] is True
    assert "918273" not in fetched.text
    overview = client.get(f"/api/v1/labs/records/{row['id']}/overview", headers=user)
    assert overview.status_code == 200, overview.text
