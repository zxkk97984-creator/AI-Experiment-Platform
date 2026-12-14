"""课程详情与学生首页共用接口；课程/班级筛选必须早于公告截断。"""

from datetime import date, timedelta

from app.models import AcademicTerm
from app.services.dashboard_service import PRIORITY_CAP
import test_school_offerings

school = test_school_offerings.school


def _publish(client, headers, scope, **fields):
    response = client.post("/api/v1/announcements", headers=headers, json={
        "scope": scope, "title": "上课安排", "content": "实验课时间更新。", **fields,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _dashboard(client, headers, **params):
    response = client.get("/api/v1/dashboard/student", headers=headers, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    return {item["id"] for item in body["announcements"]}, body["summary"]["unread_announcement_count"]


def test_course_announcements_are_filtered_before_dashboard_limit(client, school):
    headers = school["headers"]
    course = school["course"]
    first = school["offerings"][0]
    shared = _publish(client, headers["owner"], "course", course_id=course)
    local = _publish(client, headers["owner"], "offering", offering_id=first)
    urgent = {_publish(client, headers["admin"], "global", priority="urgent")
              for _ in range(PRIORITY_CAP)}

    assert _dashboard(client, headers["a"]) == (urgent, PRIORITY_CAP + 2)
    assert _dashboard(client, headers["a"], course_id=course) == ({shared, local}, 2)
    assert client.post(f"/api/v1/announcements/{shared}/read", headers=headers["a"]).status_code == 204
    assert _dashboard(client, headers["a"], course_id=course, offering_id=first) == ({shared, local}, 1)
    assert _dashboard(client, headers["a"]) == (urgent, PRIORITY_CAP + 1)


def test_switching_enrolled_sections_keeps_shared_notice_and_own_unread_count(client, school, db_session_factory):
    headers = school["headers"]
    course = school["course"]
    first = school["offerings"][0]
    # 同课程跨学期重修：两个授课实例均有效，且不违反同学期唯一归属。
    with db_session_factory.begin() as db:
        term = AcademicTerm(code="next", name="重修学期", status="active",
                            start_date=date.today() + timedelta(days=120),
                            end_date=date.today() + timedelta(days=240))
        db.add(term)
        db.flush()
        term_id = term.id
    created = client.post("/api/v1/offerings", headers=headers["admin"], json={
        "course_id": course, "academic_term_id": term_id, "teacher_id": school["users"]["other"].id,
        "code": "NEXT", "name": "重修班",
    })
    assert created.status_code == 201, created.text
    second = created.json()["id"]
    added = client.post(f"/api/v1/offerings/{second}/students", headers=headers["admin"], json={
        "student_ids": [school["users"]["a"].id], "reason": "跨学期重修",
    })
    assert added.status_code == 200, added.text
    shared = _publish(client, headers["owner"], "course", course_id=course)
    a = _publish(client, headers["owner"], "offering", offering_id=first)
    b = _publish(client, headers["other"], "offering", offering_id=second)
    assert client.post(f"/api/v1/announcements/{a}/read", headers=headers["a"]).status_code == 204

    assert _dashboard(client, headers["a"], course_id=course) == ({shared, a, b}, 2)
    assert _dashboard(client, headers["a"], course_id=course, offering_id=first) == ({shared, a}, 1)
    assert _dashboard(client, headers["a"], offering_id=second) == ({shared, b}, 2)
    assert _dashboard(client, headers["b"], course_id=course) == ({shared}, 1)
