"""P1-1: Auth Cookie 属性、轮换、旧 token 重放、并发 refresh、Origin 校验测试"""
from datetime import timedelta
import threading
import time
from unittest.mock import Mock, patch

import pytest
from redis.exceptions import ResponseError, TimeoutError as RedisTimeoutError

from conftest import auth_header, create_user, login
from app.security import create_token

API = "/api/v1"


def test_guest_refresh_distinguishes_missing_and_invalid_credentials(client, db_session_factory):
    path = f"{API}/auth/refresh"
    optional = path + "?allow_anonymous=true"
    assert client.post(path, json={}).status_code == 401
    guest = client.post(optional, json={})
    assert guest.status_code == 204 and not guest.content
    assert guest.headers["cache-control"] == "no-store"
    assert "set-cookie" not in guest.headers
    assert client.post(optional, json={"refresh_token": "invalid"}).status_code == 401
    assert client.post(optional, json={}, headers={"Origin": "https://untrusted.example"}).status_code == 403

    create_user(db_session_factory, "guest_return", "student")
    login(client, "guest_return")
    previous = client.cookies.get("dai_refresh_token")
    restored = client.post(optional, json={})
    assert restored.status_code == 200
    assert restored.json()["user"]["role"] == "student"
    assert previous and client.cookies.get("dai_refresh_token") != previous
    assert "HttpOnly" in restored.headers["set-cookie"]


# ═══════════════════════════════════════════════════════════════
# Cookie 属性
# ═══════════════════════════════════════════════════════════════

def test_login_sets_http_only_cookie(client, db_session_factory):
    """登录响应设置 HttpOnly refresh cookie"""
    create_user(db_session_factory, "ck_t", "teacher")
    r = client.post(f"{API}/auth/login", json={"username": "ck_t", "password": "Passw0rd!"})
    assert r.status_code == 200, r.text

    # 验证 Set-Cookie 头包含 HttpOnly
    cookies = r.headers.get_list("set-cookie")
    refresh_cookies = [c for c in cookies if "dai_refresh_token=" in c]
    assert len(refresh_cookies) >= 1, f"应设置 refresh cookie: {cookies}"
    cookie = refresh_cookies[0]
    assert "HttpOnly" in cookie, f"Cookie 应为 HttpOnly: {cookie}"
    assert "SameSite=Lax" in cookie or "SameSite=lax" in cookie, \
        f"Cookie 应设置 SameSite=Lax: {cookie}"
    assert "Path=/api/v1/auth" in cookie, f"Cookie Path 应为 /api/v1/auth: {cookie}"


def test_login_response_body_no_refresh_token(client, db_session_factory):
    """登录响应 JSON body 不包含 refresh_token"""
    create_user(db_session_factory, "ck2_t", "teacher")
    r = client.post(f"{API}/auth/login", json={"username": "ck2_t", "password": "Passw0rd!"})
    assert r.status_code == 200
    body = r.json()
    assert "access_token" in body
    assert "refresh_token" not in body, f"JSON body 不应包含 refresh_token: {body.keys()}"


# ═══════════════════════════════════════════════════════════════
# Token 轮换（refresh token rotation）
# ═══════════════════════════════════════════════════════════════

def test_refresh_rotates_cookie(client, db_session_factory):
    """刷新后旧 Cookie 被替换为新 Cookie"""
    create_user(db_session_factory, "ro_t", "teacher")
    login_r = client.post(f"{API}/auth/login",
                          json={"username": "ro_t", "password": "Passw0rd!"})

    # 从 Set-Cookie 提取 refresh token
    cookies1 = login_r.headers.get_list("set-cookie")
    old_refresh = ""
    for c in cookies1:
        if "dai_refresh_token=" in c:
            old_refresh = c.split("dai_refresh_token=")[1].split(";")[0]
    assert old_refresh, "应能从 Cookie 提取 refresh token"

    # 用旧 token 刷新（模拟 Cookie 携带）
    refresh_r = client.post(f"{API}/auth/refresh", json={}, cookies={"dai_refresh_token": old_refresh})
    assert refresh_r.status_code == 200, refresh_r.text

    # 新响应也有 Set-Cookie
    cookies2 = refresh_r.headers.get_list("set-cookie")
    new_cookies = [c for c in cookies2 if "dai_refresh_token=" in c]
    assert len(new_cookies) >= 1, "刷新后应设置新 Cookie"


