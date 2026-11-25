"""分关学习（staged learning）配置契约——规格 §3.1 / §4.3 / §6.1。

`LabAssessmentConfig.progression` 的唯一合法结构。缺失或 ``None`` 时实验走原有
评测路径；存在时必须通过本模块全部校验，否则 API 返回
``422 STAGE_CONFIGURATION_INVALID``。

约定：

- 本模块只描述**配置**（教师侧、随评测版本冻结），不含学生进度与证据；
  进度/证据写入 ``LabStageProgress``、``LabStageAttempt``、``KernelExecution.evidence``。
- 所有 ID（关卡、检查、加分项）在各自命名空间内唯一，字符集与既有
  ``LabCellCheck.id`` 一致：``^[a-zA-Z0-9_-]{1,40}$``。
- ``cell_ids`` 使用 Studio 版本的稳定单元格 ID；Notebook 单元格类型（markdown /
  code）不在本 schema 内，检查触发块由服务端用
  :func:`resolve_trigger_cell_id` 结合版本单元格推导（规格 §3.1）。
- 首期上限：每份实验 30 个关卡、200 个过程检查（§6.1「实施默认」）。
"""
from collections.abc import Iterable
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

# ── 首期上限与默认值（规格 §5.4 / §6.1「实施默认」） ───────────────────────
MAX_STAGES = 30
MAX_STAGE_CHECKS = 200
MAX_CELLS_PER_STAGE = 200
MAX_REPORT_CELLS_PER_STAGE = 50
MAX_FEEDBACK_CRITERIA = 30
MAX_BONUS_CRITERIA = 30
MAX_REFERENCE_CELL_MAP = 30
MAX_REFERENCE_CANDIDATES = 200
MAX_CHECK_MESSAGE_LENGTH = 1000
MAX_SCRIPT_LENGTH = 20000
DEFAULT_RUNTIME_TIMEOUT_SECONDS = 7200
DEFAULT_IDLE_RECLAIM_SECONDS = 900
STAGE_CHECK_KINDS = (
    "numeric_range",
    "numeric_close",
    "shape",
    "stdout",
    "table",
    "array",
    "plot",
    "python",
)

_ID_PATTERN = r"^[a-zA-Z0-9_-]{1,40}$"
# 受限属性选择器：标识符或点分属性路径（如 ``labels_``、``clf.n_iter_``），
# 最多 8 段；不允许下标、调用或任意表达式（规格 §5.2）。
_VARIABLE_PATTERN = r"^(?:[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*){0,7})?$"


def _non_blank_cell_id(value: str) -> str:
    if not value or not value.strip():
        raise ValueError("cell_id 不能为空")
    return value


def _non_blank_text(max_length: int):
    def _validate(value: str) -> str:
        if not value or not value.strip():
            raise ValueError("值不能为空")
        if len(value) > max_length:
            raise ValueError(f"长度不能超过 {max_length}")
        return value

    return _validate


CellId = Annotated[
    str,
    Field(max_length=100),
    AfterValidator(_non_blank_cell_id),
]
NonBlankStr = Annotated[str, AfterValidator(_non_blank_text(120))]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── 运行与反馈配置 ─────────────────────────────────────────────────────────


class LabRuntime(StrictModel):
    """分关实验运行限制（教师可配置，受管理员限额约束）。"""

    timeout_seconds: int = Field(default=DEFAULT_RUNTIME_TIMEOUT_SECONDS, ge=10, le=86400)
    idle_reclaim_seconds: int = Field(default=DEFAULT_IDLE_RECLAIM_SECONDS, ge=60, le=86400)
    device: Literal["cpu", "gpu"] = "cpu"
    environment_version_id: int | None = Field(default=None, gt=0)


class LabFeedbackCriterion(StrictModel):
    """AI 学习反馈的评分维度（不是最终成绩量表）。"""

    id: str = Field(pattern=_ID_PATTERN)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=3000)


class LabFeedbackConfig(StrictModel):
    """AI 学习反馈配置；关闭时只保留手工配置与程序检查（规格 §4.4）。"""

    enabled: bool = False
    criteria: list[LabFeedbackCriterion] = Field(
        default_factory=list, max_length=MAX_FEEDBACK_CRITERIA
    )

    @model_validator(mode="after")
    def unique_criteria(self):
        ids = [criterion.id for criterion in self.criteria]
        if len(set(ids)) != len(ids):
            raise ValueError("学习反馈评分维度 ID 不可重复")
        return self


