"""P0 契约测试：分关学习配置 schema、持久化模型与迁移（规格 §6 / ADR-004）。

覆盖三层：

1. ``backend/app/schemas/lab_progression.py`` 的合法/非法配置，以及
   ``LabAssessmentConfig`` 的 progression 互斥规则；
2. 模型与状态常量导出、唯一约束命名、扩展列；
3. 迁移 ``20261102_0002`` 的 revision 链、隔离 SQLite 上 upgrade/downgrade，
   以及临时文件库全链迁移到当前 head 后新 revision 的往返与 ORM 元数据一致性。
"""
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

pytestmark = pytest.mark.no_auto_env_seed

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION_PATH = (
    BACKEND_DIR / "alembic" / "versions" / "20261102_0002_lab_progression_contract.py"
)
PREV_REVISION = "20261102_0001"
NEW_REVISION = "20261102_0002"

NEW_TABLES = (
    "lab_stage_attempts",
    "lab_stage_progress",
    "lab_recoveries",
    "lab_stage_feedback",
)
KERNEL_EXECUTION_COLUMNS = ("stage_id", "evidence", "evidence_digest")
LAB_RECORD_COLUMNS = (
    "progression_revision",
    "kernel_generation",
    "runtime_state",
    "active_recovery_id",
)


# ── 合法配置样例（Iris 验收实验的简化版，覆盖全部 8 种检查 kind） ────────────


def iris_progression() -> dict:
    return {
        "schema_version": 1,
        "mode": "linear",
        "stages": [
            {
                "id": "stage-1",
                "title": "数据读取与探索",
                "cell_ids": ["c1", "c2"],
                "required": True,
                "check_ids": ["k1", "k2"],
                "report_cell_ids": ["c2"],
                "timeout_seconds": 120,
            },
            {
                "id": "stage-2",
                "title": "PCA 降维",
                "cell_ids": ["c3", "c4"],
                "required": True,
                "check_ids": ["k3"],
                "report_cell_ids": [],
            },
            {
                "id": "stage-3",
                "title": "降维后聚类",
                "cell_ids": ["c5"],
                "required": True,
                "check_ids": ["k4", "k5"],
                "report_cell_ids": [],
            },
            {
                "id": "stage-4",
                "title": "原始特征聚类",
                "cell_ids": ["c6"],
                "required": True,
                "check_ids": ["k6"],
                "report_cell_ids": [],
            },
            {
                "id": "stage-5",
                "title": "K 值选择（选做）",
                "cell_ids": ["c7"],
                "required": False,
                "check_ids": ["k7"],
                "report_cell_ids": [],
            },
        ],
        "checks": [
            {
                "id": "k1",
                "stage_id": "stage-1",
                "cell_id": "c1",
                "kind": "numeric_range",
                "variable": "n_rows",
                "minimum": 150,
                "maximum": 150,
                "message_pass": "数据集行数正确",
                "message_fail": "请确认读取的是完整 Iris 数据",
            },
            {
                "id": "k2",
                "stage_id": "stage-1",
                "cell_id": "c1",
                "kind": "table",
                "variable": "df",
                "table_columns": [
                    "sepal_length",
                    "sepal_width",
                    "petal_length",
                    "petal_width",
                    "species",
                ],
                "minimum_rows": 150,
                "maximum_rows": 150,
                "expected_dtypes": {"species": "object"},
            },
            {
                "id": "k3",
                "stage_id": "stage-2",
                "cell_id": "c3",
                "kind": "shape",
                "variable": "X_pca",
                "shape": [150, 2],
            },
            {
                "id": "k4",
                "stage_id": "stage-3",
                "cell_id": "c5",
                "kind": "array",
                "variable": "labels",
                "array_kind": "labels",
                "expected_length": 150,
                "expected_unique": 3,
            },
            {
                "id": "k5",
                "stage_id": "stage-3",
                "cell_id": "c5",
                "kind": "plot",
                "plot_kind": "image",
                "expected_annotations": ["簇", "PCA"],
            },
            {
                "id": "k6",
                "stage_id": "stage-4",
                "cell_id": "c6",
                "kind": "numeric_close",
                "variable": "ari",
                "expected_value": 0.43,
                "tolerance": 0.05,
            },
            {
                "id": "k7",
                "stage_id": "stage-5",
                "cell_id": "c7",
                "kind": "python",
                "variable": "inertias",
                "script": "result = {'passed': len(value) == 9}",
            },
        ],
        "reference": {
            "status": "matched",
            "cell_map": [{"stage_id": "stage-1", "reference_cell_ids": ["r1", "r2"]}],
            "candidates": [{"cell_id": "c9", "title": "数据读取", "similarity": 0.82}],
        },
        "feedback": {
            "enabled": True,
            "criteria": [
                {
                    "id": "f1",
                    "name": "解释",
                    "description": "解释保留两个主成分的理由",
                }
            ],
        },
        "bonus_criteria": [
            {
                "id": "b1",
                "name": "K 值选择",
                "description": "比较惯性与轮廓系数",
                "stage_id": "stage-5",
                "max_score": 10,
                "levels": [
                    {"id": "l0", "description": "未完成", "points": 0},
                    {"id": "l1", "description": "完成", "points": 10},
                ],
            }
        ],
        "runtime": {
            "timeout_seconds": 3600,
            "idle_reclaim_seconds": 900,
            "device": "cpu",
            "environment_version_id": None,
        },
    }


