"""Two teacher windows must not both switch the same automatic base to manual."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

from sqlalchemy import event, select

from app.models import LabAssessment, NotebookTemplate, NotebookTemplateVersion
from lab_test_support import headers, make_case


def test_only_one_manual_publish_can_replace_the_selected_base(client, db_session_factory, test_settings):
    case = make_case(db_session_factory, test_settings)
    auth = headers(case.teacher, test_settings)
    url = f"/api/v1/studio/templates/{case.template_id}/publish"
    params = {"manual_base": case.version_id}
    with db_session_factory() as db:
        engine = db.get_bind()
    sqlite = engine.dialect.name == "sqlite"
    waiting, resume = Event(), Event()

    def pause_first(connection, cursor, statement, parameters, context, executemany):
        if waiting.is_set():
            return
        sql = " ".join(statement.lower().split())
        if sqlite:
            if not sql.startswith(("update lab_assessments ", "update notebook_templates ")):
                return
        elif "from notebook_templates " not in sql or "for update" not in sql:
            return
        waiting.set()
        assert resume.wait(15)

    event.listen(engine, "before_cursor_execute", pause_first)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(client.post, url, params=params, headers=auth)
            try:
                assert waiting.wait(10)
                winner = client.post(url, params=params, headers=auth)
                assert winner.status_code == 201, winner.text
            finally:
                resume.set()
            late = pending.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", pause_first)

    assert late.status_code == 409, late.text
    assert late.json()["detail"]["code"] == "VERSION_CHANGED"
    with db_session_factory() as db:
        assert db.get(NotebookTemplate, case.template_id).current_version_id == winner.json()["id"]
        versions = db.scalars(select(NotebookTemplateVersion.id).where(
            NotebookTemplateVersion.template_id == case.template_id
        ).order_by(NotebookTemplateVersion.version_number)).all()
        assert versions == [case.version_id, winner.json()["id"]]
        assert db.scalar(select(LabAssessment.status).where(
            LabAssessment.template_version_id == case.version_id
        )) == "published"
