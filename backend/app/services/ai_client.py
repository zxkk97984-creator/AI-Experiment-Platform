"""DeepSeek OpenAI 兼容客户端——重试、脱敏、JSON 提取"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.config import Settings

logger = logging.getLogger("dai.ai_client")

_RETRYABLE_HTTP_STATUS = {429, 500, 502, 503, 504}
_NON_RETRYABLE_HTTP_STATUS = {401, 403}

# TASK-028/F-22：各操作 completion 预算（max_tokens）——防止无界输出与成本失控。
# 注意：deepseek-v4-flash 是 reasoning 模型，reasoning_content 与最终 content
# 共用 max_tokens；预算必须给两者同时留空间，否则会出现“推理耗尽 token、content 为空”。
# 新操作必须在此登记预算后才能调用 chat_json（未知操作 fail-closed）。
OPERATION_MAX_TOKENS: dict[str, int] = {
    "lab_grading": 10000,
    "lab_rubric": 8000,
    "lab_stage_checks": 8000,
    "lab_stage_feedback": 4000,
    # 1500 实测不足：reasoning 模型在复杂 Rubric 下推理 token 与 JSON 正文
    # 相加超限 → 输出被截断（Expecting ',' delimiter）甚至 content 为空
    # （finish_reason=length）。max_tokens 是上限不是花费，放宽不影响成功短响应的成本。
    "ai_grading": 8000,             # 单份作业/考试提交评分
    "rubric_generation": 8000,      # Rubric 生成（教师触发/发布门禁；2000 同样被推理耗尽）
    "test_group_generation": 12000, # 测试组生成（推理 + F/R 用例代码，成本最高）
}


class AIServiceError(RuntimeError):
    """AI 服务异常，含可重试标记"""

    def __init__(self, code: str, message: str, *, retryable: bool):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def sanitize_ai_error(text: str) -> str:
    """删除错误文本中的 Bearer token 和疑似 API Key"""
    # 删除 Authorization header 值
    text = re.sub(r"Bearer\s+\S+", "Bearer ***", text)
    # 删除 sk- 开头的 key
    text = re.sub(r"sk-[a-zA-Z0-9]+", "sk-***", text)
    text = re.sub(r"oc_sk_[a-zA-Z0-9_]+", "oc_sk_***", text)
    # 截断过长文本
    if len(text) > 1000:
        text = text[:1000]
    return text


def normalize_chat_endpoint(base_url: str) -> str:
    """规范化聊天补全端点"""
    url = base_url.rstrip("/")
    if url.endswith("/v1"):
        return f"{url}/chat/completions"
    return f"{url}/v1/chat/completions"


def extract_json_object(text: str) -> dict:
    """从文本中提取 JSON 对象——支持 markdown fence 和纯 JSON"""
    text = text.strip()
    # 尝试 markdown fence ```json ... ```
    fence_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()
    try:
        result = json.loads(text)
    except json.JSONDecodeError:
        # 兼容模型在对象前后附带的说明文字。
        brace_match = re.search(r"\{.*\}", text, re.DOTALL)
        if brace_match is None:
            raise
        result = json.loads(brace_match.group(0))
    if not isinstance(result, dict):
        raise ValueError("AI 返回的 JSON 内容必须是对象")
    return result


class DeepSeekClient:
    """DeepSeek OpenAI 兼容聊天客户端"""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        metrics_sink=None,
    ):
        self._settings = settings
        self._endpoint = normalize_chat_endpoint(settings.ai_base_url)
        endpoint = urlsplit(self._endpoint)
        # OpenCode Go 要求真实客户端标识及稳定会话；重试和同一客户端的辅助请求共用。
        # https://docs.opencode.ai/docs/go/#where-can-i-use-it
        self._provider_headers = (
            {"User-Agent": "dai-experiment-platform/1.0",
             "x-opencode-session": uuid.uuid4().hex}
            if endpoint.hostname == "opencode.ai" and endpoint.path.startswith("/zen/go/")
            else {}
        )
        # metrics_sink：TASK-029 用量指标回调（op_metrics.ai_metrics_sink），
        # 只接收 {operation, prompt_tokens, completion_tokens}，不含任何原文。
        self._metrics_sink = metrics_sink
        # 累计供应方返回的 token 用量（含重试成功响应），供练习结算持久化。
        self.usage_tokens = 0
        # trust_env=False：出站 AI 调用不读环境代理变量（socks/http 代理注入会
        # 导致请求失败甚至构造期崩溃）；如需代理应作为显式配置项提供。
        self._client = httpx.Client(
            timeout=httpx.Timeout(settings.ai_timeout_seconds),
            transport=transport,
            trust_env=False,
        )

    def __repr__(self) -> str:
        return (
            f"DeepSeekClient(endpoint={self._endpoint!r}, "
            f"model={self._settings.ai_model!r})"
        )

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        operation: str,
        module: str | None = None,
        purpose: str | None = None,
        task_type: str = "",
        task_id: str = "",
        revision: int | None = None,
        logical_call_id: str | None = None,
    ) -> dict:
        """发送聊天请求并返回解析后的 JSON 对象。

        operation 必须在 OPERATION_MAX_TOKENS 中登记（TASK-028）：未登记的操作
        fail-closed 拒绝调用，保证每次 AI 调用都有明确的 completion 预算。
        提供 module（assignment/exam/lab/practice）时执行模块允许清单门禁，
        并把每次实际网络尝试记入 AI 用量台账（07.1 / 07.2）。
        """
        max_tokens = OPERATION_MAX_TOKENS.get(operation)
        if max_tokens is None:
            raise ValueError(f"AI 操作 {operation!r} 未登记 completion 预算（OPERATION_MAX_TOKENS）")

        logical_call_id = logical_call_id or uuid.uuid4().hex[:32]
        module = str(module).strip().lower() if module is not None else ""
        self.last_logical_call_id = logical_call_id
        self.last_ledger_ids: list[int] = []
        self.last_call_meta = {
            "logical_call_id": logical_call_id, "operation": operation,
            "module": module, "purpose": purpose or operation,
        }

        from app.services import ai_accounting_service as accounting

        # fail-closed：总开关关闭、缺凭据、未传/未登记模块均不得外发（07.1）。
        # 每次拦截都写策略审计事件，实际调用数保持为零。
        allowed, gate_reason = accounting.module_gate(self._settings, module or None)
        if not allowed:
            accounting.record_policy_blocked(
                self._settings, module=module or "unknown",
                operation=operation, reason=gate_reason,
            )
            raise AIServiceError(
                "module_disabled", f"AI 模块未启用：{gate_reason}", retryable=False,
            )

        # 通过门禁后的每次实际网络尝试都必须写入用量台账（07.2）。
        def _record(outcome, *, attempt_no, provider_request_id=None, prompt_tokens=0,
                    completion_tokens=0, latency_ms=None, failure_class=None,
                    billed_unknown=False, usage_missing=False):
            row_id = accounting.record_ai_attempt(
                settings=self._settings, logical_call_id=logical_call_id,
                attempt_no=attempt_no, operation=operation, outcome=outcome,
                module=module, purpose=purpose or operation,
                provider_request_id=provider_request_id,
                prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                latency_ms=latency_ms, failure_class=failure_class,
                task_type=task_type, task_id=task_id, revision=revision,
                billed_unknown=billed_unknown, usage_missing=usage_missing,
            )
            if row_id is not None:
                self.last_ledger_ids.append(row_id)
            return row_id

        # 每操作超时/重试覆盖。测试组生成是同步教师请求：单次放宽到 120s，
        # 模型层不自动重试（业务层还有一次修复生成），避免 60s×4 次重试把
        # 请求拖到前端超时之后。
        operation_timeouts: dict[str, float] = {
            "test_group_generation": self._settings.ai_test_group_timeout_seconds,
        }
        operation_max_retries: dict[str, int] = {
            "test_group_generation": self._settings.ai_test_group_max_retries,
        }
        timeout_seconds = operation_timeouts.get(
            operation, self._settings.ai_timeout_seconds
        )
        max_attempts = 1 + operation_max_retries.get(
            operation, self._settings.ai_max_retries
        )

        request_id = uuid.uuid4().hex[:12]
        payload = {
            "model": self._settings.ai_model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self._settings.ai_api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        headers.update(self._provider_headers)

        last_error: Exception | None = None
        attempt = 0
        while attempt < max_attempts:
            attempt += 1
            attempt_no = attempt
            start = time.monotonic()
            attempt_pid: str | None = None
            attempt_prompt = 0
            attempt_completion = 0
            attempt_usage_missing = True
            recorded = False

            def record_once(outcome, *, req_id=None, billed_unknown=False,
                            usage_missing=None, failure_class=None):
                nonlocal recorded
                if recorded:
                    return
                recorded = True
                _record(
                    outcome, attempt_no=attempt_no,
                    provider_request_id=req_id or attempt_pid,
                    prompt_tokens=attempt_prompt, completion_tokens=attempt_completion,
                    latency_ms=int((time.monotonic() - start) * 1000),
                    failure_class=failure_class,
                    billed_unknown=billed_unknown,
                    usage_missing=(attempt_usage_missing if usage_missing is None else usage_missing),
                )

            try:
                response = self._client.post(
                    self._endpoint,
                    headers=headers,
                    json=payload,
                    timeout=httpx.Timeout(timeout_seconds),
                )
                elapsed = time.monotonic() - start

                # 400 且使用了 response_format：降级重试一次（无 response_format）
                if response.status_code == 400 and payload.get("response_format") is not None:
                    record_once("error", req_id=response.headers.get("x-request-id"),
                                usage_missing=True, failure_class="http_400_fallback")
                    logger.warning("AI 不支持 response_format，降级重试")
                    del payload["response_format"]
                    # 兼容性降级不占业务重试预算：允许在 max_retries=0 时再发一次
                    max_attempts += 1
                    continue

                if response.status_code in _NON_RETRYABLE_HTTP_STATUS:
                    body = sanitize_ai_error(response.text[:500])
                    record_once("auth_error", req_id=response.headers.get("x-request-id"),
                                usage_missing=True, failure_class=f"http_{response.status_code}")
                    raise AIServiceError(
                        f"http_{response.status_code}",
                        f"AI 认证失败: {body}",
                        retryable=False,
                    )

                if response.status_code in _RETRYABLE_HTTP_STATUS:
                    body = sanitize_ai_error(response.text[:500])
                    http_status = response.status_code
                    record_once(
                        "rate_limited" if http_status == 429 else "error",
                        req_id=response.headers.get("x-request-id"),
                        billed_unknown=(http_status != 429),
                        usage_missing=True, failure_class=f"http_{http_status}",
                    )
                    raise AIServiceError(
                        f"http_{http_status}",
                        f"AI 服务暂时不可用 ({http_status}): {body}",
                        retryable=True,
                    )

                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise ValueError("AI 响应必须是 JSON 对象")

                attempt_pid = (
                    response.headers.get("x-request-id")
                    or (str(data.get("id")) if data.get("id") else None)
                    or (str(data.get("request_id")) if data.get("request_id") else None)
                )
                usage = data.get("usage")
                if not isinstance(usage, dict):
                    usage = {}
                if usage.get("prompt_tokens") is not None or usage.get("completion_tokens") is not None:
                    attempt_usage_missing = False
                    try:
                        attempt_prompt = int(usage.get("prompt_tokens") or 0)
                        attempt_completion = int(usage.get("completion_tokens") or 0)
                    except (TypeError, ValueError):
                        attempt_prompt = attempt_completion = 0
                        attempt_usage_missing = True
                choices = data.get("choices", [])
                if not isinstance(choices, list) or (choices and not isinstance(choices[0], dict)):
                    raise ValueError("AI 响应的 choices 格式错误")
                logger.info(
                    "ai_chat_completed",
                    extra={
                        "request_id": request_id,
                        "operation": operation,
                        "model": self._settings.ai_model,
                        "status": response.status_code,
                        "finish_reason": choices[0].get("finish_reason")
                        if choices else None,
                        "elapsed_ms": round(elapsed * 1000),
                        "attempts": attempt,
                        # TASK-028：usage 缺失时记录 None，不阻断核算
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "total_tokens": usage.get("total_tokens"),
                        "max_tokens": max_tokens,
                    },
                )

                try:
                    self.usage_tokens += int(usage.get("prompt_tokens") or 0) + int(
                        usage.get("completion_tokens") or 0)
                except (TypeError, ValueError):
                    pass
                if self._metrics_sink is not None:
                    try:
                        self._metrics_sink({
                            "operation": operation,
                            "prompt_tokens": usage.get("prompt_tokens"),
                            "completion_tokens": usage.get("completion_tokens"),
                        })
                    except Exception:  # 指标路径绝不阻断业务
                        logger.debug("AI 指标回调失败（忽略）", exc_info=True)

                if not choices:
                    record_once("invalid_output", failure_class="empty_choices")
                    raise AIServiceError(
                        "empty_choices",
                        "AI 返回空的 choices 列表",
                        retryable=True,
                    )

                message = choices[0].get("message")
                content = message.get("content") if isinstance(message, dict) else None
                if not isinstance(content, str) or not content.strip():
                    finish_reason = choices[0].get("finish_reason")
                    hint = "（finish_reason=length，reasoning token 可能耗尽预算）" if finish_reason == "length" else ""
                    record_once("invalid_output", failure_class="bad_json")
                    raise AIServiceError(
                        "bad_json",
                        f"AI 返回空 content{hint}",
                        retryable=True,
                    )

                parsed = extract_json_object(content)
                record_once("success")
                return parsed

            except AIServiceError as exc:
                if not recorded:
                    if "429" in (exc.code or ""):
                        record_once("rate_limited", usage_missing=True, failure_class=exc.code)
                    elif exc.code in ("empty_choices", "bad_json"):
                        record_once("invalid_output", failure_class=exc.code)
                    else:
                        record_once("error", billed_unknown=True, failure_class=exc.code)
                if not exc.retryable:
                    raise
                last_error = exc
                logger.warning(
                    "ai_retryable_error",
                    extra={
                        "request_id": request_id,
                        "operation": operation,
                        "attempt": attempt,
                        "code": exc.code,
                    },
                )
            except httpx.TimeoutException:
                record_once("timeout", billed_unknown=True, failure_class="timeout")
                last_error = AIServiceError(
                    "timeout",
                    f"AI 请求超时 (尝试 {attempt}/{max_attempts})",
                    retryable=True,
                )
                logger.warning(
                    "ai_timeout",
                    extra={"request_id": request_id, "operation": operation, "attempt": attempt},
                )
            except httpx.TransportError as exc:
                record_once("error", billed_unknown=True, failure_class="network")
                last_error = AIServiceError(
                    "network_error",
                    f"AI 网络错误: {exc}",
                    retryable=True,
                )
                logger.warning(
                    "ai_network_error",
                    extra={"request_id": request_id, "operation": operation, "attempt": attempt},
                )
            except (json.JSONDecodeError, ValueError) as exc:
                record_once("invalid_output", failure_class="bad_json")
                last_error = AIServiceError(
                    "bad_json",
                    f"AI 返回非 JSON 内容: {exc}",
                    retryable=True,
                )
                logger.warning(
                    "ai_bad_json",
                    extra={"request_id": request_id, "operation": operation, "attempt": attempt},
                )
            except Exception as exc:
                record_once("error", billed_unknown=True, failure_class=type(exc).__name__)
                last_error = AIServiceError(
                    "unknown",
                    f"AI 未知错误: {exc}",
                    retryable=False,
                )
                logger.error(
                    "ai_unknown_error",
                    extra={"request_id": request_id, "attempt": attempt},
                )
                raise last_error

            if attempt < max_attempts:
                backoff = min(2 ** (attempt - 1), 8)
                logger.info(
                    "ai_retrying",
                    extra={
                        "request_id": request_id,
                        "attempt": attempt,
                        "backoff_s": backoff,
                    },
                )
                time.sleep(backoff)

        # 重试耗尽
        logger.error(
            "ai_retries_exhausted",
            extra={
                "request_id": request_id,
                "operation": operation,
                "attempts": max_attempts,
            },
        )
        raise last_error  # type: ignore[misc]

    def close(self) -> None:
        """Release the transport when a bounded authoring/grading request ends."""
        self._client.close()
