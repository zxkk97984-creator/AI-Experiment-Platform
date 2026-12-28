"""Read-only student-owned submission projections, independent of current enrollment."""
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy import case, func, literal, select, union_all
from sqlalchemy.orm import Session, load_only

from app.models.teaching import CourseOffering, OfferingEnrollment
from app.services.offering_service import offering_read_only
from app.dependencies import get_db, pagination, PaginationParams, require_roles
from app.errors import api_error
from app.models import (AcademicTerm, TeachingClass, Assignment, Chapter, Course, Exam, ExamAnswer, ExamSubmission, ExperimentModule,
                        ExperimentRecord, ExperimentSubmission, JudgeQuestion, Lesson, Submission, User, LabSubmission, LabRun)

router = APIRouter(prefix='/users/me/history', tags=['student-history'])


def history_query(student_id):
    assignment = select(literal('assignment').label('kind'), Submission.id.label('submission_id'),
        JudgeQuestion.title.label('entry_title'), Course.id.label('course_id'), Course.title.label('course_title'),
        Submission.created_at.label('submitted_at'), Submission.grading_status.label('status'),
        case((Submission.grading_status == 'completed', Submission.score), else_=None).label('score')
    ).join(JudgeQuestion, JudgeQuestion.id == Submission.question_id).join(Assignment, Assignment.id == JudgeQuestion.assignment_id
    ).join(Course, Course.id == Assignment.course_id).where(Submission.student_id == student_id)
    exam = select(literal('exam'), ExamSubmission.id, Exam.title, Course.id, Course.title,
        ExamSubmission.submitted_at, ExamSubmission.status,
        case(((ExamSubmission.status == 'graded') & Exam.show_score_after_grading, ExamSubmission.score), else_=None)
    ).join(Exam, Exam.id == ExamSubmission.exam_id).join(Course, Course.id == Exam.course_id
    ).where(ExamSubmission.student_id == student_id, ExamSubmission.status != 'started')
    experiment = select(literal('experiment'), ExperimentSubmission.id,
        func.coalesce(Lesson.title, ExperimentModule.name), Course.id, Course.title, ExperimentSubmission.submitted_at,
        case((LabSubmission.published_grade_id.is_not(None), 'graded'),
             (LabSubmission.submission_id.is_not(None), func.coalesce(LabRun.status, 'submitted')),
             (ExperimentSubmission.reviewed_at.is_not(None) & ExperimentSubmission.score.is_not(None), 'graded'), else_='submitted'),
        case((LabSubmission.published_grade_id.is_not(None), ExperimentSubmission.score),
             ((LabSubmission.submission_id.is_(None)) & ExperimentSubmission.reviewed_at.is_not(None), ExperimentSubmission.score), else_=None)
    ).outerjoin(LabSubmission, LabSubmission.submission_id == ExperimentSubmission.id
    ).outerjoin(LabRun, LabRun.id == LabSubmission.current_run_id
    ).join(ExperimentRecord, ExperimentRecord.id == ExperimentSubmission.record_id
    ).outerjoin(Lesson, Lesson.id == ExperimentRecord.lesson_id).outerjoin(Chapter, Chapter.id == Lesson.chapter_id
    ).outerjoin(CourseOffering, CourseOffering.id == ExperimentRecord.offering_id
    ).outerjoin(Course, Course.id == func.coalesce(CourseOffering.course_id, Chapter.course_id)).outerjoin(ExperimentModule, ExperimentModule.id == ExperimentRecord.module_id
    ).where(ExperimentRecord.student_id == student_id)
    return union_all(assignment, exam, experiment).subquery()


@router.get('')
def list_history(kind: Literal['all', 'assignment', 'exam', 'experiment'] = 'all', course_id: int | None = None,
                 page: PaginationParams = Depends(pagination), db: Session = Depends(get_db),
                 user: User = Depends(require_roles('student'))):
    history = history_query(user.id)
    filters = []
    if kind != 'all':
        filters.append(history.c.kind == kind)
    if course_id is not None:
        filters.append(history.c.course_id == course_id)
    total = db.scalar(select(func.count()).select_from(history).where(*filters).execution_options(teaching_history=True))
    rows = db.execute(select(history).where(*filters).order_by(history.c.submitted_at.desc(), history.c.kind,
                       history.c.submission_id.desc()).offset((page.page - 1) * page.page_size).limit(page.page_size)
                       .execution_options(teaching_history=True)).mappings().all()
    options = db.execute(select(history.c.course_id, history.c.course_title).where(history.c.course_id.is_not(None))
                         .distinct().execution_options(teaching_history=True)).all()
    return {'items': [{**r, 'score_visible': r['score'] is not None} for r in rows], 'total': total,
            'page': page.page, 'page_size': page.page_size,
            'courses': [{'id': r[0], 'name': r[1]} for r in options]}


