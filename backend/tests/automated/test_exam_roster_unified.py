"""专题 03：考试列表/监考/成绩/统计共用同一名单与状态快照。"""

from datetime import timedelta

from conftest import (
    auth_header, create_course_db, create_user, grant_teaching_fixture, login,
)
from app.models import Course, Exam, ExamQuestion, ExamSubmission, User
from app.security import hash_password
from app.services.time_utils import utc_now

API = "/api/v1"


def _bulk_users(factory, specs):
    hashed = hash_password("Passw0rd!")
    with factory() as db:
        users = [
            User(
                username=username, real_name=real_name, role=role,
                status="active", password_hash=hashed,
            )
            for username, real_name, role in specs
        ]
        db.add_all(users)
        db.flush()
        rows = [(user.id, user.username, user.real_name) for user in users]
        db.commit()
        return rows


def _make_base(factory, tag, *, student_count=3, start_delta=-10, end_delta=50,
               exam_kind="quiz", timing_mode="unified", status="published",
               audience_mode="all_enrolled"):
    specs = [(f"{tag}_teacher", f"{tag}教师", "teacher")] + [
        (f"{tag}_s{index:03d}", f"{tag}学生{index:03d}", "student")
        for index in range(student_count)
    ]
    users = _bulk_users(factory, specs)
    teacher_username = users[0][1]
    students = [{"id": row[0], "username": row[1], "real_name": row[2]} for row in users[1:]]
    cid = create_course_db(
        factory, teacher_username=teacher_username, title=f"统一口径课程 {tag}",
        status="published", visibility="class",
    )
    now = utc_now()
    with factory() as db:
        course = db.get(Course, cid)
        offering = grant_teaching_fixture(db, course, [row["id"] for row in students])
        exam = Exam(
            course_id=cid, offering_id=offering.id, title=f"统一口径考试 {tag}",
            status=status, duration_minutes=60, start_at=now + timedelta(minutes=start_delta),
            end_at=now + timedelta(minutes=end_delta), exam_kind=exam_kind,
            timing_mode=timing_mode, audience_mode=audience_mode,
        )
        db.add(exam)
        db.flush()
        exam_id, offering_id = exam.id, offering.id
        db.commit()
    return {
        "teacher_username": teacher_username, "course_id": cid, "offering_id": offering_id,
        "exam_id": exam_id, "students": students, "student_ids": [row["id"] for row in students],
    }


def _headers(client, username):
    token, _ = login(client, username)
    return auth_header(token)


def _list_item(client, headers, course_id, exam_id):
    response = client.get(
        f"{API}/exams", headers=headers,
        params={"course_id": course_id, "page_size": 100},
    )
    assert response.status_code == 200, response.text
    return next(row for row in response.json()["items"] if row["id"] == exam_id)


def _group(snapshot, key):
    return next(group for group in snapshot["groups"] if group["key"] == key)


def _group_signature(snapshot):
    def strip(group):
        item = {
            "key": group["key"], "label": group["label"], "count": group["count"],
            "filter": group["filter"], "included_in_total": group["included_in_total"],
            "exclusive": group["exclusive"],
        }
        if "children" in group:
            item["children"] = [strip(child) for child in group["children"]]
        return item

    return [strip(group) for group in snapshot["groups"]]


