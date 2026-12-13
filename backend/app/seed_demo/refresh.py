"""Refresh local demo activities without deleting student work."""
from datetime import timedelta
import argparse
import time

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import (Assignment, Exam, ExperimentModule, LabRun, NotebookTemplate, User)
from app.models.teaching import OfferingExperiment
from app.schemas.lab import LabAssessmentConfig
from app.services import lab_assessment_service as labs
from app.services.time_utils import utc_now
from .exams import _ensure_exam, _ensure_questions
from .marks import mark, marked_ids

NAME = '分关实验：拟合直线与预测'
CHECK = """import json
from pathlib import Path
data = json.loads(Path('/evidence/evidence.json').read_text())
cells = {c['id']: c.get('source', '') for c in data['cells']}
# The required numeric stage checks independently verify execution.
result = {k: {'passed': bool(cells.get(k, '').strip()), 'message': '检查代码提交情况'}
          for k in ('fit', 'predict')}
Path('/output/checks.json').write_text(json.dumps(result))
"""


def refresh_window(db, teacher):
    now = utc_now()
    challenge = db.scalar(select(Assignment).where(
        Assignment.id.in_(marked_ids(db, 'assignments')),
        Assignment.title == '拓展挑战：正数求和限时赛', Assignment.status == 'published'))
    from app.services.time_utils import as_utc
    if challenge and challenge.due_at and as_utc(challenge.due_at) <= now:
        challenge.due_at = now + timedelta(days=7)
    for delivery in db.scalars(select(OfferingExperiment).where(
            OfferingExperiment.id.in_(marked_ids(db, 'offering_experiments')),
            OfferingExperiment.status == 'published').order_by(OfferingExperiment.id)):
        if delivery.deadline and as_utc(delivery.deadline) > now:
            break
    else:
        # Reopen only the second seeded notebook, preserving expired examples.
        ids = sorted(marked_ids(db, 'offering_experiments'))
        if len(ids) >= 2:
            delivery = db.get(OfferingExperiment, ids[1])
            if delivery and delivery.status == 'published' and delivery.deadline:
                delivery.deadline = now + timedelta(days=5)

    base = db.scalar(select(Exam).where(
        Exam.id.in_(marked_ids(db, 'exams')), Exam.created_by_id == teacher.id,
        Exam.title.startswith('随堂测验：函数与列表')).order_by(Exam.id.desc()).with_for_update())
    if base is None:
        raise RuntimeError('请先初始化演示课程')
    if base.end_at and base.status == 'published' and not base.review_released_at:
        if as_utc(base.end_at) > now:
            return base
    exam = _ensure_exam(db, base.course, '随堂测验：函数与列表 ' + now.strftime('%Y%m%d-%H%M%S'),
                        now - timedelta(minutes=1), now + timedelta(minutes=90),
                        teacher.id, offering_id=base.offering_id)
    _ensure_questions(db, exam, 'open')
    return exam


def lab_config():
    cells, stages, checks, criteria = [], [], [], []
    for key, title, source, variable, value in [
        ('fit', '拟合过原点的直线', 'x = [1, 2, 3]\ny = [2, 4, 6]\nslope = sum(a*b for a,b in zip(x,y))/sum(a*a for a in x)', 'slope', 2),
        ('predict', '预测 x=5 的结果', 'prediction = slope * 5\nprint(prediction)', 'prediction', 10),
    ]:
        cells.append(dict(id=key, type='code', source=source, order=len(cells),
                          student_editable=True, source_hidden=False))
        stages.append(dict(id=key, title=title, required=True, cell_ids=[key], check_ids=[key]))
        checks.append(dict(id=key, stage_id=key, cell_id=key, kind='numeric_range',
                           variable=variable, minimum=value, maximum=value,
                           message_pass='结果正确', message_fail='请检查计算结果'))
        criteria.append(dict(id=key, name=title, description='完成本关代码并通过数值检查',
                             source='check', max_score=50))
    return LabAssessmentConfig(criteria=criteria, confirmed=True, reference_cells=cells,
                               check_script=CHECK, progression=dict(stages=stages, checks=checks,
                               feedback=dict(enabled=False, criteria=[])))