# ── 关卡与检查规则 ─────────────────────────────────────────────────────────


class LabStage(StrictModel):
    """一个学习关卡：连续单元格区间 + 检查集合（规格 §3.1）。

    - ``cell_ids`` 按 Notebook 顺序排列，区间内可含讲解、可填写 Markdown 和多个代码格。
    - 检查触发块为该关最后一个可执行代码格，由服务端推导，不落库。
    - ``report_cell_ids`` 是本关内需要学生填写/报告的可填写 Markdown 单元格。
    """

    id: str = Field(pattern=_ID_PATTERN)
    title: str = Field(min_length=1, max_length=200)
    cell_ids: list[CellId] = Field(min_length=1, max_length=MAX_CELLS_PER_STAGE)
    required: bool = True
    check_ids: list[str] = Field(default_factory=list, max_length=MAX_STAGE_CHECKS)
    report_cell_ids: list[CellId] = Field(
        default_factory=list, max_length=MAX_REPORT_CELLS_PER_STAGE
    )
    timeout_seconds: int | None = Field(default=None, ge=10, le=86400)

    @model_validator(mode="after")
    def coherent(self):
        if len(set(self.cell_ids)) != len(self.cell_ids):
            raise ValueError(f"关卡 {self.id} 的 cell_ids 不可重复")
        if len(set(self.check_ids)) != len(self.check_ids):
            raise ValueError(f"关卡 {self.id} 的 check_ids 不可重复")
        if len(set(self.report_cell_ids)) != len(self.report_cell_ids):
            raise ValueError(f"关卡 {self.id} 的 report_cell_ids 不可重复")
        orphan_reports = [c for c in self.report_cell_ids if c not in self.cell_ids]
        if orphan_reports:
            raise ValueError(
                f"关卡 {self.id} 的 report_cell_ids 必须属于本关 cell_ids：{orphan_reports}"
            )
        return self


