"""专项 06 考试容量场景回归：真实路由型 HTTP fixture + 本地 SQLite 集成。

锁定的缺陷：
* 旧 ``run_scenario_phase.concentrated`` 闭包捕获最后一个 student/client，
  多个账号实际只用了最后一个账号读取会话，且从未真正并发调用开考路由；
* 换机场景复用同一 Cookie jar，未验证旧设备凭证被 ``DEVICE_SUPERSEDED`` 拒绝；
* 交卷场景只覆盖一半学生、串行重复请求，且不核对平台真实回执字段；
* 空名单、登录失败或漏考生时场景可能误报通过；错误输出包含账号明文。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import time
from datetime import timedelta
from http.cookies import SimpleCookie
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "verify_exam_capacity.py"
API = "/api/v1"
PASSWORD = "Passw0rd!"


def _load_module():
    spec = importlib.util.spec_from_file_location("verify_exam_capacity_scenario_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


@pytest.fixture(scope="module")
def capacity():
    return _load_module()


def _cookie_from_request(request: httpx.Request, name: str) -> str | None:
    raw = request.headers.get("cookie", "")
    if not raw:
        return None
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:
        return None
    morsel = jar.get(name)
    return morsel.value if morsel is not None else None


class FakeExamPlatform:
    """Stateful synthetic platform matching the real exam routes and cookie rules."""

    def __init__(self, users: dict[str, str], *, exam_id: int = 4,
                 question_ids: tuple[int, ...] = (9,), fail_login: set[str] | None = None,
                 rotate_refresh: bool = True, rotate_access: bool = True,
                 accept_stale_device: bool = False):
        self.users = dict(users)
        self.exam_id = exam_id
        self.question_ids = list(question_ids)
        self.fail_login = set(fail_login or ())
        self.rotate_refresh = rotate_refresh
        self.rotate_access = rotate_access
        self.accept_stale_device = accept_stale_device
        self._seq = 0
        self.tokens: dict[str, str] = {}
        self.refresh_tokens: dict[str, str] = {}
        self.submissions: dict[str, dict] = {}
        self.answers: dict[str, dict[int, dict]] = {}
        self.start_calls: list[tuple[str, str]] = []
        self.refresh_calls: list[tuple[str, str]] = []
        self.takeover_calls: list[tuple[str, int]] = []
        self.submit_calls: list[tuple[str, str, int]] = []
        self.answer_calls: list[tuple[str, int, str]] = []
        self.rejected_answers: list[tuple[str, str]] = []
        self.accepted_answers: list[tuple[str, int]] = []
        self._next_submission_id = 100

    def _issue(self, username: str) -> tuple[str, str]:
        self._seq += 1
        token = f"access-{username}-{self._seq}"
        refresh = f"refresh-{username}-{self._seq}"
        self.tokens[token] = username
        self.refresh_tokens[refresh] = username
        return token, refresh

    def _user_from_auth(self, request: httpx.Request) -> str | None:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            return None
        return self.tokens.get(header[7:].strip())

    def _device_cookie(self, request: httpx.Request) -> str | None:
        return _cookie_from_request(request, f"dai_exam_device_{self.exam_id}")

    def _saved_answers(self, username: str) -> list[dict]:
        return [
            {"question_id": qid, "version": value["version"],
             "selected_options": list(value["selected_options"])}
            for qid, value in sorted(self.answers.get(username, {}).items())
        ]

    def _session_payload(self, username: str, *, can_write: bool) -> dict:
        submission = self.submissions.get(username)
        if submission is None:
            return {
                "exam": {"id": self.exam_id}, "submission": None, "questions": [],
                "saved_answers": [], "can_write": False, "takeover_required": False,
            }
        return {
            "exam": {"id": self.exam_id},
            "submission": {
                "id": submission["id"], "exam_id": self.exam_id,
                "status": submission["status"],
                "score": submission.get("score"),
                "submission_reason": submission.get("submission_reason"),
                "submitted_at": submission.get("submitted_at"),
                "write_generation": submission["write_generation"],
            },
            "id": submission["id"], "status": submission["status"],
            "questions": [], "saved_answers": self._saved_answers(username),
            "can_write": can_write,
            "takeover_required": bool(submission["status"] == "started" and not can_write),
        }

    def _device_cookie_header(self, username: str) -> tuple[str, str]:
        submission = self.submissions[username]
        value = submission["device_token"]
        return ("set-cookie",
                f"dai_exam_device_{self.exam_id}={value}; Path=/api/v1/exams/{self.exam_id}; HttpOnly; SameSite=Strict")

    def _device_matches(self, request: httpx.Request, username: str) -> bool:
        if self.accept_stale_device:
            return True
        submission = self.submissions.get(username)
        if not submission:
            return False
        return self._device_cookie(request) == submission["device_token"]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        now = time.time()
        if method == "POST" and path == "/api/v1/auth/login":
            payload = json.loads(request.content or b"{}")
            username = payload.get("username")
            password = payload.get("password")
            if username in self.fail_login or self.users.get(username) != password:
                return httpx.Response(401, json={"detail": {"code": "INVALID_CREDENTIALS"}})
            token, refresh = self._issue(username)
            return httpx.Response(200, json={
                "access_token": token, "token_type": "bearer", "expires_in": 1800,
                "user": {"username": username},
            }, headers=[(
                "set-cookie",
                f"dai_refresh_token={refresh}; Path=/api/v1/auth; HttpOnly; SameSite=Lax",
            )])
        if method == "POST" and path == "/api/v1/auth/refresh":
            cookie = _cookie_from_request(request, "dai_refresh_token")
            username = self.refresh_tokens.get(cookie or "")
            if username is None:
                return httpx.Response(401, json={"detail": {"code": "REFRESH_TOKEN_REVOKED"}})
            self.refresh_calls.append((username, cookie or ""))
            old_token = request.headers.get("authorization", "")
            if not self.rotate_refresh:
                new_refresh = cookie
            else:
                self.refresh_tokens.pop(cookie or "", None)
                _token, new_refresh = self._issue(username)
                self.refresh_tokens[new_refresh] = username
            if self.rotate_access:
                new_token, _ = self._issue(username)
            else:
                new_token = next(
                    (token for token, owner in self.tokens.items() if owner == username), "")
            return httpx.Response(200, json={
                "access_token": new_token, "token_type": "bearer", "expires_in": 1800,
                "user": {"username": username},
            }, headers=[(
                "set-cookie",
                f"dai_refresh_token={new_refresh}; Path=/api/v1/auth; HttpOnly; SameSite=Lax",
            )])
        username = self._user_from_auth(request)
        if username is None:
            return httpx.Response(401, json={"detail": {"code": "INVALID_TOKEN"}})
        exam_path = f"/api/v1/exams/{self.exam_id}"
        if method == "POST" and path == f"{exam_path}/start":
            self.start_calls.append((username, request.headers.get("authorization", "")))
            submission = self.submissions.get(username)
            headers: list[tuple[str, str]] = []
            if submission is None:
                self._next_submission_id += 1
                submission = {
                    "id": self._next_submission_id, "status": "started",
                    "write_generation": 1, "device_token": f"dev-{username}-1",
                    "submission_reason": None, "submitted_at": None, "score": None,
                }
                self.submissions[username] = submission
                self.answers[username] = {}
                headers.append(self._device_cookie_header(username))
                can_write = True
            else:
                if submission["status"] != "started":
                    return httpx.Response(403, json={"detail": {"code": "EXAM_ALREADY_SUBMITTED"}})
                can_write = self._device_matches(request, username)
            return httpx.Response(201, json=self._session_payload(username, can_write=can_write),
                                  headers=headers)
        if method == "GET" and path == f"{exam_path}/session":
            submission = self.submissions.get(username)
            can_write = bool(submission and submission["status"] == "started"
                             and self._device_matches(request, username))
            return httpx.Response(200, json=self._session_payload(username, can_write=can_write))
        if method == "POST" and path == f"{exam_path}/takeover":
            payload = json.loads(request.content or b"{}")
            submission = self.submissions.get(username)
            if submission is None or submission["status"] != "started":
                return httpx.Response(409, json={"detail": {"code": "SUBMISSION_NOT_ACTIVE"}})
            if payload.get("current_password") != self.users[username]:
                return httpx.Response(403, json={"detail": {"code": "REAUTH_FAILED"}})
            if payload.get("expected_write_generation") != submission["write_generation"]:
                return httpx.Response(409, json={"detail": {"code": "DEVICE_SUPERSEDED"}})
            submission["write_generation"] += 1
            submission["device_token"] = f"dev-{username}-{submission['write_generation']}"
            self.takeover_calls.append((username, submission["write_generation"]))
            body = {
                "submission": {"id": submission["id"], "exam_id": self.exam_id,
                               "status": "started",
                               "write_generation": submission["write_generation"]},
                "saved_answers": self._saved_answers(username),
                "can_write": True, "takeover_required": False,
            }
            return httpx.Response(200, json=body, headers=[self._device_cookie_header(username)])
        if method == "PUT" and path == f"{exam_path}/answers":
            payload = json.loads(request.content or b"{}")
            submission = self.submissions.get(username)
            if submission is None or submission["status"] != "started":
                return httpx.Response(403, json={"detail": {"code": "EXAM_NOT_STARTED"}})
            if payload.get("expected_write_generation") != submission["write_generation"]:
                self.rejected_answers.append((username, "generation"))
                self.answer_calls.append((username, int(payload.get("expected_write_generation") or 0), "rejected"))
                return httpx.Response(409, json={"detail": {"code": "DEVICE_SUPERSEDED"}})
            if not self._device_cookie(request):
                return httpx.Response(409, json={"detail": {"code": "DEVICE_TAKEOVER_REQUIRED"}})
            if not self._device_matches(request, username):
                self.rejected_answers.append((username, "cookie"))
                self.answer_calls.append((username, int(payload.get("expected_write_generation") or 0), "rejected"))
                return httpx.Response(409, json={"detail": {"code": "DEVICE_SUPERSEDED"}})
            results = []
            for item in payload.get("answers") or []:
                qid = item["question_id"]
                selection = list(item.get("selected_options") or [])
                expected = item.get("expected_version")
                existing = self.answers[username].get(qid)
                if existing is None:
                    if expected not in (None, 0):
                        results.append({"question_id": qid, "ok": False, "code": "ANSWER_VERSION_CONFLICT"})
                        continue
                    version = 1
                else:
                    if expected is not None and expected != existing["version"]:
                        if existing["selected_options"] == selection:
                            results.append({"question_id": qid, "ok": True, "version": existing["version"]})
                            continue
                        results.append({"question_id": qid, "ok": False, "code": "ANSWER_VERSION_CONFLICT"})
                        continue
                    version = existing["version"] + 1
                self.answers[username][qid] = {"version": version, "selected_options": selection}
                results.append({"question_id": qid, "ok": True, "version": version})
            if all(item.get("ok") for item in results):
                self.accepted_answers.append((username, submission["write_generation"]))
                self.answer_calls.append((username, submission["write_generation"], "accepted"))
            return httpx.Response(200, json={
                "results": results, "write_generation": submission["write_generation"],
                "server_now": "2026-12-29T00:00:00+00:00",
            })
        if method == "POST" and path == f"{exam_path}/submit":
            payload = json.loads(request.content or b"{}")
            submission = self.submissions.get(username)
            if submission is None:
                return httpx.Response(403, json={"detail": {"code": "EXAM_NOT_STARTED"}})
            if submission["status"] == "started":
                if payload.get("expected_write_generation") != submission["write_generation"]:
                    return httpx.Response(409, json={"detail": {"code": "DEVICE_SUPERSEDED"}})
                if not self._device_cookie(request):
                    return httpx.Response(409, json={"detail": {"code": "DEVICE_TAKEOVER_REQUIRED"}})
                if not self._device_matches(request, username):
                    return httpx.Response(409, json={"detail": {"code": "DEVICE_SUPERSEDED"}})
                submission["status"] = "graded"
                submission["submission_reason"] = "manual"
                submission["submitted_at"] = f"2026-12-29T00:00:{self._seq:02d}+00:00"
                submission["score"] = 10.0
                self.submit_calls.append((username, "first", submission["id"]))
            else:
                self.submit_calls.append((username, "idempotent", submission["id"]))
            return httpx.Response(
                201, json=self._session_payload(username, can_write=False))
        return httpx.Response(404, json={"detail": {"code": "NOT_FOUND"}})


class GatedStartTransport(httpx.AsyncBaseTransport):
    """Waits until all expected /start requests are in flight before answering."""

    def __init__(self, handler, *, parties: int):
        self.handler = handler
        self.parties = parties
        self.arrived = 0
        self.max_inflight = 0
        self.event = asyncio.Event()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        is_start = request.method == "POST" and request.url.path.endswith("/start")
        if is_start:
            self.arrived += 1
            self.max_inflight = max(self.max_inflight, self.arrived)
            if self.arrived >= self.parties:
                self.event.set()
            try:
                await asyncio.wait_for(self.event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
        try:
            return self.handler(request)
        finally:
            if is_start:
                self.arrived -= 1

    async def aclose(self) -> None:
        return None


def _manifest(users: dict[str, str], *, exam_id: int = 4, question_ids=(9,)) -> dict:
    return {
        "base_url": "http://capacity.test", "exam_id": exam_id,
        "question_ids": list(question_ids),
        "students": [{"username": name, "password": password} for name, password in users.items()],
    }


def _student_emails(count: int = 3) -> dict[str, str]:
    names = ["alice@example.test", "bob@example.test", "carol@example.test", "dave@example.test"]
    return {name: f"Secret-{index}!" for index, name in enumerate(names[:count])}


def test_scenario_concentrated_start_takeover_refresh_covers_every_student(capacity):
    users = _student_emails(3)
    platform = FakeExamPlatform(users)
    transport = GatedStartTransport(platform, parties=len(users))
    report = asyncio.run(capacity.run_scenario_phase(
        _manifest(users), "reconnect-takeover", transport=transport))

    assert report["ok"] is True, report
    assert transport.max_inflight == len(users), "开考请求必须真正并发在途"
    assert sorted(user for user, _ in platform.start_calls) == sorted(users)
    assert len({token for _, token in platform.start_calls}) == len(users), "每人必须使用自己的令牌开考"
    concentrated = report["checks"]["concentrated_session"]
    assert concentrated["expected"] == 3 and concentrated["started"] == 3
    assert concentrated["distinct_submissions"] == 3 and concentrated["ok"] is True
    assert concentrated["count"] == 3 and concentrated["p95_ms"] is not None

    refreshed = report["checks"]["reconnect_refresh"]
    assert sorted(user for user, _ in platform.refresh_calls) == sorted(users)
    assert refreshed["expected"] == 3 and refreshed["verified"] == 3
    assert refreshed["rotated_cookies"] == 3 and refreshed["failed"] == 0
    assert refreshed["ok"] is True

    takeover = report["checks"]["takeover"]
    assert takeover["expected"] == 3 and takeover["attempted"] == 3
    assert takeover["takeover_ok"] == 3 and takeover["new_device_saved"] == 3
    assert takeover["old_device_rejected"] == 3
    assert takeover["old_device_cookie_rejected"] == 3
    assert takeover["ok"] is True
    assert report["checks"]["final_verification"]["verified"] == 3
    assert report["checks"]["final_verification"]["ok"] is True
    assert report["expected_rejections"]["DEVICE_SUPERSEDED"] == 6
    assert len(platform.rejected_answers) == 6
    assert len(platform.accepted_answers) == 3
    assert len(platform.takeover_calls) == 3

    serialized = json.dumps(report, ensure_ascii=False)
    for username in users:
        assert username not in serialized
    for password in users.values():
        assert password not in serialized
    assert "access-" not in serialized and "refresh-" not in serialized
    assert "dev-" not in serialized
    assert "student#0001" in json.dumps(report.get("errors", []), ensure_ascii=False) or report["errors"] == []


def test_scenario_concurrent_submit_retry_covers_all_students_and_receipts(capacity):
    users = _student_emails(4)
    platform = FakeExamPlatform(users)
    report = asyncio.run(capacity.run_scenario_phase(
        _manifest(users), "full-exam", transport=httpx.MockTransport(platform)))

    assert report["ok"] is True, report
    assert sorted(user for user, _ in platform.start_calls) == sorted(users)
    submit_check = report["checks"]["submit_idempotency"]
    assert submit_check["expected"] == 4 and submit_check["attempted"] == 4
    assert submit_check["submitted"] == 4
    assert submit_check["duplicate_same_receipt"] == 4
    assert submit_check["idempotent_retry"] == 4
    assert submit_check["receipts_verified"] == 4
    assert submit_check["distinct_receipts"] == 4
    assert submit_check["ok"] is True
    for username, submission in platform.submissions.items():
        assert submission["status"] == "graded"
        assert submission["submission_reason"] == "manual"
        calls = [call for call in platform.submit_calls if call[0] == username]
        assert len(calls) >= 3
        assert {call[2] for call in calls} == {submission["id"]}
    serialized = json.dumps(report, ensure_ascii=False)
    for username in users:
        assert username not in serialized
    assert "access-" not in serialized and "Secret-" not in serialized


def test_scenario_adopts_existing_started_submission_before_refresh_and_submit(capacity):
    users = _student_emails(2)
    platform = FakeExamPlatform(users)
    for username in users:
        platform._next_submission_id += 1
        platform.submissions[username] = {
            "id": platform._next_submission_id, "status": "started",
            "write_generation": 1, "device_token": f"old-{username}-1",
            "submission_reason": None, "submitted_at": None, "score": None,
        }
        platform.answers[username] = {}
    report = asyncio.run(capacity.run_scenario_phase(
        _manifest(users), "submit", transport=httpx.MockTransport(platform)))
    assert report["ok"] is True, report
    assert report["checks"]["concentrated_session"]["adopted"] == 2
    assert report["checks"]["concentrated_session"]["started"] == 2
    assert len(platform.takeover_calls) == 2
    assert report["checks"]["submit_idempotency"]["ok"] is True
    assert report["checks"]["submit_idempotency"]["distinct_receipts"] == 2


@pytest.mark.parametrize("scenario", ["reconnect-takeover", "submit", "full-exam"])
def test_scenario_empty_manifest_never_passes(capacity, scenario):
    report = asyncio.run(capacity.run_scenario_phase(
        {"base_url": "http://capacity.test", "exam_id": 4, "question_ids": [9], "students": []},
        scenario, transport=httpx.MockTransport(lambda request: httpx.Response(500))))
    assert report["ok"] is False
    assert report["checks"]["concentrated_session"]["ok"] is False
    assert report["checks"]["reconnect_refresh"]["ok"] is False
    assert any("students-empty" in error for error in report["errors"])


def test_scenario_missing_student_login_fails_gate_without_leaking_account(capacity):
    users = _student_emails(3)
    missing = "bob@example.test"
    platform = FakeExamPlatform(users, fail_login={missing})
    report = asyncio.run(capacity.run_scenario_phase(
        _manifest(users), "submit", transport=httpx.MockTransport(platform)))

    assert report["ok"] is False
    assert report["students_expected"] == 3
    assert report["students_authenticated"] == 2
    assert report["checks"]["concentrated_session"]["expected"] == 3
    assert report["checks"]["concentrated_session"]["started"] == 2
    assert report["checks"]["concentrated_session"]["ok"] is False
    assert report["checks"]["reconnect_refresh"]["expected"] == 3
    assert report["checks"]["reconnect_refresh"]["ok"] is False
    assert report["checks"]["submit_idempotency"]["expected"] == 3
    assert report["checks"]["submit_idempotency"]["attempted"] == 2
    assert report["checks"]["submit_idempotency"]["ok"] is False
    serialized = json.dumps(report, ensure_ascii=False)
    assert missing not in serialized
    assert any("login:student#0002" in error for error in report["errors"])


def test_scenario_refresh_gate_rejects_unrotated_token_or_cookie(capacity):
    users = _student_emails(2)
    same_token = FakeExamPlatform(users, rotate_access=False)
    report = asyncio.run(capacity.run_scenario_phase(
        _manifest(users), "standard", transport=httpx.MockTransport(same_token)))
    assert report["ok"] is False
    assert report["checks"]["reconnect_refresh"]["ok"] is False
    assert report["checks"]["reconnect_refresh"]["failed"] == 2
    assert any("token-not-rotated" in error for error in report["errors"])

    no_rotation = FakeExamPlatform(users, rotate_refresh=False)
    report_cookie = asyncio.run(capacity.run_scenario_phase(
        _manifest(users), "standard", transport=httpx.MockTransport(no_rotation)))
    assert report_cookie["ok"] is False
    assert report_cookie["checks"]["reconnect_refresh"]["ok"] is False
    assert any("cookie-not-rotated" in error for error in report_cookie["errors"])


def test_scenario_detects_platform_not_rejecting_stale_device(capacity):
    users = _student_emails(2)
    platform = FakeExamPlatform(users, accept_stale_device=True)
    report = asyncio.run(capacity.run_scenario_phase(
        _manifest(users), "takeover", transport=httpx.MockTransport(platform)))
    assert report["ok"] is False
    takeover = report["checks"]["takeover"]
    assert takeover["old_device_rejected"] == 2
    assert takeover["old_device_cookie_rejected"] == 0
    assert takeover["ok"] is False
    assert any("old-device-stale-cookie" in error for error in report["errors"])


def test_run_load_errors_are_redacted_and_empty_manifest_fails(capacity):
    users = _student_emails(2)
    platform = FakeExamPlatform(users, fail_login={"bob@example.test"})

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/answers"):
            return httpx.Response(200, json={"results": [{
                "question_id": 9, "ok": True, "version": 1}]})
        if request.url.path.endswith("/session"):
            response = platform(request)
            if response.status_code == 200:
                body = response.json()
                if body.get("submission") and request.headers.get("authorization"):
                    # 保存成功后核对阶段返回已保存答案
                    token = request.headers["authorization"].split(" ", 1)[1]
                    username = platform.tokens.get(token)
                    body["saved_answers"] = platform._saved_answers(username or "")
            return response
        return platform(request)

    report = asyncio.run(capacity.run_load(
        _manifest(users), ramp_seconds=0, steady_seconds=0.05, interval=0.001,
        transport=httpx.MockTransport(handler)))
    assert report["passed"] is False
    assert report["coverage"]["saved_students"] == 1
    assert report["coverage"]["verified_students"] == 1
    serialized = json.dumps(report, ensure_ascii=False)
    assert "bob@example.test" not in serialized
    assert any("setup:student#0002" in error for error in report["errors"])

    empty = asyncio.run(capacity.run_load(
        {"base_url": "http://capacity.test", "exam_id": 4, "question_ids": [9], "students": []},
        ramp_seconds=0, steady_seconds=0, interval=0,
        transport=httpx.MockTransport(lambda request: httpx.Response(500))))
    assert empty["passed"] is False
    assert empty["coverage"]["expected_students"] == 0
    assert any("students-empty" in error for error in empty["errors"])


def _seed_exam(client, db_session_factory, *, tag: str, student_count: int):
    from conftest import auth_header, create_course_db, create_user, login
    from teaching_test_support import grant_course_students

    from app.services.time_utils import utc_now

    teacher = f"capacity_teacher_{tag}"
    students = [f"capacity_student_{tag}_{index}" for index in range(student_count)]
    create_user(db_session_factory, teacher, "teacher")
    for name in students:
        create_user(db_session_factory, name, "student", password=PASSWORD)
    teacher_token, _ = login(client, teacher)
    course_id = create_course_db(
        db_session_factory, teacher_username=teacher, title=f"Capacity {tag}",
        status="published", visibility="public",
    )
    now = utc_now()
    created = client.post(f"{API}/exams", headers=auth_header(teacher_token), json={
        "course_id": course_id, "title": f"Capacity Exam {tag}",
        "duration_minutes": 60,
        "start_at": (now - timedelta(minutes=5)).isoformat(),
        "end_at": (now + timedelta(minutes=60)).isoformat(),
        "timing_mode": "per_student",
    })
    assert created.status_code == 201, created.text
    exam_id = created.json()["id"]
    grant_course_students(db_session_factory, course_id, students)
    question = client.post(f"{API}/exams/{exam_id}/questions",
                           headers=auth_header(teacher_token), json={
                               "question_type": "single_choice",
                               "prompt": "2 + 2 = ?",
                               "options": {"A": "4", "B": "5"},
                               "correct_answer": {"correct": ["A"]},
                               "points": 10,
                           })
    assert question.status_code == 201, question.text
    published = client.patch(f"{API}/exams/{exam_id}", headers=auth_header(teacher_token),
                             json={"status": "published"})
    assert published.status_code == 200, published.text
    return exam_id, question.json()["id"], students


def test_scenario_full_exam_against_real_exam_routes(capacity, client, app, db_session_factory):
    exam_id, question_id, students = _seed_exam(
        client, db_session_factory, tag="full", student_count=2)
    users = {name: PASSWORD for name in students}
    manifest = _manifest(users, exam_id=exam_id, question_ids=(question_id,))
    report = asyncio.run(capacity.run_scenario_phase(
        manifest, "full-exam", transport=httpx.ASGITransport(app=app)))

    assert report["ok"] is True, report
    assert report["checks"]["concentrated_session"]["ok"] is True
    assert report["checks"]["reconnect_refresh"]["ok"] is True
    assert report["checks"]["submit_idempotency"]["ok"] is True
    assert report["checks"]["submit_idempotency"]["expected"] == 2
    assert report["checks"]["submit_idempotency"]["distinct_receipts"] == 2

    from sqlalchemy import select

    from app.models import ExamSubmission, User

    with db_session_factory() as db:
        rows = db.execute(
            select(ExamSubmission, User.username)
            .join(User, User.id == ExamSubmission.student_id)
            .where(ExamSubmission.exam_id == exam_id)
        ).all()
        assert {username for _, username in rows} == set(students)
        assert all(submission.status in ("graded", "grading", "submitted")
                   for submission, _ in rows)
        assert all(submission.submission_reason == "manual" for submission, _ in rows)


def test_combined_load_then_scenario_adopts_device_against_real_routes(
        capacity, client, app, db_session_factory):
    exam_id, question_id, students = _seed_exam(
        client, db_session_factory, tag="combined", student_count=1)
    users = {name: PASSWORD for name in students}
    manifest = _manifest(users, exam_id=exam_id, question_ids=(question_id,))
    load_report = asyncio.run(capacity.run_load(
        manifest, ramp_seconds=0, steady_seconds=0.05, interval=0.001,
        transport=httpx.ASGITransport(app=app)))
    assert load_report["passed"] is True, load_report
    scenario = asyncio.run(capacity.run_scenario_phase(
        manifest, "submit", transport=httpx.ASGITransport(app=app)))
    assert scenario["ok"] is True, scenario
    assert scenario["checks"]["concentrated_session"]["adopted"] == 1
    assert scenario["checks"]["submit_idempotency"]["ok"] is True

    from sqlalchemy import select

    from app.models import ExamSubmission

    with db_session_factory() as db:
        submissions = db.scalars(select(ExamSubmission).where(
            ExamSubmission.exam_id == exam_id)).all()
        assert len(submissions) == 1
        assert submissions[0].status in ("graded", "grading", "submitted")
        assert submissions[0].submission_reason == "manual"


def test_scenario_takeover_against_real_exam_routes(capacity, client, app, db_session_factory):
    exam_id, question_id, students = _seed_exam(
        client, db_session_factory, tag="takeover", student_count=2)
    users = {name: PASSWORD for name in students}
    manifest = _manifest(users, exam_id=exam_id, question_ids=(question_id,))
    report = asyncio.run(capacity.run_scenario_phase(
        manifest, "reconnect-takeover", transport=httpx.ASGITransport(app=app)))

    assert report["ok"] is True, report
    takeover = report["checks"]["takeover"]
    assert takeover["expected"] == 2 and takeover["takeover_ok"] == 2
    assert takeover["old_device_rejected"] == 2
    assert takeover["old_device_cookie_rejected"] == 2
    assert takeover["new_device_saved"] == 2
    assert takeover["ok"] is True
    assert report["checks"]["final_verification"]["verified"] == 2
    assert report["expected_rejections"]["DEVICE_SUPERSEDED"] == 4
