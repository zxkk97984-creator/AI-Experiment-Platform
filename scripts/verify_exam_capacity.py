#!/usr/bin/env python3
"""考试答案保存容量验证：30/100/200 名独立测试学生，遵守批次五的判定基线。

判据（暂定本地基线，不是生产 SLA）：

* 读取（GET /exams/{id}/session）P95 ≤ 1 秒
* 保存（PUT /exams/{id}/answers）P95 ≤ 2 秒、P99 ≤ 5 秒
* 零答案丢失（结束时逐人核对服务端答案）
* 零版本回退（同一题的 expected_version 只增不减）
* 429/409/5xx/超时全部进入报告，**不从分母里剔除**

两种用法：

    # 1) 在可丢弃数据库里造 N 名独立学生 + 一场考试（显式确认标志）
    python scripts/verify_exam_capacity.py seed --students 30 --out /tmp/exam-capacity.json

    # 2) 对指定服务跑负载（ramp 60s，稳定期默认 300s；200 人建议 1800s）
    python scripts/verify_exam_capacity.py run --manifest /tmp/exam-capacity.json \
        --ramp-seconds 60 --steady-seconds 300 --report .runtime/review-fixes-20261012/capacity-30.json

脚本自身：每人最多一个保存在途；按服务器返回的版本推进；不写业务库（seed 只在显式要求时
对给定 DAI_DATABASE_URL 生效，且必须带 --allow-disposable-database）。
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack
import json
import math
import os
import secrets
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1] / "backend"
READ_P95_LIMIT_MS = 1000
SAVE_P95_LIMIT_MS = 2000
SAVE_P99_LIMIT_MS = 5000
COMPLETED_SUBMISSION_STATUSES = ("submitted", "grading", "graded", "review_required")


def _student_tag(index: int) -> str:
    """报告脱敏：只以序号标识考生，不输出账号、学号、姓名、令牌或答案内容。"""
    return f"student#{index + 1:04d}"


def _is_positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _cookie_value(client: httpx.AsyncClient, name: str) -> str | None:
    for cookie in client.cookies.jar:
        if cookie.name == name:
            return cookie.value
    return None


def _error_code(response: httpx.Response) -> str | None:
    try:
        detail = response.json().get("detail")
    except Exception:  # noqa: BLE001 - 非 JSON 错误响应按状态码处理
        return None
    if isinstance(detail, dict):
        code = detail.get("code")
        return str(code) if code else None
    return None


def _is_device_superseded(response: httpx.Response | None) -> bool:
    return (response is not None and response.status_code == 409
            and _error_code(response) == "DEVICE_SUPERSEDED")


def _parse_saved_answers(raw_answers, *, questions: set[int] | None = None) -> dict[int, dict]:
    """校验会话返回的 saved_answers 结构，返回 question_id -> 条目。"""
    if raw_answers is None:
        raw_answers = []
    if not isinstance(raw_answers, list):
        raise ValueError("saved-answers-shape")
    parsed: dict[int, dict] = {}
    for item in raw_answers:
        if not isinstance(item, dict):
            raise ValueError("answer-shape")
        question_id = item.get("question_id")
        version = item.get("version")
        if not isinstance(question_id, int) or isinstance(question_id, bool):
            raise ValueError("answer-question-id")
        if questions is not None and question_id not in questions:
            raise ValueError("answer-question-id")
        if question_id in parsed:
            raise ValueError("answer-question-id")
        if not isinstance(version, int) or isinstance(version, bool) or version < 0:
            raise ValueError("answer-version")
        parsed[question_id] = item
    return parsed


def _selection_matches(saved: dict, selection: list[str]) -> bool:
    raw = saved.get("selected_options")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        return False
    try:
        return sorted(str(value) for value in raw) == sorted(str(value) for value in selection)
    except TypeError:
        return False


def build_targets(*, read_p95: float, save_p95: float, save_p99: float,
                  missing: int, mismatched: int, unverified: int, regressions: int,
                  error_count: int, expected_students: int, saved_students: int,
                  verified_students: int, save_samples: int) -> tuple[dict, dict, bool]:
    """容量门禁判据（A13）：延迟分位数 **加** 错误数、人数覆盖与每人成功样本。

    只比较分位数会把"全员 500、零成功保存"误判为通过——这里要求：

    * 全部 HTTP/协议/任务异常计入 ``error_count``，必须为 0；
    * 完整人数覆盖（每人都有成功保存样本、每位学生都完成最终答案核对）；
    * 存在实际样本量（``save_samples >= expected_students``）。
    """
    targets = {
        f"read_p95_le_{READ_P95_LIMIT_MS}ms": read_p95 <= READ_P95_LIMIT_MS,
        f"save_p95_le_{SAVE_P95_LIMIT_MS}ms": save_p95 <= SAVE_P95_LIMIT_MS,
        f"save_p99_le_{SAVE_P99_LIMIT_MS}ms": save_p99 <= SAVE_P99_LIMIT_MS,
        "zero_answer_loss": missing == 0 and mismatched == 0 and unverified == 0,
        "zero_version_regression": regressions == 0,
        "zero_errors": error_count == 0,
        "full_coverage": (unverified == 0 and expected_students > 0
                          and saved_students >= expected_students
                          and verified_students >= expected_students
                          and save_samples >= expected_students),
        "every_student_saved": (expected_students > 0
                                and saved_students >= expected_students),
        "final_answers_verified": (expected_students > 0
                                   and verified_students >= expected_students),
    }
    coverage = {
        "expected_students": expected_students,
        "saved_students": saved_students,
        "verified_students": verified_students,
        "unverified_students": unverified,
        "save_samples": save_samples,
    }
    return targets, coverage, all(targets.values())


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


@dataclass
class Latency:
    read_ms: list[float] = field(default_factory=list)
    save_ms: list[float] = field(default_factory=list)
    statuses: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def note(self, bucket: str, status: int) -> None:
        self.statuses[f"{bucket}:{status}"] = self.statuses.get(f"{bucket}:{status}", 0) + 1


@dataclass
class Student:
    username: str
    password: str
    token: str = ""
    submission_id: int | None = None
    versions: dict[int, int] = field(default_factory=dict)
    answered: dict[int, list[str]] = field(default_factory=dict)
    saving: int = 0
    version_regressions: int = 0
    write_generation: int = 1  # 换机/接管会推进写入代次；每次保存都必须回传当前值
    saved_ok: int = 0          # 成功保存次数（A13：每人必须有成功样本）
    verified: bool = False     # 核对阶段是否成功读取到会话
    access_expires_at: float = 0.0


@dataclass
class ScenarioRecord:
    tag: str
    student: Student
    client: httpx.AsyncClient


def _client(base_url: str, timeout: float = 20.0,
            transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    # 本机回环验证：显式关闭环境代理，避免宿主代理影响结果
    return httpx.AsyncClient(base_url=base_url, timeout=timeout, trust_env=False,
                             transport=transport)


def _expires_at(payload: dict) -> float:
    expires_in = payload.get("expires_in", 1800)
    if isinstance(expires_in, bool) or not isinstance(expires_in, (int, float)) or expires_in <= 0:
        expires_in = 1800
    return time.monotonic() + float(expires_in)


async def _login(client: httpx.AsyncClient, student: Student) -> bool:
    response = await client.post("/api/v1/auth/login",
                                 json={"username": student.username, "password": student.password})
    if response.status_code != 200:
        return False
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001 - 非 JSON 响应按登录失败处理
        return False
    if not isinstance(payload, dict):
        return False
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        return False
    student.token = token
    student.access_expires_at = _expires_at(payload)
    return True


async def _refresh_if_needed(client: httpx.AsyncClient, student: Student) -> bool:
    """Use this student's own refresh-cookie jar before its access token expires."""
    if student.access_expires_at and time.monotonic() + 60 < student.access_expires_at:
        return True
    response = await client.post("/api/v1/auth/refresh", json={})
    if response.status_code != 200:
        return False
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(payload, dict):
        return False
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        return False
    student.token = token
    student.access_expires_at = _expires_at(payload)
    return True