class LabStageCheckRule(StrictModel):
    """过程检查规则（规格 §4.3 / §6.1）。

    规则由教师所有，学生只看到 ``message_pass`` / ``message_fail`` / ``student_hint``。
    每种 ``kind`` 只使用其对应判据字段，其余字段保留默认值即可：

    - ``numeric_range``：``minimum`` / ``maximum``
    - ``numeric_close``：``expected_value`` / ``tolerance``
    - ``shape``：``shape``（非负整数维度）
    - ``stdout``：``expected_output`` / ``stdout_mode``
    - ``table``：``table_columns`` / ``minimum_rows`` / ``maximum_rows`` /
      ``expected_dtypes``（列名 → dtype 字符串）
    - ``array``：``array_kind``（labels / values）/ ``expected_length`` / ``expected_unique``
    - ``plot``：``plot_kind``（image / any）/ ``expected_annotations``
    - ``python``：``script``（隔离检查器执行，返回布尔 ``passed`` 与受限 ``message``）

    校验语义沿用 ``LabCellCheck.coherent()``：与 ``kind`` 相关的判据必须自洽，
    其它 kind 的字段保持默认值即可（不做互斥拒绝，兼容草稿与历史导入）。
    """

    id: str = Field(pattern=_ID_PATTERN)
    stage_id: str = Field(pattern=_ID_PATTERN)
    cell_id: CellId
    kind: Literal[
        "numeric_range",
        "numeric_close",
        "shape",
        "stdout",
        "table",
        "array",
        "plot",
        "python",
    ]
    required: bool = True
    variable: str = Field(default="", pattern=_VARIABLE_PATTERN)
    minimum: float | None = Field(default=None, allow_inf_nan=False)
    maximum: float | None = Field(default=None, allow_inf_nan=False)
    expected_value: float | None = Field(default=None, allow_inf_nan=False)
    tolerance: float = Field(default=1e-6, ge=0, le=1e6, allow_inf_nan=False)
    shape: list[int] = Field(default_factory=list, max_length=8)
    expected_output: str = Field(default="", max_length=10000)
    stdout_mode: Literal["exact", "contains"] = "exact"
    table_columns: list[NonBlankStr] = Field(default_factory=list, max_length=200)
    minimum_rows: int | None = Field(default=None, ge=0)
    maximum_rows: int | None = Field(default=None, ge=0)
    expected_dtypes: dict[str, NonBlankStr] = Field(default_factory=dict)
    array_kind: Literal["labels", "values"] = "values"
    expected_length: int | None = Field(default=None, ge=0)
    expected_unique: int | None = Field(default=None, ge=1)
    plot_kind: Literal["image", "any"] = "image"
    expected_annotations: list[NonBlankStr] = Field(default_factory=list, max_length=20)
    script: str = Field(default="", max_length=MAX_SCRIPT_LENGTH)
    message_pass: str = Field(default="检查通过", max_length=MAX_CHECK_MESSAGE_LENGTH)
    message_fail: str = Field(default="尚未满足本关要求", max_length=MAX_CHECK_MESSAGE_LENGTH)
    student_hint: str = Field(default="", max_length=MAX_CHECK_MESSAGE_LENGTH)

    @model_validator(mode="after")
    def coherent(self):
        if self.kind in {"numeric_range", "numeric_close", "shape", "table", "array"} and not self.variable:
            raise ValueError(f"{self.kind} 检查须声明观察变量")
        if self.kind == "numeric_range":
            if (
                self.minimum is None
                or self.maximum is None
                or self.minimum > self.maximum
            ):
                raise ValueError("数值区间检查须包含有效 minimum ≤ maximum")
        if self.kind == "numeric_close" and self.expected_value is None:
            raise ValueError("近似数值检查须设置 expected_value")
        if self.kind == "shape":
            if not self.shape or any(dimension < 0 for dimension in self.shape):
                raise ValueError("形状检查须声明非负整数维度")
        if self.kind == "stdout" and self.stdout_mode == "contains" and not self.expected_output:
            raise ValueError("包含匹配须设置非空 expected_output")
        if self.kind == "table":
            if not self.table_columns:
                raise ValueError("表格检查须声明期望列集合 table_columns")
            if len(set(self.table_columns)) != len(self.table_columns):
                raise ValueError("表格检查的期望列不可重复")
            if (
                self.minimum_rows is not None
                and self.maximum_rows is not None
                and self.minimum_rows > self.maximum_rows
            ):
                raise ValueError("表格行数下界不得大于上界")
            unknown_dtypes = sorted(set(self.expected_dtypes) - set(self.table_columns))
            if unknown_dtypes:
                raise ValueError(
                    f"expected_dtypes 的列必须属于 table_columns：{unknown_dtypes}"
                )
        if self.kind == "array":
            if len(set(self.expected_annotations)) != len(self.expected_annotations):
                raise ValueError("期望标注不可重复")
        if self.kind == "python" and not self.script.strip():
            raise ValueError("python 检查须填写隔离检查器脚本")
        return self


# ── 参考 Notebook 配对（规格 §4.2；原始参考 cells 复用 reference_cells） ─────


class LabStageReferenceCellMap(StrictModel):
    """一关的参考单元格配对结果。"""

    stage_id: str = Field(pattern=_ID_PATTERN)
    reference_cell_ids: list[CellId] = Field(
        default_factory=list, max_length=MAX_CELLS_PER_STAGE
    )

    @model_validator(mode="after")
    def unique_cell_ids(self):
        if len(set(self.reference_cell_ids)) != len(self.reference_cell_ids):
            raise ValueError(f"关卡 {self.stage_id} 的参考单元格不可重复")
        return self


class LabStageReferenceCandidate(StrictModel):
    """未自动匹配时的候选参考单元格（教师确认前的人工配对依据）。"""

    cell_id: CellId
    title: str = Field(default="", max_length=200)
    similarity: float = Field(default=0, ge=0, le=1, allow_inf_nan=False)


class LabStageReference(StrictModel):
    """参考 Notebook 配对状态；原始参考 cells 继续存放在
    ``LabAssessmentConfig.reference_cells``，不在此重复定义（规格 §4.2）。"""

    status: Literal["pending", "matched", "needs_review"] = "pending"
    cell_map: list[LabStageReferenceCellMap] = Field(
        default_factory=list, max_length=MAX_REFERENCE_CELL_MAP
    )
    candidates: list[LabStageReferenceCandidate] = Field(
        default_factory=list, max_length=MAX_REFERENCE_CANDIDATES
    )


