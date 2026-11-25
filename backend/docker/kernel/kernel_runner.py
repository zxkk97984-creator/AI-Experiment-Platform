"""Trusted kernel runner — runs *inside* the kernel container, next to ipykernel.

The runner is the only component allowed to talk to the persistent ipykernel.
It receives one JSON request on stdin, executes the student code through the
Jupyter messaging protocol, collects the declared structured observations and
prints exactly one JSON result document to stdout.

Request (stdin)
---------------
    {"code": "<student code>", "cell_id": "c2", "timeout_seconds": 120,
     "observations": [{"id": "k1", "variable": "X_pca", "kind": "shape"}],
     "kernel_generation": 3}

Result (stdout)
---------------
    {"status": "succeeded|error|timeout|cancelled|kernel_lost",
     "outputs": [...], "observations": [...], "execution_time_ms": 1234,
     "kernel_generation": 3, "truncated": false,
     "error_code": null, "error_message": null}

Messaging rules (Jupyter message protocol)
------------------------------------------
- Every IOPub message is accepted only when ``parent_header.msg_id`` equals the
  msg_id of *this* execute request, so output of another request or a stale
  ``idle`` status can never end the current execution (acceptance A10).
- Completion requires the matching ``execute_reply`` on the shell channel *and*
  the matching ``idle`` status when it is available; the reply is authoritative.
- A single deadline (``timeout_seconds``) covers cells that stay silent for a
  long time.  The runner interrupts the kernel itself when the deadline passes
  and returns the partial outputs it already collected.
- Code errors, timeouts, cancellation (SIGINT/KeyboardInterrupt) and kernel loss
  are reported as distinct statuses.  Printed text is *never* parsed for control
  decisions; observations come from ``user_expressions`` evaluated by ipykernel
  after the cell completed, plus image mime types on IOPub display messages.

Resource bounds (implementation defaults from the staged-learning spec §5.2):
structured evidence <= 1 MiB; textual observation <= 32 KiB; exceeding a bound
marks the result ``truncated`` so dependent checks can report "insufficient
evidence" instead of silently judging incomplete data.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
import time
from queue import Empty

# ── Wire protocol limits (implementation defaults, spec §5.2) ──────────────
EVIDENCE_LIMIT_BYTES = 1024 * 1024
TEXT_OBSERVATION_LIMIT = 32 * 1024
OUTPUT_TEXT_LIMIT = 32 * 1024
MAX_OUTPUTS_BYTES = 1024 * 1024
MAX_OUTPUT_MESSAGES = 2000
MAX_OBSERVATIONS = 64

CONNECTION_FILE = os.environ.get("DAI_KERNEL_CONN_FILE", "/tmp/conn.json")
CONNECT_TIMEOUT = 10.0
# Grace period after the deadline during which the interrupted kernel may still
# deliver the matching execute_reply / idle status.
INTERRUPT_GRACE = 2.5
SESSION_TIMEOUT_FALLBACK = 1800
MAX_TIMEOUT_SECONDS = 86400

OBSERVATION_KINDS = frozenset({"numeric", "shape", "table", "array", "plot", "stdout"})
IMAGE_MIME_PREFIX = "image/"

STATUS_SUCCEEDED = "succeeded"
STATUS_ERROR = "error"
STATUS_TIMEOUT = "timeout"
STATUS_CANCELLED = "cancelled"
STATUS_KERNEL_LOST = "kernel_lost"

ERROR_CELL = "CELL_ERROR"
ERROR_TIMEOUT = "CELL_TIMEOUT"
ERROR_CANCELLED = "CELL_CANCELLED"
ERROR_KERNEL_LOST = "KERNEL_LOST"
ERROR_EVIDENCE_LIMIT = "EVIDENCE_LIMIT"
ERROR_INVALID_REQUEST = "INVALID_REQUEST"

_IDENTIFIER_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\Z")
_INTERRUPTION_NAMES = frozenset({"KeyboardInterrupt", "CancelledError"})


class InvalidRequest(ValueError):
    """The stdin payload does not satisfy the runner contract."""


# ── Request parsing ────────────────────────────────────────────────────────

def parse_request(raw: str) -> dict:
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise InvalidRequest(f"无效的 JSON 请求: {exc}") from exc
    if not isinstance(data, dict):
        raise InvalidRequest("请求必须是 JSON 对象")
    code = data.get("code")
    if code is None:
        code = ""
    if not isinstance(code, str):
        raise InvalidRequest("code 必须是字符串")
    if len(code) > 50000:
        raise InvalidRequest("代码过长，最多 50000 字符")

    timeout = data.get("timeout_seconds", SESSION_TIMEOUT_FALLBACK)
    try:
        timeout = int(timeout)
    except (TypeError, ValueError) as exc:
        raise InvalidRequest("timeout_seconds 必须是整数") from exc
    if timeout <= 0 or timeout > MAX_TIMEOUT_SECONDS:
        raise InvalidRequest("timeout_seconds 超出允许范围")

    generation = data.get("kernel_generation", 0)
    try:
        generation = int(generation or 0)
    except (TypeError, ValueError) as exc:
        raise InvalidRequest("kernel_generation 必须是整数") from exc
    if generation < 0:
        raise InvalidRequest("kernel_generation 不能为负数")

    return {
        "code": code,
        "cell_id": data.get("cell_id"),
        "timeout_seconds": timeout,
        "observations": normalize_observations(data.get("observations")),
        "kernel_generation": generation,
    }


def normalize_observations(raw) -> list[dict]:
    """Validate observation declarations; raise InvalidRequest on bad input."""
    if raw in (None, []):
        return []
    if not isinstance(raw, list):
        raise InvalidRequest("observations 必须是数组")
    if len(raw) > MAX_OBSERVATIONS:
        raise InvalidRequest(f"observations 最多 {MAX_OBSERVATIONS} 项")
    seen: set[str] = set()
    result = []
    for item in raw:
        if not isinstance(item, dict):
            raise InvalidRequest("observation 必须是对象")
        identifier = item.get("id")
        kind = item.get("kind")
        variable = item.get("variable")
        if not isinstance(identifier, str) or not identifier or len(identifier) > 80:
            raise InvalidRequest("observation id 无效")
        if identifier in seen:
            raise InvalidRequest(f"observation id 重复: {identifier}")
        seen.add(identifier)
        if kind not in OBSERVATION_KINDS:
            raise InvalidRequest(f"不支持的 observation kind: {kind}")
        if kind in {"numeric", "shape", "table", "array"}:
            if not isinstance(variable, str) or not _IDENTIFIER_PATH.fullmatch(variable):
                raise InvalidRequest(f"observation {identifier} 的 variable 无效")
        elif variable is not None and not isinstance(variable, str):
            raise InvalidRequest(f"observation {identifier} 的 variable 无效")
        result.append({"id": identifier, "variable": variable, "kind": kind})
    return result


# ── Observation expressions (evaluated by ipykernel after the cell) ────────
#
# Expressions are single, self-contained Python expressions so a failing rule
# (missing name, wrong type) is isolated by ipykernel's user_expressions
# handling instead of aborting the cell.  Everything is shipped as a JSON string
# through ``__import__('json')`` because the result MIME type is text/plain.

_JSON_DUMPS = "__import__('json').dumps"


def observation_expressions(observations: list[dict]) -> dict[str, str]:
    expressions: dict[str, str] = {}
    for observation in observations:
        kind = observation["kind"]
        variable = observation.get("variable")
        if kind == "numeric":
            expressions[observation["id"]] = (
                "(lambda v: %s({'ok': True, 'value': float(v)}))(v=%s)"
                % (_JSON_DUMPS, variable)
            )
        elif kind == "shape":
            expressions[observation["id"]] = (
                "(lambda v: %s({'ok': True, 'value': {'shape': ([int(x) for x in v.shape]"
                " if hasattr(v, 'shape') else [int(len(v))])}}))(v=%s)"
                % (_JSON_DUMPS, variable)
            )
        elif kind == "table":
            expressions[observation["id"]] = (
                "(lambda v: %s({'ok': True, 'value': {'columns': [str(c) for c in list(v.columns)[:256]],"
                " 'rows': int(len(v)), 'dtypes': [str(t) for t in list(v.dtypes)[:256]]}}))(v=%s)"
                % (_JSON_DUMPS, variable)
            )
        elif kind == "array":
            expressions[observation["id"]] = (
                "(lambda v: (lambda seq: %s({'ok': True, 'value': {"
                "'length': int(len(seq)), 'unique': sorted({str(x) for x in seq})[:100],"
                " 'unique_count': len(set(seq))}}))(v.tolist() if hasattr(v, 'tolist') else v))(v=%s)"
                % (_JSON_DUMPS, variable)
            )
    return expressions


def _parse_expression_value(value) -> dict | None:
    """Decode one ``user_expressions`` reply entry into a dict, if possible."""
    if not isinstance(value, dict):
        return None
    if value.get("status") != "ok":
        return {
            "ok": False,
            "error_type": str(value.get("ename") or "ObservationError"),
            "error": "%s: %s" % (value.get("ename") or "ObservationError",
                                 value.get("evalue") or "观察表达式求值失败"),
        }
    data = value.get("data")
    if not isinstance(data, dict):
        return None
    text = data.get("text/plain")
    if not isinstance(text, str):
        return None
    decoded = None
    try:
        decoded = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        decoded = text
    if isinstance(decoded, str):
        try:
            decoded = json.loads(decoded)
        except ValueError:
            return None
    if not isinstance(decoded, dict):
        return None
    return decoded


def _finite_number(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _normalize_observation_value(kind: str, parsed: dict) -> dict:
    """Coerce one evaluated observation into the documented value shape."""
    if not parsed.get("ok", True):
        return {"ok": False, "error_type": parsed.get("error_type") or "ObservationError",
                "error": str(parsed.get("error") or "观察表达式求值失败")}
    value = parsed.get("value")
    if kind == "numeric":
        number = _finite_number(value)
        if number is None:
            return {"ok": False, "error_type": "ValueError",
                    "error": "观察值不是有限数值"}
        return {"ok": True, "value": number}
    if not isinstance(value, dict):
        return {"ok": False, "error_type": "ValueError", "error": "观察值结构无效"}
    if kind == "shape":
        shape = value.get("shape")
        if not isinstance(shape, list) or any(not isinstance(x, int) for x in shape):
            return {"ok": False, "error_type": "ValueError", "error": "shape 不是整数列表"}
        return {"ok": True, "value": {"shape": shape}}
    if kind == "table":
        columns, rows, dtypes = value.get("columns"), value.get("rows"), value.get("dtypes")
        if (not isinstance(columns, list) or not isinstance(rows, int)
                or not isinstance(dtypes, list)):
            return {"ok": False, "error_type": "ValueError", "error": "table 结构无效"}
        return {"ok": True, "value": {"columns": [str(c) for c in columns],
                                      "rows": rows,
                                      "dtypes": [str(t) for t in dtypes]}}
    if kind == "array":
        length, unique = value.get("length"), value.get("unique")
        if not isinstance(length, int) or not isinstance(unique, list):
            return {"ok": False, "error_type": "ValueError", "error": "array 结构无效"}
        unique_count = value.get("unique_count")
        if not isinstance(unique_count, int):
            unique_count = len(unique)
        return {"ok": True, "value": {"length": length,
                                      "unique": [str(x) for x in unique],
                                      "unique_count": unique_count}}
    return {"ok": False, "error_type": "ValueError", "error": "未知观察类型"}


def collect_observations(declarations: list[dict], expressions: dict[str, str],
                         user_expressions: dict, outputs: list[dict],
                         stream_truncated: bool = False) -> list[dict]:
    """Build the structured observations from the execute_reply and outputs.

    ``plot`` and ``stdout`` observations are derived from IOPub output (image
    mime types / stdout stream) instead of being evaluated expressions; printed
    text is only *evidence payload* here, never a control signal.
    """
    stdout_text = "".join(
        output["content"].get("text") or ""
        for output in outputs
        if output.get("msg_type") == "stream"
        and (output.get("content") or {}).get("name") == "stdout"
    )
    image_formats = sorted({
        mime
        for output in outputs
        if output.get("msg_type") in {"display_data", "execute_result"}
        for mime in (output.get("content") or {}).get("data", {})
        if isinstance(mime, str) and mime.startswith(IMAGE_MIME_PREFIX)
    })
    plot_count = sum(
        1 for output in outputs
        if output.get("msg_type") in {"display_data", "execute_result"}
        and any(mime.startswith(IMAGE_MIME_PREFIX)
                for mime in (output.get("content") or {}).get("data", {}))
    )

    observations: list[dict] = []
    for declaration in declarations:
        identifier, kind = declaration["id"], declaration["kind"]
        item: dict = {"id": identifier, "kind": kind}
        if kind == "plot":
            item.update({"ok": True, "value": {"present": plot_count > 0,
                                               "count": plot_count,
                                               "formats": image_formats}})
        elif kind == "stdout":
            text = stdout_text[:TEXT_OBSERVATION_LIMIT]
            item.update({"ok": True, "value": {
                "text": text,
                "length": len(stdout_text),
                "truncated": stream_truncated or len(stdout_text) > TEXT_OBSERVATION_LIMIT}})
        else:
            parsed = _parse_expression_value(user_expressions.get(identifier))
            if parsed is None:
                item.update({"ok": False, "error_type": "ObservationError",
                             "error": "未取得观察值（表达式缺失或返回非 JSON）"})
            else:
                item.update(_normalize_observation_value(kind, parsed))
                if item.get("ok") and kind == "stdout":
                    item["value"]["text"] = item["value"]["text"][:TEXT_OBSERVATION_LIMIT]
        observations.append(item)
    return observations


# ── Output collection helpers ──────────────────────────────────────────────

def _decode_content(content) -> dict:
    content = dict(content or {})
    data = content.get("data")
    if isinstance(data, dict):
        content["data"] = {
            key: (value.decode("utf-8", "replace") if isinstance(value, bytes) else value)
            for key, value in data.items()
        }
    return content


def _json_bytes(value) -> int:
    try:
        return len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError):
        return EVIDENCE_LIMIT_BYTES + 1


def _append_output(outputs: list[dict], collector: dict, msg_type: str, content: dict) -> None:
    """Append one correlated output, enforcing text and total-output bounds."""
    content = _decode_content(content)
    if msg_type == "stream":
        text = content.get("text")
        if isinstance(text, str) and len(text) > OUTPUT_TEXT_LIMIT:
            content["text"] = text[:OUTPUT_TEXT_LIMIT]
            collector["truncated"] = True
            if content.get("name") == "stdout":
                collector["stream_truncated"] = True
    elif isinstance(content.get("data"), dict):
        for mime, text in list(content["data"].items()):
            if isinstance(text, str) and len(text) > OUTPUT_TEXT_LIMIT:
                content["data"][mime] = text[:OUTPUT_TEXT_LIMIT]
                collector["truncated"] = True
    if len(outputs) >= MAX_OUTPUT_MESSAGES:
        collector["truncated"] = True
        return
    collector["output_bytes"] += _json_bytes({"msg_type": msg_type, "content": content})
    if collector["output_bytes"] > MAX_OUTPUTS_BYTES:
        collector["truncated"] = True
        return
    outputs.append({"msg_type": msg_type, "content": content})


def enforce_evidence_limit(observations: list[dict], collector: dict) -> list[dict]:
    """Drop trailing observations until the evidence payload fits 1 MiB."""
    while observations and _json_bytes(observations) > EVIDENCE_LIMIT_BYTES:
        observations.pop()
        collector["truncated"] = True
    return observations


# ── Kernel connection / interruption ───────────────────────────────────────

def _load_connection_info() -> dict:
    with open(CONNECTION_FILE, encoding="utf-8") as handle:
        conn_info = json.load(handle)
    conn_info["ip"] = "127.0.0.1"
    conn_info["kernel_name"] = ""
    return conn_info


def _request_interrupt(client) -> None:
    """Best-effort SIGINT to the kernel process; never fails the runner."""
    try:
        client.interrupt_kernel()
        return
    except Exception:
        pass
    # ``docker exec`` runs beside the ipykernel in the same PID namespace, where
    # the kernel is PID 1.  Only do this inside the container: a test process or
    # host-side invocation must never signal the host's PID 1.
    if os.environ.get("DAI_KERNEL_CONTAINER") != "1":
        return
    try:
        import signal

        os.kill(1, signal.SIGINT)
    except OSError:
        pass


def _reply_error_message(reply: dict) -> tuple[str, str]:
    content = reply.get("content") or {}
    ename = str(content.get("ename") or "Error")
    evalue = str(content.get("evalue") or "")
    message = f"{ename}: {evalue}" if evalue else ename
    return ename, message


# ── Main execution loop ────────────────────────────────────────────────────

def run(request: dict, client_factory=None) -> dict:
    """Execute one request against the persistent kernel, return the result dict."""
    from jupyter_client import BlockingKernelClient

    factory = client_factory or BlockingKernelClient
    started = time.monotonic()
    collector = {"truncated": False, "output_bytes": 0}
    outputs: list[dict] = []
    observations: list[dict] = []
    status = STATUS_SUCCEEDED
    error_code = None
    error_message = None
    reply: dict | None = None
    idle_seen = False

    try:
        client = factory()
        client.load_connection_info(_load_connection_info())
        client.start_channels()
    except Exception as exc:  # noqa: BLE001 - connection setup is kernel health
        return _result(STATUS_KERNEL_LOST, outputs, observations, started,
                       request["kernel_generation"], collector["truncated"],
                       ERROR_KERNEL_LOST, f"无法连接内核: {type(exc).__name__}: {exc}")

    expressions = observation_expressions(request["observations"])
    deadline = started + request["timeout_seconds"]
    timed_out = False
    try:
        try:
            client.wait_for_ready(timeout=CONNECT_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - kernel did not become ready
            return _result(STATUS_KERNEL_LOST, outputs, observations, started,
                           request["kernel_generation"], collector["truncated"],
                           ERROR_KERNEL_LOST,
                           f"内核未就绪: {type(exc).__name__}: {exc}")
        if request["code"].strip():
            msg_id = client.execute(request["code"],
                                    user_expressions=expressions,
                                    allow_stdin=False)
        else:
            # An empty cell trivially succeeds; no round-trip is necessary.
            return _result(STATUS_SUCCEEDED, outputs, [], started,
                           request["kernel_generation"], False, None, None)

        reply_at: float | None = None
        while True:
            # The reply is authoritative; the correlated idle status normally
            # follows it. Wait briefly for trailing output, then finish.
            if reply is not None and (idle_seen or time.monotonic() - reply_at >= 0.5):
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if reply is not None:
                    break  # the execution finished; only the idle status is late
                timed_out = True
                _request_interrupt(client)
                _drain_after_interrupt(client, msg_id, outputs, collector)
                break

            try:
                message = client.get_iopub_msg(timeout=min(0.2, max(0.01, remaining)))
            except Empty:
                message = None
            if message is not None:
                if _parent_matches(message, msg_id):
                    msg_type = message.get("msg_type", "")
                    if msg_type == "status":
                        if (message.get("content") or {}).get("execution_state") == "idle":
                            idle_seen = True
                    elif msg_type in {"stream", "display_data", "execute_result", "error"}:
                        _append_output(outputs, collector, msg_type,
                                       message.get("content") or {})
                # Messages belonging to other requests are ignored (A10).

            if reply is None:
                try:
                    candidate = client.get_shell_msg(timeout=0)
                except Empty:
                    candidate = None
                if candidate is not None and _parent_matches(candidate, msg_id):
                    reply = candidate
                    reply_at = time.monotonic()
    except Exception as exc:  # noqa: BLE001 - channel failure means kernel loss
        return _result(STATUS_KERNEL_LOST, outputs, observations, started,
                       request["kernel_generation"], collector["truncated"],
                       ERROR_KERNEL_LOST, f"内核连接中断: {type(exc).__name__}: {exc}")
    finally:
        try:
            client.stop_channels()
        except Exception:  # noqa: BLE001 - best effort cleanup
            pass

    elapsed_ms = int((time.monotonic() - started) * 1000)
    if timed_out:
        status, error_code = STATUS_TIMEOUT, ERROR_TIMEOUT
        error_message = (f"单元格执行超过 {request['timeout_seconds']} 秒，已中断本次执行："
                         "内核与内存变量已保留；中断不撤销代码已经产生的修改")
    elif reply is not None:
        content = reply.get("content") or {}
        reply_status = content.get("status")
        if reply_status == "error":
            ename, error_message = _reply_error_message(reply)
            if ename in _INTERRUPTION_NAMES:
                status, error_code = STATUS_CANCELLED, ERROR_CANCELLED
                error_message = "已中断本次执行"
            else:
                status, error_code = STATUS_ERROR, ERROR_CELL
        elif reply_status == "ok":
            status, error_code = STATUS_SUCCEEDED, None
        else:
            status, error_code = STATUS_KERNEL_LOST, ERROR_KERNEL_LOST
            error_message = f"execute_reply 状态无效: {reply_status!r}"
    elif idle_seen:
        # Defensive: idle without a reply cannot prove completion.
        status, error_code = STATUS_KERNEL_LOST, ERROR_KERNEL_LOST
        error_message = "未收到 execute_reply"
    else:
        status, error_code = STATUS_KERNEL_LOST, ERROR_KERNEL_LOST
        error_message = "未收到执行完成消息"

    # Harvest every user_expression the kernel did evaluate.  A timeout/error/
    # cancel reply may still carry partial state; missing entries are reported as
    # ``ok: false`` so dependent checks can enter "insufficient evidence".
    user_expressions: dict = {}
    if reply is not None:
        candidate = (reply.get("content") or {}).get("user_expressions")
        if isinstance(candidate, dict):
            user_expressions = candidate
    observations = collect_observations(request["observations"], expressions,
                                        user_expressions, outputs,
                                        collector.get("stream_truncated", False))
    observations = enforce_evidence_limit(observations, collector)
    if collector["truncated"] and error_code is None:
        error_code = ERROR_EVIDENCE_LIMIT
    if collector["truncated"] and status == STATUS_SUCCEEDED:
        error_message = "结构化证据或输出超过 1 MiB 上限，已截断"
    return _result(status, outputs, observations, started, request["kernel_generation"],
                   collector["truncated"], error_code, error_message)


def _drain_after_interrupt(client, msg_id, outputs, collector) -> None:
    """Collect already-produced outputs during a short post-interrupt grace."""
    grace_deadline = time.monotonic() + INTERRUPT_GRACE
    while time.monotonic() < grace_deadline:
        try:
            message = client.get_iopub_msg(timeout=0.1)
        except Empty:
            message = None
        except Exception:  # noqa: BLE001 - kernel already gone; keep partial outputs
            break
        if message is not None and _parent_matches(message, msg_id):
            msg_type = message.get("msg_type", "")
            if msg_type in {"stream", "display_data", "execute_result", "error"}:
                _append_output(outputs, collector, msg_type, message.get("content") or {})
            elif msg_type == "status" and \
                    (message.get("content") or {}).get("execution_state") == "idle":
                break
        try:
            candidate = client.get_shell_msg(timeout=0)
        except Empty:
            candidate = None
        except Exception:  # noqa: BLE001
            break
        if candidate is not None and _parent_matches(candidate, msg_id):
            break


def _parent_matches(message: dict, msg_id: str) -> bool:
    parent = message.get("parent_header") or {}
    return parent.get("msg_id") == msg_id


def _result(status, outputs, observations, started, generation, truncated,
            error_code, error_message) -> dict:
    return {
        "status": status,
        "outputs": outputs,
        "observations": observations,
        "execution_time_ms": int((time.monotonic() - started) * 1000),
        "kernel_generation": generation,
        "truncated": bool(truncated),
        "error_code": error_code,
        "error_message": error_message,
    }


def invalid_result(message: str) -> dict:
    return {
        "status": STATUS_ERROR,
        "outputs": [],
        "observations": [],
        "execution_time_ms": 0,
        "kernel_generation": 0,
        "truncated": False,
        "error_code": ERROR_INVALID_REQUEST,
        "error_message": message,
    }


def write_result(result: dict) -> None:
    try:
        text = json.dumps(result, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError):
        text = json.dumps(_json_safe(result), ensure_ascii=False)
    sys.stdout.write(text)
    sys.stdout.flush()


def _json_safe(value):
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def main() -> int:
    try:
        request = parse_request(sys.stdin.read())
    except InvalidRequest as exc:
        write_result(invalid_result(str(exc)))
        return 1
    try:
        result = run(request)
    except Exception as exc:  # noqa: BLE001 - never leak a traceback as result
        result = invalid_result(f"runner 内部错误: {type(exc).__name__}: {exc}")
        write_result(result)
        return 1
    write_result(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