def _auth(student: Student) -> dict[str, str]:
    return {"Authorization": f"Bearer {student.token}"}


def _apply_started_submission(student: Student, submission) -> bool:
    if not isinstance(submission, dict) or submission.get("status") != "started":
        return False
    submission_id = submission.get("id")
    if not _is_positive_int(submission_id):
        return False
    raw_generation = submission.get("write_generation")
    if raw_generation is None:
        generation = max(1, student.write_generation or 1)
    elif _is_positive_int(raw_generation):
        generation = raw_generation
    else:
        return False
    student.submission_id = submission_id
    student.write_generation = generation
    return True


async def _adopt_device(client: httpx.AsyncClient, exam_id: int, student: Student,
                        *, device_id: str) -> bool:
    """当前设备没有写入凭证时，按平台换机路由二次验密接管以取得新代次与凭证。"""
    response = await client.post(
        f"/api/v1/exams/{exam_id}/takeover", headers=_auth(student),
        json={"current_password": student.password,
              "expected_write_generation": student.write_generation,
              "device_id": device_id[:64]},
    )
    if response.status_code != 200:
        return False
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(body, dict):
        return False
    submission = body.get("submission")
    if not isinstance(submission, dict) or submission.get("status") != "started":
        return False
    submission_id = submission.get("id")
    if not _is_positive_int(submission_id):
        return False
    if student.submission_id is not None and submission_id != student.submission_id:
        return False
    generation = submission.get("write_generation")
    if not _is_positive_int(generation) or generation <= student.write_generation:
        return False
    try:
        saved = _parse_saved_answers(body.get("saved_answers") or [])
    except ValueError:
        return False
    student.submission_id = submission_id
    student.write_generation = generation
    for question_id, item in saved.items():
        student.versions[question_id] = max(student.versions.get(question_id, 0), item["version"])
    return True


async def _ensure_started(client: httpx.AsyncClient, exam_id: int, student: Student) -> bool:
    session = await client.get(f"/api/v1/exams/{exam_id}/session", headers=_auth(student))
    if session.status_code != 200:
        return False
    try:
        payload = session.json()
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(payload, dict):
        return False
    submission = payload.get("submission")
    if isinstance(submission, dict) and submission.get("status") == "started":
        if not _apply_started_submission(student, submission):
            return False
        try:
            saved = _parse_saved_answers(payload.get("saved_answers") or [])
        except ValueError:
            return False
        for question_id, item in saved.items():
            student.versions[question_id] = item["version"]
        if payload.get("can_write") is False or payload.get("takeover_required") is True:
            if payload.get("takeover_required"):
                return await _adopt_device(client, exam_id, student, device_id="capacity-load")
            return False
        return True
    started = await client.post(f"/api/v1/exams/{exam_id}/start", headers=_auth(student))
    if started.status_code not in (200, 201):
        return False
    try:
        started_payload = started.json()
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(started_payload, dict):
        return False
    if not _apply_started_submission(student, started_payload.get("submission") or {}):
        return False
    try:
        saved = _parse_saved_answers(started_payload.get("saved_answers") or [])
    except ValueError:
        return False
    for question_id, item in saved.items():
        student.versions[question_id] = item["version"]
    if started_payload.get("can_write") is False or started_payload.get("takeover_required") is True:
        if started_payload.get("takeover_required"):
            return await _adopt_device(client, exam_id, student, device_id="capacity-load")
        return False
    return True


async def _one_student_loop(client: httpx.AsyncClient, exam_id: int, student: Student,
                            questions: list[int], latency: Latency, stop: asyncio.Event,
                            interval: float) -> None:
    choice = ["A", "B"]
    round_index = 0
    while not stop.is_set():
        if student.saving:
            await asyncio.sleep(0.05)
            continue
        question_id = questions[round_index % len(questions)]
        selection = [choice[round_index % 2]]
        expected = student.versions.get(question_id, 0)
        payload = {"expected_write_generation": student.write_generation, "answers": [{
            "question_id": question_id,
            "expected_version": expected,
            "selected_options": selection,
        }]}
        student.saving = 1
        started = time.perf_counter()
        try:
            if not await _refresh_if_needed(client, student):
                latency.errors.append("refresh-before-save")
                break
            response = await client.put(f"/api/v1/exams/{exam_id}/answers", headers=_auth(student),
                                        json=payload)
            elapsed = (time.perf_counter() - started) * 1000
            latency.save_ms.append(elapsed)
            latency.note("save", response.status_code)
            if response.status_code == 200:
                try:
                    response_payload = response.json()
                    results = response_payload.get("results")
                    if not isinstance(results, list) or len(results) != 1:
                        raise ValueError("save-results-cardinality")
                    result = results[0]
                    if not isinstance(result, dict) or result.get("question_id") != question_id:
                        raise ValueError("save-result-question-id")
                    if result.get("ok") is not True:
                        raise ValueError(f"save-item:{result.get('code') or 'not-ok'}")
                    version = result.get("version")
                    if not isinstance(version, int) or isinstance(version, bool) or version <= 0:
                        raise ValueError("save-result-version")
                    if version < expected:
                        student.version_regressions += 1
                        raise ValueError("save-result-version-regression")
                    if version == expected:
                        raise ValueError("save-result-version")
                    student.versions[question_id] = max(student.versions.get(question_id, 0), version)
                    student.answered[question_id] = selection
                    student.saved_ok += 1
                except (ValueError, TypeError, KeyError) as exc:
                    latency.errors.append(f"save-protocol:{str(exc)[:80]}")
            elif response.status_code == 409:
                latency.errors.append("save-conflict")
            else:
                latency.errors.append(f"save-http:{response.status_code}")
        except Exception as exc:  # 超时/连接错误都计入
            latency.save_ms.append((time.perf_counter() - started) * 1000)
            latency.errors.append(f"save-exc:{type(exc).__name__}")
        finally:
            student.saving = 0

        read_started = time.perf_counter()
        try:
            if not await _refresh_if_needed(client, student):
                latency.errors.append("refresh-before-read")
                round_index += 1
                await asyncio.sleep(interval)
                continue
            session = await client.get(f"/api/v1/exams/{exam_id}/session", headers=_auth(student))
            latency.read_ms.append((time.perf_counter() - read_started) * 1000)
            latency.note("read", session.status_code)
            if session.status_code == 200:
                try:
                    payload_session = session.json()
                    if not isinstance(payload_session, dict):
                        raise ValueError("read-shape")
                    parsed_answers = _parse_saved_answers(
                        payload_session.get("saved_answers"), questions=set(questions))
                    for saved_question_id, saved in parsed_answers.items():
                        version = saved["version"]
                        current = student.versions.get(saved_question_id, 0)
                        if version < current:
                            student.version_regressions += 1
                        student.versions[saved_question_id] = max(current, version)
                except (ValueError, TypeError, KeyError) as exc:
                    latency.errors.append(f"read-protocol:{str(exc)[:80]}")
            else:
                latency.errors.append(f"read-http:{session.status_code}")
        except Exception as exc:
            latency.read_ms.append((time.perf_counter() - read_started) * 1000)
            latency.errors.append(f"read-exc:{type(exc).__name__}")

        round_index += 1
        await asyncio.sleep(interval)