# ── 选做加分（规格 §7.2） ──────────────────────────────────────────────────


class LabBonusLevel(StrictModel):
    """选做加分的评分等级（结构对齐 LabLevel）。"""

    id: str = Field(pattern=_ID_PATTERN)
    description: str = Field(min_length=1, max_length=1500)
    points: float = Field(ge=0, le=100, allow_inf_nan=False)


class LabBonusCriterion(StrictModel):
    """选做加分项：必须绑定选做关卡，加分总额上限 100。"""

    id: str = Field(pattern=_ID_PATTERN)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=3000)
    stage_id: str = Field(pattern=_ID_PATTERN)
    max_score: float = Field(gt=0, le=100, allow_inf_nan=False)
    levels: list[LabBonusLevel] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def coherent(self):
        if not self.levels:
            return self
        if len(self.levels) < 2 or len({level.id for level in self.levels}) != len(
            self.levels
        ):
            raise ValueError(f"选做加分项 {self.id} 至少需要两个唯一等级")
        points = [level.points for level in self.levels]
        if max(points) != self.max_score or min(points) != 0:
            raise ValueError(f"选做加分项 {self.id} 的等级须包含零分与满分 max_score")
        return self


# ── 顶层结构 ───────────────────────────────────────────────────────────────


class LabProgression(StrictModel):
    """``LabAssessmentConfig.progression`` 的完整结构（规格 §6.1）。"""

    schema_version: Literal[1] = 1
    mode: Literal["linear"] = "linear"
    stages: list[LabStage] = Field(min_length=1, max_length=MAX_STAGES)
    checks: list[LabStageCheckRule] = Field(default_factory=list, max_length=MAX_STAGE_CHECKS)
    reference: LabStageReference | None = None
    feedback: LabFeedbackConfig = Field(default_factory=LabFeedbackConfig)
    bonus_criteria: list[LabBonusCriterion] = Field(
        default_factory=list, max_length=MAX_BONUS_CRITERIA
    )
    runtime: LabRuntime = Field(default_factory=LabRuntime)

    @model_validator(mode="after")
    def coherent(self):
        stage_ids = [stage.id for stage in self.stages]
        if len(set(stage_ids)) != len(stage_ids):
            raise ValueError("关卡 ID 不可重复")
        if not any(stage.required for stage in self.stages):
            raise ValueError("分关配置至少需要一个必做关")
        seen_optional = False
        for stage in self.stages:
            if not stage.required:
                seen_optional = True
            elif seen_optional:
                raise ValueError("必做关必须排列在选做关之前")

        check_ids = [check.id for check in self.checks]
        if len(set(check_ids)) != len(check_ids):
            raise ValueError("过程检查 ID 不可重复")

        stages_by_id = {stage.id: stage for stage in self.stages}
        checks_by_stage: dict[str, list[LabStageCheckRule]] = {
            stage.id: [] for stage in self.stages
        }
        for check in self.checks:
            stage = stages_by_id.get(check.stage_id)
            if stage is None:
                raise ValueError(f"检查 {check.id} 引用的关卡 {check.stage_id} 不存在")
            if check.cell_id not in stage.cell_ids:
                raise ValueError(
                    f"检查 {check.id} 关联的单元格 {check.cell_id} 不属于关卡 {check.stage_id}"
                )
            checks_by_stage[check.stage_id].append(check)

        seen_cells: set[str] = set()
        for stage in self.stages:
            own_ids = {check.id for check in checks_by_stage[stage.id]}
            if set(stage.check_ids) != own_ids:
                raise ValueError(
                    f"关卡 {stage.id} 的 check_ids 必须与本关检查定义一致"
                    f"（缺失 {sorted(own_ids - set(stage.check_ids))}，"
                    f"多余 {sorted(set(stage.check_ids) - own_ids)}）"
                )
            if stage.required and not any(
                check.required for check in checks_by_stage[stage.id]
            ):
                raise ValueError(f"必做关 {stage.id} 至少需要一个必做检查")
            for cell_id in stage.cell_ids:
                if cell_id in seen_cells:
                    raise ValueError(f"单元格 {cell_id} 同时属于多个关卡")
                seen_cells.add(cell_id)

        if self.reference is not None:
            mapped_stage_ids = [mapping.stage_id for mapping in self.reference.cell_map]
            if len(set(mapped_stage_ids)) != len(mapped_stage_ids):
                raise ValueError("参考配对 cell_map 的 stage_id 不可重复")
            unknown_stages = sorted(set(mapped_stage_ids) - set(stage_ids))
            if unknown_stages:
                raise ValueError(f"参考配对引用了不存在的关卡：{unknown_stages}")
            candidate_cell_ids = [
                candidate.cell_id for candidate in self.reference.candidates
            ]
            if len(set(candidate_cell_ids)) != len(candidate_cell_ids):
                raise ValueError("参考配对 candidates 的 cell_id 不可重复")

        bonus_ids = [criterion.id for criterion in self.bonus_criteria]
        if len(set(bonus_ids)) != len(bonus_ids):
            raise ValueError("选做加分项 ID 不可重复")
        for criterion in self.bonus_criteria:
            stage = stages_by_id.get(criterion.stage_id)
            if stage is None:
                raise ValueError(
                    f"选做加分项 {criterion.id} 引用的关卡 {criterion.stage_id} 不存在"
                )
            if stage.required:
                raise ValueError(f"选做加分项 {criterion.id} 必须绑定选做关卡")
        if sum(criterion.max_score for criterion in self.bonus_criteria) > 100 + 1e-9:
            raise ValueError("选做加分总额不得超过 100")
        return self

    def stage_ids(self) -> list[str]:
        """按顺序返回关卡 ID（学生端展示顺序以此为准）。"""
        return [stage.id for stage in self.stages]

    def required_stage_ids(self) -> list[str]:
        return [stage.id for stage in self.stages if stage.required]

    def optional_stage_ids(self) -> list[str]:
        return [stage.id for stage in self.stages if not stage.required]

    def checks_for_stage(self, stage_id: str) -> list[LabStageCheckRule]:
        return [check for check in self.checks if check.stage_id == stage_id]

    def stage_for_cell(self, cell_id: str) -> LabStage | None:
        """单元格所属关卡；未归属任何关卡时返回 ``None``（纯讲解可放在关外）。"""
        for stage in self.stages:
            if cell_id in stage.cell_ids:
                return stage
        return None