def _minimal_progression(stage_count: int = 1, check_count_per_stage: int = 1) -> dict:
    stages = []
    checks = []
    for index in range(stage_count):
        stage_id = f"stage-{index + 1}"
        check_ids = [f"k{index + 1}-{n + 1}" for n in range(check_count_per_stage)]
        stages.append(
            {
                "id": stage_id,
                "title": f"关卡 {index + 1}",
                "cell_ids": [f"c{index + 1}"],
                "required": True,
                "check_ids": check_ids,
            }
        )
        for check_id in check_ids:
            checks.append(
                {
                    "id": check_id,
                    "stage_id": stage_id,
                    "cell_id": f"c{index + 1}",
                    "kind": "numeric_range",
                    "variable": "value",
                    "minimum": 0,
                    "maximum": 1,
                }
            )
    return {"stages": stages, "checks": checks}


# ── 1. schema：合法配置 ─────────────────────────────────────────────────────


def test_valid_progression_round_trips_through_json():
    from app.schemas.lab_progression import LabProgression

    progression = LabProgression.model_validate(iris_progression())
    assert progression.schema_version == 1
    assert progression.mode == "linear"
    assert progression.stage_ids() == [
        "stage-1",
        "stage-2",
        "stage-3",
        "stage-4",
        "stage-5",
    ]
    assert progression.required_stage_ids() == [
        "stage-1",
        "stage-2",
        "stage-3",
        "stage-4",
    ]
    assert progression.optional_stage_ids() == ["stage-5"]
    assert [check.id for check in progression.checks_for_stage("stage-3")] == ["k4", "k5"]
    assert progression.stage_for_cell("c4").id == "stage-2"
    assert progression.stage_for_cell("c99") is None
    assert progression.reference.status == "matched"
    assert progression.bonus_criteria[0].max_score == 10
    # 教师端保存 → 学生端读取的 JSON 往返必须稳定
    dumped = progression.model_dump(mode="json")
    assert LabProgression.model_validate(dumped) == progression


def test_progression_defaults_are_offline_compatible():
    from app.schemas.lab_progression import LabProgression

    progression = LabProgression.model_validate(_minimal_progression())
    assert progression.feedback.enabled is False
    assert progression.feedback.criteria == []
    assert progression.reference is None
    assert progression.bonus_criteria == []
    assert progression.runtime.timeout_seconds == 7200
    assert progression.runtime.idle_reclaim_seconds == 900
    assert progression.runtime.device == "cpu"
    assert progression.runtime.environment_version_id is None
    check = progression.checks[0]
    assert check.required is True
    assert check.message_pass == "检查通过"
    assert check.message_fail == "尚未满足本关要求"
    assert check.student_hint == ""
    assert check.array_kind == "values"
    assert check.plot_kind == "image"


