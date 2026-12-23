from sqlalchemy.dialects import mysql

from app.models import ExamAnswer, ExamQuestion, JudgeQuestion, Lesson, Submission
from app.models.practice import PracticeSubmission
from app.schemas import ExamQuestionCreate, LessonCreate


def test_wide_text_models_use_mediumtext_on_mysql():
    dialect = mysql.dialect()
    for column in (Lesson.__table__.c.content, ExamQuestion.__table__.c.prompt,
                   ExamQuestion.__table__.c.starter_code, ExamQuestion.__table__.c.hidden_tests,
                   JudgeQuestion.__table__.c.starter_code, JudgeQuestion.__table__.c.hidden_tests,
                   Submission.__table__.c.code, ExamAnswer.__table__.c.code_answer,
                   PracticeSubmission.__table__.c.code):
        assert column.type.compile(dialect=dialect).upper() == "MEDIUMTEXT", column


def test_rich_text_accepts_72kb_and_rejects_above_two_mib():
    text = "a" * 72000
    assert LessonCreate(title="x", content=text).content == text
    assert ExamQuestionCreate(question_type="single_choice", prompt=text).prompt == text
    chinese = "汉" * 30000
    assert ExamQuestionCreate(question_type="single_choice", prompt=chinese).prompt == chinese
    try:
        ExamQuestionCreate(question_type="single_choice", prompt="汉" * 800000)
    except Exception:
        pass
    else:
        raise AssertionError("oversized rich text must be rejected before writing")
