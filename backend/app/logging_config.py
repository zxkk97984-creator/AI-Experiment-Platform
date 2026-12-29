"""结构化日志配置——统一 request_id / client_request_id / task_id 透传。

生产输出 JSON（含 extra 字段，脱敏）。文件日志始终写 JSON 行并按大小轮转，
供管理员日志页直读；API 与各 Worker 写不同文件，避免多进程轮转冲突。

日志内容采用允许字段与脱敏规则（02.3）：剔除凭据、学生源码、答案与个人信息，
异常文本同样经过敏感模式清洗。
"""
import contextvars
import json
import logging
import re
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

# ContextVar 替代全局类变量，避免并发请求相互覆盖
_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
_client_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("client_request_id", default="-")
_task_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("task_id", default="-")
_worker_role_var: contextvars.ContextVar[str] = contextvars.ContextVar("worker_role", default="-")

# 敏感 extra 键（防凭据/源码/答案进入日志）。*_tokens 是成本指标键，必须放行。
_SENSITIVE_KEY_PATTERN = (
    "api_key", "apikey", "password", "passwd", "secret", "authorization",
    "cookie", "bearer", "credential", "private_key", "access_token",
    "refresh_token", "session_token", "device_token",
)
_SENSITIVE_EXACT_KEYS = {
    "token", "set-cookie", "code", "code_answer", "text_answers",
    "selected_options", "answer", "answers", "student_code", "source_code",
    "submission_code", "raw_response", "prompt_tokens_text", "messages",
    "sql_parameters", "params",
}
_SAFE_TOKEN_KEYS = {"prompt_tokens", "completion_tokens", "total_tokens", "max_tokens"}

_SANITIZE_PATTERNS = (
    (re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.I), "Bearer ***"),
    (re.compile(r"\b(?:sk|oc_sk)[_-][A-Za-z0-9_-]{6,}"), "***"),
    (re.compile(r"(?i)(password|passwd|secret|api_key|token)\s*[=:]\s*[^\s,;\"']+"), r"\1=***"),
    (re.compile(r"(?i)([?&](?:token|key|password|secret)=)[^&\s]+"), r"\1***"),
)
MAX_LOG_TEXT_LENGTH = 4000


def sanitize_log_text(value) -> str:
    """Scrub common secret patterns from free-form log text; truncate long text."""
    text = str(value)
    for pattern, replacement in _SANITIZE_PATTERNS:
        text = pattern.sub(replacement, text)
    if len(text) > MAX_LOG_TEXT_LENGTH:
        text = text[:MAX_LOG_TEXT_LENGTH] + "…[truncated]"
    return text


def set_request_id(rid: str):
    """设置当前请求 ID，返回 ContextVar token 用于请求结束后 reset"""
    return _request_id_var.set(rid)


def get_request_id() -> str:
    return _request_id_var.get()


def set_client_request_id(value: str | None):
    return _client_request_id_var.set((value or "-")[:80] or "-")


def get_client_request_id() -> str:
    return _client_request_id_var.get()


def set_task_context(task_id: str | None, worker_role: str | None = None):
    token = (_task_id_var.set(str(task_id)[:120] if task_id is not None else "-"),
             _worker_role_var.set(str(worker_role)[:40] if worker_role else "-"))
    return token


def reset_task_context(token) -> None:
    try:
        task_token, role_token = token
        _task_id_var.reset(task_token)
        _worker_role_var.reset(role_token)
    except Exception:
        pass


def get_task_context() -> tuple[str, str]:
    return _task_id_var.get(), _worker_role_var.get()


class RequestIDFilter(logging.Filter):
    """将请求/任务上下文注入日志记录——挂在 handler 而非 root logger"""

    def filter(self, record):
        record.request_id = _request_id_var.get()
        record.client_request_id = _client_request_id_var.get()
        record.task_id = _task_id_var.get()
        record.worker_role = _worker_role_var.get()
        return True