@pytest.mark.parametrize(
    "kind,overrides",
    [
        ("numeric_range", {"variable": "n_rows", "minimum": 1, "maximum": 150}),
        ("numeric_close", {"variable": "ari", "expected_value": 0.43}),
        ("shape", {"variable": "X_pca", "shape": [150, 2]}),
        ("stdout", {"expected_output": "accuracy=0.97", "stdout_mode": "contains"}),
        (
            "table",
            {
                "variable": "df",
                "table_columns": ["a", "b"],
                "minimum_rows": 1,
                "maximum_rows": 10,
                "expected_dtypes": {"a": "float64"},
            },
        ),
        (
            "array",
            {"variable": "labels", "array_kind": "labels", "expected_length": 150},
        ),
        ("plot", {"plot_kind": "image", "expected_annotations": ["PCA"]}),
        ("python", {"script": "result = {'passed': True}"}),
    ],
)
def test_each_supported_check_kind_validates(kind, overrides):
    from app.schemas.lab_progression import LabProgression

    data = _minimal_progression()
    rule = {
        "id": "k1-1",
        "stage_id": "stage-1",
        "cell_id": "c1",
        "kind": kind,
        **overrides,
    }
    data["checks"] = [rule]
    progression = LabProgression.model_validate(data)
    assert progression.checks[0].kind == kind


def test_resolve_trigger_cell_id_uses_last_code_cell():
    from app.schemas.lab_progression import LabProgression, resolve_trigger_cell_id

    stage = LabProgression.model_validate(iris_progression()).stages[0]
    assert resolve_trigger_cell_id(stage, {"c1", "c2"}) == "c2"
    assert resolve_trigger_cell_id(stage, ["c1"]) == "c1"
    assert resolve_trigger_cell_id(stage, ["c9"]) is None


# ── 2. schema：非法配置 ─────────────────────────────────────────────────────


def _mutate(mutator):
    def _apply() -> dict:
        data = copy.deepcopy(iris_progression())
        mutator(data)
        return data

    return _apply


def _no_required_stage(data):
    for stage in data["stages"]:
        stage["required"] = False


def _optional_stage_before_required(data):
    data["stages"].insert(0, data["stages"].pop())


def _duplicate_stage_id(data):
    data["stages"][1]["id"] = "stage-1"


def _duplicate_check_id(data):
    data["checks"][1]["id"] = "k1"


def _check_unknown_stage(data):
    data["checks"][0]["stage_id"] = "stage-x"


def _stage_check_ids_mismatch(data):
    data["stages"][0]["check_ids"].append("k9")


def _required_stage_without_required_check(data):
    for check in data["checks"]:
        if check["stage_id"] == "stage-1":
            check["required"] = False


def _overlapping_cells(data):
    data["stages"][1]["cell_ids"].append("c2")


def _check_cell_outside_stage(data):
    data["checks"][0]["cell_id"] = "c4"


def _report_cell_outside_stage(data):
    data["stages"][0]["report_cell_ids"] = ["c4"]


def _duplicate_report_cells(data):
    data["stages"][0]["report_cell_ids"] = ["c2", "c2"]


def _too_many_stages(data):
    data.clear()
    data.update(_minimal_progression(stage_count=31))


def _too_many_checks(data):
    data.clear()
    data.update(_minimal_progression(stage_count=2, check_count_per_stage=101))


def _invalid_kind(data):
    data["checks"][0]["kind"] = "regex"


def _numeric_range_without_maximum(data):
    del data["checks"][0]["maximum"]


def _numeric_range_inverted(data):
    data["checks"][0]["minimum"] = 200
    data["checks"][0]["maximum"] = 150


def _numeric_close_without_expected(data):
    del data["checks"][5]["expected_value"]


def _shape_empty(data):
    data["checks"][2]["shape"] = []


def _stdout_contains_without_output(data):
    data["checks"][6].update(
        {"kind": "stdout", "stdout_mode": "contains", "expected_output": ""}
    )


def _table_without_columns(data):
    data["checks"][1]["table_columns"] = []


def _table_dtype_column_undeclared(data):
    data["checks"][1]["expected_dtypes"] = {"unknown_column": "int64"}


def _table_rows_inverted(data):
    data["checks"][1]["minimum_rows"] = 200
    data["checks"][1]["maximum_rows"] = 150


def _array_without_variable(data):
    data["checks"][3]["variable"] = ""


def _python_without_script(data):
    data["checks"][6]["script"] = ""