async def run_load(manifest: dict, ramp_seconds: int, steady_seconds: int,
                   interval: float, timeout: float = 20.0,
                   transport: httpx.AsyncBaseTransport | None = None) -> dict:
    manifest = manifest if isinstance(manifest, dict) else {}
    base_url = str(manifest.get("base_url") or "").rstrip("/")
    exam_id = manifest.get("exam_id")
    raw_questions = manifest.get("question_ids")
    questions = ([item for item in raw_questions if _is_positive_int(item)]
                 if isinstance(raw_questions, list) else [])
    latency = Latency()
    if not base_url:
        latency.errors.append("manifest:base-url")
    if not _is_positive_int(exam_id):
        latency.errors.append("manifest:exam-id")
    if not questions or (isinstance(raw_questions, list) and len(questions) != len(raw_questions)):
        latency.errors.append("manifest:question-ids")

    raw_students = manifest.get("students")
    if not isinstance(raw_students, list) or not raw_students:
        latency.errors.append("manifest:students-empty")
        raw_students = []
    students: list[Student] = []
    login_jobs: list[tuple[int, Student]] = []
    seen_usernames: set[str] = set()
    for index, item in enumerate(raw_students):
        username = item.get("username") if isinstance(item, dict) else None
        password = item.get("password") if isinstance(item, dict) else None
        if (not isinstance(username, str) or not username.strip()
                or not isinstance(password, str) or not password):
            latency.errors.append(f"manifest:{_student_tag(index)}:invalid")
            students.append(Student("", ""))
            continue
        student = Student(username, password)
        students.append(student)
        if username in seen_usernames:
            latency.errors.append(f"manifest:{_student_tag(index)}:duplicate-account")
            continue
        seen_usernames.add(username)
        login_jobs.append((index, student))

    started_at = datetime.now(timezone.utc)
    stop = asyncio.Event()
    active: list[tuple[Student, httpx.AsyncClient]] = []
    async with AsyncExitStack() as stack:
        authenticated: list[Student] = []
        for position, (index, student) in enumerate(login_jobs):
            try:
                client = await stack.enter_async_context(
                    _client(base_url, timeout, transport=transport))
                if await _login(client, student) and await _ensure_started(client, exam_id, student):
                    authenticated.append(student)
                    active.append((student, client))
                else:
                    latency.errors.append(f"setup:{_student_tag(index)}")
            except Exception as exc:  # noqa: BLE001 - 登录/开场超时不得中断整场验证
                latency.errors.append(f"setup-exc:{type(exc).__name__}")
            # 登录是 bcrypt 密集操作：错开一点，避免 100 个并发登录把 CPU 打满
            await asyncio.sleep(0.05 if position else 0)
        ramp_step = max(ramp_seconds / len(active), 0.05) if active else 0
        tasks = []
        if questions:
            for position, (student, client) in enumerate(active):
                tasks.append(asyncio.create_task(
                    _one_student_loop(client, exam_id, student, questions, latency, stop, interval)))
                await asyncio.sleep(ramp_step)

        await asyncio.sleep(steady_seconds)
        stop.set()
        task_results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in task_results:
            if isinstance(result, BaseException):
                latency.errors.append(f"task-exc:{type(result).__name__}")

        # 逐人核对：服务端答案必须与本地最后一次成功保存一致（零答案丢失）。
        # 核对阶段同样计入失败：超时/连接错误 = 该学生未验证（绝不当成"没丢"）。
        missing = 0
        mismatched = 0
        unverified = 0
        for student, client in active:
            try:
                if not await _refresh_if_needed(client, student):
                    unverified += 1
                    latency.errors.append("verify-refresh")
                    continue
                session = await client.get(f"/api/v1/exams/{exam_id}/session",
                                           headers=_auth(student))
            except Exception as exc:  # noqa: BLE001 - 核对超时/断连都算未验证
                unverified += 1
                latency.errors.append(f"verify-exc:{type(exc).__name__}")
                continue
            if session.status_code != 200:
                missing += 1
                latency.errors.append(f"verify-http:{session.status_code}")
                continue
            try:
                payload_session = session.json()
                if not isinstance(payload_session, dict):
                    raise ValueError("verify-shape")
                server_answers = _parse_saved_answers(
                    payload_session.get("saved_answers"), questions=set(questions))
                student.verified = True
            except (ValueError, TypeError, KeyError) as exc:
                unverified += 1
                latency.errors.append(f"verify-protocol:{str(exc)[:80]}")
                continue
            for question_id, selection in student.answered.items():
                saved = server_answers.get(question_id)
                if saved is None:
                    missing += 1
                    continue
                if not _selection_matches(saved, selection):
                    mismatched += 1
                server_version = saved.get("version")
                if (isinstance(server_version, int) and not isinstance(server_version, bool)
                        and server_version < student.versions.get(question_id, 0)):
                    student.version_regressions += 1

    elapsed = (datetime.now(timezone.utc) - started_at).total_seconds()
    read_p95 = _percentile(latency.read_ms, 0.95)
    save_p95 = _percentile(latency.save_ms, 0.95)
    save_p99 = _percentile(latency.save_ms, 0.99)
    regressions = sum(student.version_regressions for student in students)
    saved_students = sum(1 for student in students if student.saved_ok > 0)
    successful_save_samples = sum(student.saved_ok for student in students)
    verified_students = sum(1 for student in students if student.verified)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base_url,
        "students": len(students),
        "authenticated_students": len(authenticated),
        "ramp_seconds": ramp_seconds,
        "steady_seconds": steady_seconds,
        "elapsed_seconds": round(elapsed, 1),
        "read": {"count": len(latency.read_ms), "p95_ms": round(read_p95, 1),
                 "max_ms": round(max(latency.read_ms, default=0.0), 1)},
        "save": {"count": len(latency.save_ms), "p95_ms": round(save_p95, 1),
                 "p99_ms": round(save_p99, 1),
                 "max_ms": round(max(latency.save_ms, default=0.0), 1)},
        "successful_save_samples": successful_save_samples,
        "statuses": latency.statuses,
        "errors": latency.errors[:50],
        "error_count": len(latency.errors),
        "answer_loss": {"missing": missing, "mismatched": mismatched,
                        "unverified_students": unverified},
        "version_regressions": regressions,
        "targets": {
            f"read_p95_le_{READ_P95_LIMIT_MS}ms": read_p95 <= READ_P95_LIMIT_MS,
            f"save_p95_le_{SAVE_P95_LIMIT_MS}ms": save_p95 <= SAVE_P95_LIMIT_MS,
            f"save_p99_le_{SAVE_P99_LIMIT_MS}ms": save_p99 <= SAVE_P99_LIMIT_MS,
            "zero_answer_loss": missing == 0 and mismatched == 0 and unverified == 0,
            "zero_version_regression": regressions == 0,
        },
    }
    # A13：passed 必须覆盖"协议/任务异常 + 人数覆盖 + 每人成功保存 + 最终答案校验"，
    # 只比较延迟分位数会把"全员 500"误判为通过。
    targets, coverage, passed = build_targets(
        read_p95=read_p95, save_p95=save_p95, save_p99=save_p99,
        missing=missing, mismatched=mismatched, unverified=unverified,
        regressions=regressions, error_count=len(latency.errors),
        expected_students=len(students), saved_students=saved_students,
        verified_students=verified_students, save_samples=successful_save_samples)
    report["targets"].update(targets)
    report["coverage"] = coverage
    report["passed"] = passed
    return report