def test_sixty_person_snapshot_agrees_across_list_grades_proctor_statistics(client, db_session_factory):
    ctx = _make_base(db_session_factory, "roster60", student_count=60)
    sids, eid, cid = ctx["student_ids"], ctx["exam_id"], ctx["course_id"]
    now = utc_now()
    with db_session_factory() as db:
        db.add_all([
            ExamSubmission(
                exam_id=eid, student_id=sids[0], status="started",
                started_at=now - timedelta(minutes=5), expires_at=now + timedelta(minutes=55),
            ),
            ExamSubmission(
                exam_id=eid, student_id=sids[1], status="graded", score=80.0,
                started_at=now - timedelta(minutes=20), submitted_at=now - timedelta(minutes=10),
                graded_at=now - timedelta(minutes=5),
                grading_version_map={"1": {"version_id": None, "points": 100.0}},
            ),
        ])
        db.commit()
    headers = _headers(client, ctx["teacher_username"])

    expected_status_counts = {
        "scheduled": 0, "ready": 58, "in_progress": 1, "submitted": 0,
        "grading": 0, "review_required": 0, "graded": 1, "missed": 0,
    }
    item = _list_item(client, headers, cid, eid)
    assert item["eligible_count"] == item["expected_count"] == 60
    assert item["not_entered_count"] == 58
    assert item["scheduled_count"] == 0 and item["ready_count"] == 58
    assert item["in_progress_count"] == 1
    assert item["submitted_total"] == item["participant_count"] == item["submitted_count"] == 1
    assert item["submitted_breakdown"] == {
        "submitted": 0, "grading": 0, "review_required": 0, "graded": 1,
    }
    assert item["graded_count"] == 1
    assert item["missed_count"] == 0
    assert item["out_of_roster_count"] == 0
    assert item["total_people_count"] == 60
    assert item["status_counts"] == expected_status_counts
    assert item["as_of"] and item["server_now"]
    assert [group["key"] for group in item["groups"]] == [
        "eligible", "not_entered", "in_progress", "submitted_total", "missed", "out_of_roster",
    ]
    assert _group(item, "eligible")["count"] == 60
    assert _group(item, "eligible")["included_in_total"] is False
    assert _group(item, "not_entered")["count"] == 58
    assert _group(item, "not_entered")["filter"] == {"status": "not_entered"}
    assert [(child["key"], child["count"]) for child in _group(item, "not_entered")["children"]] == [
        ("scheduled", 0), ("ready", 58),
    ]
    assert _group(item, "in_progress")["filter"] == {"status": "in_progress"}
    assert _group(item, "in_progress")["as_of"] == item["as_of"]
    assert [(child["key"], child["count"]) for child in _group(item, "submitted_total")["children"]] == [
        ("submitted", 0), ("grading", 0), ("review_required", 0), ("graded", 1),
    ]
    assert _group(item, "missed")["count"] == 0
    assert _group(item, "out_of_roster")["count"] == 0
    assert _group(item, "out_of_roster")["included_in_total"] is False

    grades = client.get(
        f"{API}/exams/{eid}/grades", headers=headers, params={"page_size": 100},
    )
    assert grades.status_code == 200, grades.text
    body = grades.json()
    summary = body["summary"]
    assert body["total"] == len(body["items"]) == 60
    assert summary["expected_count"] == summary["eligible_count"] == 60
    assert summary["not_entered_count"] == 58
    assert summary["scheduled_count"] == 0 and summary["ready_count"] == 58
    assert summary["in_progress_count"] == 1
    assert summary["submitted_total"] == summary["submitted_count"] == summary["participant_count"] == 1
    assert summary["submitted_breakdown"] == item["submitted_breakdown"]
    assert summary["graded_count"] == 1
    assert summary["missed_count"] == 0
    assert summary["out_of_roster_count"] == 0
    assert summary["total_people_count"] == 60
    assert summary["status_counts"] == expected_status_counts
    assert body["groups"] == summary["groups"]
    assert _group_signature(body) == _group_signature(item)
    assert body["as_of"] == summary["as_of"]
    assert body["exam"]["server_now"] == body["server_now"]
    assert summary["calculable"] is True
    assert summary["pass_rate"] == 100.0
    assert summary["average_percentage"] == 80.0
    assert summary["average_score"] == 80.0

    filter_expectations = {
        "not_entered": 58, "unentered": 58, "ready": 58, "scheduled": 0,
        "in_progress": 1, "submitted_total": 1, "graded": 1, "submitted": 0,
        "entered": 2, "eligible": 60, "out_of_roster": 0, "missed": 0,
    }
    for status_value, expected_total in filter_expectations.items():
        response = client.get(
            f"{API}/exams/{eid}/grades", headers=headers,
            params={"status": status_value, "page_size": 100},
        )
        assert response.status_code == 200, (status_value, response.text)
        filtered = response.json()
        assert filtered["total"] == expected_total, status_value
        assert len(filtered["items"]) == expected_total, status_value
        if status_value in ("not_entered", "unentered"):
            assert {row["status"] for row in filtered["items"]} <= {"scheduled", "ready"}
        elif status_value == "submitted_total":
            assert {row["status"] for row in filtered["items"]} == {"graded"}
        elif status_value == "entered":
            assert {row["status"] for row in filtered["items"]} == {"in_progress", "graded"}
        elif status_value == "eligible":
            assert all(row["in_roster"] for row in filtered["items"])
    invalid = client.get(
        f"{API}/exams/{eid}/grades", headers=headers, params={"status": "bogus"},
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_GRADE_STATUS_FILTER"

    proctor = client.get(
        f"{API}/exams/{eid}/proctor", headers=headers, params={"limit": 1},
    )
    assert proctor.status_code == 200, proctor.text
    overview = proctor.json()
    # limit 仅限制 events，不再截断 200 行名册。
    assert len(overview["students"]) == overview["filtered_count"] == 60
    assert overview["totals"]["students"] == overview["total_people_count"] == 60
    assert overview["totals"]["in_progress"] == 1
    assert overview["totals"]["eligible_count"] == 60
    assert overview["totals"]["not_entered_count"] == 58
    assert overview["totals"]["submitted_total"] == 1
    assert overview["totals"]["missed_count"] == 0
    assert overview["summary"]["status_counts"] == expected_status_counts
    assert overview["summary"]["submitted_breakdown"] == item["submitted_breakdown"]
    assert overview["groups"] == overview["summary"]["groups"]
    assert _group_signature(overview) == _group_signature(item)
    assert overview["as_of"] == overview["refreshed_at"] == overview["server_now"]
    statuses = [row["status"] for row in overview["students"]]
    assert statuses.count("ready") == 58
    assert statuses.count("in_progress") == 1
    assert statuses.count("graded") == 1
    assert all(row["in_roster"] for row in overview["students"])
    graded_row = next(row for row in overview["students"] if row["status"] == "graded")
    assert graded_row["submission_status"] == "graded" and graded_row["score"] == 80.0
    active_row = next(row for row in overview["students"] if row["status"] == "in_progress")
    assert active_row["submission_status"] == "started"
    waiting_row = next(row for row in overview["students"] if row["status"] == "ready")
    assert waiting_row["submission_id"] is None and waiting_row["submission_status"] is None

    proctor_filtered = client.get(
        f"{API}/exams/{eid}/proctor", headers=headers, params={"status": "not_entered"},
    ).json()
    assert len(proctor_filtered["students"]) == proctor_filtered["filtered_count"] == 58
    # 过滤后 totals/summary 仍是完整快照，卡片与总数不随列表过滤漂移。
    assert proctor_filtered["totals"]["students"] == 60
    assert proctor_filtered["summary"]["not_entered_count"] == 58
    search_name = ctx["students"][7]["username"]
    searched = client.get(
        f"{API}/exams/{eid}/proctor", headers=headers, params={"q": search_name},
    ).json()
    assert [row["username"] for row in searched["students"]] == [search_name]
    assert searched["filtered_count"] == 1
    assert client.get(
        f"{API}/exams/{eid}/proctor", headers=headers, params={"status": "bogus"},
    ).status_code == 422

    stats = client.get(f"{API}/teacher/grade-statistics", headers=headers)
    assert stats.status_code == 200, stats.text
    statistics = stats.json()
    exam_stats = next(row for row in statistics["exams"] if row["id"] == eid)
    for key in (
        "eligible_count", "expected_count", "not_entered_count", "scheduled_count",
        "ready_count", "in_progress_count", "submitted_total", "submitted_breakdown",
        "graded_count", "missed_count", "out_of_roster_count", "total_people_count",
        "status_counts",
    ):
        assert exam_stats[key] == item[key], key
    assert exam_stats["as_of"] == statistics["as_of"]
    assert exam_stats["calculable"] is True
    assert exam_stats["classified_count"] == exam_stats["valid_count"] == 1
    assert exam_stats["missing_baseline_count"] == 0
    assert exam_stats["pass_rate"] == 100.0 and exam_stats["excellent_rate"] == 0.0
    assert exam_stats["average_percentage"] == 80.0 and exam_stats["average_score"] == 80.0
    assert statistics["graded_count"] == 1 and statistics["calculable"] is True
    assert statistics["pass_rate"] == 100.0 and statistics["average_score"] == 80.0


def test_out_of_roster_historical_attempts_are_counted_separately(client, db_session_factory):
    ctx = _make_base(db_session_factory, "outside", student_count=3)
    eid, cid = ctx["exam_id"], ctx["course_id"]
    outsider = create_user(db_session_factory, "outside_outsider", "student", real_name="名单外同学")
    with db_session_factory() as db:
        db.add_all([
            ExamSubmission(
                exam_id=eid, student_id=ctx["student_ids"][0], status="graded", score=80.0,
                grading_version_map={"1": {"version_id": None, "points": 100.0}},
            ),
            ExamSubmission(
                exam_id=eid, student_id=outsider.id, status="graded", score=90.0,
                grading_version_map={"1": {"version_id": None, "points": 100.0}},
            ),
        ])
        db.commit()
    headers = _headers(client, ctx["teacher_username"])
    item = _list_item(client, headers, cid, eid)
    assert item["eligible_count"] == item["expected_count"] == 3
    assert item["out_of_roster_count"] == 1
    assert item["total_people_count"] == 4
    assert item["graded_count"] == 2
    assert item["submitted_total"] == item["participant_count"] == 2
    assert item["not_entered_count"] == 2
    assert item["status_counts"] == {
        "scheduled": 0, "ready": 2, "in_progress": 0, "submitted": 0,
        "grading": 0, "review_required": 0, "graded": 2, "missed": 0,
    }
    assert item["out_of_roster_status_counts"]["graded"] == 1
    assert _group(item, "eligible")["count"] == 3
    assert _group(item, "out_of_roster")["count"] == 1

    body = client.get(
        f"{API}/exams/{eid}/grades", headers=headers, params={"page_size": 100},
    ).json()
    assert body["total"] == 4
    rows = {row["student_id"]: row for row in body["items"]}
    assert rows[outsider.id]["in_roster"] is False and rows[outsider.id]["out_of_roster"] is True
    assert rows[outsider.id]["status"] == "graded" and rows[outsider.id]["score"] == 90.0
    assert rows[ctx["student_ids"][0]]["in_roster"] is True
    assert body["summary"]["expected_count"] == 3
    assert body["summary"]["out_of_roster_count"] == 1
    assert body["summary"]["total_people_count"] == 4
    assert body["summary"]["graded_count"] == 2
    for status_value, expected_ids in (
        ("out_of_roster", {outsider.id}),
        ("eligible", set(ctx["student_ids"])),
        ("submitted_total", {outsider.id, ctx["student_ids"][0]}),
        ("graded", {outsider.id, ctx["student_ids"][0]}),
        ("not_entered", {ctx["student_ids"][1], ctx["student_ids"][2]}),
    ):
        filtered = client.get(
            f"{API}/exams/{eid}/grades", headers=headers,
            params={"status": status_value, "page_size": 100},
        ).json()
        assert filtered["total"] == len(expected_ids), status_value
        assert {row["student_id"] for row in filtered["items"]} == expected_ids, status_value

    overview = client.get(f"{API}/exams/{eid}/proctor", headers=headers).json()
    assert len(overview["students"]) == 4
    proctor_rows = {row["student_id"]: row for row in overview["students"]}
    assert proctor_rows[outsider.id]["in_roster"] is False
    assert proctor_rows[outsider.id]["out_of_roster"] is True
    assert proctor_rows[outsider.id]["status"] == "graded"
    assert overview["totals"]["students"] == 4
    assert overview["totals"]["eligible_count"] == 3
    assert overview["totals"]["out_of_roster_count"] == 1
    only_outside = client.get(
        f"{API}/exams/{eid}/proctor", headers=headers, params={"status": "out_of_roster"},
    ).json()
    assert [row["student_id"] for row in only_outside["students"]] == [outsider.id]

    statistics = client.get(f"{API}/teacher/grade-statistics", headers=headers).json()
    exam_stats = next(row for row in statistics["exams"] if row["id"] == eid)
    assert exam_stats["eligible_count"] == exam_stats["expected_count"] == 3
    assert exam_stats["out_of_roster_count"] == 1
    assert exam_stats["graded_count"] == 2
    assert exam_stats["classified_count"] == 2
    assert exam_stats["pass_rate"] == 100.0
    assert exam_stats["average_score"] == 85.0 and exam_stats["average_percentage"] == 85.0
    assert statistics["graded_count"] == 2 and statistics["classified_count"] == 2


def test_scheduled_ready_missed_and_started_future_anomaly_share_definitions(client, db_session_factory):
    ctx = _make_base(db_session_factory, "timeline", student_count=3, start_delta=60, end_delta=120)
    cid, eid = ctx["course_id"], ctx["exam_id"]
    headers = _headers(client, ctx["teacher_username"])
    future = _list_item(client, headers, cid, eid)
    assert future["scheduled_count"] == 3 and future["ready_count"] == 0
    assert future["not_entered_count"] == 3
    assert future["status_counts"]["scheduled"] == 3
    future_grades = client.get(
        f"{API}/exams/{eid}/grades", headers=headers, params={"status": "not_entered"},
    ).json()
    assert future_grades["total"] == 3
    assert {row["status"] for row in future_grades["items"]} == {"scheduled"}
    assert client.get(
        f"{API}/exams/{eid}/grades", headers=headers, params={"status": "ready"},
    ).json()["total"] == 0
    future_stats = client.get(f"{API}/teacher/grade-statistics", headers=headers).json()
    future_exam_stats = next(row for row in future_stats["exams"] if row["id"] == eid)
    assert future_exam_stats["not_entered_count"] == 3
    assert future_exam_stats["graded_count"] == 0
    assert future_exam_stats["calculable"] is False
    assert future_exam_stats["reason"] == "no_graded_attempts"
    assert future_exam_stats["pass_rate"] is None and future_exam_stats["average_score"] is None

    # 同一教师/课程/授课班下另建一场已结束考试，沿用同一批学生。
    now = utc_now()
    with db_session_factory() as db:
        ended = Exam(
            course_id=cid, offering_id=ctx["offering_id"], title="已结束考试",
            status="published", duration_minutes=60, start_at=now - timedelta(minutes=120),
            end_at=now - timedelta(minutes=60), exam_kind="quiz", timing_mode="unified",
            audience_mode="all_enrolled",
        )
        db.add(ended)
        db.flush()
        ended_id = ended.id
        db.commit()
    ended_item = _list_item(client, headers, cid, ended_id)
    assert ended_item["missed_count"] == 3
    assert ended_item["not_entered_count"] == 0
    assert ended_item["status_counts"]["missed"] == 3
    ended_grades = client.get(
        f"{API}/exams/{ended_id}/grades", headers=headers, params={"status": "missed", "page_size": 100},
    ).json()
    assert ended_grades["total"] == 3
    assert {row["status"] for row in ended_grades["items"]} == {"missed"}
    assert client.get(
        f"{API}/exams/{ended_id}/grades", headers=headers, params={"status": "not_entered"},
    ).json()["total"] == 0
    ended_overview = client.get(f"{API}/exams/{ended_id}/proctor", headers=headers).json()
    assert ended_overview["summary"]["missed_count"] == 3
    assert ended_overview["totals"]["missed_count"] == 3
    assert {row["status"] for row in ended_overview["students"]} == {"missed"}

    # 异常数据：当前进行中的考试里，started 的 started_at 在未来时，
    # 与 student_exam_status 一致归入尚未开放（scheduled+ready 同场可展开）。
    with db_session_factory() as db:
        live = Exam(
            course_id=cid, offering_id=ctx["offering_id"], title="进行中考试",
            status="published", duration_minutes=60, start_at=now - timedelta(minutes=10),
            end_at=now + timedelta(minutes=50), exam_kind="quiz", timing_mode="unified",
            audience_mode="all_enrolled",
        )
        db.add(live)
        db.flush()
        live_id = live.id
        db.commit()
    with db_session_factory() as db:
        db.add(ExamSubmission(
            exam_id=live_id, student_id=ctx["student_ids"][0], status="started",
            started_at=now + timedelta(minutes=5), expires_at=now + timedelta(minutes=65),
        ))
        db.commit()
    anomaly = _list_item(client, headers, cid, live_id)
    assert anomaly["scheduled_count"] == 1 and anomaly["ready_count"] == 2
    assert anomaly["not_entered_count"] == 3
    anomaly_grades = client.get(
        f"{API}/exams/{live_id}/grades", headers=headers, params={"status": "not_entered", "page_size": 100},
    ).json()
    assert anomaly_grades["total"] == 3
    assert [row["status"] for row in anomaly_grades["items"]].count("scheduled") == 1
    assert [row["status"] for row in anomaly_grades["items"]].count("ready") == 2
    anomaly_proctor = client.get(f"{API}/exams/{live_id}/proctor", headers=headers).json()
    assert anomaly_proctor["summary"]["scheduled_count"] == 1
    assert anomaly_proctor["summary"]["ready_count"] == 2
    assert {row["status"] for row in anomaly_proctor["students"]} == {"scheduled", "ready"}


def test_proctor_returns_full_roster_beyond_200_and_list_filters(client, db_session_factory):
    ctx = _make_base(db_session_factory, "big205", student_count=205, exam_kind="midterm")
    cid, eid, headers = ctx["course_id"], ctx["exam_id"], _headers(client, ctx["teacher_username"])
    overview = client.get(f"{API}/exams/{eid}/proctor", headers=headers).json()
    assert len(overview["students"]) == overview["filtered_count"] == 205
    assert overview["totals"]["students"] == overview["total_people_count"] == 205
    assert overview["summary"]["not_entered_count"] == 205
    assert overview["summary"]["ready_count"] == 205
    grades = client.get(
        f"{API}/exams/{eid}/grades", headers=headers, params={"page": 3, "page_size": 100},
    ).json()
    assert grades["total"] == 205 and len(grades["items"]) == 5
    assert all(row["status"] == "ready" and row["in_roster"] for row in grades["items"])

    def list_total(**params):
        response = client.get(f"{API}/exams", headers=headers, params={"page_size": 100, **params})
        assert response.status_code == 200, response.text
        return response.json()["total"]

    assert list_total(course_id=cid, exam_kind="midterm") == 1
    assert list_total(course_id=cid, exam_kind="quiz") == 0
    assert list_total(course_id=cid, offering_id=ctx["offering_id"]) == 1
    assert list_total(course_id=cid, offering_id=ctx["offering_id"] + 9999) == 0
    assert list_total(course_id=cid, phase="active") == 1
    assert list_total(course_id=cid, phase="upcoming") == 0
    invalid = client.get(f"{API}/exams", headers=headers, params={"exam_kind": "bogus"})
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["code"] == "INVALID_EXAM_KIND_FILTER"
    invalid_phase = client.get(f"{API}/exams", headers=headers, params={"phase": "bogus"})
    assert invalid_phase.status_code == 422
    assert invalid_phase.json()["detail"]["code"] == "INVALID_EXAM_PHASE_FILTER"


def test_current_question_points_never_affect_roster_or_grade_denominators(client, db_session_factory):
    ctx = _make_base(db_session_factory, "curpoints", student_count=2)
    eid, cid = ctx["exam_id"], ctx["course_id"]
    with db_session_factory() as db:
        # 当前题目是 100 分，但历史答卷冻结满分是 10 分；不能按当前题分回填。
        db.add(ExamQuestion(
            exam_id=eid, question_type="single_choice", prompt="当前题",
            correct_answer={"correct": ["A"]}, points=100,
        ))
        db.add(ExamSubmission(
            exam_id=eid, student_id=ctx["student_ids"][0], status="graded", score=6.0,
            grading_version_map={"1": {"version_id": None, "points": 10.0}},
        ))
        db.commit()
    headers = _headers(client, ctx["teacher_username"])
    summary = client.get(f"{API}/exams/{eid}/grades", headers=headers).json()["summary"]
    assert summary["classified_count"] == 1 and summary["unclassified_count"] == 0
    assert summary["average_percentage"] == 60.0
    assert summary["pass_rate"] == 100.0 and summary["excellent_rate"] == 0.0
    assert summary["average_score"] == 6.0
    item = _list_item(client, headers, cid, eid)
    assert item["max_score"] == 100.0  # 题目当前总分仍是 100，但只作试卷信息。
    stats = client.get(f"{API}/teacher/grade-statistics", headers=headers).json()
    exam_stats = next(row for row in stats["exams"] if row["id"] == eid)
    assert exam_stats["average_percentage"] == 60.0 and exam_stats["pass_rate"] == 100.0
