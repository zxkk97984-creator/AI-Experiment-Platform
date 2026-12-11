"""Notebook 分关学习后端闭环测试（Phase 4）。

覆盖：
1. Studio `.ipynb` Markdown 内联图片附件往返（使用真实 Iris 讲义夹具）、MIME 过滤与学生端投影
2. 分关 `baseline` 试跑（必做关执行 + §7.5 #6 反例拒绝 + 选做关独立执行 + `result["stages"]`）
3. 分关 `evaluate` 隔离评分（选做关代码崩溃不影响必做分、满分 100 封顶与 `LabGradeRevision.breakdown` 持久化）
4. DeepSeek AI 接线（`generate-stage-checks` 启用/降级静态推断、`_process_stage_feedback` 成功与失败不阻断过关 A13）
5. 教师端班级分关进度汇总接口（矩阵、统计、权限隔离）
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.config import get_settings
from app.models import (
    Chapter,
    Course,
    ExperimentRecord,
    ExperimentSubmission,
    LabAssessment,
    LabGradeRevision,
    LabRecord,
    LabRun,
    LabStageAttempt,
    LabStageFeedback,
    LabStageProgress,
    LabSubmission,
    Lesson,
    NotebookTemplate,
    NotebookTemplateVersion,
    OfferingExperiment,
)
from app.schemas.studio import StudioCell
from app.services import lab_grading, lab_processing, studio_service
from app.services.lab_queue import claim_run
from app.services.lab_runtime import RuntimeFailure, RuntimeResult
from tests.automated.conftest import (
    auth_header,
    create_user,
    grant_teaching_fixture,
    login,
    seed_basic_environment,
)

IRIS_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "notebook_staged"
    / "实验二 数据降维与Kmeans聚类实践.ipynb"
)
IRIS_REF_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "notebook_staged"
    / "实验二 数据降维与Kmeans聚类实践 - 代码参考.ipynb"
)


# ── 1. Studio Markdown 图片附件往返与安全过滤 ────────────────────────────────


def test_studio_notebook_markdown_attachments_roundtrip_and_student_projection(
    client, db_session_factory
):
    assert IRIS_FIXTURE.is_file(), f"缺少夹具：{IRIS_FIXTURE}"
    raw_bytes = IRIS_FIXTURE.read_bytes()

    imported = studio_service.parse_import(IRIS_FIXTURE.name, raw_bytes)
    target = next((c for c in imported.cells if c["id"] == "068822c8"), None)
    assert target is not None
    assert target["type"] == "markdown"
    assert isinstance(target.get("attachments"), dict)
    assert any("image/png" in mimes for mimes in target["attachments"].values())

    # 导出后再导入：图片附件无损保留
    exported = studio_service.export_notebook(imported.cells, imported.metadata)
    reimported = studio_service.parse_import("roundtrip.ipynb", exported)
    target2 = next((c for c in reimported.cells if c["id"] == "068822c8"), None)
    assert target2 is not None
    assert target2["attachments"] == target["attachments"]

    # 恶意 MIME 被 StudioCell 拒绝，且 code 单元格不允许携带 attachments
    with pytest.raises(ValidationError):
        StudioCell(
            id="md-bad",
            type="markdown",
            source="![x](attachment:a.svg)",
            order=0,
            attachments={"a.svg": {"image/svg+xml": "PHN2Zz48L3N2Zz4="}},
        )
    with pytest.raises(ValidationError):
        StudioCell(
            id="code-bad",
            type="code",
            source="x = 1",
            order=0,
            attachments={"a.png": {"image/png": "iVBORw0KGgo="}},
        )

    # 学生读取实验记录时能拿到 Markdown 单元格的 attachments
    teacher = create_user(db_session_factory, "att_tea", "teacher")
    student = create_user(db_session_factory, "att_stu", "student")
    with db_session_factory() as db:
        seed_basic_environment(db)
        course = Course(title="聚类附件课", status="published", teacher_id=teacher.id)
        db.add(course)
        db.flush()
        ch = Chapter(course_id=course.id, title="第一章", order_index=0)
        db.add(ch)
        db.flush()
        tpl = NotebookTemplate(name="Iris 模板", owner_id=teacher.id, status="published")
        db.add(tpl)
        db.flush()
        ver = NotebookTemplateVersion(
            template_id=tpl.id,
            version_number=1,
            sha256="a" * 64,
            cells=imported.cells,
            cell_order=[c["id"] for c in imported.cells],
            published_by_id=teacher.id,
        )
        db.add(ver)
        db.flush()
        tpl.current_version_id = ver.id
        lesson = Lesson(
            chapter_id=ch.id,
            title="实验二",
            content_type="notebook",
            order_index=0,
            status="published",
            template_id=tpl.id,
        )
        db.add(lesson)
        db.flush()
        offering = grant_teaching_fixture(db, course, student_ids=[student.id])
        db.add(
            OfferingExperiment(
                offering_id=offering.id,
                entry_kind="lesson",
                entry_id=lesson.id,
                template_version_id=ver.id,
                status="published",
            )
        )
        rec = ExperimentRecord(
            student_id=student.id,
            lesson_id=lesson.id,
            offering_id=offering.id,
            scope_key=f"offering:{offering.id}",
            template_version_id=ver.id,
            status="started",
            record_revision=1,
        )
        db.add(rec)
        db.commit()
        rec_id = rec.id

    stu_token, _ = login(client, student.username)
    detail = client.get(f"/api/v1/experiments/records/{rec_id}", headers=auth_header(stu_token))
    assert detail.status_code == 200, detail.text
    out_cell = next(c for c in detail.json()["cells"] if c["id"] == "068822c8")
    assert out_cell["attachments"] == target["attachments"]


# ── 辅助：构造带分关配置的评测与模板 ─────────────────────────────────────────


def _staged_config(*, include_optional: bool = True, python_check: str | None = None) -> dict:
    s1_check_id = "chk_s1_py" if python_check is not None else "chk_s1_shape"
    stages = [
        {
            "id": "s1",
            "title": "第一关：读取与预处理",
            "required": True,
            "cell_ids": ["c_req", "m_rep"],
            "check_ids": [s1_check_id],
            "report_cell_ids": ["m_rep"],
        }
    ]
    checks = []
    if python_check is not None:
        checks.append(
            {
                "id": "chk_s1_py",
                "stage_id": "s1",
                "cell_id": "c_req",
                "kind": "python",
                "required": True,
                "script": python_check,
                "message_pass": "自定义检查通过",
                "message_fail": "自定义检查未通过",
            }
        )
    else:
        checks.append(
            {
                "id": "chk_s1_shape",
                "stage_id": "s1",
                "cell_id": "c_req",
                "kind": "shape",
                "variable": "X",
                "shape": [150, 4],
                "required": True,
                "message_pass": "X 形状正确",
                "message_fail": "X 形状应为 [150, 4]",
            }
        )
    bonus_criteria = []
    if include_optional:
        stages.append(
            {
                "id": "s2_opt",
                "title": "选做关：KMeans 扩展分析",
                "required": False,
                "cell_ids": ["c_opt"],
                "check_ids": ["chk_s2_score"],
                "report_cell_ids": [],
            }
        )
        checks.append(
            {
                "id": "chk_s2_score",
                "stage_id": "s2_opt",
                "cell_id": "c_opt",
                "kind": "numeric_range",
                "variable": "sil",
                "minimum": 0.4,
                "maximum": 1.0,
                "required": True,
                "message_pass": "轮廓系数达标",
                "message_fail": "轮廓系数未达标",
            }
        )
        bonus_criteria.append(
            {
                "id": "bonus_s2",
                "name": "选做扩展加分",
                "description": "完成不同 k 值下的轮廓系数分析",
                "stage_id": "s2_opt",
                "max_score": 20,
            }
        )
    return {
        "task_type": "notebook",
        "requirements": "完成 Iris 降维与聚类实验",
        "grade_selection": "highest",
        "criteria": [
            {
                "id": "crit_req",
                "name": "必做单元格检查",
                "source": "cell",
                "max_score": 100,
            }
        ],
        "cell_checks": [
            {
                "id": "crit_req",
                "cell_id": "c_req",
                "kind": "shape",
                "variable": "X",
                "shape": [150, 4],
            }
        ],
        "progression": {
            "schema_version": 1,
            "mode": "linear",
            "stages": stages,
            "checks": checks,
            "bonus_criteria": bonus_criteria,
            "feedback": {
                "enabled": True,
                "criteria": [
                    {"id": "fb_clarity", "name": "代码清晰度", "description": "变量命名规范、逻辑清楚"},
                    {"id": "fb_report", "name": "实验分析完整性", "description": "能结合输出解释聚类效果"},
                ],
            },
        },
    }


def _seed_staged_lab(db, teacher, student, *, config: dict):
    seed_basic_environment(db)
    course = Course(title="分关实验课", status="published", teacher_id=teacher.id)
    db.add(course)
    db.flush()
    ch = Chapter(course_id=course.id, title="第一章", order_index=0)
    db.add(ch)
    db.flush()
    cells = [
        {"id": "c_req", "type": "code", "source": "X = [[0]*4 for _ in range(150)]", "order": 0, "student_editable": True},
        {"id": "m_rep", "type": "markdown", "source": "答：已完成降维分析", "order": 1, "student_editable": True},
        {"id": "c_opt", "type": "code", "source": "sil = 0.65", "order": 2, "student_editable": True},
    ]
    tpl = NotebookTemplate(name="分关模板", owner_id=teacher.id, status="published")
    db.add(tpl)
    db.flush()
    ver = NotebookTemplateVersion(
        template_id=tpl.id,
        version_number=1,
        sha256="e" * 64,
        cells=cells,
        cell_order=[c["id"] for c in cells],
        published_by_id=teacher.id,
    )
    db.add(ver)
    db.flush()
    tpl.current_version_id = ver.id
    lesson = Lesson(
        chapter_id=ch.id,
        title="分关实验",
        content_type="notebook",
        order_index=0,
        status="published",
        template_id=tpl.id,
    )
    db.add(lesson)
    db.flush()
    offering = grant_teaching_fixture(db, course, student_ids=[student.id])
    assessment = LabAssessment(
        entry_key=f"lesson:{lesson.id}",
        owner_id=teacher.id,
        version=1,
        status="draft",
        config=config,
        template_version_id=ver.id,
        config_hash="h" * 64,
    )
    db.add(assessment)
    db.flush()
    db.add(
        OfferingExperiment(
            offering_id=offering.id,
            entry_kind="lesson",
            entry_id=lesson.id,
            template_version_id=ver.id,
            assessment_id=assessment.id,
            status="published",
        )
    )
    rec = ExperimentRecord(
        student_id=student.id,
        lesson_id=lesson.id,
        offering_id=offering.id,
        scope_key=f"offering:{offering.id}",
        template_version_id=ver.id,
        cells_sources={"c_req": "X = [[0]*4]*150", "m_rep": "答：降维特征保留了主要方差", "c_opt": "sil = 0.68"},
        status="started",
        record_revision=1,
    )
    db.add(rec)
    db.flush()
    db.add(LabRecord(record_id=rec.id, assessment_id=assessment.id, progression_revision=1))
    db.commit()
    return course.id, offering.id, lesson.id, assessment.id, rec.id, ver.id, cells


# ── 2. Staged Baseline 试跑：必做 + 反例验证 + 独立选做 ──────────────────────


def test_staged_baseline_runs_required_negative_and_independent_optional(
    db_session_factory, test_settings, monkeypatch, tmp_path
):
    settings = test_settings.model_copy(update={"lab_work_dir": str(tmp_path / "labwork")})
    teacher = create_user(db_session_factory, "base_tea", "teacher")
    student = create_user(db_session_factory, "base_stu", "student")
    cfg = _staged_config(include_optional=True)

    with db_session_factory() as db:
        _cid, _oid, _lid, assess_id, _rec_id, ver_id, cells = _seed_staged_lab(db, teacher, student, config=cfg)
        run = LabRun(
            kind="baseline",
            owner_id=teacher.id,
            assessment_id=assess_id,
            status="queued",
            snapshot={
                "image_ref": "sha256:" + "1" * 64,
                "assessment_hash": "h" * 64,
                "assessment_config": cfg,
                "template_version_id": ver_id,
                "cells": cells,
            },
        )
        db.add(run)
        db.commit()
        run_id = run.id

    executed_cell_sets: list[list[str]] = []

    def fake_execute_training(**kwargs):
        work_dir = Path(kwargs["work_dir"])
        work_dir.mkdir(parents=True, exist_ok=True)
        cids = [c["id"] for c in kwargs["cells"]]
        executed_cell_sets.append(cids)
        obs = {}
        if "c_req" in cids:
            obs["c_req"] = {
                "completed": True,
                "stdout": "",
                "values": {
                    "crit_req": {"shape": [150, 4]},
                    "chk_s1_shape": {"shape": [150, 4]},
                },
            }
        if "c_opt" in cids:
            obs["c_opt"] = {
                "completed": True,
                "stdout": "",
                "values": {"chk_s2_score": {"value": 0.65}},
            }
        (work_dir / ".platform-cell-evidence.json").write_text(json.dumps(obs), encoding="utf-8")
        return RuntimeResult(exit_code=0, logs="ok", elapsed_seconds=0.42, output_dir=work_dir)

    monkeypatch.setattr(lab_processing, "execute_training", fake_execute_training)
    with db_session_factory() as db:
        claimed = claim_run(db, settings)
        assert claimed is not None
        claimed_id, token = claimed
        assert claimed_id == run_id

    lab_processing.process_run(db_session_factory, run_id, token, settings)

    # 验证执行隔离：第 1 次仅跑必做（不含 c_opt），第 2 次独立跑选做（必做 + c_opt）
    assert executed_cell_sets == [["c_req", "m_rep"], ["c_req", "m_rep", "c_opt"]]

    with db_session_factory() as db:
        finished = db.get(LabRun, run_id)
        assert finished.status == "succeeded", finished.error_message
        stages = finished.result["stages"]
        assert len(stages) == 2
        assert stages[0]["stage_id"] == "s1" and stages[0]["passed"] is True and stages[0]["negative_verified"] is True
        assert stages[1]["stage_id"] == "s2_opt" and stages[1]["passed"] is True and stages[1]["negative_verified"] is True
        assess = db.get(LabAssessment, assess_id)
        assert assess.validated_hash == "h" * 64


def test_staged_baseline_rejects_vacuous_python_rule_that_passes_negative_sample(
    db_session_factory, test_settings, monkeypatch, tmp_path
):
    settings = test_settings.model_copy(update={"lab_work_dir": str(tmp_path / "labwork")})
    teacher = create_user(db_session_factory, "neg_tea", "teacher")
    student = create_user(db_session_factory, "neg_stu", "student")
    cfg = _staged_config(include_optional=False, python_check="print('always pass')")

    with db_session_factory() as db:
        _cid, _oid, _lid, assess_id, _rec_id, ver_id, cells = _seed_staged_lab(db, teacher, student, config=cfg)
        run = LabRun(
            kind="baseline",
            owner_id=teacher.id,
            assessment_id=assess_id,
            status="queued",
            snapshot={
                "image_ref": "sha256:" + "1" * 64,
                "assessment_hash": "h" * 64,
                "assessment_config": cfg,
                "template_version_id": ver_id,
                "cells": cells,
            },
        )
        db.add(run)
        db.commit()
        run_id = run.id

    def fake_execute_training(**kwargs):
        work_dir = Path(kwargs["work_dir"])
        work_dir.mkdir(parents=True, exist_ok=True)
        obs = {"c_req": {"completed": True, "stdout": "", "values": {"crit_req": {"shape": [150, 4]}}}}
        (work_dir / ".platform-cell-evidence.json").write_text(json.dumps(obs), encoding="utf-8")
        return RuntimeResult(exit_code=0, logs="ok", elapsed_seconds=0.2, output_dir=work_dir)

    # 模拟一个无论输入什么都返回 passed=True 的“假检查脚本”
    def fake_execute_check(**kwargs):
        out_dir = Path(kwargs["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "checks.json").write_text(
            json.dumps({"chk_s1_py": {"passed": True, "message": "always ok"}}),
            encoding="utf-8",
        )
        return RuntimeResult(exit_code=0, logs="ok", elapsed_seconds=0.1, output_dir=out_dir)

    monkeypatch.setattr(lab_processing, "execute_training", fake_execute_training)
    monkeypatch.setattr(lab_processing, "execute_check", fake_execute_check)

    with db_session_factory() as db:
        claimed_id, token = claim_run(db, settings)
        assert claimed_id == run_id

    lab_processing.process_run(db_session_factory, run_id, token, settings)

    with db_session_factory() as db:
        finished = db.get(LabRun, run_id)
        assert finished.status == "needs_review"
        assert "未能拒绝错误反例" in (finished.error_message or "")
        assess = db.get(LabAssessment, assess_id)
        assert assess.validated_hash is None


# ── 3. Isolated Evaluate + LabGradeRevision.breakdown 持久化 ─────────────────


@pytest.mark.parametrize("optional_failure", ["execution", "missing_evidence", "cleanup"])
def test_staged_evaluate_isolates_optional_failure_and_persists_breakdown(
    db_session_factory, test_settings, monkeypatch, tmp_path, optional_failure
):
    settings = test_settings.model_copy(update={"lab_work_dir": str(tmp_path / "labwork")})
    teacher = create_user(db_session_factory, "eval_tea", "teacher")
    student = create_user(db_session_factory, "eval_stu", "student")
    cfg = _staged_config(include_optional=True)

    with db_session_factory() as db:
        _cid, _oid, _lid, assess_id, rec_id, ver_id, cells = _seed_staged_lab(db, teacher, student, config=cfg)
        assess = db.get(LabAssessment, assess_id)
        assess.status = "published"
        sub = ExperimentSubmission(
            record_id=rec_id,
            attempt_number=1,
            cells_snapshot={"c_req": "X = [[0]*4]*150", "c_opt": "1 / 0"},
            client_request_id="00000000-0000-4000-8000-000000000001",
        )
        db.add(sub)
        db.flush()
        run = LabRun(
            kind="evaluate",
            owner_id=student.id,
            record_id=rec_id,
            assessment_id=assess_id,
            submission_id=sub.id,
            status="queued",
            snapshot={
                "image_ref": "sha256:" + "1" * 64,
                "assessment_hash": "h" * 64,
                "assessment_config": cfg,
                "template_version_id": ver_id,
                "cells": cells,
                "optional_stage_ids": ["s2_opt"],
            },
        )
        db.add(run)
        db.flush()
        db.add(
            LabSubmission(
                submission_id=sub.id,
                assessment_id=assess_id,
                current_run_id=run.id,
                submission_hash="f" * 64,
            )
        )
        db.commit()
        run_id, sub_id = run.id, sub.id

    def fake_execute_training(**kwargs):
        work_dir = Path(kwargs["work_dir"])
        work_dir.mkdir(parents=True, exist_ok=True)
        cids = [c["id"] for c in kwargs["cells"]]
        # 选做关代码崩溃（exit_code=1），必须被隔离，不能拖垮必做成绩
        if "c_opt" in cids:
            if optional_failure == "cleanup":
                raise RuntimeFailure("cleanup uncertain", "SANDBOX_CLEANUP_FAILED", infrastructure=True)
            return RuntimeResult(exit_code=int(optional_failure == "execution"), logs="",
                                 elapsed_seconds=0.1, output_dir=work_dir)
        obs = {
            "c_req": {
                "completed": True,
                "stdout": "",
                "values": {"crit_req": {"shape": [150, 4]}},
            }
        }
        (work_dir / ".platform-cell-evidence.json").write_text(json.dumps(obs), encoding="utf-8")
        return RuntimeResult(exit_code=0, logs="ok", elapsed_seconds=0.3, output_dir=work_dir)

    monkeypatch.setattr(lab_processing, "execute_training", fake_execute_training)
    with db_session_factory() as db:
        claimed_id, token = claim_run(db, settings)
        assert claimed_id == run_id

    if optional_failure == "cleanup":
        with pytest.raises(RuntimeFailure, match="cleanup uncertain"):
            lab_processing.process_run(db_session_factory, run_id, token, settings)
        with db_session_factory() as db:
            pending = db.get(LabRun, run_id)
            assert pending.status == "running"
            assert pending.lease_token == token
        return

    lab_processing.process_run(db_session_factory, run_id, token, settings)

    with db_session_factory() as db:
        finished = db.get(LabRun, run_id)
        assert finished.status == "succeeded", finished.error_message
        state = db.get(LabSubmission, sub_id)
        grade = db.get(LabGradeRevision, state.published_grade_id)
        assert grade is not None
        assert grade.total == 100.0
        assert grade.breakdown is not None
        assert grade.breakdown["required_score"] == 100.0
        assert grade.breakdown["bonus_score"] == 0.0
        assert grade.breakdown["max_bonus"] == 20.0
        assert grade.breakdown["optional_stage_ids"] == ["s2_opt"]
        assert grade.breakdown["bonus_items"][0]["status"] == "zero"
        read_dict = lab_grading.grade_read(grade)
        assert read_dict["breakdown"] == grade.breakdown


# ── 4. DeepSeek AI 接线：备课规则生成与关后学习反馈 ───────────────────────────


def test_generate_stage_checks_ai_enabled_and_static_fallback(
    app, client, db_session_factory, test_settings, monkeypatch
):
    teacher = create_user(db_session_factory, "ai_chk_tea", "teacher")
    student = create_user(db_session_factory, "ai_chk_stu", "student")
    cfg = _staged_config(include_optional=False)
    ref_parsed = studio_service.parse_import(IRIS_REF_FIXTURE.name, IRIS_REF_FIXTURE.read_bytes())
    cfg["reference_cells"] = [
        {"id": "c_req", "type": "code", "source": "import pandas as pd\ndf = pd.read_csv('./iris.csv')\nX = df.drop('species', axis=1)\n"}
    ]
    with db_session_factory() as db:
        _cid, _oid, lesson_id, _aid, _rid, _vid, _cells = _seed_staged_lab(db, teacher, student, config=cfg)

    tea_token, _ = login(client, teacher.username)

    # 1) AI 关闭时：不再返回 503，优雅降级为静态推断草稿（ai_used=False）
    disabled = test_settings.model_copy(update={"ai_enabled": False})
    app.dependency_overrides[get_settings] = lambda: disabled
    try:
        res = client.post(
            f"/api/v1/labs/entries/lesson/{lesson_id}/assessment/generate-stage-checks",
            json={},
            headers=auth_header(tea_token),
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ai_used"] is False
        assert body["saved"] is False
        assert body["requires_teacher_confirmation"] is True
        assert any(w["code"] == "AI_FALLBACK_STATIC" for w in body["warnings"])
    finally:
        app.dependency_overrides[get_settings] = lambda: test_settings

    # 2) AI 启用时：调用 DeepSeekClient.chat_json，过滤非法 python 规则，返回合法声明式草稿（ai_used=True）
    from app.services import ai_client

    def fake_chat_json(self, messages, **kwargs):
        return {
            "checks": [
                {
                    "id": "ai_shape_1",
                    "stage_id": "s1",
                    "cell_id": "c_req",
                    "kind": "shape",
                    "variable": "X",
                    "shape": [150, 4],
                    "required": True,
                    "message_pass": "X 维度正确",
                    "message_fail": "X 维度不符",
                },
                {
                    "id": "ai_evil_py",
                    "stage_id": "s1",
                    "cell_id": "c_req",
                    "kind": "python",
                    "script": "import os",
                    "required": True,
                },
            ],
            "warnings": [{"code": "AI_NOTE", "message": "请确认样本数与列数"}],
        }

    monkeypatch.setattr(ai_client.DeepSeekClient, "chat_json", fake_chat_json)
    res_ai = client.post(
        f"/api/v1/labs/entries/lesson/{lesson_id}/assessment/generate-stage-checks",
        json={},
        headers=auth_header(tea_token),
    )
    assert res_ai.status_code == 200, res_ai.text
    body_ai = res_ai.json()
    assert body_ai["ai_used"] is True
    assert len(body_ai["checks"]) == 1
    assert body_ai["checks"][0]["id"] == "ai_shape_1"
    assert ref_parsed.cells  # 确认参考夹具可读


def test_stage_feedback_ai_success_and_failure_never_blocks_progress(
    db_session_factory, test_settings, monkeypatch
):
    teacher = create_user(db_session_factory, "fb_tea", "teacher")
    student = create_user(db_session_factory, "fb_stu", "student")
    cfg = _staged_config(include_optional=False)
    cfg["reference_cells"] = [{"id": "c_req", "type": "code", "source": "SECRET_REF_TOKEN = 'DO_NOT_LEAK'"}]

    with db_session_factory() as db:
        _cid, _oid, _lid, assess_id, rec_id, _vid, _cells = _seed_staged_lab(db, teacher, student, config=cfg)
        prog_row = LabStageProgress(
            record_id=rec_id,
            assessment_id=assess_id,
            stage_id="s1",
            status="passed",
            attempt_count=1,
            input_digest="d" * 64,
        )
        db.add(prog_row)
        att = LabStageAttempt(
            record_id=rec_id,
            assessment_id=assess_id,
            stage_id="s1",
            source="auto",
            status="passed",
            input_digest="d" * 64,
            result={"checks": [{"id": "chk_s1_shape", "status": "passed", "message": "X 形状正确"}]},
        )
        db.add(att)
        db.flush()
        fb = LabStageFeedback(
            record_id=rec_id,
            assessment_id=assess_id,
            stage_id="s1",
            status="queued",
            input_digest="d" * 64,
            is_current=True,
        )
        db.add(fb)
        db.flush()
        run = LabRun(
            kind="stage_feedback",
            owner_id=student.id,
            record_id=rec_id,
            assessment_id=assess_id,
            status="queued",
            snapshot={"stage_id": "s1", "attempt_id": att.id, "feedback_id": fb.id},
        )
        db.add(run)
        db.commit()
        run_id, fb_id = run.id, fb.id

    captured_prompts: list[str] = []
    from app.services import ai_client

    def fake_feedback_ai(self, messages, **kwargs):
        captured_prompts.append(json.dumps(messages, ensure_ascii=False))
        return {
            "summary": "数据结构处理清晰，符合实验目标。",
            "strengths": ["特征矩阵维度正确"],
            "suggestions": ["可补充标准化前后均值对比"],
        }

    monkeypatch.setattr(ai_client.DeepSeekClient, "chat_json", fake_feedback_ai)
    with db_session_factory() as db:
        claimed_id, token = claim_run(db, test_settings)
        assert claimed_id == run_id

    lab_processing.process_run(db_session_factory, run_id, token, test_settings)

    # 1) 验证不泄露参考解答
    assert captured_prompts and "SECRET_REF_TOKEN" not in captured_prompts[0]
    with db_session_factory() as db:
        fb_done = db.get(LabStageFeedback, fb_id)
        assert fb_done.status == "ready"
        assert "数据结构处理清晰" in fb_done.content
        assert fb_done.result["strengths"] == ["特征矩阵维度正确"]

    # 2) AI 报错时：反馈标记 failed，但关卡进度依然保持 passed（A13）
    with db_session_factory() as db:
        fb2 = LabStageFeedback(
            record_id=rec_id,
            assessment_id=assess_id,
            stage_id="s1",
            status="queued",
            input_digest="e" * 64,
            is_current=True,
        )
        db.add(fb2)
        db.flush()
        run2 = LabRun(
            kind="stage_feedback",
            owner_id=student.id,
            record_id=rec_id,
            assessment_id=assess_id,
            status="queued",
            snapshot={"stage_id": "s1", "feedback_id": fb2.id},
        )
        db.add(run2)
        db.commit()
        run2_id, fb2_id = run2.id, fb2.id

    def failing_ai(self, messages, **kwargs):
        raise RuntimeError("deepseek timeout")

    monkeypatch.setattr(ai_client.DeepSeekClient, "chat_json", failing_ai)
    with db_session_factory() as db:
        claimed2_id, token2 = claim_run(db, test_settings)
        assert claimed2_id == run2_id

    lab_processing.process_run(db_session_factory, run2_id, token2, test_settings)

    with db_session_factory() as db:
        assert db.get(LabStageFeedback, fb2_id).status == "failed"
        assert db.get(LabRun, run2_id).status == "failed"
        p = db.query(LabStageProgress).filter_by(record_id=rec_id, stage_id="s1").one()
        assert p.status == "passed"


# ── 5. 教师端班级分关进度汇总接口 ─────────────────────────────────────────────


def test_class_progression_summary_matrix_and_authorization(client, db_session_factory):
    teacher = create_user(db_session_factory, "cls_tea", "teacher")
    other_teacher = create_user(db_session_factory, "cls_other_tea", "teacher")
    stu_a = create_user(db_session_factory, "cls_stu_a", "student", real_name="张三")
    stu_b = create_user(db_session_factory, "cls_stu_b", "student", real_name="李四")
    cfg = _staged_config(include_optional=True)

    with db_session_factory() as db:
        _cid, offering_id, lesson_id, assess_id, rec_a_id, _vid, _cells = _seed_staged_lab(
            db, teacher, stu_a, config=cfg
        )
        # 再选入 stu_b（尚未开始实验）
        from app.models import CourseOffering
        from app.services import offering_service

        offering_obj = db.get(CourseOffering, offering_id)
        offering_service.enroll_student(db, offering_obj, stu_b.id, origin="manual")
        assess = db.get(LabAssessment, assess_id)
        assess.status = "published"
        att_fail = LabStageAttempt(
            record_id=rec_a_id,
            assessment_id=assess_id,
            stage_id="s2_opt",
            source="auto",
            status="failed",
            input_digest="x" * 64,
            result={"checks": [{"id": "chk_s2_score", "status": "failed", "message": "轮廓系数未达标"}]},
        )
        db.add(att_fail)
        db.flush()
        db.add_all([
            LabStageProgress(
                record_id=rec_a_id,
                assessment_id=assess_id,
                stage_id="s1",
                status="passed",
                attempt_count=1,
            ),
            LabStageProgress(
                record_id=rec_a_id,
                assessment_id=assess_id,
                stage_id="s2_opt",
                status="failed",
                attempt_count=2,
                latest_attempt_id=att_fail.id,
            ),
        ])
        db.commit()

    tea_token, _ = login(client, teacher.username)
    other_token, _ = login(client, other_teacher.username)
    stu_token, _ = login(client, stu_a.username)

    url = f"/api/v1/labs/offerings/{offering_id}/entries/lesson/{lesson_id}/progression-summary"
    assert client.get(url, headers=auth_header(stu_token)).status_code == 403
    assert client.get(url, headers=auth_header(other_token)).status_code == 403

    res = client.get(url, headers=auth_header(tea_token))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["enabled"] is True
    assert len(data["stages"]) == 2
    assert data["stage_stats"][0]["passed_count"] == 1
    assert data["stage_stats"][0]["not_started_count"] == 1
    assert data["stage_stats"][1]["failed_count"] == 1

    by_name = {row["real_name"]: row for row in data["students"]}
    assert by_name["张三"]["passed_required_count"] == 1
    assert by_name["张三"]["required_total"] == 1
    assert by_name["张三"]["stages"][1]["latest_failed_message"] == "轮廓系数未达标"
    assert by_name["李四"]["record_id"] is None
    assert by_name["李四"]["stages"][0]["status"] == "not_started"