def _receipt_from_submit_response(response: httpx.Response | None) -> tuple[dict | None, str]:
    """按平台 `POST /exams/{id}/submit` 实际响应核对唯一交卷回执字段。"""
    if response is None:
        return None, "request-exception"
    if response.status_code != 201:
        return None, f"http-{response.status_code}"
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        return None, "response-not-json"
    if not isinstance(body, dict):
        return None, "response-shape"
    submission = body.get("submission")
    if not isinstance(submission, dict):
        return None, "submission-shape"
    submission_id = submission.get("id")
    status_value = submission.get("status")
    reason = submission.get("submission_reason")
    submitted_at = submission.get("submitted_at")
    if not _is_positive_int(submission_id):
        return None, "receipt-id"
    if status_value not in COMPLETED_SUBMISSION_STATUSES:
        return None, "receipt-status"
    if reason != "manual":
        return None, "receipt-reason"
    if submitted_at is None:
        return None, "receipt-submitted-at"
    return {
        "id": submission_id, "status": status_value, "reason": reason,
        "submitted_at": submitted_at,
    }, ""


async def _submit_once(client: httpx.AsyncClient, student: Student, exam_id: int) -> httpx.Response | None:
    try:
        return await client.post(
            f"/api/v1/exams/{exam_id}/submit", headers=_auth(student),
            json={"expected_write_generation": student.write_generation})
    except Exception:  # noqa: BLE001 - 超时/断连由调用方计入错误
        return None