def resolve_trigger_cell_id(stage: LabStage, code_cell_ids: Iterable[str]) -> str | None:
    """关卡检查触发块 = 本关按 Notebook 顺序最后一个可执行代码格（规格 §3.1）。

    单元格类型由 Studio 版本提供，本 schema 不持久化触发块：学生端只读取服务端
    计算结果，避免草稿与发布版本之间出现两份触发点事实。
    """
    code_ids = set(code_cell_ids)
    for cell_id in reversed(stage.cell_ids):
        if cell_id in code_ids:
            return cell_id
    return None


__all__ = [
    "CellId",
    "DEFAULT_IDLE_RECLAIM_SECONDS",
    "DEFAULT_RUNTIME_TIMEOUT_SECONDS",
    "MAX_BONUS_CRITERIA",
    "MAX_CELLS_PER_STAGE",
    "MAX_CHECK_MESSAGE_LENGTH",
    "MAX_FEEDBACK_CRITERIA",
    "MAX_REFERENCE_CANDIDATES",
    "MAX_REFERENCE_CELL_MAP",
    "MAX_REPORT_CELLS_PER_STAGE",
    "MAX_SCRIPT_LENGTH",
    "MAX_STAGES",
    "MAX_STAGE_CHECKS",
    "STAGE_CHECK_KINDS",
    "LabBonusCriterion",
    "LabBonusLevel",
    "LabFeedbackConfig",
    "LabFeedbackCriterion",
    "LabProgression",
    "LabRuntime",
    "LabStage",
    "LabStageCheckRule",
    "LabStageReference",
    "LabStageReferenceCandidate",
    "LabStageReferenceCellMap",
    "StrictModel",
    "resolve_trigger_cell_id",
]
