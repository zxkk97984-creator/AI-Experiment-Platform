"""Two teacher windows with the same offering, automatic exam bindings and draft makeups."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import select

from app.api import exams, gradebook
from app.models import AuditEvent, Exam, ExamSubmission
from app.models.gradebook import Gradebook, GradebookCategory, GradebookColumn, GradebookSnapshot
from app.services import gradebook_service as grades
from conftest import SynchronousASGIClient
from test_gradebook import API, case, column, exam_source, publish, save, single_config  # noqa: F401
from test_gradebook_templates import create_exam


def _after_other_commit(app, client, monkeypatch, hook, first_write, delayed_write):
    module, name = hook
    # Pause only after authentication has opened the delayed request's RR snapshot,
    # but before it locks the teacher/offering. Let the other request commit first.
    started, resume = Event(), Event()
    original = getattr(module, name)

    def pause(*args, **kwargs):
        if not started.is_set():
            started.set()
            assert resume.wait(timeout=25)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, pause)

    def delayed():
        with SynchronousASGIClient(app) as window:
            return delayed_write(window)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(delayed)
        try:
            assert started.wait(timeout=25)
            other = first_write(client)
            assert other.status_code == 200, other.text
        finally:
            resume.set()
        return pending.result(timeout=25)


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
    config_body = {
        "expected_revision": snapshot["revision"], "categories": single_config([column("manual")]),
    }
    config_plan = client.post(f"{base}/config/preflight", headers=case.headers, json=config_body)
    assert config_plan.status_code == 200, config_plan.text
    assert config_plan.json()["requires_confirmation"] is True
    config_token = config_plan.json()["confirmation_token"]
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
                **config_body, "confirmation": config_token,
            })
        return view.patch(f"/api/v1/exams/{trial}", headers=case.headers, json={
            "makeup_for_id": parent, "makeup_rule": "highest",
        })

    module, name = {
        "configure": (grades, "save_config"),
        "disable": (gradebook, "require_offering"),
        "link": (exams, "require_exam"),
    }[late]
    result = _after_other_commit(
        app, client, monkeypatch, (module, name),
        lambda view: change(view, first), lambda view: change(view, late),
    )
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


@pytest.mark.parametrize("initial, repeat", [
    (None, True), (29, True), (None, False), (28, False), (29, False),
])
def test_concurrent_exam_binding_respects_existing_columns_and_capacity(
    app, client, case, db_session_factory, monkeypatch, initial, repeat,  # noqa: F811
):
    first, _ = exam_source(db_session_factory, case)
    second = first if repeat else exam_source(db_session_factory, case)[0]
    if initial is not None:
        config = grades.default_config()
        regular = next(item for item in config if item["key"] == "regular")
        regular["columns"] = [dict(regular["columns"][0], key=f"col-{i}") for i in range(initial)]
        save(client, case, config)

    def enable(view, exam, category="regular"):
        route = f"{API}/offerings/{case.offering}/binding/exam/{exam}"
        return view.put(route, headers=case.headers, json={"enabled": True, "category_key": category})

    result = _after_other_commit(
        app, client, monkeypatch, (gradebook, "require_offering"),
        lambda view: enable(view, first), lambda view: enable(view, second),
    )
    # Only a different task needs another slot. Repeating the 30th is a no-op.
    full = initial == 29 and not repeat
    if full:
        assert result.status_code == 409 and result.json()["detail"]["code"] == "GRADEBOOK_CATEGORY_FULL"
    else:
        assert result.status_code == 200, result.text
    expected = [first] if repeat or full else [first, second]
    # Moving the graded exam is not a retry: the existing confirmation still applies.
    move = enable(client, first, "final")
    assert move.status_code == 409 and move.json()["detail"]["code"] == "GRADEBOOK_BINDING_CONFIRM"
    with db_session_factory() as db:
        book = db.scalar(select(Gradebook).where(Gradebook.offering_id == case.offering))
        assert book.revision == 1 + len(expected)
        category = db.scalar(select(GradebookCategory).where(
            GradebookCategory.gradebook_id == book.id, GradebookCategory.key == "regular",
        ))
        bound = db.scalars(select(GradebookColumn).where(
            GradebookColumn.gradebook_id == book.id, GradebookColumn.source_kind == "exam",
        ).order_by(GradebookColumn.id)).all()
        assert [c.source_id for c in bound] == expected
        assert all(not c.inactive and c.category_id == category.id for c in bound)
        # A newly seeded book starts with one manual column at position zero.
        start = 1 if initial is None else initial
        assert [c.position for c in bound] == list(range(start, start + len(expected)))
        events = db.scalars(select(AuditEvent).where(
            AuditEvent.action == "gradebook.bind", AuditEvent.target_id == str(book.id),
        )).all()
        assert len(events) == len(expected)