async def run_scenario_phase(manifest: dict, scenario: str, *, timeout: float = 20.0,
                             transport: httpx.AsyncBaseTransport | None = None) -> dict:
    """集中开考、断网重连、换机与交卷幂等场景（06.3 / 06.4）。

    每个场景都要求 manifest 中全部独立学生覆盖：可登录、真正并发开考、
    刷新各自 Cookie、完成换机/旧设备拒绝或交卷回执核对。空名单、登录失败或
    任何未覆盖考生都会使 ``ok`` 为 false；报告绝不包含账号、令牌或答案内容。
    """
    manifest = manifest if isinstance(manifest, dict) else {}
    base_url = str(manifest.get("base_url") or "").rstrip("/")
    exam_id = manifest.get("exam_id")
    raw_questions = manifest.get("question_ids")
    question_ids = ([item for item in raw_questions if _is_positive_int(item)]
                    if isinstance(raw_questions, list) else [])
    raw_rows = manifest.get("students")
    rows = raw_rows if isinstance(raw_rows, list) else []
    expected = len(rows)
    result: dict = {
        "scenario": scenario, "checks": {}, "expected_rejections": {}, "errors": [],
        "students_expected": expected, "students_authenticated": 0,
    }

    def fail_early(message: str) -> dict:
        result["errors"].append(message)
        result["checks"]["concentrated_session"] = {
            "count": 0, "expected": expected, "started": 0, "adopted": 0,
            "distinct_submissions": 0, "p95_ms": None, "limit_ms": READ_P95_LIMIT_MS,
            "ok": False,
        }
        result["checks"]["reconnect_refresh"] = {
            "attempted": 0, "expected": expected, "failed": 0, "verified": 0,
            "rotated_cookies": 0, "ok": False,
        }
        result["coverage"] = {"expected_students": expected, "authenticated_students": 0}
        result["ok"] = False
        return result

    if not base_url:
        return fail_early("manifest:base-url")
    if not _is_positive_int(exam_id):
        return fail_early("manifest:exam-id")
    if not question_ids or (isinstance(raw_questions, list) and len(question_ids) != len(raw_questions)):
        return fail_early("manifest:question-ids")
    if not rows:
        return fail_early("manifest:students-empty")
    question_id = question_ids[0]

    prepared: list[tuple[int, str, str]] = []
    seen_usernames: set[str] = set()
    for index, item in enumerate(rows):
        tag = _student_tag(index)
        username = item.get("username") if isinstance(item, dict) else None
        password = item.get("password") if isinstance(item, dict) else None
        if (not isinstance(username, str) or not username.strip()
                or not isinstance(password, str) or not password):
            result["errors"].append(f"manifest:{tag}:invalid")
            continue
        if username in seen_usernames:
            result["errors"].append(f"manifest:{tag}:duplicate-account")
            continue
        seen_usernames.add(username)
        prepared.append((index, username, password))

    active: list[ScenarioRecord] = []
    async with AsyncExitStack() as stack:
        for index, username, password in prepared:
            tag = _student_tag(index)
            try:
                client = await stack.enter_async_context(
                    _client(base_url, timeout, transport=transport))
                student = Student(username, password)
                if await _login(client, student):
                    active.append(ScenarioRecord(tag=tag, student=student, client=client))
                else:
                    result["errors"].append(f"login:{tag}")
            except Exception as exc:  # noqa: BLE001
                result["errors"].append(f"login-exc:{tag}:{type(exc).__name__}")
            # 登录是 bcrypt 密集操作：集中开考前错开登录，避免把 CPU 打满
            await asyncio.sleep(0.02 if index else 0)
        result["students_authenticated"] = len(active)

        # ── 集中开考：每个学生用自己的账号与独立 Cookie jar 并发 POST /start ──
        if active:
            barrier = asyncio.Barrier(len(active)) if hasattr(asyncio, "Barrier") else None

            async def concentrated(record: ScenarioRecord) -> dict:
                outcome = {"ok": False, "latency": None, "adopted": False,
                           "submission_id": None, "error": None}
                try:
                    if barrier is not None:
                        await barrier.wait()
                    started_at = time.perf_counter()
                    try:
                        response = await record.client.post(
                            f"/api/v1/exams/{exam_id}/start", headers=_auth(record.student))
                        outcome["latency"] = (time.perf_counter() - started_at) * 1000
                    except Exception as exc:  # noqa: BLE001
                        outcome["latency"] = (time.perf_counter() - started_at) * 1000
                        outcome["error"] = f"start-exc:{record.tag}:{type(exc).__name__}"
                        return outcome
                    if response.status_code not in (200, 201):
                        outcome["error"] = f"start:{record.tag}:{response.status_code}"
                        return outcome
                    try:
                        payload = response.json()
                    except Exception:  # noqa: BLE001
                        outcome["error"] = f"start:{record.tag}:response-not-json"
                        return outcome
                    if not isinstance(payload, dict):
                        outcome["error"] = f"start:{record.tag}:response-shape"
                        return outcome
                    submission = payload.get("submission")
                    if not _apply_started_submission(record.student, submission):
                        outcome["error"] = f"start:{record.tag}:protocol"
                        return outcome
                    try:
                        saved = _parse_saved_answers(payload.get("saved_answers") or [])
                    except ValueError:
                        outcome["error"] = f"start:{record.tag}:protocol"
                        return outcome
                    for saved_question_id, item in saved.items():
                        record.student.versions[saved_question_id] = item["version"]
                    if (payload.get("can_write") is False
                            or payload.get("takeover_required") is True):
                        if not payload.get("takeover_required"):
                            outcome["error"] = f"start:{record.tag}:no-write-access"
                            return outcome
                        adopted = await _adopt_device(
                            record.client, exam_id, record.student,
                            device_id=f"capacity-{record.tag}-a")
                        if not adopted:
                            outcome["error"] = f"start:{record.tag}:adopt-failed"
                            return outcome
                        outcome["adopted"] = True
                    outcome["submission_id"] = record.student.submission_id
                    outcome["ok"] = True
                    return outcome
                except Exception as exc:  # noqa: BLE001
                    outcome["error"] = f"start-exc:{record.tag}:{type(exc).__name__}"
                    return outcome

            outcomes = await asyncio.gather(*(concentrated(record) for record in active))
            latencies: list[float] = []
            seen_submissions: dict[int, str] = {}
            started_ok = adopted_count = 0
            for record, outcome in zip(active, outcomes):
                if outcome["latency"] is not None:
                    latencies.append(outcome["latency"])
                if outcome["error"]:
                    result["errors"].append(outcome["error"])
                submission_id = outcome["submission_id"]
                if outcome["ok"] and submission_id is not None:
                    if submission_id in seen_submissions:
                        outcome["ok"] = False
                        result["errors"].append(f"start:{record.tag}:duplicate-submission")
                    else:
                        seen_submissions[submission_id] = record.tag
                if outcome["ok"]:
                    started_ok += 1
                    if outcome["adopted"]:
                        adopted_count += 1
                elif outcome["error"] is None and submission_id is not None:
                    # 仅因重复 submission 被判定失败的样本已经记录错误
                    pass
            p95 = _percentile(latencies, 0.95) if latencies else None
            concentrated_ok = bool(
                expected > 0 and len(active) == expected and started_ok == expected
                and len(seen_submissions) == expected and p95 is not None
                and p95 <= READ_P95_LIMIT_MS
                and not any(o["error"] for o in outcomes)
            )
            result["checks"]["concentrated_session"] = {
                "count": len(latencies), "expected": expected, "started": started_ok,
                "adopted": adopted_count, "distinct_submissions": len(seen_submissions),
                "p95_ms": round(p95, 1) if p95 is not None else None,
                "limit_ms": READ_P95_LIMIT_MS, "ok": concentrated_ok,
            }
        else:
            result["checks"]["concentrated_session"] = {
                "count": 0, "expected": expected, "started": 0, "adopted": 0,
                "distinct_submissions": 0, "p95_ms": None, "limit_ms": READ_P95_LIMIT_MS,
                "ok": False,
            }

        # ── 断网重连：各学生用自己 Cookie jar 刷新令牌并核对轮换与新令牌可用 ──
        async def refresh_one(record: ScenarioRecord) -> dict:
            student = record.student
            client = record.client
            old_token = student.token
            old_cookie = _cookie_value(client, "dai_refresh_token")
            try:
                response = await client.post("/api/v1/auth/refresh", json={})
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "rotated": False,
                        "error": f"refresh-exc:{record.tag}:{type(exc).__name__}"}
            if response.status_code != 200:
                return {"ok": False, "rotated": False,
                        "error": f"refresh:{record.tag}:{response.status_code}"}
            try:
                payload = response.json()
            except Exception:  # noqa: BLE001
                return {"ok": False, "rotated": False,
                        "error": f"refresh:{record.tag}:response-not-json"}
            if not isinstance(payload, dict):
                return {"ok": False, "rotated": False,
                        "error": f"refresh:{record.tag}:response-shape"}
            token = payload.get("access_token")
            if not isinstance(token, str) or not token:
                return {"ok": False, "rotated": False,
                        "error": f"refresh:{record.tag}:token-missing"}
            if old_token and token == old_token:
                return {"ok": False, "rotated": False,
                        "error": f"refresh:{record.tag}:token-not-rotated"}
            student.token = token
            student.access_expires_at = _expires_at(payload)
            new_cookie = _cookie_value(client, "dai_refresh_token")
            rotated = bool(old_cookie is not None and new_cookie is not None
                           and new_cookie != old_cookie)
            if old_cookie is not None and not rotated:
                return {"ok": False, "rotated": False,
                        "error": f"refresh:{record.tag}:cookie-not-rotated"}
            try:
                session = await client.get(
                    f"/api/v1/exams/{exam_id}/session", headers=_auth(student))
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "rotated": rotated,
                        "error": f"refresh-session-exc:{record.tag}:{type(exc).__name__}"}
            if session.status_code != 200:
                return {"ok": False, "rotated": rotated,
                        "error": f"refresh-session:{record.tag}:{session.status_code}"}
            try:
                session_payload = session.json()
                if not isinstance(session_payload, dict):
                    raise ValueError("session-shape")
                submission = session_payload.get("submission") or {}
                if (not isinstance(submission, dict)
                        or submission.get("id") != student.submission_id
                        or submission.get("status") != "started"):
                    raise ValueError("session-mismatch")
                if session_payload.get("can_write") is False:
                    raise ValueError("device-access-lost")
            except Exception:  # noqa: BLE001
                return {"ok": False, "rotated": rotated,
                        "error": f"refresh-session-protocol:{record.tag}"}
            return {"ok": True, "rotated": rotated, "error": None}

        refresh_outcomes = (await asyncio.gather(
            *(refresh_one(record) for record in active)) if active else [])
        refreshed_ok = rotated_count = refresh_failed = 0
        for outcome in refresh_outcomes:
            if outcome["ok"]:
                refreshed_ok += 1
                if outcome["rotated"]:
                    rotated_count += 1
            else:
                refresh_failed += 1
                if outcome["error"]:
                    result["errors"].append(outcome["error"])
        result["checks"]["reconnect_refresh"] = {
            "attempted": len(active), "expected": expected, "failed": refresh_failed,
            "verified": refreshed_ok, "rotated_cookies": rotated_count,
            "ok": bool(expected > 0 and len(active) == expected and refresh_failed == 0
                       and refreshed_ok == expected),
        }

        # ── 换机接管：旧设备两代次/凭证请求均被拒，新设备保存并最终核对 ──
        if scenario in ("takeover", "reconnect-takeover"):
            takeover_ok = old_gen_rejected = old_cookie_rejected = new_saved = 0
            takeover_errors: list[str] = []

            async def takeover_one(record: ScenarioRecord) -> dict:
                old_student = record.student
                old_client = record.client
                old_generation = old_student.write_generation
                if not old_student.submission_id or not _is_positive_int(old_generation):
                    return {"takeover_ok": False, "errors": [f"takeover:{record.tag}:setup"]}
                try:
                    new_client = await stack.enter_async_context(
                        _client(base_url, timeout, transport=transport))
                    new_student = Student(
                        old_student.username, old_student.password,
                        submission_id=old_student.submission_id,
                        write_generation=old_generation,
                    )
                    if not await _login(new_client, new_student):
                        return {"takeover_ok": False, "errors": [
                            f"takeover:{record.tag}:new-device-login"]}
                    try:
                        response = await new_client.post(
                            f"/api/v1/exams/{exam_id}/takeover", headers=_auth(new_student),
                            json={"current_password": new_student.password,
                                  "expected_write_generation": old_generation,
                                  "device_id": f"capacity-{record.tag}-b"[:64]})
                    except Exception as exc:  # noqa: BLE001
                        return {"takeover_ok": False, "errors": [
                            f"takeover-exc:{record.tag}:{type(exc).__name__}"]}
                    if response.status_code != 200:
                        return {"takeover_ok": False, "errors": [
                            f"takeover:{record.tag}:{response.status_code}"]}
                    try:
                        body = response.json()
                    except Exception:  # noqa: BLE001
                        return {"takeover_ok": False, "errors": [
                            f"takeover:{record.tag}:response-not-json"]}
                    submission = body.get("submission") if isinstance(body, dict) else None
                    if (not isinstance(submission, dict)
                            or submission.get("id") != old_student.submission_id
                            or submission.get("status") != "started"):
                        return {"takeover_ok": False, "errors": [
                            f"takeover:{record.tag}:protocol"]}
                    new_generation = submission.get("write_generation")
                    if (not _is_positive_int(new_generation)
                            or new_generation <= old_generation):
                        return {"takeover_ok": False, "errors": [
                            f"takeover:{record.tag}:generation"]}
                    try:
                        saved = _parse_saved_answers(body.get("saved_answers") or [])
                    except ValueError:
                        return {"takeover_ok": False, "errors": [
                            f"takeover:{record.tag}:protocol"]}
                    new_student.write_generation = new_generation
                    for saved_question_id, item in saved.items():
                        new_student.versions[saved_question_id] = item["version"]
                    current = saved.get(question_id)
                    current_version = current["version"] if current else 0
                    current_selection = (list(current.get("selected_options") or [])
                                         if current and isinstance(current.get("selected_options"), list)
                                         else [])
                    new_selection = ["B"] if current_selection == ["A"] else ["A"]
                    old_answer = {"question_id": question_id,
                                  "expected_version": current_version,
                                  "selected_options": ["A"]}
                    errors: list[str] = []
                    try:
                        stale_generation = await old_client.put(
                            f"/api/v1/exams/{exam_id}/answers", headers=_auth(old_student),
                            json={"expected_write_generation": old_generation,
                                  "answers": [old_answer]})
                    except Exception as exc:  # noqa: BLE001
                        stale_generation = None
                        errors.append(f"old-device-exc:{record.tag}:{type(exc).__name__}")
                    gen_rejected = _is_device_superseded(stale_generation)
                    if not gen_rejected:
                        status = getattr(stale_generation, "status_code", "exception")
                        errors.append(f"old-device-stale-generation:{record.tag}:{status}")
                    try:
                        stale_cookie = await old_client.put(
                            f"/api/v1/exams/{exam_id}/answers", headers=_auth(old_student),
                            json={"expected_write_generation": new_generation,
                                  "answers": [old_answer]})
                    except Exception as exc:  # noqa: BLE001
                        stale_cookie = None
                        errors.append(f"old-device-exc:{record.tag}:{type(exc).__name__}")
                    cookie_rejected = _is_device_superseded(stale_cookie)
                    if not cookie_rejected:
                        status = getattr(stale_cookie, "status_code", "exception")
                        errors.append(f"old-device-stale-cookie:{record.tag}:{status}")
                    new_save = None
                    try:
                        new_save = await new_client.put(
                            f"/api/v1/exams/{exam_id}/answers", headers=_auth(new_student),
                            json={"expected_write_generation": new_generation,
                                  "answers": [{"question_id": question_id,
                                               "expected_version": current_version,
                                               "selected_options": new_selection}]})
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"new-device-exc:{record.tag}:{type(exc).__name__}")
                    saved_ok = False
                    if new_save is not None and new_save.status_code == 200:
                        try:
                            save_payload = new_save.json()
                            results = save_payload.get("results")
                            if isinstance(results, list) and len(results) == 1:
                                item = results[0]
                                version = item.get("version") if isinstance(item, dict) else None
                                if (isinstance(item, dict) and item.get("ok") is True
                                        and item.get("question_id") == question_id
                                        and _is_positive_int(version)
                                        and version > current_version):
                                    saved_ok = True
                                    new_student.versions[question_id] = version
                                    new_student.answered[question_id] = new_selection
                                    new_student.saved_ok += 1
                        except Exception:  # noqa: BLE001
                            saved_ok = False
                    if not saved_ok:
                        status = getattr(new_save, "status_code", "exception")
                        errors.append(f"new-device-save:{record.tag}:{status}")
                    if saved_ok:
                        record.student = new_student
                        record.client = new_client
                    return {
                        "takeover_ok": True, "old_gen_rejected": gen_rejected,
                        "old_cookie_rejected": cookie_rejected, "new_saved": saved_ok,
                        "errors": errors,
                    }
                except Exception as exc:  # noqa: BLE001
                    return {"takeover_ok": False,
                            "errors": [f"takeover-exc:{record.tag}:{type(exc).__name__}"]}

            for record in active:
                outcome = await takeover_one(record)
                if outcome.get("takeover_ok"):
                    takeover_ok += 1
                if outcome.get("old_gen_rejected"):
                    old_gen_rejected += 1
                if outcome.get("old_cookie_rejected"):
                    old_cookie_rejected += 1
                if outcome.get("new_saved"):
                    new_saved += 1
                for message in outcome.get("errors") or []:
                    takeover_errors.append(message)
                    result["errors"].append(message)
            result["expected_rejections"]["DEVICE_SUPERSEDED"] = (
                old_gen_rejected + old_cookie_rejected)

            # 最终核对：每位学生服务端答案必须与新设备最后确认保存一致
            async def verify_one(record: ScenarioRecord) -> bool:
                student = record.student
                client = record.client
                if student.saved_ok <= 0 or not student.submission_id:
                    return False
                try:
                    if not await _refresh_if_needed(client, student):
                        return False
                    session = await client.get(
                        f"/api/v1/exams/{exam_id}/session", headers=_auth(student))
                except Exception:  # noqa: BLE001
                    return False
                if session.status_code != 200:
                    return False
                try:
                    payload = session.json()
                    submission = payload.get("submission") if isinstance(payload, dict) else None
                    if (not isinstance(submission, dict)
                            or submission.get("id") != student.submission_id
                            or submission.get("status") != "started"):
                        return False
                    saved = _parse_saved_answers(payload.get("saved_answers"))
                except Exception:  # noqa: BLE001
                    return False
                for saved_question_id, selection in student.answered.items():
                    item = saved.get(saved_question_id)
                    if item is None or not _selection_matches(item, selection):
                        return False
                    if item["version"] < student.versions.get(saved_question_id, 0):
                        return False
                return True

            verified_flags = (await asyncio.gather(
                *(verify_one(record) for record in active)) if active else [])
            verified_students = sum(1 for flag in verified_flags if flag)
            for record, flag in zip(active, verified_flags):
                if not flag:
                    result["errors"].append(f"final-verify:{record.tag}")
            result["checks"]["takeover"] = {
                "expected": expected, "attempted": len(active), "takeover_ok": takeover_ok,
                "old_device_rejected": old_gen_rejected,
                "old_device_cookie_rejected": old_cookie_rejected,
                "new_device_saved": new_saved,
                "ok": bool(expected > 0 and len(active) == expected
                           and takeover_ok == expected and old_gen_rejected == expected
                           and old_cookie_rejected == expected and new_saved == expected
                           and not takeover_errors),
            }
            result["checks"]["final_verification"] = {
                "expected": expected, "attempted": len(active),
                "verified": verified_students,
                "ok": bool(expected > 0 and len(active) == expected
                           and verified_students == expected),
            }

        # ── 交卷幂等：全员并发提交 + 并发重复请求 + 终态回执复核 ──
        if scenario in ("submit", "full-exam"):
            async def submit_one(record: ScenarioRecord) -> dict:
                student = record.student
                if not student.submission_id or not _is_positive_int(student.write_generation):
                    return {"errors": [f"submit:{record.tag}:not-started"]}
                first, second = await asyncio.gather(
                    _submit_once(record.client, student, exam_id),
                    _submit_once(record.client, student, exam_id),
                )
                errors: list[str] = []
                first_receipt, first_error = _receipt_from_submit_response(first)
                second_receipt, second_error = _receipt_from_submit_response(second)
                if first_error:
                    errors.append(f"submit:{record.tag}:first:{first_error}")
                if second_error:
                    errors.append(f"submit:{record.tag}:second:{second_error}")
                ids_match = False
                submitted = False
                if first_receipt and second_receipt:
                    ids_match = first_receipt["id"] == second_receipt["id"]
                    submitted = bool(ids_match
                                     and first_receipt["id"] == student.submission_id)
                    if not ids_match:
                        errors.append(f"submit:{record.tag}:receipt-mismatch")
                    elif first_receipt["id"] != student.submission_id:
                        errors.append(f"submit:{record.tag}:receipt-identity")
                third = await _submit_once(record.client, student, exam_id)
                third_receipt, third_error = _receipt_from_submit_response(third)
                if third_error:
                    errors.append(f"submit:{record.tag}:retry:{third_error}")
                retry_ok = bool(
                    first_receipt and third_receipt
                    and third_receipt["id"] == first_receipt["id"]
                    and third_receipt["id"] == student.submission_id)
                if first_receipt and third_receipt and not retry_ok:
                    errors.append(f"submit:{record.tag}:retry-mismatch")
                verified = bool(submitted and retry_ok)
                receipt_id = first_receipt["id"] if submitted and first_receipt else None
                return {
                    "submitted": submitted, "duplicate_same_receipt": ids_match and submitted,
                    "idempotent_retry": retry_ok, "receipts_verified": verified,
                    "receipt_id": receipt_id, "errors": errors,
                }

            submit_outcomes = await asyncio.gather(
                *(submit_one(record) for record in active))
            submitted_ok = duplicate_ok = retry_ok = verified_ok = 0
            receipt_ids: list[int] = []
            submit_errors: list[str] = []
            for outcome in submit_outcomes:
                submitted_ok += int(outcome["submitted"])
                duplicate_ok += int(outcome["duplicate_same_receipt"])
                retry_ok += int(outcome["idempotent_retry"])
                verified_ok += int(outcome["receipts_verified"])
                if outcome["receipt_id"] is not None:
                    receipt_ids.append(outcome["receipt_id"])
                for message in outcome["errors"]:
                    submit_errors.append(message)
                    result["errors"].append(message)
            if len(set(receipt_ids)) != len(receipt_ids):
                submit_errors.append("submit:duplicate-receipt-across-students")
                result["errors"].append("submit:duplicate-receipt-across-students")
            result["checks"]["submit_idempotency"] = {
                "expected": expected, "attempted": len(active), "submitted": submitted_ok,
                "duplicate_same_receipt": duplicate_ok, "idempotent_retry": retry_ok,
                "receipts_verified": verified_ok,
                "distinct_receipts": len(set(receipt_ids)),
                "ok": bool(expected > 0 and len(active) == expected
                           and submitted_ok == expected and duplicate_ok == expected
                           and retry_ok == expected and verified_ok == expected
                           and len(set(receipt_ids)) == expected and not submit_errors),
            }

    result["coverage"] = {
        "expected_students": expected,
        "authenticated_students": len(active),
        "checks": {name: bool(check.get("ok")) for name, check in result["checks"].items()
                   if isinstance(check, dict)},
    }
    result["ok"] = bool(
        expected > 0 and not result["errors"] and len(active) == expected
        and result["checks"]
        and all(isinstance(check, dict) and check.get("ok") is True
                for check in result["checks"].values())
    )
    return result