def test_old_refresh_token_replay_rejected(client, db_session_factory):
    """旧 refresh token 重放被拒绝（token 轮换安全）"""
    create_user(db_session_factory, "rp_t", "teacher")
    login_r = client.post(f"{API}/auth/login",
                          json={"username": "rp_t", "password": "Passw0rd!"})

    old_refresh = ""
    for c in login_r.headers.get_list("set-cookie"):
        if "dai_refresh_token=" in c:
            old_refresh = c.split("dai_refresh_token=")[1].split(";")[0]

    # 第一次刷新成功
    r1 = client.post(f"{API}/auth/refresh", json={}, cookies={"dai_refresh_token": old_refresh})
    assert r1.status_code == 200

    # 用旧 token 再次刷新 → 401（token 已被撤销）
    r2 = client.post(f"{API}/auth/refresh", json={}, cookies={"dai_refresh_token": old_refresh})
    assert r2.status_code == 401, f"旧 token 重放应返回 401: {r2.status_code}"


# ═══════════════════════════════════════════════════════════════
# Logout 清除 Cookie
# ═══════════════════════════════════════════════════════════════

def test_logout_clears_cookie(client, db_session_factory):
    """登出后 Cookie 被清除"""
    create_user(db_session_factory, "lo_t", "teacher")
    login_r = client.post(f"{API}/auth/login",
                          json={"username": "lo_t", "password": "Passw0rd!"})
    access_token = login_r.json()["access_token"]

    old_refresh = ""
    for c in login_r.headers.get_list("set-cookie"):
        if "dai_refresh_token=" in c:
            old_refresh = c.split("dai_refresh_token=")[1].split(";")[0]

    logout_r = client.post(f"{API}/auth/logout", json={},
                           cookies={"dai_refresh_token": old_refresh},
                           headers=auth_header(access_token))
    assert logout_r.status_code == 204

    # 登出后 Cookie 被清除
    cookies = logout_r.headers.get_list("set-cookie")
    clear_cookies = [c for c in cookies if "dai_refresh_token=" in c]
    if clear_cookies:
        # 清除 Cookie 的 max-age 应为 0 或值为空
        assert 'Max-Age=0' in clear_cookies[0] or 'max-age=0' in clear_cookies[0] or \
               'dai_refresh_token="";' in clear_cookies[0] or \
               'dai_refresh_token=;' in clear_cookies[0], \
               f"Cookie 应被清除: {clear_cookies[0]}"


def test_logout_with_expired_access_revokes_valid_refresh_cookie(
    client,
    db_session_factory,
    test_settings,
):
    """Access 已过期时，logout 仍须撤销有效 refresh cookie，避免刷新后恢复会话。"""
    user = create_user(db_session_factory, "lo_expired_t", "teacher")
    login_r = client.post(
        f"{API}/auth/login",
        json={"username": "lo_expired_t", "password": "Passw0rd!"},
    )
    refresh_token = next(
        cookie.split("dai_refresh_token=")[1].split(";")[0]
        for cookie in login_r.headers.get_list("set-cookie")
        if "dai_refresh_token=" in cookie
    )
    expired_access = create_token(
        subject=user.id,
        role=user.role,
        token_type="access",
        secret_key=test_settings.secret_key,
        algorithm=test_settings.algorithm,
        expires_delta=timedelta(seconds=-1),
        session_version=user.session_version,
    )

    logout_r = client.post(
        f"{API}/auth/logout",
        json={},
        cookies={"dai_refresh_token": refresh_token},
        headers=auth_header(expired_access),
    )

    assert logout_r.status_code == 204, logout_r.text
    replay_r = client.post(
        f"{API}/auth/refresh",
        json={},
        cookies={"dai_refresh_token": refresh_token},
    )
    assert replay_r.status_code == 401


def test_logout_does_not_revoke_another_users_refresh_cookie(
    client,
    db_session_factory,
):
    """旧会话的 access token 不能清除随后建立的其他用户会话。"""
    create_user(db_session_factory, "lo_old_t", "teacher")
    create_user(db_session_factory, "lo_new_t", "teacher")
    old_login = client.post(
        f"{API}/auth/login",
        json={"username": "lo_old_t", "password": "Passw0rd!"},
    )
    new_login = client.post(
        f"{API}/auth/login",
        json={"username": "lo_new_t", "password": "Passw0rd!"},
    )
    old_access = old_login.json()["access_token"]
    new_refresh = next(
        cookie.split("dai_refresh_token=")[1].split(";")[0]
        for cookie in new_login.headers.get_list("set-cookie")
        if "dai_refresh_token=" in cookie
    )

    logout_r = client.post(
        f"{API}/auth/logout",
        json={},
        cookies={"dai_refresh_token": new_refresh},
        headers=auth_header(old_access),
    )

    assert logout_r.status_code == 204
    assert not any(
        "dai_refresh_token=" in cookie and "Max-Age=0" in cookie
        for cookie in logout_r.headers.get_list("set-cookie")
    )
    refresh_r = client.post(
        f"{API}/auth/refresh",
        json={},
        cookies={"dai_refresh_token": new_refresh},
    )
    assert refresh_r.status_code == 200, refresh_r.text


