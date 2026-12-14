"""Two teacher windows with the same offering, pre-existing grades and a draft makeup."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import select

from app.api import exams, gradebook
from app.models import Exam, ExamSubmission
from app.models.gradebook import Gradebook, GradebookColumn, GradebookSnapshot
from app.services import gradebook_service as grades
from conftest import SynchronousASGIClient
from test_gradebook import API, case, column, exam_source, publish, save, single_config  # noqa: F401
from test_gradebook_templates import create_exam


@pytest.mark.parametrize("first, late", [
    ("link", "configure"), ("link", "disable"),
    ("configure", "link"), ("disable", "link"),
])
def test_makeup_and_original_binding_use_current_state(
    app, client, case, db_session_factory, monkeypatch, first, late,  # noqa: F811
):
    parent, submission = exam_source(db_session_factory, case)
    with db_session_factory() as db:
        db.add(ExamSubmission(exam_id=parent, student_id=case.second.id, status="graded", score=156))
        db.commit()
    book = save(client, case, single_config([column(source_kind="exam", source_id=parent)]))
    published = publish(client, case, book["revision"])
    assert published.status_code == 201, published.text
    snapshot = published.json()
    trial = create_exam(client, case, exam_kind="quiz", title="补考")
    base = f"{API}/offerings/{case.offering}"
    binding = f"{base}/binding/exam/{parent}"
    token = None
    if "disable" in (first, late):
        prompt = client.put(binding, headers=case.headers, json={"enabled": False})
        assert prompt.status_code == 409 and prompt.json()["detail"]["code"] == "GRADEBOOK_BINDING_CONFIRM"
        token = prompt.json()["detail"]["fields"]["confirmation"][0]

    def change(view, action):
        if action == "disable":
            return view.put(binding, headers=case.headers, json={"enabled": False, "confirmation": token})
        if action == "configure":
            return view.put(f"{base}/config", headers=case.headers, json={
                "expected_revision": snapshot["revision"], "categories": single_config([column("manual")]),
            })
        return view.patch(f"/api/v1/exams/{trial}", headers=case.headers, json={
            "makeup_for_id": parent, "makeup_rule": "highest",
        })

    # Pause only after authentication has opened the delayed request's RR snapshot,
    # but before it locks the teacher/offering. Let the other request commit first.
    started, resume = Event(), Event()
    module, name = {
        "configure": (grades, "save_config"),
        "disable": (gradebook, "require_offering"),
        "link": (exams, "require_exam"),
    }[late]
    original = getattr(module, name)

    def pause(*args, **kwargs):
        if not started.is_set():
            started.set()
            assert resume.wait(timeout=25)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, pause)

    def delayed():
        with SynchronousASGIClient(app) as window:
            return change(window, late)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(delayed)
        try:
            assert started.wait(timeout=25)
            other = change(client, first)
            assert other.status_code == 200, other.text
        finally:
            resume.set()
        result = pending.result(timeout=25)
    expected = (409, "MAKEUP_BOUND") if first == "link" else (422, "MAKEUP_INVALID")
    assert result.status_code == expected[0], result.text
    assert result.json()["detail"]["code"] == expected[1]

    with db_session_factory() as db:
        current = db.scalar(select(Gradebook).where(Gradebook.offering_id == case.offering))
        assert current.revision == snapshot["revision"] + (first != "link")
        assert current.published_snapshot_id == snapshot["id"]
        frozen = db.get(GradebookSnapshot, snapshot["id"])
        assert frozen.payload_hash == snapshot["payload_hash"]
        assert [row["final_score"] for row in frozen.payload["rows"]] == ["70.00", "78.00"]
        assert db.get(ExamSubmission, submission).score == 140
        retake = db.get(Exam, trial)
        assert (retake.makeup_for_id, retake.makeup_rule) == (
            (parent, "highest") if first == "link" else (None, None)
        )
        original_column = db.scalar(select(GradebookColumn).where(
            GradebookColumn.gradebook_id == current.id,
            GradebookColumn.source_kind == "exam", GradebookColumn.source_id == parent,
        ))
        if first == "configure":
            assert original_column is None
        else:
            assert original_column.inactive is (first == "disable")