def _bonus_binds_required_stage(data):
    data["bonus_criteria"][0]["stage_id"] = "stage-1"


def _bonus_total_over_100(data):
    data["bonus_criteria"].append(
        {
            "id": "b2",
            "name": "额外加分",
            "description": "超过上限",
            "stage_id": "stage-5",
            "max_score": 95,
        }
    )


def _bonus_levels_mismatch(data):
    data["bonus_criteria"][0]["levels"][1]["points"] = 5


def _bonus_duplicate_id(data):
    data["bonus_criteria"].append(copy.deepcopy(data["bonus_criteria"][0]))


def _reference_unknown_stage(data):
    data["reference"]["cell_map"][0]["stage_id"] = "stage-x"


def _reference_duplicate_candidate(data):
    data["reference"]["candidates"].append(
        copy.deepcopy(data["reference"]["candidates"][0])
    )


def _unknown_top_level_field(data):
    data["unknown_field"] = 1


def _unknown_check_field(data):
    data["checks"][0]["unknown_field"] = 1


def _unsupported_schema_version(data):
    data["schema_version"] = 2


def _unsupported_mode(data):
    data["mode"] = "graph"


INVALID_MUTATORS = {
    "no-required-stage": _no_required_stage,
    "optional-before-required": _optional_stage_before_required,
    "duplicate-stage-id": _duplicate_stage_id,
    "duplicate-check-id": _duplicate_check_id,
    "check-unknown-stage": _check_unknown_stage,
    "stage-check-ids-mismatch": _stage_check_ids_mismatch,
    "required-stage-without-required-check": _required_stage_without_required_check,
    "overlapping-cells": _overlapping_cells,
    "check-cell-outside-stage": _check_cell_outside_stage,
    "report-cell-outside-stage": _report_cell_outside_stage,
    "duplicate-report-cells": _duplicate_report_cells,
    "too-many-stages": _too_many_stages,
    "too-many-checks": _too_many_checks,
    "invalid-kind": _invalid_kind,
    "numeric-range-without-maximum": _numeric_range_without_maximum,
    "numeric-range-inverted": _numeric_range_inverted,
    "numeric-close-without-expected": _numeric_close_without_expected,
    "shape-empty": _shape_empty,
    "stdout-contains-without-output": _stdout_contains_without_output,
    "table-without-columns": _table_without_columns,
    "table-dtype-column-undeclared": _table_dtype_column_undeclared,
    "table-rows-inverted": _table_rows_inverted,
    "array-without-variable": _array_without_variable,
    "python-without-script": _python_without_script,
    "bonus-binds-required-stage": _bonus_binds_required_stage,
    "bonus-total-over-100": _bonus_total_over_100,
    "bonus-levels-mismatch": _bonus_levels_mismatch,
    "bonus-duplicate-id": _bonus_duplicate_id,
    "reference-unknown-stage": _reference_unknown_stage,
    "reference-duplicate-candidate": _reference_duplicate_candidate,
    "unknown-top-level-field": _unknown_top_level_field,
    "unknown-check-field": _unknown_check_field,
    "unsupported-schema-version": _unsupported_schema_version,
    "unsupported-mode": _unsupported_mode,
}

INVALID_MUTATIONS = [
    pytest.param(_mutate(mutator), id=name)
    for name, mutator in INVALID_MUTATORS.items()
]


@pytest.mark.parametrize("mutator", INVALID_MUTATIONS)
def test_invalid_progression_is_rejected(mutator):
    from app.schemas.lab_progression import LabProgression

    with pytest.raises(ValidationError):
        LabProgression.model_validate(mutator())


# ── 3. LabAssessmentConfig 集成与互斥规则 ───────────────────────────────────


def test_assessment_config_accepts_progression_for_notebook():
    from app.schemas.lab import LabAssessmentConfig

    config = LabAssessmentConfig(task_type="notebook", progression=iris_progression())
    assert config.progression is not None
    assert config.progression.stage_ids()[0] == "stage-1"
    # 保存→读取往返（评测草稿 PUT/GET 的载荷形态）
    reloaded = LabAssessmentConfig.model_validate(config.model_dump())
    assert reloaded == config


