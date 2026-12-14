"""The course experiment leaderboard follows the current teaching roster."""
import pytest

from app.models import CourseOffering, ExperimentRecord, ExperimentSubmission, LabSubmission
from conftest import create_user
from lab_test_support import headers, make_case, record
from test_lab_cell_api import _published


@pytest.mark.parametrize("transfer", [True, False])
def test_class_board_tracks_roster_changes_without_rewriting_history(
    client, db_session_factory, test_settings, transfer,
):
    case = make_case(db_session_factory, test_settings)
    admin = headers(case.admin, test_settings)
    me = headers(case.student, test_settings)
    mate = create_user(db_session_factory, "lab-mate", "student", real_name="转班同学")
    roster = f"/api/v1/offerings/{case.offering_id}/students"
    add = {"student_ids": [mate.id], "reason": "新学期选课"}
    assert client.post(roster, headers=admin, json=add).status_code == 200
    own = record(client, case, test_settings)
    other = record(client, case, test_settings, mate)
    with db_session_factory.begin() as db:
        db.get(CourseOffering, case.offering_id).leaderboard_named = transfer
        _published(db, db.get(ExperimentRecord, own["id"]), case.student, case.assessment_id, 82)
        ident = _published(db, db.get(ExperimentRecord, other["id"]), mate, case.assessment_id, 94)
        grade_id = db.get(LabSubmission, ident).published_grade_id
        assert grade_id

    url = f"/api/v1/labs/records/{own['id']}/leaderboard"

    def board():
        response = client.get(url, headers=me)
        assert response.status_code == 200, response.text
        return [(item["rank"], item["score"], item["is_me"]) for item in response.json()["items"]]

    original = [(1, 94, False), (2, 82, True)]
    assert board() == original
    if transfer:
        moved = client.post(f"{roster}/{mate.id}/transfer", headers=admin,
                            json={"destination_offering_id": case.other_offering_id, "reason": "调整教学班"})
    else:
        moved = client.request("DELETE", f"{roster}/{mate.id}", headers=admin, json={"reason": "退选课程"})
    assert moved.status_code == 200, moved.text
    assert board() == [(1, 82, True)]

    historical = client.get(f"/api/v1/users/me/history/experiment/{ident}", headers=headers(mate, test_settings))
    assert historical.status_code == 200 and historical.json()["score"] == 94
    with db_session_factory() as db:
        assert db.get(ExperimentSubmission, ident).score == 94
        assert db.get(LabSubmission, ident).published_grade_id == grade_id

    if transfer:
        back = client.post(f"/api/v1/offerings/{case.other_offering_id}/students/{mate.id}/transfer",
                           headers=admin, json={"destination_offering_id": case.offering_id, "reason": "转回原班"})
    else:
        back = client.post(roster, headers=admin, json=add)
    assert back.status_code == 200, back.text
    assert board() == original