def _is_sensitive_key(name: str) -> bool:
    lowered = name.lower()
    if lowered in _SAFE_TOKEN_KEYS:
        return False
    if lowered in _SENSITIVE_EXACT_KEYS:
        return True
    return any(part in lowered for part in _SENSITIVE_KEY_PATTERN)


class JsonFormatter(logging.Formatter):
    """生产 JSON 行格式：标准字段 + extra 字段；敏感键剔除、文本脱敏。"""

    _BASE_FIELDS = {
        "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
        "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
        "created", "msecs", "relativeCreated", "thread", "threadName",
        "processName", "process", "taskName", "message", "asctime",
        "request_id", "client_request_id", "task_id", "worker_role",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "rid": getattr(record, "request_id", "-"),
            "client_rid": getattr(record, "client_request_id", "-"),
            "task_id": getattr(record, "task_id", "-"),
            "role": getattr(record, "worker_role", "-"),
            "message": sanitize_log_text(record.getMessage()),
        }
        for key, value in record.__dict__.items():
            if key in self._BASE_FIELDS or key.startswith("_"):
                continue
            if _is_sensitive_key(key):
                continue
            if isinstance(value, str):
                value = sanitize_log_text(value)
            elif isinstance(value, (list, dict)):
                try:
                    rendered = json.dumps(value, ensure_ascii=False, default=str)
                except Exception:
                    continue
                if any(marker in rendered.lower() for marker in ("password", "api_key", "secret", "bearer ")):
                    continue
                value = value if len(rendered) < MAX_LOG_TEXT_LENGTH else rendered[:MAX_LOG_TEXT_LENGTH] + "…"
            payload[key] = value
        if record.exc_info:
            payload["exc"] = sanitize_log_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def _build_file_handler(log_path: Path, max_bytes: int, backup_count: int) -> RotatingFileHandler:
    """JSON 行格式文件 handler（轮转）；目录自动创建，权限收紧到 0o640。"""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8",
    )
    handler.setFormatter(JsonFormatter())
    try:
        log_path.chmod(0o640)
    except OSError:
        pass  # 容器/受限环境下静默降级
    return handler


def setup_logging(environment: str = "development", *, process_name: str = "api", settings=None):
    """配置根日志。

    - 控制台：开发人类可读 / 生产 JSON
    - 文件：始终 JSON 行 + 按大小轮转（settings.log_dir 为空时禁用），
      文件名 dai-{process_name}.log——管理员日志页依赖此格式直读。
    """
    if settings is not None and getattr(settings, "log_process_name", ""):
        process_name = str(settings.log_process_name)
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    handler = logging.StreamHandler(sys.stdout)
    if environment == "production":
        handler.setFormatter(JsonFormatter())
    else:
        fmt = "%(asctime)s [%(levelname)s] %(name)s rid=%(request_id)s task=%(task_id)s: %(message)s"
        handler.setFormatter(logging.Formatter(fmt, datefmt="%Y-%m-%dT%H:%M:%S"))
    # Filter 加到 handler 而非 root logger，确保子 logger 记录也能获得 request_id
    handler.addFilter(RequestIDFilter())
    for previous in root.handlers[:]:
        root.removeHandler(previous)
        if any(isinstance(f, RequestIDFilter) for f in previous.filters):
            previous.close()
    root.addHandler(handler)

    # 文件日志（可选）：日志页读取的就是这些文件
    if settings is None:
        from app.config import get_settings
        try:
            settings = get_settings()
        except Exception:
            settings = None
    log_dir = getattr(settings, "log_dir", "") or ""
    if log_dir and process_name:
        try:
            file_handler = _build_file_handler(
                Path(log_dir) / f"dai-{process_name}.log",
                max_bytes=int(getattr(settings, "log_max_bytes", 20 * 1024 * 1024)),
                backup_count=int(getattr(settings, "log_backup_count", 10)),
            )
            file_handler.addFilter(RequestIDFilter())
            root.addHandler(file_handler)
        except OSError:
            # 文件系统不可写等场景不阻断服务启动
            root.warning("文件日志初始化失败（跳过）", exc_info=True)

    # 抑制 noisy 库
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("fakeredis").setLevel(logging.WARNING)