def publish_lab(db, teacher, offering_id, settings):
    module = db.scalar(select(ExperimentModule).where(ExperimentModule.name == NAME,
        ExperimentModule.id.in_(marked_ids(db, 'experiment_modules'))))
    config = lab_config()
    if not module:
        source = db.scalars(select(NotebookTemplate).where(
            NotebookTemplate.id.in_(marked_ids(db, 'notebook_templates')),
            NotebookTemplate.owner_id == teacher.id, NotebookTemplate.draft_environment_version_id.is_not(None))
            .order_by(NotebookTemplate.id.desc())).first()
        cells = [dict(c) for c in config.reference_cells]
        cells[0]['source'] = 'x = [1, 2, 3]\ny = [2, 4, 6]\n# 计算过原点的最小二乘斜率 slope\nslope = 0'
        cells[1]['source'] = '# 用拟合的斜率预测 x=5 时的值\nprediction = 0\nprint(prediction)'
        template = NotebookTemplate(name=NAME, owner_id=teacher.id, draft_cells=cells,
            draft_metadata={}, draft_revision=1, draft_environment_version_id=source.draft_environment_version_id,
            draft_import_policy_mode='restricted', draft_allowed_imports=[])
        db.add(template)
        db.flush()
        mark(db, 'notebook_templates', template.id)
        module = ExperimentModule(name=NAME, template_id=template.id, owner_id=teacher.id,
                                  status='draft', description='依次完成拟合和预测，两关各 50 分。')
        db.add(module)
        db.flush()
        mark(db, 'experiment_modules', module.id)
    draft, published = labs.get_assessments(db, 'module', module.id)
    if not published:
        draft = labs.save_draft(db, 'module', module.id, teacher, config, settings)
        mark(db, 'lab_assessments', draft.id)
        mark(db, 'notebook_template_versions', draft.template_version_id)
        from app.api.labs import baseline
        baseline('module', module.id, db, teacher, settings)
        db.refresh(draft)
        mark(db, 'lab_runs', draft.validation_run_id)
        db.commit()
        for _ in range(150):
            run = db.get(LabRun, draft.validation_run_id, populate_existing=True)
            db.commit()
            if run.status not in ('queued', 'running', 'recovering'):
                break
            time.sleep(2)
        print('baseline', run.id, run.status, run.error_code)
        db.refresh(draft)
        published = labs.publish_assessment(db, 'module', module.id, teacher, settings)
    row = db.scalar(select(OfferingExperiment).where(OfferingExperiment.offering_id == offering_id,
        OfferingExperiment.entry_kind == 'module', OfferingExperiment.entry_id == module.id))
    if not row:
        row = OfferingExperiment(offering_id=offering_id, entry_kind='module', entry_id=module.id,
            status='published', assessment_id=published.id, template_version_id=published.template_version_id)
        db.add(row)
        db.flush()
        mark(db, 'offering_experiments', row.id)
    print('module', module.id, 'assessment', published.id)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--lab', action='store_true', help='通过正在运行的 Lab Worker 完成试评后发布')
    args = parser.parse_args()
    settings = get_settings()
    from sqlalchemy.engine import make_url
    if settings.environment != 'development' or make_url(settings.database_url).host not in ('localhost', '127.0.0.1'):
        raise SystemExit('只允许在本机开发库执行')
    with SessionLocal() as db:
        teacher = db.scalars(select(User).where(User.username == 'teacher_zhang',
            User.id.in_(marked_ids(db, 'users')))).one()
        exam = refresh_window(db, teacher)
        print('exam', exam.id, exam.end_at)
        db.commit()
        if args.lab:
            publish_lab(db, teacher, exam.offering_id, settings)
            db.commit()


if __name__ == '__main__':
    main()