def test_assessment_config_rejects_progression_for_model_tasks():
    from app.schemas.lab import LabAssessmentConfig

    with pytest.raises(ValidationError, match="仅支持 Notebook"):
        LabAssessmentConfig(
            task_type="tabular_classification", progression=iris_progression()
        )


def test_assessment_config_rejects_progression_with_legacy_cell_checks():
    from app.schemas.lab import LabAssessmentConfig

    with pytest.raises(ValidationError, match="不可与旧 cell_checks 混用"):
        LabAssessmentConfig(
            task_type="notebook",
            cell_checks=[{"id": "c1", "cell_id": "cell-1", "kind": "numeric_range",
                          "variable": "x", "minimum": 0, "maximum": 1}],
            criteria=[
                {
                    "id": "c1",
                    "name": "旧 Cell 检查",
                    "description": "旧路径",
                    "source": "cell",
                    "max_score": 100,
                }
            ],
            progression=iris_progression(),
        )


def test_assessment_config_without_progression_keeps_legacy_path():
    from app.schemas.lab import LabAssessmentConfig

    config = LabAssessmentConfig(
        task_type="notebook",
        cell_checks=[
            {
                "id": "c1",
                "cell_id": "cell-1",
                "kind": "numeric_range",
                "variable": "x",
                "minimum": 0,
                "maximum": 1,
            }
        ],
        criteria=[
            {
                "id": "c1",
                "name": "旧 Cell 检查",
                "description": "旧路径",
                "source": "cell",
                "max_score": 100,
            }
        ],
    )
    assert config.progression is None
    assert len(config.cell_checks) == 1


# ── 4. 模型、状态常量与证据契约 ─────────────────────────────────────────────


def test_new_models_are_exported_with_expected_columns():
    from app.database import Base
    from app.models import (
        KernelExecution,
        LabRecord,
        LabRecovery,
        LabStageAttempt,
        LabStageFeedback,
        LabStageProgress,
    )

    for model in (LabStageAttempt, LabStageProgress, LabRecovery, LabStageFeedback):
        assert model.__tablename__ in Base.metadata.tables

    assert set(KERNEL_EXECUTION_COLUMNS) <= set(KernelExecution.__table__.c.keys())
    assert set(LAB_RECORD_COLUMNS) <= set(LabRecord.__table__.c.keys())
    # evidence 列必须允许 NULL：历史 kernel_executions 行无法用跨方言 JSON 默认值回填
    assert KernelExecution.__table__.c.evidence.nullable is True
    assert KernelExecution.__table__.c.stage_id.nullable is True
    assert KernelExecution.__table__.c.evidence_digest.nullable is True
    assert LabRecord.__table__.c.runtime_state.nullable is False
    assert LabRecord.__table__.c.runtime_state.default.arg == "none"
    assert LabRecord.__table__.c.active_recovery_id.nullable is True


def test_unique_constraints_match_dedupe_contract():
    from app.models import LabRecovery, LabStageAttempt, LabStageFeedback, LabStageProgress

    def unique_names(model) -> set[str]:
        return {
            constraint.name
            for constraint in model.__table__.constraints
            if isinstance(constraint, sa.UniqueConstraint)
        }

    assert "uq_lab_stage_attempt_auto" in unique_names(LabStageAttempt)
    assert "uq_lab_stage_attempt_request" in unique_names(LabStageAttempt)
    assert "uq_lab_stage_progress_record_stage" in unique_names(LabStageProgress)
    assert "uq_lab_recovery_request" in unique_names(LabRecovery)
    assert "uq_lab_recovery_active_record" in unique_names(LabRecovery)
    assert "uq_lab_stage_feedback_digest" in unique_names(LabStageFeedback)