def seed_students(students: int, exam_questions: int, output: Path, base_url: str,
                  password: str) -> dict:
    """在给定 DAI_DATABASE_URL（必须可丢弃）里造独立学生与一场考试。"""
    database_url = os.environ.get("DAI_DATABASE_URL")
    if not database_url:
        raise SystemExit("seed 需要 DAI_DATABASE_URL 指向可丢弃数据库")
    sys.path.insert(0, str(BACKEND))
    from app.security import hash_password

    from app.database import Base, create_engine_from_url, sessionmaker_for_engine
    from app.models import (AcademicTerm, Course, CourseOffering, CourseTeachingClass,
                            Exam, ExamQuestion, TeachingClass, User)
    from app.services.offering_service import enroll_student

    engine = create_engine_from_url(database_url)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker_for_engine(engine)
    now = datetime.now(timezone.utc)
    created = []
    with factory() as db:
        teacher = db.query(User).filter(User.username == "capacity_teacher").one_or_none()
        if teacher is None:
            teacher = User(username="capacity_teacher", real_name="容量教师", role="teacher",
                           status="active", password_hash=hash_password(password))
            db.add(teacher)
            db.flush()
        term = AcademicTerm(code=f"cap-{secrets.token_hex(3)}", name="容量学期",
                            start_date=now.date(), end_date=(now + timedelta(days=120)).date(),
                            status="active")
        db.add(term)
        db.flush()
        klass = TeachingClass(academic_term_id=term.id, code=f"cap-{secrets.token_hex(3)}",
                              name="容量教学班", status="active")
        db.add(klass)
        db.flush()
        course = Course(title=f"容量课-{secrets.token_hex(3)}", status="published",
                        teacher_id=teacher.id, academic_term_id=term.id)
        db.add(course)
        db.flush()
        db.add(CourseTeachingClass(course_id=course.id, teaching_class_id=klass.id))
        offering = CourseOffering(course_id=course.id, academic_term_id=term.id,
                                  teaching_class_id=klass.id, teacher_id=teacher.id, status="active")
        db.add(offering)
        db.flush()
        exam = Exam(course_id=course.id, title=f"容量考试-{secrets.token_hex(3)}",
                    status="published", duration_minutes=120, offering_id=offering.id,
                    start_at=now - timedelta(minutes=10), end_at=now + timedelta(hours=2))
        db.add(exam)
        db.flush()
        question_ids = []
        for index in range(exam_questions):
            question = ExamQuestion(exam_id=exam.id, question_type="single_choice",
                                    prompt=f"容量题 {index + 1}", points=2,
                                    correct_answer={"correct": ["A"]},
                                    options={"A": "选项 A", "B": "选项 B"},
                                    order_index=index, grading_mode="legacy")
            db.add(question)
            db.flush()
            question_ids.append(question.id)
        for index in range(students):
            username = f"cap_student_{index + 1:04d}"
            student = db.query(User).filter_by(username=username).one_or_none()
            if student is None:
                student = User(username=username, real_name=f"容量学生{index + 1}",
                               role="student", status="active",
                               password_hash=hash_password(password))
                db.add(student)
                db.flush()
            enroll_student(db, offering, student.id, origin="class")
            created.append({"username": username, "password": password})
        db.commit()
        manifest = {
            "base_url": base_url,
            "exam_id": exam.id,
            "course_id": course.id,
            "question_ids": question_ids,
            "students": created,
        }
    engine.dispose()
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"exam_id": manifest["exam_id"], "students": len(created),
            "questions": len(manifest["question_ids"]), "manifest": str(output)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="考试答案保存容量验证")
    sub = parser.add_subparsers(dest="action", required=True)

    seed = sub.add_parser("seed", help="在可丢弃数据库里造学生与考试")
    seed.add_argument("--students", type=int, default=30)
    seed.add_argument("--questions", type=int, default=10)
    seed.add_argument("--base-url", default="http://127.0.0.1:8000")
    seed.add_argument("--password", default="Passw0rd!")
    seed.add_argument("--out", type=Path, required=True)
    seed.add_argument("--allow-disposable-database", action="store_true",
                      help="确认 DAI_DATABASE_URL 指向可丢弃数据库")

    run = sub.add_parser("run", help="按 manifest 跑负载")
    run.add_argument("--manifest", type=Path, required=True)
    run.add_argument("--ramp-seconds", type=int, default=60)
    run.add_argument("--steady-seconds", type=int, default=300)
    run.add_argument("--interval", type=float, default=1.0,
                     help="每个学生两轮之间的间隔（秒）")
    run.add_argument("--timeout", type=float, default=20.0,
                     help="单请求超时（秒）；超时计入错误，不从分母剔除")
    run.add_argument("--report", type=Path, default=None)
    run.add_argument("--scenario", choices=["standard", "takeover", "reconnect-takeover", "submit", "full-exam"],
                     default="standard", help="附加场景：集中读取、换机、交卷幂等或整场模拟")

    args = parser.parse_args(argv)
    if args.action == "seed":
        if not args.allow_disposable_database:
            raise SystemExit("必须显式传 --allow-disposable-database（避免误对业务库造数据）")
        result = seed_students(args.students, args.questions, args.out, args.base_url, args.password)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    report = asyncio.run(run_load(manifest, args.ramp_seconds, args.steady_seconds,
                                  args.interval, args.timeout))
    if args.scenario != "standard":
        scenario_report = asyncio.run(run_scenario_phase(manifest, args.scenario, timeout=args.timeout))
        report["scenario"] = scenario_report
        report["scenario_passed"] = scenario_report["ok"]
        report["passed"] = bool(report["passed"] and scenario_report["ok"])
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
