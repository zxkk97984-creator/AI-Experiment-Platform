"""课程编号在新建、重新读取、搜索与修改期间保持一致。"""

import pytest

from conftest import auth_header, create_user, login


@pytest.mark.parametrize("role", ["teacher", "admin"])
def test_course_code_round_trip_and_search(client, db_session_factory, role):
    create_user(db_session_factory, "course-editor", role)
    auth = auth_header(login(client, "course-editor")[0])
    url = "/api/v1/courses"
    code = "CS-101"
    payload = {"title": "基础实验", "code": code, "default_score": 0}
    created = client.post(url, headers=auth, json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["code"] == code
    assert created.json()["default_score"] == 0
    course_id = created.json()["id"]
    item = f"{url}/{course_id}"
    detail = client.get(item, headers=auth)
    assert detail.status_code == 200 and detail.json()["code"] == code
    found = client.get(url, headers=auth, params={"q": code})
    assert found.status_code == 200
    assert [(row["id"], row["code"]) for row in found.json()["items"]] == [(course_id, code)]
    changed = client.patch(item, headers=auth, json={"description": "更新介绍"})
    assert changed.status_code == 200 and changed.json()["code"] == code
    cleared = client.patch(item, headers=auth, json={"code": None})
    assert cleared.status_code == 200 and cleared.json()["code"] is None
    assert client.get(url, headers=auth, params={"q": code}).json()["items"] == []


def test_optional_course_code_storage_limit_for_create_and_update(client, db_session_factory):
    create_user(db_session_factory, "course-creator", "teacher")
    auth = auth_header(login(client, "course-creator")[0])
    url = "/api/v1/courses"
    payload = {"title": "无编号课程"}
    created = client.post(url, headers=auth, json=payload)
    assert created.status_code == 201 and created.json()["code"] is None
    item = f"{url}/{created.json()['id']}"
    code = "课" * 50
    changed = client.patch(item, headers=auth, json={"code": code})
    assert changed.status_code == 200 and changed.json()["code"] == code
    too_long = {"code": code + "1"}
    assert client.post(url, headers=auth, json={**payload, **too_long}).status_code == 422
    assert client.patch(item, headers=auth, json=too_long).status_code == 422
    assert client.get(item, headers=auth).json()["code"] == code
    assert client.get(url, headers=auth).json()["total"] == 1