def test_status_and_evidence_constants():
    from app.models.kernel_exec import (
        KERNEL_EVIDENCE_MAX_BYTES,
        KERNEL_EVIDENCE_SCHEMA_VERSION,
        KERNEL_EVIDENCE_STATUSES,
        KERNEL_EVIDENCE_TEXT_LIMIT,
    )
    from app.models.lab import (
        LAB_RUN_STAGE_CHECK,
        LAB_RUN_STAGE_FEEDBACK,
        RECOVERY_STATUSES,
        RUNTIME_STATES,
        STAGE_ATTEMPT_SOURCES,
        STAGE_ATTEMPT_STATUSES,
        STAGE_FEEDBACK_STATUSES,
        STAGE_PROGRESS_STATUSES,
    )

    assert STAGE_PROGRESS_STATUSES == (
        "locked",
        "available",
        "in_progress",
        "failed",
        "passed",
        "teacher_confirmed",
        "stale",
    )
    assert "superseded" in STAGE_ATTEMPT_STATUSES
    assert STAGE_ATTEMPT_SOURCES == ("auto", "manual", "teacher")
    assert RECOVERY_STATUSES == ("queued", "running", "succeeded", "failed", "cancelled")
    assert STAGE_FEEDBACK_STATUSES == ("queued", "running", "ready", "failed", "stale")
    assert RUNTIME_STATES == ("none", "ready", "restore_required", "unavailable")
    assert (LAB_RUN_STAGE_CHECK, LAB_RUN_STAGE_FEEDBACK) == (
        "stage_check",
        "stage_feedback",
    )
    assert KERNEL_EVIDENCE_SCHEMA_VERSION == 1
    assert "kernel_lost" in KERNEL_EVIDENCE_STATUSES
    assert KERNEL_EVIDENCE_MAX_BYTES == 1024 * 1024
    assert KERNEL_EVIDENCE_TEXT_LIMIT == 32 * 1024


def test_model_status_check_constraints_cover_constants():
    from app.models.lab import (
        RECOVERY_STATUSES,
        STAGE_ATTEMPT_STATUSES,
        STAGE_PROGRESS_STATUSES,
    )
    from app.models import LabRecovery, LabStageAttempt, LabStageProgress

    def check_sql(model) -> str:
        return " ".join(
            str(constraint.sqltext)
            for constraint in model.__table__.constraints
            if isinstance(constraint, sa.CheckConstraint)
        )

    progress_sql = check_sql(LabStageProgress)
    for status in STAGE_PROGRESS_STATUSES:
        assert f"'{status}'" in progress_sql
    attempt_sql = check_sql(LabStageAttempt)
    for status in STAGE_ATTEMPT_STATUSES:
        assert f"'{status}'" in attempt_sql
    recovery_sql = check_sql(LabRecovery)
    for status in RECOVERY_STATUSES:
        assert f"'{status}'" in recovery_sql