# ═══════════════════════════════════════════════════════════════
# 并发 refresh —— 真并发 Barrier
# ═══════════════════════════════════════════════════════════════

@pytest.mark.parametrize("legacy_redis", [False, True])
def test_concurrent_refresh_only_one_succeeds(client, db_session_factory, redis_client, monkeypatch, legacy_redis):
    """真并发 refresh：两个线程同时用同一旧 token 刷新，只有第一个成功（GETDEL 原子性）"""
    create_user(db_session_factory, "cr_t", "teacher")
    login_r = client.post(f"{API}/auth/login",
                          json={"username": "cr_t", "password": "Passw0rd!"})

    old_refresh = ""
    for c in login_r.headers.get_list("set-cookie"):
        if "dai_refresh_token=" in c:
            old_refresh = c.split("dai_refresh_token=")[1].split(";")[0]
    assert old_refresh, "应能提取 refresh token"
    if legacy_redis:
        monkeypatch.setattr(redis_client, "getdel", Mock(side_effect=ResponseError("unknown command `GETDEL`")))

    results = []
    errors = []
    barrier = threading.Barrier(2, timeout=5)

    def do_refresh():
        try:
            barrier.wait()  # 同步起点——两个线程同时发起 refresh
            r = client.post(f"{API}/auth/refresh", json={},
                           cookies={"dai_refresh_token": old_refresh})
            results.append(r.status_code)
        except Exception as e:
            errors.append(str(e))

    t1 = threading.Thread(target=do_refresh)
    t2 = threading.Thread(target=do_refresh)
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)

    assert len(errors) == 0, f"线程异常: {errors}"
    assert len(results) == 2, f"应有 2 个结果: {results}"

    # 只有 1 个能成功（GETDEL 原子删除），另一个应 401
    success_count = sum(1 for s in results if s == 200)
    fail_count = sum(1 for s in results if s == 401)
    assert success_count == 1, f"应有恰好 1 个成功: results={results}"
    assert fail_count == 1, f"应有恰好 1 个 401: results={results}"


@pytest.mark.parametrize("failure", [RedisTimeoutError(), ResponseError("NOPERM GETDEL")])
def test_refresh_never_retries_uncertain_or_denied_consumption(
    client, db_session_factory, redis_client, monkeypatch, failure,
):
    create_user(db_session_factory, "refresh_fault", "student")
    login(client, "refresh_fault")
    consume = Mock(side_effect=failure)
    transaction = Mock()
    monkeypatch.setattr(redis_client, "getdel", consume)
    monkeypatch.setattr(redis_client, "pipeline", transaction)
    response = client.post(f"{API}/auth/refresh", json={})
    assert response.status_code == 503
    consume.assert_called_once()
    transaction.assert_not_called()


# ═══════════════════════════════════════════════════════════════
# Origin 校验
# ═══════════════════════════════════════════════════════════════

def test_refresh_rejects_cross_origin(client, db_session_factory):
    """refresh 拒绝跨域请求（Origin 不在 CORS 白名单）"""
    create_user(db_session_factory, "orig_t", "teacher")
    login_r = client.post(f"{API}/auth/login",
                          json={"username": "orig_t", "password": "Passw0rd!"})

    old_refresh = ""
    for c in login_r.headers.get_list("set-cookie"):
        if "dai_refresh_token=" in c:
            old_refresh = c.split("dai_refresh_token=")[1].split(";")[0]

    # 使用恶意的 Origin 头
    r = client.post(f"{API}/auth/refresh", json={},
                    cookies={"dai_refresh_token": old_refresh},
                    headers={"Origin": "https://evil.com"})
    assert r.status_code == 403, f"跨域 Origin 应返回 403: {r.status_code} {r.text}"


def test_refresh_allows_same_origin(client, db_session_factory):
    """refresh 放行无 Origin 头的请求（同源请求）"""
    create_user(db_session_factory, "orig2_t", "teacher")
    login_r = client.post(f"{API}/auth/login",
                          json={"username": "orig2_t", "password": "Passw0rd!"})

    old_refresh = ""
    for c in login_r.headers.get_list("set-cookie"):
        if "dai_refresh_token=" in c:
            old_refresh = c.split("dai_refresh_token=")[1].split(";")[0]

    # 无 Origin 头（同源请求）→ 应放行
    r = client.post(f"{API}/auth/refresh", json={},
                    cookies={"dai_refresh_token": old_refresh})
    assert r.status_code == 200, f"同源请求应返回 200: {r.status_code} {r.text}"
