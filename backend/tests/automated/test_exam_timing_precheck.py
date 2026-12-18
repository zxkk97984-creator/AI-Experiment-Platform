"""E02：考试时间模式语义与短窗口预检/显式确认。"""

from datetime import datetime, timedelta, timezone

from conftest import auth_header, create_course_db, create_user, login
from app.services.time_utils import as_utc

API = "/api/v1"


def _teacher_headers(client, factory, tag):
    username = f"{tag}_teacher"
    create_user(factory, username, "teacher")
    cid = create_course_db(
        factory, teacher_username=username, title=f"时间预检课程 {tag}",
        status="published", visibility="class",
    )
    token, _ = login(client, username)
    return cid, auth_header(token)


def _dt(value):
    return datetime.fromisoformat(value)


def _utc(value):
    return as_utc(_dt(value))


def test_unified_short_window_precheck_reports_semantics_duration_and_suggestions(client, db_session_factory):
    _cid, headers = _teacher_headers(client, db_session_factory, "short")
    start = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 18, 9, 15, tzinfo=timezone.utc)
    response = client.post(
        f"{API}/exams/timing-precheck", headers=headers,
        json={
            "timing_mode": "unified", "duration_minutes": 60,
            "start_at": start.isoformat(), "end_at": end.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["timing_mode"] == "unified"
    assert body["field_labels"]["end_at"] == "统一收卷时间"
    assert body["field_labels"]["start_at"] == "开考时间"
    assert body["field_labels"]["duration_minutes"] == "考试时长"
    assert "min(" in body["field_semantics"]["end_at"]
    assert body["expiry_formula"] == "min(入场时间 + 考试时长, 统一收卷时间)"
    assert body["valid"] is True and body["errors"] == []
    assert body["window_minutes"] == 15
    assert body["duration_minutes"] == 60
    earliest = body["earliest_entrant"]
    assert _dt(earliest["entry_at"]) == start
    assert _dt(earliest["expires_at"]) == end
    assert earliest["available_minutes"] == 15
    assert earliest["nominal_duration_minutes"] == 60
    assert earliest["lost_minutes"] == 45
    assert body["available_minutes"] == 15
    assert body["example"]["entry_offset_minutes"] == 10
    assert body["example"]["remaining_minutes"] == 5
    assert _dt(body["example"]["entry_at"]) == start + timedelta(minutes=10)
    assert _dt(body["example"]["expires_at"]) == end
    assert body["short_window"] is True
    assert body["requires_acknowledgement"] is True
    assert body["acknowledge_param"] == "acknowledge_short_window"
    assert [warning["code"] for warning in body["warnings"]] == ["EXAM_SHORT_WINDOW"]
    warning = body["warnings"][0]
    assert warning["available_minutes"] == 15
    assert warning["lost_minutes"] == 45
    assert "15" in warning["message"] and "5" in warning["message"]
    assert body["suggestions"]["keep_duration"]["duration_minutes"] == 15
    assert _dt(body["suggestions"]["extend_window"]["end_at"]) == start + timedelta(minutes=60)
    assert body["suggestions"]["keep_short_window"]["acknowledge_short_window"] is True


def test_per_student_uses_latest_entry_semantics_and_full_duration(client, db_session_factory):
    _cid, headers = _teacher_headers(client, db_session_factory, "perstudent")
    start = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 18, 9, 15, tzinfo=timezone.utc)
    response = client.post(
        f"{API}/exams/timing-precheck", headers=headers,
        json={
            "timing_mode": "per_student", "duration_minutes": 60,
            "start_at": start.isoformat(), "end_at": end.isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["timing_mode"] == "per_student"
    assert body["field_labels"]["end_at"] == "最晚入场时间"
    assert "入场时间 + 考试时长" in body["field_semantics"]["end_at"]
    assert body["expiry_formula"] == "入场时间 + 考试时长"
    assert body["earliest_entrant"]["available_minutes"] == 60
    assert _dt(body["earliest_entrant"]["expires_at"]) == start + timedelta(minutes=60)
    assert body["earliest_entrant"]["lost_minutes"] == 0
    assert body["short_window"] is False
    assert body["requires_acknowledgement"] is False
    assert body["warnings"] == []
    assert body["example"] is None
    assert body["suggestions"] == {"keep_duration": None, "extend_window": None, "keep_short_window": None}
    assert body["valid"] is True

    # 窗口足够长时不报短窗口。
    full = client.post(
        f"{API}/exams/timing-precheck", headers=headers,
        json={
            "timing_mode": "unified", "duration_minutes": 60,
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(minutes=60)).isoformat(),
        },
    ).json()
    assert full["short_window"] is False
    assert full["earliest_entrant"]["available_minutes"] == 60
    assert full["suggestions"]["keep_short_window"] is None


def test_precheck_validates_window_and_normalizes_timezone(client, db_session_factory):
    _cid, headers = _teacher_headers(client, db_session_factory, "invalid")
    start = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)
    invalid = client.post(
        f"{API}/exams/timing-precheck", headers=headers,
        json={
            "timing_mode": "unified", "duration_minutes": 60,
            "start_at": start.isoformat(),
            "end_at": (start - timedelta(minutes=5)).isoformat(),
        },
    )
    assert invalid.status_code == 200, invalid.text
    body = invalid.json()
    assert body["valid"] is False
    assert [error["code"] for error in body["errors"]] == ["EXAM_WINDOW_INVALID"]
    assert body["short_window"] is False
    assert body["warnings"] == []

    local = timezone(timedelta(hours=8))
    start_local = datetime(2026, 12, 18, 9, 0, tzinfo=local)
    end_local = datetime(2026, 12, 18, 9, 15, tzinfo=local)
    zoned = client.post(
        f"{API}/exams/timing-precheck", headers=headers,
        json={
            "timing_mode": "unified", "duration_minutes": 60,
            "start_at": start_local.isoformat(), "end_at": end_local.isoformat(),
        },
    ).json()
    assert zoned["short_window"] is True
    assert zoned["available_minutes"] == 15
    assert _dt(zoned["earliest_entrant"]["entry_at"]) == start_local
    assert _dt(zoned["earliest_entrant"]["entry_at"]).utcoffset() == timedelta(0)


def test_create_and_update_preserve_legacy_behavior_but_strict_timing_requires_confirmation(
    client, db_session_factory,
):
    cid, headers = _teacher_headers(client, db_session_factory, "strict")
    start = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 18, 9, 15, tzinfo=timezone.utc)
    payload = {
        "course_id": cid, "title": "短窗口考试", "duration_minutes": 60,
        "start_at": start.isoformat(), "end_at": end.isoformat(), "timing_mode": "unified",
    }
    # 旧客户端不传 strict_timing：短窗口仍可创建草稿（不破坏既有创建流程）。
    legacy = client.post(f"{API}/exams", headers=headers, json=payload)
    assert legacy.status_code == 201, legacy.text
    legacy_id = legacy.json()["id"]
    existing_precheck = client.get(f"{API}/exams/{legacy_id}/timing-precheck", headers=headers)
    assert existing_precheck.status_code == 200, existing_precheck.text
    assert existing_precheck.json()["short_window"] is True
    assert existing_precheck.json()["available_minutes"] == 15

    # 新前端启用 strict_timing 时，未确认短窗口被 422 拒绝；显式确认后允许保留。
    rejected = client.post(
        f"{API}/exams", headers=headers, json={**payload, "title": "严格短窗口"},
        params={"strict_timing": "true"},
    )
    assert rejected.status_code == 422, rejected.text
    detail = rejected.json()["detail"]
    assert detail["code"] == "EXAM_SHORT_WINDOW_UNCONFIRMED"
    assert "acknowledge_short_window" in detail["fields"]
    confirmed = client.post(
        f"{API}/exams", headers=headers, json={**payload, "title": "确认短窗口"},
        params={"strict_timing": "true", "acknowledge_short_window": "true"},
    )
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["duration_minutes"] == 60

    invalid_window = client.post(
        f"{API}/exams", headers=headers,
        json={
            **payload, "title": "无效窗口",
            "end_at": (start - timedelta(minutes=5)).isoformat(),
        },
        params={"strict_timing": "true", "acknowledge_short_window": "true"},
    )
    assert invalid_window.status_code == 422, invalid_window.text
    assert invalid_window.json()["detail"]["code"] == "EXAM_TIMING_INVALID"

    # PATCH：默认不拦截；strict_timing=true 时未确认拒绝且不落库，确认后生效。
    long_payload = {
        **payload, "title": "可编辑考试",
        "end_at": (start + timedelta(minutes=60)).isoformat(),
    }
    created = client.post(f"{API}/exams", headers=headers, json=long_payload)
    assert created.status_code == 201, created.text
    exam_id = created.json()["id"]
    patch_body = {"start_at": start.isoformat(), "end_at": end.isoformat()}
    blocked = client.patch(
        f"{API}/exams/{exam_id}", headers=headers, json=patch_body,
        params={"strict_timing": "true"},
    )
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["detail"]["code"] == "EXAM_SHORT_WINDOW_UNCONFIRMED"
    unchanged = client.get(f"{API}/exams/{exam_id}", headers=headers).json()
    assert _utc(unchanged["end_at"]) == start + timedelta(minutes=60)
    allowed = client.patch(
        f"{API}/exams/{exam_id}", headers=headers, json=patch_body,
        params={"strict_timing": "true", "acknowledge_short_window": "true"},
    )
    assert allowed.status_code == 200, allowed.text
    assert _utc(allowed.json()["end_at"]) == end
    # 默认（非严格）PATCH 仍与旧行为一致。
    non_strict = client.patch(
        f"{API}/exams/{exam_id}", headers=headers,
        json={"end_at": (start + timedelta(minutes=45)).isoformat()},
    )
    assert non_strict.status_code == 200, non_strict.text


def test_precheck_requires_teacher_or_admin_role(client, db_session_factory):
    create_user(db_session_factory, "precheck_student", "student")
    token, _ = login(client, "precheck_student")
    response = client.post(
        f"{API}/exams/timing-precheck", headers=auth_header(token),
        json={"timing_mode": "unified", "duration_minutes": 60},
    )
    assert response.status_code == 403