def _read_only_experiment(db, offering_id, course_id, student_id):
    # This is a display hint for an already-owned submission. Writes must still
    # recheck the current class, term, enrollment and course under their own locks.
    if not offering_id:
        return True
    scope = db.execute(
        select(CourseOffering, AcademicTerm, TeachingClass)
        .select_from(CourseOffering)
        .join(Course, Course.id == CourseOffering.course_id)
        .join(AcademicTerm, AcademicTerm.id == CourseOffering.academic_term_id)
        .outerjoin(TeachingClass, TeachingClass.id == CourseOffering.teaching_class_id)
        .join(OfferingEnrollment, OfferingEnrollment.offering_id == CourseOffering.id)
        .options(load_only(CourseOffering.status, CourseOffering.academic_term_id),
                 load_only(AcademicTerm.status),
                 load_only(TeachingClass.status, TeachingClass.academic_term_id))
        .where(CourseOffering.id == offering_id, Course.id == course_id, Course.status == 'published',
               OfferingEnrollment.student_id == student_id, OfferingEnrollment.status == 'active')
    ).first()
    return scope is None or offering_read_only(*scope)


@router.get('/{kind}/{submission_id}')
def history_detail(kind: Literal['assignment', 'exam', 'experiment'], submission_id: int,
                   db: Session = Depends(get_db), user: User = Depends(require_roles('student'))):
    history = history_query(user.id)
    row = db.execute(select(history).where(history.c.kind == kind, history.c.submission_id == submission_id)
                     .execution_options(teaching_history=True)).mappings().first()
    if row is None:
        raise api_error(404, 'SUBMISSION_NOT_FOUND', '提交记录不存在')
    result = {**row, 'score_visible': row['score'] is not None}
    if kind == 'assignment':
        from app.api.judge import _diagnostic_of
        submission = db.get(Submission, submission_id)
        question = db.get(JudgeQuestion, submission.question_id)
        result['task_route'] = f'/student/assignments/{question.assignment_id}'
        diagnostic = _diagnostic_of(submission) if row['score'] is not None else None
        result.update(
            code=submission.code,
            tests_passed=submission.tests_passed if row['score'] is not None else None,
            tests_total=submission.tests_total if row['score'] is not None else None,
            diagnostic=diagnostic.model_dump() if diagnostic is not None else None,
        )
        # Do not expose raw judge stdout, stderr or hidden-test details.
    elif kind == 'exam':
        exam_submission = db.get(ExamSubmission, submission_id)
        exam = db.scalar(
            select(Exam).where(Exam.id == exam_submission.exam_id)
            .execution_options(teaching_history=True)
        )
        result['task_route'] = f'/student/exams/{exam_submission.exam_id}'
        score_visible = row['score'] is not None
        review_released = bool(exam and exam.review_released_at)
        questions_visible = bool(review_released and exam.show_questions_after_review)
        answer_scores_visible = bool(score_visible and review_released and exam.show_answers_after_review)
        result['review_released'] = review_released
        if questions_visible:
            answers = db.scalars(
                select(ExamAnswer).where(ExamAnswer.submission_id == submission_id).order_by(ExamAnswer.id)
            ).all()
            result['answers'] = [
                {
                    'question_id': a.question_id,
                    'code': a.code_answer,
                    'selected_options': a.selected_options,
                    'text_answers': a.text_answers,
                    'score': a.score if answer_scores_visible else None,
                }
                for a in answers
            ]
        else:
            result['answers'] = []
    else:
        submission = db.get(ExperimentSubmission, submission_id)
        record = submission.record
        # Historical submissions remain readable even when the notebook can no longer open.
        result['read_only'] = _read_only_experiment(db, record.offering_id, row['course_id'], user.id)
        if record.offering_id and result['read_only']:
            result['task_route'] = '/student/feedback'
        else:
            context = f'?offering_id={record.offering_id}' if record.offering_id else ''
            result['task_route'] = (f'/student/courses/{row["course_id"]}/notebook/{record.lesson_id}{context}'
                                    if record.lesson_id else f'/student/experiments/{record.module_id}{context}')
        snapshot = submission.cells_snapshot or {}
        if isinstance(snapshot.get('cells'), dict):
            snapshot = snapshot['cells']
        version = record.template_version
        cells = sorted((c for c in (version.cells if version else []) if not c.get('source_hidden')), key=lambda c:c.get('order', 0))
        result['cells'] = [{'id': c['id'], 'type': c.get('type', 'code'), 'source': snapshot[c['id']],
                            'output': (submission.outputs_snapshot or {}).get(c['id'])} for c in cells if c['id'] in snapshot]
        lab = db.get(LabSubmission, submission.id)
        run = db.get(LabRun, lab.current_run_id) if lab and lab.current_run_id else None
        result['lab_enabled'] = lab is not None
        result['lab_status'] = run.status if run else None
        result['feedback'] = submission.feedback if (lab is None and submission.reviewed_at is not None) or row['score'] is not None else None
        result['attempt_number'] = submission.attempt_number
    return result