# ── 5. 迁移：revision 链 + 隔离 SQLite 升降 ─────────────────────────────────


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "lab_progression_migration", MIGRATION_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _minimal_schema(engine) -> None:
    """只创建 upgrade 引用的前置表，不依赖 ORM 模型。"""
    metadata = sa.MetaData()
    sa.Table("users", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table(
        "experiment_records", metadata, sa.Column("id", sa.Integer(), primary_key=True)
    )
    sa.Table(
        "lab_assessments", metadata, sa.Column("id", sa.Integer(), primary_key=True)
    )
    sa.Table("lab_runs", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    sa.Table(
        "kernel_executions",
        metadata,
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("record_id", sa.Integer()),
    )
    sa.Table(
        "lab_records",
        metadata,
        sa.Column("record_id", sa.Integer(), primary_key=True),
        sa.Column("assessment_id", sa.Integer()),
    )
    metadata.create_all(engine)


def _run_upgrade(engine, migration) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()


def _run_downgrade(engine, migration) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.downgrade()


@pytest.fixture()
def engine():
    engine = sa.create_engine("sqlite://", connect_args={"check_same_thread": False})
    _minimal_schema(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def test_migration_revision_chain():
    migration = _load_migration()
    assert migration.revision == NEW_REVISION
    assert migration.down_revision == PREV_REVISION
    assert migration.branch_labels is None
    assert migration.depends_on is None


def test_migration_upgrade_and_downgrade_are_additive(engine):
    migration = _load_migration()
    with engine.begin() as connection:
        connection.execute(
            sa.text("INSERT INTO users (id) VALUES (999)")
        )

    _run_upgrade(engine, migration)

    inspector = sa.inspect(engine)
    tables = set(inspector.get_table_names())
    for table in NEW_TABLES:
        assert table in tables
    kernel_columns = {c["name"] for c in inspector.get_columns("kernel_executions")}
    assert set(KERNEL_EXECUTION_COLUMNS) <= kernel_columns
    record_columns = {c["name"] for c in inspector.get_columns("lab_records")}
    assert set(LAB_RECORD_COLUMNS) <= record_columns
    assert "ix_kernel_executions_stage_id" in {
        index["name"] for index in inspector.get_indexes("kernel_executions")
    }
    assert "uq_lab_stage_progress_record_stage" in {
        constraint["name"]
        for constraint in inspector.get_unique_constraints("lab_stage_progress")
    }
    assert {
        "ck_lab_stage_attempt_status",
        "ck_lab_stage_attempt_source",
        "ck_lab_stage_attempt_decision",
    } <= {
        constraint["name"]
        for constraint in inspector.get_check_constraints("lab_stage_attempts")
    }
    # 迁移不改已有数据
    with engine.connect() as connection:
        assert (
            connection.execute(sa.text("SELECT id FROM users WHERE id = 999")).scalar()
            == 999
        )

    _run_downgrade(engine, migration)

    inspector = sa.inspect(engine)
    assert not (set(NEW_TABLES) & set(inspector.get_table_names()))
    kernel_columns = {c["name"] for c in inspector.get_columns("kernel_executions")}
    assert not (set(KERNEL_EXECUTION_COLUMNS) & kernel_columns)
    assert "ix_kernel_executions_stage_id" not in {
        index["name"] for index in inspector.get_indexes("kernel_executions")
    }
    record_columns = {c["name"] for c in inspector.get_columns("lab_records")}
    assert not (set(LAB_RECORD_COLUMNS) & record_columns)
    with engine.connect() as connection:
        assert (
            connection.execute(sa.text("SELECT id FROM users WHERE id = 999")).scalar()
            == 999
        )


# ── 6. 迁移：临时文件库全链升级后新 revision 往返 ──────────────────────────


def test_full_chain_round_trip_keeps_orm_metadata_in_sync(tmp_path):
    from migration_stage_support import assert_head_metadata, historical_schema, migrate_file

    database_path = tmp_path / "lab_progression_migration.db"
    # base → 迁移 A → seed basic 环境 → 当前 head（含本迁移）；与部署命令一致
    historical_schema(database_path, "head")

    engine = sa.create_engine(f"sqlite:///{database_path}")
    try:
        with engine.begin() as connection:
            tables = set(sa.inspect(connection).get_table_names())
            for table in NEW_TABLES:
                assert table in tables, f"head 缺少新表 {table}"
            kernel_columns = {
                c["name"] for c in sa.inspect(connection).get_columns("kernel_executions")
            }
            assert set(KERNEL_EXECUTION_COLUMNS) <= kernel_columns
            record_columns = {
                c["name"] for c in sa.inspect(connection).get_columns("lab_records")
            }
            assert set(LAB_RECORD_COLUMNS) <= record_columns
            version = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar()
            assert version == NEW_REVISION
            # 与 ORM 元数据一致：只允许仓库既有的 6 条历史 BIGINT 类型差异
            assert_head_metadata(connection)
            assert connection.execute(sa.text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()

    # 回滚一个 revision：新表与新列全部消失，已有表不受影响
    migrate_file(database_path, "downgrade", PREV_REVISION)
    engine = sa.create_engine(f"sqlite:///{database_path}")
    try:
        with engine.begin() as connection:
            tables = set(sa.inspect(connection).get_table_names())
            assert not (set(NEW_TABLES) & tables)
            kernel_columns = {
                c["name"] for c in sa.inspect(connection).get_columns("kernel_executions")
            }
            assert not (set(KERNEL_EXECUTION_COLUMNS) & kernel_columns)
            record_columns = {
                c["name"] for c in sa.inspect(connection).get_columns("lab_records")
            }
            assert not (set(LAB_RECORD_COLUMNS) & record_columns)
            version = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar()
            assert version == PREV_REVISION
    finally:
        engine.dispose()

    # 再次升级：迁移可重复执行
    migrate_file(database_path, "upgrade", "head")
    engine = sa.create_engine(f"sqlite:///{database_path}")
    try:
        with engine.begin() as connection:
            assert set(NEW_TABLES) <= set(sa.inspect(connection).get_table_names())
            assert_head_metadata(connection)
    finally:
        engine.dispose()
