"""Catalog facets include all published problems, independent of filtering/pagination."""
from practice_test_support import as_admin, as_student, create_and_publish, problem_payload


def test_available_tags_ignore_page_and_filters_but_exclude_unpublished(client, db_session_factory):
    _, admin = as_admin(client, db_session_factory)
    create_and_publish(client, admin, title="first", tags=["shared", "loops"])
    create_and_publish(client, admin, title="second", tags=["shared", "lists"])
    archived, _ = create_and_publish(client, admin, title="old", tags=["archived-only"])
    response = client.post(f"/api/v1/admin/practice/problems/{archived['id']}/archive", headers=admin)
    assert response.status_code == 200, response.text
    response = client.post("/api/v1/admin/practice/problems", json=problem_payload(title="draft", tags=["draft-only"]), headers=admin)
    assert response.status_code == 201, response.text
    _, student = as_student(client, db_session_factory)
    for params in [{"page_size": 1}, {"search": "first", "tag": "loops"}, {"search": "no-such-problem"}]:
        response = client.get("/api/v1/practice/problems", params=params, headers=student)
        assert response.status_code == 200, response.text
        assert response.json()["meta"]["available_tags"] == ["lists", "loops", "shared"]
