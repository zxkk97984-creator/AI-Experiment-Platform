"""
Kernel Session 管理器

架构：
- docker run 启动持久 ipykernel（network none，无 -p），conn file 在 /tmp/conn.json
- 每次 execute 用 docker exec -i <container> python /.dai/kernel_runner.py
- trusted runner 在容器内通过 jupyter_client.BlockingKernelClient 连接 ipykernel
- 学生代码通过 stdin JSON 传入，不出现于 argv
- 单格超时来自模板版本/配置（10–1800s）：超时只中断当前执行，保留 kernel 与内存变量；
  只有内核探测无响应才销毁重建，并在结果里标记 state_lost（「状态已丢失，请从头重跑」）
- Redis 执行锁从「nx ex=60 无续期」改为租约 + 心跳续期，长执行不会被放行第二个执行者
- Redis 持久化 session + hidden init marker
"""
import hashlib
import json
import logging
import math
import os
import secrets
import subprocess
import threading
import time
from typing import Optional

from app.config import Settings, get_settings
from app.services import sandbox_ownership as sandbox

logger = logging.getLogger("kernel_manager")

# 兼容回退值：生产调用方（学生执行 / 隐藏初始化 / 教师预览）必须显式传
# timeout_seconds（模板版本或配置），只有未传的老调用点才落到这里。
KERNEL_HARD_TIMEOUT = 30
# 超时后探测内核是否还能响应（runner 会等 ipykernel 的 idle 状态）。
KERNEL_PROBE_TIMEOUT = 8
# 超时/取消后等 runner 自然收尾的宽限期：拿到部分输出并确认当前执行已结束。
KERNEL_INTERRUPT_GRACE = 5
# 执行锁租约：TTL 必须大于续期间隔（TTL/3），否则长执行中途锁会过期。
EXEC_LOCK_TTL = 60
KERNEL_SESSION_TTL_SECONDS = 7500
# runner 在容器内运行，自己用 timeout_seconds 做统一截止；manager 的 SQL/进程
# 硬边界多留一点收集宽限，让 runner 先把自己的 timeout 结果写回 stdout。
RUNNER_TIMEOUT_GRACE = 2.0
# 内核活动/代次/设备标签（恢复与接管时核对）。
KERNEL_GENERATION_KEY = "kernel:generation:{record_id}"
SUPPORTED_DEVICES = frozenset({"cpu", "gpu"})
RUNNER_PATH = "/opt/dai/kernel_runner.py"
LEGACY_RUNNER_PATH = "/.dai/kernel_runner.py"
PROCESS_TEXT_KWARGS = {"text": True, "encoding": "utf-8", "errors": "replace"}
KERNEL_REDIS_CONNECT_TIMEOUT = 2.0
KERNEL_REDIS_SOCKET_TIMEOUT = 3.0
KERNEL_REDIS_MAX_CONNECTIONS = 32


def build_redis_client(settings: Settings):
    """创建带连接/读取超时和连接池上限的 Kernel Redis 客户端。"""
    import redis

    return redis.from_url(
        settings.redis_url,
        socket_connect_timeout=KERNEL_REDIS_CONNECT_TIMEOUT,
        socket_timeout=KERNEL_REDIS_SOCKET_TIMEOUT,
        max_connections=KERNEL_REDIS_MAX_CONNECTIONS,
    )

# 超时只中断当前执行（保留变量）时的用户可见文案
TIMEOUT_PRESERVED_MESSAGE = (
    "单元格执行超过 {seconds} 秒，已中断本次执行：内核与内存变量已保留；"
    "中断不撤销代码已经产生的修改"
)
# 内核无响应、必须销毁重建时的用户可见文案（状态确实丢失）
STATE_LOST_MESSAGE = (
    "内核无响应，已重建：内存中的变量、导入与模型状态已丢失，请从头重新运行全部单元格"
)
# 取消请求已发出但无法确认内核停止：不能静默当作取消完成（规格 §5.6）
CANCEL_UNCONFIRMED_MESSAGE = (
    "已请求取消，但无法确认内核已停止：本次执行按取消处理，内核状态与资源待恢复确认"
)


def _container_is_running(container_name: str) -> bool:
    """Check whether the exact Docker container name is running (^/name$)."""
    result = subprocess.run(
        ["docker", "ps", "-q", "-f", f"name=^/{container_name}$"],
        capture_output=True, **PROCESS_TEXT_KWARGS,
    )
    return bool(result.stdout.strip())


class KernelSession:
    """单个 kernel session 的运行时状态

    Phase 5：增加 environment_version_id / image_ref，Redis 元数据与 Docker label
    均持久化环境身份，恢复时校验；环境不匹配即销毁重建（计划 9.3）。
    """

    def __init__(self, record_id: int, container_name: str, conn_info: dict,
                 lesson_storage_dir: str = "",
                 initialized_template_version_id: int | None = None,
                 environment_version_id: int | None = None,
                 image_ref: str | None = None,
                 runner_path: str | None = None,
                 memory_mb: int = 256,
                 cpus: float = 1.0,
                 resource_token: str | None = None,
                 last_active_at: float | None = None,
                 device: str = "cpu",
                 gpu: str | None = None,
                 kernel_generation: int = 0,
                 dataset_dir: str = "",
                 dataset_digest: str = "",
                 instance_id: str | None = None):
        self.record_id = record_id
        self.container_name = container_name
        self.conn_info = conn_info
        self.lesson_storage_dir = lesson_storage_dir
        self.initialized_template_version_id = initialized_template_version_id
        self.environment_version_id = environment_version_id
        self.image_ref = image_ref
        self.runner_path = runner_path
        self.memory_mb = memory_mb
        self.cpus = cpus
        self.resource_token = resource_token
        self.last_active_at = float(last_active_at or time.time())
        self.device = device if device in SUPPORTED_DEVICES else "cpu"
        self.gpu = gpu
        self.kernel_generation = int(kernel_generation or 0)
        self.dataset_dir = dataset_dir
        self.dataset_digest = dataset_digest
        self.instance_id = instance_id

    @property
    def is_alive(self) -> bool:
        return _container_is_running(self.container_name)

    def matches_environment(self, image_ref: str | None,
                            environment_version_id: int | None) -> bool:
        """环境身份是否与期望一致。

        期望值 None 表示「未绑定环境版本」的存量兼容路径——不强制匹配（旧 session 可复用）；
        期望值非 None 时，session 记录缺失（旧格式）或不一致 → 不匹配，需重建。
        """
        if environment_version_id is not None:
            if self.environment_version_id != environment_version_id:
                return False
        if image_ref is not None:
            if self.image_ref != image_ref:
                return False
        return True

    def to_redis_dict(self) -> dict:
        return {
            "container_name": self.container_name,
            "conn_info": self.conn_info,
            "lesson_storage_dir": self.lesson_storage_dir,
            "initialized_template_version_id": self.initialized_template_version_id,
            "environment_version_id": self.environment_version_id,
            "image_ref": self.image_ref,
            "runner_path": self.runner_path,
            "memory_mb": self.memory_mb,
            "cpus": self.cpus,
            "resource_token": self.resource_token,
            "last_active_at": self.last_active_at,
            "device": self.device,
            "gpu": self.gpu,
            "kernel_generation": self.kernel_generation,
            "dataset_dir": self.dataset_dir,
            "dataset_digest": self.dataset_digest,
            "instance_id": self.instance_id,
        }

    @classmethod
    def from_redis_dict(cls, record_id: int, data: dict) -> "KernelSession":
        return cls(
            record_id=record_id,
            container_name=data["container_name"],
            conn_info=data["conn_info"],
            lesson_storage_dir=data.get("lesson_storage_dir", ""),
            initialized_template_version_id=data.get("initialized_template_version_id"),
            environment_version_id=data.get("environment_version_id"),
            image_ref=data.get("image_ref"),
            runner_path=data.get("runner_path"),
            memory_mb=data.get("memory_mb", 256),
            cpus=data.get("cpus", 1.0),
            resource_token=data.get("resource_token"),
            last_active_at=data.get("last_active_at"),
            device=data.get("device", "cpu"),
            gpu=data.get("gpu"),
            kernel_generation=data.get("kernel_generation", 0),
            dataset_dir=data.get("dataset_dir", ""),
            dataset_digest=data.get("dataset_digest", ""),
            instance_id=data.get("instance_id"),
        )


class KernelManager:
    """管理所有 kernel session 的生命周期"""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self._sessions: dict[int, KernelSession] = {}
        # Factories come only from an authenticated caller's db bind. Never
        # silently reach the application's global DB from a test or preview.
        self._resource_factories = {}
        self._resource_tokens = {}
        self._lease_keeper_stops: dict[int, threading.Event] = {}
        self._lease_keeper_threads: dict[int, threading.Thread] = {}
        self._redis_lock = threading.Lock()
        self._redis_client = None
        self._redis_factory = None
        self._redis_url: str | None = None

    def _get_redis(self):
        """复用带超时的共享 Redis 客户端（避免热点路径每调用新建未关闭连接池）。"""
        import redis

        factory = redis.from_url
        url = self.settings.redis_url
        if (self._redis_client is None
                or self._redis_factory is not factory
                or self._redis_url != url):
            with self._redis_lock:
                if (self._redis_client is None
                        or self._redis_factory is not factory
                        or self._redis_url != url):
                    old_client = self._redis_client
                    self._redis_client = None
                    self._redis_factory = None
                    self._redis_url = None
                    if old_client is not None:
                        try:
                            old_client.close()
                        except Exception:
                            pass
                    client = build_redis_client(self.settings)
                    self._redis_client = client
                    self._redis_factory = factory
                    self._redis_url = url
        return self._redis_client

    def close(self) -> None:
        with self._redis_lock:
            client = self._redis_client
            self._redis_client = None
            self._redis_factory = None
            self._redis_url = None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def _reserve(self, record_id, token, memory_mb, cpus, factory, device="cpu"):
        from app.services.lab_resources import reserve_resources, touch_resources
        with factory() as db:
            reservation = reserve_resources(db, key=f"kernel:{record_id}", token=token,
                kind="kernel", cpus=cpus, memory_mb=memory_mb, settings=self.settings,
                device=device)
            if reservation is None:
                raise RuntimeError("交互计算资源已占满，请稍后再试")
            touch_resources(db, f"kernel:{record_id}", token, self.settings)
            db.commit()
        self._resource_factories[record_id] = factory
        self._resource_tokens[record_id] = token
        return reservation

    def _touch_resources(self, record_id, session):
        factory = self._resource_factories.get(record_id)
        if factory is None:
            return
        from app.services.lab_resources import touch_resources
        with factory() as db:
            if not touch_resources(db, f"kernel:{record_id}", session.resource_token, self.settings):
                raise RuntimeError("交互计算资源租约已失效，请重启实验内核")
            db.commit()

    def _adopt_resources(self, session, factory):
        factory = factory or self._resource_factories.get(session.record_id)
        if factory is not None:
            token = session.resource_token or secrets.token_hex(16)
            self._reserve(session.record_id, token, session.memory_mb, session.cpus, factory,
                          device=session.device)
            session.resource_token = token
            self._write_session_redis(session.record_id, session)
            self._start_lease_keeper(session.record_id, session)
        # Attaching another process to an existing kernel is not student activity.
        self._merge_shared_activity(session)

    @staticmethod
    def _activity_key(record_id: int) -> str:
        return f"kernel:activity:{record_id}"

    def _merge_shared_activity(self, session, redis_client=None) -> float:
        """Keep activity time monotonic across API and kernel worker processes."""
        try:
            import redis
            client = redis_client or self._get_redis()
            key = self._activity_key(session.record_id)
            incoming = float(session.last_active_at)
            with client.pipeline() as pipe:
                while True:
                    try:
                        pipe.watch(key)
                        raw = pipe.get(key)
                        stored = max(incoming, float(raw or 0))
                        pipe.multi()
                        pipe.set(key, repr(stored), ex=KERNEL_SESSION_TTL_SECONDS)
                        pipe.execute()
                        session.last_active_at = stored
                        break
                    except redis.WatchError:
                        continue
            return session.last_active_at
        except Exception as exc:
            raise RuntimeError(f"Redis 内核活动时间更新失败: {exc}") from exc

    def _touch_session_activity(self, session, *, strict: bool = True) -> None:
        session.last_active_at = time.time()
        try:
            client = self._get_redis()
            self._merge_shared_activity(session, client)
            client.setex(
                f"kernel:session:{session.record_id}", KERNEL_SESSION_TTL_SECONDS,
                json.dumps(session.to_redis_dict()),
            )
        except Exception:
            if strict:
                raise
            logger.warning("Kernel %s 活动时间未能写入 Redis", session.record_id, exc_info=True)

    def _shared_activity_at(self, record_id: int) -> float | None:
        """Read cross-process activity, upgrading session metadata from older builds."""
        client = self._get_redis()
        activity_key = self._activity_key(record_id)
        raw = client.get(activity_key)
        if raw is not None:
            return float(raw)
        session_raw = client.get(f"kernel:session:{record_id}")
        if not session_raw:
            return None
        data = json.loads(session_raw)
        timestamp = float(data.get("last_active_at") or 0)
        if timestamp > 0:
            client.setex(activity_key, KERNEL_SESSION_TTL_SECONDS, repr(timestamp))
            return timestamp
        return None

    def _instance_id(self) -> str:
        return sandbox.instance_id(self.settings)

    def _instance_scope(self) -> str:
        from app.services.instance_identity import instance_scope
        return instance_scope(self.settings)

    def _make_container_name(self, record_id: int) -> str:
        return sandbox.kernel_container_name(self.settings, record_id)

    @staticmethod
    def _legacy_container_name(record_id: int) -> str:
        return sandbox.legacy_kernel_container_name(record_id)

    def _is_expected_container_name(self, record_id: int, container_name: str | None) -> bool:
        if not container_name:
            return False
        return container_name in {
            self._make_container_name(record_id),
            self._legacy_container_name(record_id),
        }

    def _kernel_ownership_problem(self, meta: sandbox.ContainerRecord, record_id: int, *,
                                  expected_generation: int | None = None) -> str | None:
        """Return a reason when ``meta`` is not this instance's kernel for ``record_id``."""
        try:
            expected_record = int(record_id)
        except (TypeError, ValueError):
            return "记录标识非法"
        if meta.name not in {
            self._make_container_name(expected_record),
            self._legacy_container_name(expected_record),
        }:
            return f"容器名 {meta.name} 与记录不匹配"
        labels = meta.labels
        current_instance = self._instance_id()
        if not current_instance or labels.get(sandbox.LABEL_INSTANCE) != current_instance:
            return "实例归属不匹配"
        if labels.get(sandbox.LABEL_TASK_TYPE) != sandbox.TASK_KERNEL:
            return "任务类型不匹配"
        raw_record = labels.get(sandbox.LABEL_RECORD_ID)
        try:
            label_record = int(str(raw_record).strip())
        except (TypeError, ValueError):
            return "缺少记录归属标签"
        if label_record != expected_record:
            return "记录归属标签不匹配"
        raw_generation = labels.get(sandbox.LABEL_GENERATION)
        try:
            generation = int(str(raw_generation).strip())
        except (TypeError, ValueError):
            return "缺少代次标签"
        if generation < 0:
            return "代次标签非法"
        if expected_generation is not None and generation != int(expected_generation):
            return "代次不匹配"
        expected_execution = f"kernel-{expected_record}-{generation}"
        if labels.get(sandbox.LABEL_EXECUTION_ID) != expected_execution:
            return "执行标识不匹配"
        node_label = labels.get(sandbox.LABEL_NODE_ID, "") or ""
        current_node = self._node_identity()
        if not node_label or not current_node or node_label != current_node:
            return "节点身份不匹配"
        return None

    def _record_kernel_containers(self, record_id: int, *, all_states: bool = True):
        return sandbox.list_record_containers(record_id, all_states=all_states)

    @staticmethod
    def _remove_verified_container(meta: sandbox.ContainerRecord) -> None:
        try:
            sandbox.remove_container_record(meta)
        except sandbox.SandboxDockerError as exc:
            raise RuntimeError("无法确认实验容器已停止，计算资源暂不释放") from exc

    def _node_identity(self) -> str:
        # Node ownership is part of adoption: an unavailable daemon identity
        # must not turn into an empty label or skip the ownership comparison.
        return sandbox.node_id(self.settings)

    def _session_instance_matches(self, session: KernelSession) -> bool:
        return session.instance_id in (None, "", self._instance_id())

    def _verify_session_container(self, session: KernelSession,
                                  meta: sandbox.ContainerRecord) -> str | None:
        """Re-verify ownership, generation, environment and lease labels for adoption."""
        generation = session.kernel_generation if session.kernel_generation > 0 else None
        problem = self._kernel_ownership_problem(meta, session.record_id,
                                                 expected_generation=generation)
        if problem:
            return problem
        labels = meta.labels
        if session.environment_version_id is not None:
            raw_env = labels.get(sandbox.LABEL_ENVIRONMENT_VERSION, "").strip()
            try:
                label_env = int(raw_env)
            except ValueError:
                return "容器缺少合法环境版本标签"
            if label_env != session.environment_version_id:
                return "环境版本不匹配"
            if labels.get(sandbox.LABEL_IMAGE_DIGEST) != (session.image_ref or ""):
                return "镜像摘要不匹配"
        label_token = labels.get(sandbox.LABEL_RESOURCE_TOKEN) or None
        if session.resource_token or label_token:
            if label_token != session.resource_token:
                return "资源租约令牌不匹配"
        for label, attr, cast in (
            ("dai.memory_mb", "memory_mb", int),
            ("dai.cpus", "cpus", float),
        ):
            raw = labels.get(label, "").strip()
            if not raw:
                continue
            try:
                value = cast(raw)
            except ValueError:
                return f"标签 {label} 非法"
            if value != getattr(session, attr):
                return f"标签 {label} 与 session 不一致"
        label_device = labels.get("dai.device")
        if label_device and label_device.strip().lower() != session.device:
            return "设备标签与 session 不一致"
        label_gpu = (labels.get("dai.gpu_device") or "").strip() or None
        if label_gpu != session.gpu:
            if label_gpu or session.gpu:
                return "GPU 设备标签与 session 不一致"
        return None

    @staticmethod
    def _normalise_dataset_files(dataset_files) -> list[list[str]]:
        rows: list[list[str]] = []
        for item in dataset_files or []:
            if isinstance(item, dict):
                path, object_key = item.get("path"), item.get("object_key")
                sha256 = item.get("sha256") or ""
            else:
                try:
                    path, object_key, sha256 = item
                except (TypeError, ValueError) as exc:
                    raise RuntimeError("数据集文件清单格式无效") from exc
            if not path or not object_key:
                raise RuntimeError("数据集文件清单缺少路径或对象键")
            rows.append([str(path), str(object_key), str(sha256 or "")])
        rows.sort()
        return rows

    @classmethod
    def _dataset_manifest_digest(cls, dataset_files) -> str:
        rows = cls._normalise_dataset_files(dataset_files)
        if not rows:
            return ""
        return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()

    def _prepare_dataset_course(self, record_id: int, dataset_files, assets_dir: str,
                                digest: str = "") -> tuple[str, str]:
        """Materialise the Notebook dataset manifest into a read-only /course tree."""
        from app.services import lab_runtime
        rows = self._normalise_dataset_files(dataset_files)
        digest = digest or self._dataset_manifest_digest(rows)
        prepared = lab_runtime.prepare_notebook_course(
            rows, settings=self.settings, assets_dir=assets_dir or None)
        logger.info("Kernel %s 数据集课程目录已准备: %s", record_id, prepared)
        return str(prepared), digest

    def _next_kernel_generation(self, record_id: int) -> int:
        """Monotonic kernel generation for this record (survives kernel rebuilds)."""
        previous = 0
        session = self._sessions.get(record_id)
        if session is not None:
            previous = max(previous, int(session.kernel_generation or 0))
        try:
            client = self._get_redis()
            raw = client.get(KERNEL_GENERATION_KEY.format(record_id=record_id))
            if raw is not None and str(raw).strip().isdigit():
                previous = max(previous, int(raw))
            generation = previous + 1
            client.setex(KERNEL_GENERATION_KEY.format(record_id=record_id),
                         KERNEL_SESSION_TTL_SECONDS, str(generation))
            return generation
        except Exception:  # noqa: BLE001 - Redis 抖动不阻断内核创建
            logger.warning("Kernel %s 内核代次未能持久化", record_id, exc_info=True)
            return previous + 1

    # GPU 独占租约必须覆盖内核整个存活期，而不只是执行期间：后台线程续租。
    def _start_lease_keeper(self, record_id: int, session: KernelSession) -> None:
        if session.device != "gpu" or not session.resource_token:
            return
        existing = self._lease_keeper_stops.get(record_id)
        if existing is not None and not existing.is_set():
            return
        if self._resource_factories.get(record_id) is None:
            return
        stop = threading.Event()
        thread = threading.Thread(target=self._lease_keeper_loop, args=(record_id, stop),
                                  daemon=True, name=f"kernel-lease-{record_id}")
        self._lease_keeper_stops[record_id] = stop
        self._lease_keeper_threads[record_id] = thread
        thread.start()

    def _stop_lease_keeper(self, record_id: int) -> None:
        stop = self._lease_keeper_stops.pop(record_id, None)
        thread = self._lease_keeper_threads.pop(record_id, None)
        if stop is not None:
            stop.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)

    def _lease_keeper_loop(self, record_id: int, stop: threading.Event) -> None:
        interval = max(5.0, float(self.settings.lab_lease_seconds) / 3.0)
        while not stop.wait(interval):
            try:
                if not self._renew_session_lease(record_id):
                    logger.warning("Kernel %s 的 GPU 租约已失效，停止续租", record_id)
                    return
            except Exception:  # noqa: BLE001 - 续租线程不能拖垮内核
                logger.warning("Kernel %s 的 GPU 租约续期失败", record_id, exc_info=True)

    def _renew_session_lease(self, record_id: int) -> bool:
        from app.services.lab_resources import touch_resources
        session = self._sessions.get(record_id)
        factory = self._resource_factories.get(record_id)
        if session is None or factory is None or not session.resource_token:
            return False
        with factory() as db:
            renewed = touch_resources(db, f"kernel:{record_id}", session.resource_token,
                                      self.settings)
            db.commit()
        return bool(renewed)

    def _make_lock_token(self) -> str:
        return secrets.token_hex(16)

    def _kernel_path(self, *parts: str) -> str:
        """返回 API/Worker 容器内可写的 Kernel 共享目录路径。"""
        if self.settings.judge_work_dir:
            return os.path.join(self.settings.judge_work_dir, *parts)
        return os.path.join(os.environ.get("TEMP", "/tmp"), *parts)

    def _docker_host_path(self, container_path: str) -> str:
        """把共享目录中的容器路径转换为 Docker daemon 可见的宿主机路径。"""
        container_root = self.settings.judge_work_dir.replace("\\", "/").rstrip("/")
        host_root = self.settings.judge_host_work_dir.replace("\\", "/").rstrip("/")
        normalized = container_path.replace("\\", "/")
        if container_root and host_root and (
            normalized == container_root or normalized.startswith(f"{container_root}/")
        ):
            relative = normalized[len(container_root):].lstrip("/")
            return f"{host_root}/{relative}" if relative else host_root
        return container_path

    def _generate_conn_file(self, record_id: int) -> tuple[str, dict]:
        from jupyter_client import write_connection_file

        tmp_dir = self._kernel_path("kernels", self._instance_scope())
        os.makedirs(tmp_dir, exist_ok=True)
        conn_path = os.path.join(tmp_dir, f"kernel-rec-{record_id}.json")
        key = secrets.token_hex(24).encode("ascii")
        # Kernel containers use ``--network none`` and do not publish ports, so
        # every container has its own network namespace.  Supplying the ports
        # explicitly avoids jupyter_client opening host sockets merely to
        # discover free ports.  That probe is both unnecessary here and fails
        # in restricted workers where socket creation is denied.
        write_connection_file(
            conn_path,
            ip="0.0.0.0",
            key=key,
            shell_port=20001,
            iopub_port=20002,
            stdin_port=20003,
            control_port=20004,
            hb_port=20005,
        )
        with open(conn_path) as f:
            conn_info = json.load(f)
        conn_info["ip"] = "0.0.0.0"
        with open(conn_path, "w") as f:
            json.dump(conn_info, f)
        # Kernel sandbox 以 UID 1000 运行；文件仍以 :ro 挂载，但必须可读。
        os.chmod(conn_path, 0o644)
        return conn_path, conn_info

    def _write_session_redis(self, record_id: int, session: KernelSession):
        """写 Redis session 元数据"""
        try:
            r = self._get_redis()
            self._merge_shared_activity(session, r)
            r.setex(f"kernel:session:{record_id}", KERNEL_SESSION_TTL_SECONDS,
                    json.dumps(session.to_redis_dict()))
        except Exception as e:
            raise RuntimeError(f"Redis 写入失败: {e}") from e

    def _read_session_redis(self, record_id: int) -> KernelSession | None:
        try:
            r = self._get_redis()
            data_str = r.get(f"kernel:session:{record_id}")
            if data_str:
                session = KernelSession.from_redis_dict(record_id, json.loads(data_str))
                raw_activity = r.get(self._activity_key(record_id))
                if raw_activity is not None:
                    session.last_active_at = max(session.last_active_at, float(raw_activity))
                return session
        except Exception:
            logger.debug("Redis 读取 kernel session %d 失败", record_id, exc_info=True)
        return None

    def is_template_initialized(self, record_id: int, version_id: int) -> bool:
        """检查 template version 是否已初始化"""
        try:
            r = self._get_redis()
            marker = r.get(f"kernel:init:{record_id}")
            if marker:
                return int(marker) == version_id
        except Exception:
            logger.debug("Redis 读取 kernel init 标记 %d 失败", record_id, exc_info=True)
        session = self._sessions.get(record_id)
        return (session is not None and
                session.initialized_template_version_id == version_id)

    def mark_template_initialized(self, record_id: int, version_id: int):
        """标记 template version 已初始化（Redis + 内存）"""
        session = self._sessions.get(record_id)
        if not session:
            raise RuntimeError(f"Kernel session {record_id} 不可用")

        previous_version_id = session.initialized_template_version_id
        r = None
        try:
            r = self._get_redis()
            r.setex(f"kernel:init:{record_id}", KERNEL_SESSION_TTL_SECONDS, str(version_id))
            session.initialized_template_version_id = version_id
            self._write_session_redis(record_id, session)
        except Exception as exc:
            session.initialized_template_version_id = previous_version_id
            if r is not None:
                try:
                    r.delete(f"kernel:init:{record_id}")
                except Exception:
                    logger.warning("Redis 删除 kernel init 标记 %d 失败", record_id, exc_info=True)
            raise RuntimeError(f"Kernel 初始化标记持久化失败: {exc}") from exc

    def create_session(self, record_id: int, lesson_storage_dir: str = "", *,
                       image_ref: str | None = None, environment_version_id: int | None = None,
                       memory_mb: int | None = None, cpus: float | None = None,
                       resource_factory=None, device: str = "cpu",
                       dataset_files=None, dataset_dir: str = "",
                       dataset_digest: str = "") -> KernelSession:
        from app.services.lab_node import require_interactive_node
        require_interactive_node(self.settings)
        device = (device or "cpu").strip().lower()
        if device not in SUPPORTED_DEVICES:
            raise RuntimeError("不支持的计算设备")
        memory_mb = int(memory_mb if memory_mb is not None else self.settings.judge_memory_limit_mb)
        cpus = float(cpus if cpus is not None else self.settings.judge_cpu_limit)
        if memory_mb < 128 or not math.isfinite(cpus) or cpus <= 0:
            raise RuntimeError("实验运行资源配置无效")
        factory = resource_factory or self._resource_factories.get(record_id)
        token = secrets.token_hex(16) if factory is not None else None
        reservation = None
        if factory is not None:
            self._reclaim_dead_kernel_lease(record_id, factory)
            reservation = self._reserve(record_id, token, memory_mb, cpus, factory,
                                        device=device)
        if dataset_dir and not os.path.isdir(dataset_dir):
            # Cache directory survived Redis but not the host work dir: never
            # silently start a kernel without its read-only /course dataset.
            logger.warning("Kernel %s 数据集课程目录已丢失: %s", record_id, dataset_dir)
            dataset_dir, dataset_digest = "", ""
        gpu = reservation.gpu if reservation is not None else None
        if device == "gpu" and not gpu:
            # Without an exclusive device lease we cannot prove the GPU is ours;
            # release nothing yet (nothing was reserved) and fail closed.
            raise RuntimeError("GPU 交互内核需要排他设备租约，当前无法确认可用 GPU")
        try:
            if dataset_files and not dataset_dir:
                dataset_dir, dataset_digest = self._prepare_dataset_course(
                    record_id, dataset_files, lesson_storage_dir, dataset_digest)
            generation = self._next_kernel_generation(record_id)
            session = self._launch_session(record_id, lesson_storage_dir, image_ref=image_ref,
                environment_version_id=environment_version_id, memory_mb=memory_mb,
                cpus=cpus, resource_token=token, device=device, gpu=gpu,
                kernel_generation=generation, dataset_dir=dataset_dir,
                dataset_digest=dataset_digest)
            self._start_lease_keeper(record_id, session)
            return session
        except Exception:
            # The reservation stays occupied if Docker cannot confirm removal.
            self.destroy(record_id)
            raise

    def _launch_session(self, record_id: int,
                       lesson_storage_dir: str = "",
                       *,
                       image_ref: str | None = None,
                       environment_version_id: int | None = None,
                       memory_mb: int, cpus: float, resource_token: str | None,
                       device: str = "cpu", gpu: str | None = None,
                       kernel_generation: int = 0, dataset_dir: str = "",
                       dataset_digest: str = "") -> KernelSession:
        """创建 Kernel 容器（Phase 5：镜像参数使用环境 digest）。

        - 位置参数保持旧签名兼容：create_session(record_id, lesson_storage_dir)。
        - image_ref：环境版本不可变镜像引用；None 仅用于未绑定环境版本的存量兼容
          路径（回退 settings.kernel_image），与 exam 判题路径同一原则。
        - environment_version_id：持久化到 Redis 元数据与 Docker label，供恢复校验。
        - 安全参数全部保留：--network none / --cap-drop ALL / no-new-privileges /
          --read-only / tmpfs / pids / cpu / 内存限制——只改镜像，不放松安全。
        """
        from app.services.lab_node import require_interactive_node
        require_interactive_node(self.settings)
        container_name = self._make_container_name(record_id)

        conn_path, conn_info = self._generate_conn_file(record_id)

        work_dir = self._kernel_path("workspaces", self._instance_scope(), f"student_{record_id}")
        os.makedirs(work_dir, exist_ok=True)
        # 所有 Kernel 镜像均以 USER student (UID 1000) + --read-only 运行；
        # 若宿主机/后端容器以 root 运行，bind-mount 目录默认为 root:root 0755，
        # 必须 chown 1000:1000，否则学生在 /work 写文件会触发 PermissionError。
        if os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0:
            try:
                os.chown(work_dir, 1000, 1000)
                os.chmod(work_dir, 0o755)
            except OSError:
                logger.warning(
                    "无法调整 Kernel work_dir 属主为 1000:1000，回退为宽松权限: %s",
                    work_dir, exc_info=True,
                )
                try:
                    os.chmod(work_dir, 0o777)
                except OSError:
                    pass
        host_conn_path = self._docker_host_path(conn_path)
        host_work_dir = self._docker_host_path(work_dir)

        # OpenBLAS 默认按宿主机核数创建线程（如 20 线程），与 ipykernel 自身线程、
        # docker exec 进程竞争 pids 配额，曾导致 "pthread_create failed" 后容器
        # 半死、exec 报 "procReady not received"。限制 BLAS 线程数后，
        # pids-limit 保持安全基线 50 即可满足沙箱内线程需求。
        cmd = [
            "docker", "run", "-d", "--name", container_name,
            "--network", "none",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--read-only",
            "--tmpfs", "/tmp:exec,size=64m",
            "--cpus", f"{cpus:g}", "--memory", f"{memory_mb}m", "--pids-limit", "50",
            "-e", "OPENBLAS_NUM_THREADS=4",
            "-e", "OMP_NUM_THREADS=4",
            "-e", "MKL_NUM_THREADS=4",
            "-l", f"dai.record_id={record_id}",
        ]
        if environment_version_id is not None:
            cmd.extend(["-l", f"dai.environment_version_id={environment_version_id}"])
        if image_ref:
            cmd.extend(["-l", f"dai.image_digest={image_ref}"])
        if resource_token:
            cmd.extend(["-l", f"dai.lab_resource_token={resource_token}"])
        cmd.extend(["-l", f"dai.memory_mb={memory_mb}", "-l", f"dai.cpus={cpus:g}"])
        cmd.extend(["-l", f"dai.device={device}"])
        cmd.extend(["-l", f"dai.kernel_generation={int(kernel_generation or 0)}"])
        cmd.extend(["-l", f"dai.node_id={self._node_identity()}"])
        cmd.extend([
            "-l", f"dai.instance_id={sandbox.instance_id(self.settings)}",
            "-l", "dai.task_type=kernel",
            "-l", f"dai.execution_id=kernel-{record_id}-{int(kernel_generation or 0)}",
        ])
        # The runner sends SIGINT to the kernel process (PID 1 of this container)
        # when a cell passes its deadline; only enable that inside the sandbox.
        cmd.extend(["-e", "DAI_KERNEL_CONTAINER=1", "-e", f"DAI_LAB_DEVICE={device}"])
        if device == "gpu":
            if not gpu:
                raise RuntimeError("GPU 内核缺少排他设备标识")
            cmd.extend(["--gpus", f"device={gpu}", "-l", f"dai.gpu_device={gpu}"])
        if lesson_storage_dir:
            cmd.extend(["-l", f"dai.course_dir={lesson_storage_dir}"])
        if dataset_dir:
            cmd.extend(["-l", f"dai.dataset_dir={dataset_dir}"])
        if dataset_digest:
            cmd.extend(["-l", f"dai.dataset_digest={dataset_digest}"])
        course_source = dataset_dir or lesson_storage_dir
        if course_source:
            cmd.extend(["-l", f"dai.course_mount={course_source}"])
        cmd.extend([
            "-v", f"{host_conn_path}:/tmp/conn.json:ro",
            "-v", f"{host_work_dir}:/work:rw",
        ])
        if course_source and os.path.isdir(course_source):
            cmd.extend(["-v", f"{self._docker_host_path(course_source)}:/course:ro"])
        cmd.extend([image_ref or self.settings.kernel_image,
                    "python", "-m", "ipykernel_launcher", "-f", "/tmp/conn.json"])

        result = subprocess.run(cmd, capture_output=True, **PROCESS_TEXT_KWARGS)
        if result.returncode != 0:
            # A same-name container can only be a stale container of this
            # instance (scoped name).  Verify ownership before replacing it;
            # never delete another instance's or an unowned object.
            existing = None
            try:
                existing = sandbox.inspect_container(container_name, timeout=10)
            except sandbox.SandboxDockerError:
                logger.warning("Kernel 容器启动失败后无法核实同名容器归属: %s", container_name,
                               exc_info=True)
            if existing is not None:
                problem = self._kernel_ownership_problem(existing, record_id)
                if problem is None and existing.name == container_name:
                    self._remove_verified_container(existing)
                    result = subprocess.run(cmd, capture_output=True, **PROCESS_TEXT_KWARGS)
                else:
                    raise RuntimeError(
                        f"Docker 启动失败（同名容器归属不明: {problem or existing.name}）: "
                        f"{result.stderr}"
                    )
            if result.returncode != 0:
                raise RuntimeError(f"Docker 启动失败: {result.stderr}")

        time.sleep(4)
        for _ in range(10):
            if _container_is_running(container_name):
                break
            time.sleep(1)
        else:
            raise RuntimeError("Kernel 容器未存活")

        # 容器 alive ≠ 容器可执行：ipykernel 启动（导入 numpy/pandas 等）期间
        # docker exec 会报 "procReady not received"。轮询探测 exec 可用后再返回，
        # runner 内部另有 wait_for_ready(10s) 等待 kernel 就绪。
        for _ in range(15):
            try:
                probe = subprocess.run(
                    ["docker", "exec", container_name, "python", "-c", "import os"],
                    capture_output=True, **PROCESS_TEXT_KWARGS,
                )
            except (subprocess.TimeoutExpired, OSError) as exc:
                # 探测异常（如超时销毁重建场景）视为暂不可用，继续重试
                logger.warning("Kernel 容器 exec 探测异常 record_id=%d: %s", record_id, exc)
                probe = None
            if probe is not None and probe.returncode == 0:
                break
            time.sleep(1)
        else:
            # 探测始终未通过：容器已死则销毁并报错；容器仍存活则降级继续
            # （runner 内部 wait_for_ready 兜底），避免超时销毁重建路径丢失 session
            if not _container_is_running(container_name):
                raise RuntimeError("Kernel 容器 exec 探测超时")
            logger.warning(
                "Kernel 容器 exec 探测未就绪，降级继续 record_id=%d", record_id
            )

        runner_path = LEGACY_RUNNER_PATH
        if environment_version_id is not None:
            runner_probe = subprocess.run(
                ["docker", "exec", container_name, "test", "-s", RUNNER_PATH],
                capture_output=True, **PROCESS_TEXT_KWARGS,
            )
            if runner_probe.returncode != 0:
                detail = (runner_probe.stderr or runner_probe.stdout or "runner missing").strip()
                raise RuntimeError(
                    f"环境镜像缺少可用 Kernel runner {RUNNER_PATH}: {detail}"
                )
            runner_path = RUNNER_PATH

        session = KernelSession(record_id, container_name, conn_info,
                                lesson_storage_dir=lesson_storage_dir,
                                environment_version_id=environment_version_id,
                                image_ref=image_ref or self.settings.kernel_image,
                                runner_path=runner_path, memory_mb=memory_mb,
                                cpus=cpus, resource_token=resource_token,
                                device=device, gpu=gpu,
                                kernel_generation=kernel_generation,
                                dataset_dir=dataset_dir,
                                dataset_digest=dataset_digest,
                                instance_id=self._instance_id())
        self._write_session_redis(record_id, session)
        self._sessions[record_id] = session
        return session

    def get_or_create_session(self, record_id: int,
                              lesson_storage_dir: str = "",
                              *,
                              image_ref: str | None = None,
                              environment_version_id: int | None = None,
                              memory_mb: int | None = None, cpus: float | None = None,
                              resource_factory=None, device: str = "cpu",
                              dataset_files=None) -> KernelSession:
        """获取或创建 Kernel session（计划 9.3 重建策略）。

        位置参数保持旧签名兼容：get_or_create_session(record_id, lesson_storage_dir)。

        同一 record 期望的环境与内存/Redis/Docker label 记录不一致时，
        销毁旧容器后按新 digest 重建；环境 profile 新增 v2 不主动重建任何旧 record
        （期望环境未变时仍复用）；900 秒空闲清理策略保持不变。
        """
        if resource_factory is not None:
            self._resource_factories[record_id] = resource_factory
        device = (device or "cpu").strip().lower()
        dataset_digest = self._dataset_manifest_digest(dataset_files) if dataset_files else ""
        def matches(session):
            return (session.matches_environment(image_ref, environment_version_id)
                and (memory_mb is None or session.memory_mb == memory_mb)
                and (cpus is None or session.cpus == cpus)
                and session.device == device
                and (not lesson_storage_dir or session.lesson_storage_dir == lesson_storage_dir)
                and (not dataset_digest or session.dataset_digest == dataset_digest))

        session = self._sessions.get(record_id)
        if session is not None and not self._session_instance_matches(session):
            logger.warning("Kernel session %d 属于其他部署实例，忽略本地记录", record_id)
            self._sessions.pop(record_id, None)
            session = None
        if session:
            if session.is_alive and matches(session):
                self._adopt_resources(session, resource_factory)
                return session
            logger.info("Kernel session %d 已停止或配置不匹配，销毁重建（期望 env=%s）",
                        record_id, environment_version_id)
            self.destroy(record_id)
            self._sessions.pop(record_id, None)

        effective_factory = resource_factory or self._resource_factories.get(record_id)
        session = self._read_session_redis(record_id)
        if session and not self._session_instance_matches(session):
            logger.warning("Kernel session %d Redis 记录属于其他部署实例，不接管", record_id)
            session = None
        if session:
            meta = None
            inspect_failed = False
            try:
                meta = sandbox.inspect_container(session.container_name, timeout=10)
            except sandbox.SandboxDockerError:
                inspect_failed = True
                logger.warning("Kernel %s 无法核实 Redis 会话容器状态", record_id,
                               exc_info=True)
            if inspect_failed:
                # Cannot prove ownership/state: never adopt or delete blindly.
                session = None
            elif meta is not None:
                problem = self._verify_session_container(session, meta)
                if problem is None:
                    if not meta.running:
                        logger.info("Kernel session %d 容器已停止，销毁重建", record_id)
                        self._sessions[record_id] = session
                        self.destroy(record_id)
                        self._sessions.pop(record_id, None)
                    elif not matches(session):
                        # Redis 记录的环境与期望不一致（含旧格式无环境字段）：销毁重建
                        logger.info("Kernel session %d Redis 记录环境不匹配，销毁重建", record_id)
                        self._sessions[record_id] = session
                        self.destroy(record_id)
                        self._sessions.pop(record_id, None)
                    elif not self._verify_recovered_lease(
                        record_id, session.resource_token, effective_factory
                    ):
                        logger.warning("Kernel session %d 资源租约无法核对，拒绝接管", record_id)
                        raise RuntimeError("Kernel 资源租约无法核对，拒绝接管")
                    else:
                        if session.instance_id != self._instance_id():
                            session.instance_id = self._instance_id()
                        self._sessions[record_id] = session
                        self._adopt_resources(session, resource_factory)
                        return session
                else:
                    # A foreign/unowned container occupies the recorded name:
                    # never adopt, stop or release its resources.
                    logger.warning(
                        "Kernel session %d Redis 记录容器归属校验失败（%s），不接管",
                        record_id, problem,
                    )
            else:
                logger.info("Kernel session %d 容器已不存在，清理过期会话", record_id)
                self._sessions[record_id] = session
                self.destroy(record_id)
                self._sessions.pop(record_id, None)

        # Redis 过期/API 重启后若已归属本实例的内核容器仍存活，先从 Docker 恢复
        try:
            self.recover_from_docker(record_id=record_id, resource_factory=effective_factory)
        except Exception:
            logger.warning("Kernel session %d Docker 恢复失败，继续创建", record_id,
                           exc_info=True)
        recovered = self._sessions.get(record_id)
        if recovered:
            if recovered.is_alive and matches(recovered):
                self._adopt_resources(recovered, effective_factory)
                return recovered
            logger.info("Kernel session %d Docker 恢复后配置不匹配，销毁重建", record_id)
            self.destroy(record_id)
            self._sessions.pop(record_id, None)

        return self.create_session(record_id, image_ref=image_ref,
                                   environment_version_id=environment_version_id,
                                   lesson_storage_dir=lesson_storage_dir, memory_mb=memory_mb,
                                   cpus=cpus, resource_factory=resource_factory,
                                   device=device, dataset_files=dataset_files,
                                   dataset_digest=dataset_digest)

    def execute(self, record_id: int, code: str, *, timeout_seconds: int | None = None,
                interrupt_event=None, observations=None, cell_id: str | None = None) -> dict:
        """通过 docker exec + trusted runner 在持久 ipykernel 中执行代码。

        timeout_seconds：本次执行的超时（模板版本/配置，10–1800s；分关运行配置
        最高 86400s）。runner 在容器内用同一 deadline 统一收口，manager 只多留
        一个收集宽限。observations：本次执行声明的结构化观察（由分关检查配置
        冻结进 KernelExecution.context），经 stdin 传给 runner 的 user_expressions。
        interrupt_event：worker 的取消信号（threading.Event），置位时中断当前执行。

        超时语义（规格）：先只中断当前执行、保留 kernel 与变量；只有探测确认内核
        无响应才销毁重建，且返回 state_lost=True + 明确文案。
        返回 outcome ∈ succeeded | timeout | cancelled | failed（代码异常或内核丢失）。
        """
        def cancelled_before_start():
            generation = self._current_generation(record_id)
            return {"outputs": [], "observations": [], "execution_time_ms": 0,
                    "outcome": "cancelled", "state_lost": False,
                    "timeout_seconds": int(timeout_seconds or KERNEL_HARD_TIMEOUT),
                    "kernel_generation": generation, "truncated": False,
                    "error_code": "CELL_CANCELLED", "error_message": "已中断本次执行",
                    "message": "已中断本次执行"}

        if interrupt_event is not None and interrupt_event.is_set():
            return cancelled_before_start()
        from app.services.lab_node import require_interactive_node
        require_interactive_node(self.settings)
        session = self._sessions.get(record_id)
        if not session or not session.is_alive:
            raise RuntimeError(f"Kernel session {record_id} 不可用")
        self._touch_resources(record_id, session)

        timeout = int(timeout_seconds or KERNEL_HARD_TIMEOUT)
        if timeout <= 0:
            raise RuntimeError("执行超时配置无效")
        observations = self._normalize_observations(observations)

        # Redis 互斥锁（fail closed）：nx + TTL 租约，运行期间由心跳线程续期
        lock_key = f"kernel:lock:{record_id}"
        lock_token = self._make_lock_token()
        try:
            r = self._get_redis()
            acquired = r.set(lock_key, lock_token, nx=True, ex=EXEC_LOCK_TTL)
            if not acquired:
                raise RuntimeError("Kernel 正忙，请等待当前代码执行完成")
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(f"Redis 不可用，无法获取执行锁: {e}") from e

        renew_stop = threading.Event()
        renew_thread = threading.Thread(
            target=self._renew_exec_lock, args=(r, lock_key, lock_token, renew_stop),
            kwargs={"ttl": EXEC_LOCK_TTL},
            daemon=True, name=f"kernel-exec-lock-{record_id}",
        )
        renew_thread.start()
        started = time.perf_counter()
        interrupted = False
        cancel_unconfirmed = False
        try:
            # Cancellation may arrive while acquiring the execution lock.
            if interrupt_event is not None and interrupt_event.is_set():
                return cancelled_before_start()
            self._touch_session_activity(session)
            # docker exec 运行 trusted runner，代码与观察声明通过 stdin JSON 传入
            runner_path = session.runner_path or (
                RUNNER_PATH if session.environment_version_id is not None
                else LEGACY_RUNNER_PATH
            )
            exec_cmd = [
                "docker", "exec", "-i", session.container_name,
                "python", runner_path,
            ]
            try:
                proc = subprocess.Popen(
                    exec_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, **PROCESS_TEXT_KWARGS,
                )
            except OSError as exc:
                raise RuntimeError(f"Kernel runner 启动失败: {exc}") from exc

            deadline = started + timeout + RUNNER_TIMEOUT_GRACE
            payload_document = {
                "code": code,
                "timeout_seconds": timeout,
                "observations": observations,
                "kernel_generation": session.kernel_generation,
            }
            if cell_id:
                payload_document["cell_id"] = cell_id
            payload = json.dumps(payload_document)
            stdout = stderr = None
            timed_out = False
            first_call = True
            while True:
                if interrupt_event is not None and interrupt_event.is_set() and not interrupted:
                    if first_call:
                        # The runner is still waiting for stdin. An interrupt
                        # sent before the payload cannot cancel future code.
                        proc.kill()
                        proc.communicate(timeout=5)
                        return cancelled_before_start()
                    interrupted = True
                    if not self._send_interrupt(session):
                        # 无法确认内核停止：不能静默当作取消成功，也不能一直等到
                        # 执行 deadline。结束本次收集并明确上报，资源由恢复流程确认。
                        cancel_unconfirmed = True
                        proc.kill()
                        stdout, stderr = self._collect_after_interrupt(proc)
                        break
                remaining = deadline - time.perf_counter()
                try:
                    # 轮询式等待：既能及时响应取消，也能在超时后先中断再判断。
                    # 代码只在首次 communicate(input=...) 写入 stdin —— 不能手动 close()
                    # 后再 communicate()（CPython 3.12 会 flush 已关闭的 stdin 抛 ValueError）。
                    if first_call:
                        stdout, stderr = proc.communicate(
                            input=payload, timeout=min(0.5, max(0.05, remaining)))
                    else:
                        stdout, stderr = proc.communicate(
                            timeout=min(0.5, max(0.05, remaining)))
                    break
                except subprocess.TimeoutExpired:
                    if time.perf_counter() >= deadline:
                        timed_out = True
                        self._send_interrupt(session)
                        stdout, stderr = self._collect_after_interrupt(proc)
                        break
                finally:
                    first_call = False
            elapsed_ms = int((time.perf_counter() - started) * 1000)

            parsed = self._parse_runner_result(stdout, stderr)
            if timed_out:
                if parsed["status"] == "timeout":
                    # runner reached its own unified deadline and reported it.
                    return self._runner_timeout_outcome(session, record_id, parsed, elapsed_ms, timeout)
                return self._timeout_outcome(session, record_id, stdout, stderr,
                                             elapsed_ms, timeout)
            if interrupted:
                # 取消：交回已产生的输出与耗时，是否落库由 worker 的终态判定决定
                message = (CANCEL_UNCONFIRMED_MESSAGE if cancel_unconfirmed
                           else "已中断本次执行")
                payload = self._cancelled_outcome(session, parsed, elapsed_ms, timeout,
                                                  message)
                if cancel_unconfirmed:
                    payload["error_code"] = "CANCEL_UNCONFIRMED"
                return payload
            if proc.returncode != 0:
                if parsed["status"] == "kernel_lost":
                    return self._kernel_lost_outcome(session, record_id, parsed, elapsed_ms,
                                                     timeout)
                detail = (parsed["error_message"] or (stderr or "").strip()
                          or (stdout or "").strip() or "unknown runner error")
                raise RuntimeError(f"Kernel runner 执行失败: {detail}")
            return self._runner_outcome(session, record_id, parsed, elapsed_ms, timeout)

        finally:
            renew_stop.set()
            renew_thread.join(timeout=5)
            # token-safe unlock
            try:
                r.eval(
                    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end",
                    1, lock_key, lock_token,
                )
            except Exception:
                logger.debug("锁释放失败或已过期 record_id=%d", record_id, exc_info=True)
            self._touch_session_activity(session, strict=False)

    @staticmethod
    def _normalize_observations(observations) -> list[dict]:
        """Validate the observation declarations frozen for this execution."""
        if observations in (None, []):
            return []
        kinds = {"numeric", "shape", "table", "array", "plot", "stdout"}
        if not isinstance(observations, (list, tuple)) or len(observations) > 64:
            raise RuntimeError("观察声明无效")
        normalized = []
        seen = set()
        for item in observations:
            if not isinstance(item, dict):
                raise RuntimeError("观察声明无效")
            identifier = item.get("id")
            kind = item.get("kind")
            variable = item.get("variable")
            if not isinstance(identifier, str) or not identifier or identifier in seen:
                raise RuntimeError("观察声明 id 无效或重复")
            if kind not in kinds:
                raise RuntimeError(f"不支持的观察类型: {kind}")
            if variable is not None and not isinstance(variable, str):
                raise RuntimeError("观察变量无效")
            seen.add(identifier)
            normalized.append({"id": identifier, "variable": variable, "kind": kind})
        return normalized

    def _current_generation(self, record_id: int) -> int:
        session = self._sessions.get(record_id)
        if session is not None:
            return int(session.kernel_generation or 0)
        return 0

    def _outcome_payload(self, session, parsed, elapsed_ms, timeout, *, outcome, state_lost,
                         message, error_code=None, error_message=None) -> dict:
        return {"outputs": parsed.get("outputs") or [],
                "observations": parsed.get("observations") or [],
                "execution_time_ms": elapsed_ms,
                "outcome": outcome, "state_lost": bool(state_lost),
                "timeout_seconds": timeout,
                "kernel_generation": (parsed.get("kernel_generation")
                                      if parsed.get("kernel_generation") is not None
                                      else session.kernel_generation),
                "truncated": bool(parsed.get("truncated")),
                "error_code": error_code,
                "error_message": error_message,
                "message": message}

    def _runner_timeout_outcome(self, session, record_id, parsed, elapsed_ms, timeout) -> dict:
        """runner 报告超时后仍要探测内核：能响应才保留变量，否则按状态丢失重建。"""
        if not self._probe_kernel(session):
            return self._rebuild_after_timeout(session, record_id, parsed, elapsed_ms,
                                               timeout)
        message = (parsed.get("error_message")
                   or TIMEOUT_PRESERVED_MESSAGE.format(seconds=timeout))
        return self._outcome_payload(session, parsed, elapsed_ms, timeout,
                                     outcome="timeout", state_lost=False, message=message,
                                     error_code="CELL_TIMEOUT", error_message=message)

    def _cancelled_outcome(self, session, parsed, elapsed_ms, timeout, message) -> dict:
        return self._outcome_payload(session, parsed, elapsed_ms, timeout,
                                     outcome="cancelled", state_lost=False,
                                     message=message, error_code="CELL_CANCELLED",
                                     error_message=message)

    def _runner_outcome(self, session, record_id, parsed, elapsed_ms, timeout) -> dict:
        """Map the runner terminal status onto the manager outcome vocabulary."""
        status = parsed.get("status")
        if status in (None, "succeeded"):
            message = parsed.get("error_message")
            return self._outcome_payload(session, parsed, elapsed_ms, timeout,
                                         outcome="succeeded", state_lost=False,
                                         message=message,
                                         error_code=parsed.get("error_code"),
                                         error_message=message)
        if status == "timeout":
            return self._runner_timeout_outcome(session, record_id, parsed, elapsed_ms, timeout)
        if status == "cancelled":
            return self._cancelled_outcome(session, parsed, elapsed_ms, timeout,
                                           parsed.get("error_message") or "已中断本次执行")
        if status == "kernel_lost":
            return self._kernel_lost_outcome(session, record_id, parsed, elapsed_ms, timeout)
        message = parsed.get("error_message") or parsed.get("error_code")
        return self._outcome_payload(session, parsed, elapsed_ms, timeout,
                                     outcome="failed", state_lost=False, message=message,
                                     error_code=parsed.get("error_code") or "CELL_ERROR",
                                     error_message=message)

    def _kernel_lost_outcome(self, session, record_id, parsed, elapsed_ms, timeout) -> dict:
        """Kernel died or stopped answering: rebuild it and report state loss."""
        rebuild_error = None
        generation = session.kernel_generation
        old_storage = session.lesson_storage_dir
        try:
            self.destroy(record_id)
            rebuilt = self.create_session(
                record_id, old_storage, image_ref=session.image_ref,
                environment_version_id=session.environment_version_id,
                memory_mb=session.memory_mb, cpus=session.cpus,
                device=session.device, dataset_dir=session.dataset_dir,
                dataset_digest=session.dataset_digest)
            generation = rebuilt.kernel_generation
        except Exception as exc:  # noqa: BLE001 - 重建失败也要给出明确状态丢失结论
            rebuild_error = exc
            logger.warning("Kernel %d 丢失后重建失败: %s", record_id, exc, exc_info=True)
        message = STATE_LOST_MESSAGE if rebuild_error is None else (
            f"{STATE_LOST_MESSAGE}（重建失败：{rebuild_error}）")
        payload = self._outcome_payload(session, parsed, elapsed_ms, timeout,
                                        outcome="failed", state_lost=True, message=message,
                                        error_code="KERNEL_LOST", error_message=message)
        payload["kernel_generation"] = generation
        return payload

    @staticmethod
    def _renew_exec_lock(r, lock_key, lock_token, stop_event, *, ttl=EXEC_LOCK_TTL,
                         interval=None):
        """执行锁心跳：只有仍持有该 token 时才续期（CAS），避免续到别人的锁。"""
        wait = interval if interval is not None else max(0.05, ttl / 3)
        script = ("if redis.call('get', KEYS[1]) == ARGV[1] "
                  "then return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end")
        while not stop_event.wait(wait):
            try:
                if not r.eval(script, 1, lock_key, lock_token, ttl):
                    return
            except Exception:
                # Redis 抖动：下个周期再试。锁 TTL 仍在，不会放行第二个执行者。
                logger.debug("执行锁续期失败 %s", lock_key, exc_info=True)

    @staticmethod
    def _send_interrupt(session) -> bool:
        """只中断容器内当前执行（SIGINT 给 ipykernel），不动容器、不丢变量。

        ``docker exec`` 直接执行二进制、不经过 shell，内核镜像通常没有独立的
        ``kill`` 可执行文件（返回 127）。因此优先使用镜像内 ``sh`` 的 builtin
        kill，再回退到镜像内 python 的 ``os.kill``，并校验返回码：中断失败不能
        被静默当成成功（规格 §5.6/A17）。返回是否确认已发出中断。
        """
        container_name = session.container_name
        commands = (
            ["docker", "exec", container_name, "sh", "-c", "kill -INT 1"],
            ["docker", "exec", container_name, "python", "-c",
             "import os, signal; os.kill(1, signal.SIGINT)"],
        )
        failures = []
        for command in commands:
            label = " ".join(command[3:])
            try:
                result = subprocess.run(command, capture_output=True, **PROCESS_TEXT_KWARGS, timeout=10)
            except (OSError, subprocess.TimeoutExpired) as exc:
                failures.append(f"{label}: {exc}")
                continue
            if result.returncode == 0:
                return True
            detail = str(result.stderr or result.stdout or "").strip()
            failures.append(f"{label}: rc={result.returncode} {detail}".strip())
        logger.warning("中断 kernel 当前执行失败 record=%s: %s",
                       session.record_id, "; ".join(failures))
        return False

    @classmethod
    def _collect_after_interrupt(cls, proc, *, grace=KERNEL_INTERRUPT_GRACE):
        """中断后等 runner 收尾以取回部分输出；超宽限期则杀掉 runner 进程。"""
        try:
            return proc.communicate(timeout=grace)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                return proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                return None, None

    TERMINAL_RUNNER_STATUSES = frozenset(
        {"succeeded", "error", "timeout", "cancelled", "kernel_lost"})

    @classmethod
    def _parse_runner_result(cls, stdout, stderr) -> dict:
        """Parse the trusted runner's stdout; support the legacy outputs-only format."""
        parsed = {
            "status": None, "outputs": [], "observations": [],
            "execution_time_ms": None, "kernel_generation": None,
            "truncated": False, "error_code": None, "error_message": None,
        }
        text = (stdout or "").strip()
        data = None
        if text:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                parsed["outputs"].append(
                    {"msg_type": "stream", "content": {"name": "stdout", "text": text}})
        if isinstance(data, dict):
            if data.get("error"):
                parsed["outputs"].append(
                    {"msg_type": "error", "content": {"text": str(data["error"])}})
            outputs = data.get("outputs")
            if isinstance(outputs, list):
                parsed["outputs"].extend(item for item in outputs if isinstance(item, dict))
            status = data.get("status")
            if status in cls.TERMINAL_RUNNER_STATUSES:
                parsed["status"] = status
            observations = data.get("observations")
            if isinstance(observations, list):
                parsed["observations"] = [
                    item for item in observations if isinstance(item, dict)][:64]
            for key in ("execution_time_ms", "kernel_generation"):
                value = data.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    parsed[key] = value
            parsed["truncated"] = bool(data.get("truncated"))
            if isinstance(data.get("error_code"), str):
                parsed["error_code"] = data["error_code"]
            if isinstance(data.get("error_message"), str):
                parsed["error_message"] = data["error_message"]
        elif text and data is not None:
            parsed["outputs"].append(
                {"msg_type": "stream", "content": {"name": "stdout", "text": text}})
        elif stderr and not parsed["outputs"]:
            parsed["outputs"].append(
                {"msg_type": "stream", "content": {"name": "stderr", "text": stderr}})
        return parsed

    @classmethod
    def _parse_runner_output(cls, stdout, stderr) -> list[dict]:
        """Backward-compatible helper returning only the collected outputs."""
        return cls._parse_runner_result(stdout, stderr)["outputs"]

    def _probe_kernel(self, session, *, timeout=KERNEL_PROBE_TIMEOUT) -> bool:
        """内核是否还能响应：跑一次最小 runner（等 ipykernel idle），失败即无响应。"""
        runner_path = session.runner_path or (
            RUNNER_PATH if session.environment_version_id is not None
            else LEGACY_RUNNER_PATH
        )
        try:
            probe = subprocess.run(
                ["docker", "exec", "-i", session.container_name, "python", runner_path],
                input=json.dumps({"code": "pass"}),
                capture_output=True, **PROCESS_TEXT_KWARGS, timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return probe.returncode == 0

    def _timeout_outcome(self, session, record_id, stdout, stderr, elapsed_ms, timeout) -> dict:
        """超时结果：能恢复 → 保留变量；不能恢复 → 销毁重建并明确提示状态丢失。"""
        parsed = self._parse_runner_result(stdout, stderr)
        if self._probe_kernel(session):
            message = TIMEOUT_PRESERVED_MESSAGE.format(seconds=timeout)
            return self._outcome_payload(session, parsed, elapsed_ms, timeout,
                                         outcome="timeout", state_lost=False,
                                         message=message, error_code="CELL_TIMEOUT",
                                         error_message=message)
        return self._rebuild_after_timeout(session, record_id, parsed, elapsed_ms, timeout)

    def _rebuild_after_timeout(self, session, record_id, parsed, elapsed_ms, timeout) -> dict:
        """超时且内核无响应：销毁重建（内存状态确实丢失）。"""
        rebuild_error = None
        old_storage = session.lesson_storage_dir
        try:
            self.destroy(record_id)
            self.create_session(record_id, old_storage, image_ref=session.image_ref,
                                environment_version_id=session.environment_version_id,
                                memory_mb=session.memory_mb, cpus=session.cpus,
                                device=session.device, dataset_dir=session.dataset_dir,
                                dataset_digest=session.dataset_digest)
        except Exception as exc:  # noqa: BLE001 - 重建失败也要给出明确状态丢失结论
            rebuild_error = exc
            logger.warning("Kernel %d 超时后重建失败: %s", record_id, exc, exc_info=True)
        message = STATE_LOST_MESSAGE if rebuild_error is None else (
            f"{STATE_LOST_MESSAGE}（重建失败：{rebuild_error}）"
        )
        return self._outcome_payload(session, parsed, elapsed_ms, timeout,
                                     outcome="failed", state_lost=True, message=message,
                                     error_code="CELL_TIMEOUT", error_message=message)

    def interrupt(self, record_id: int, *, resource_factory=None):
        session = self._sessions.get(record_id)
        if session is not None and not self._session_instance_matches(session):
            logger.warning("Kernel %s 本地会话属于其他部署实例，忽略中断请求", record_id)
            session = None
        if session is None:
            session = self._read_session_redis(record_id)
            if session is not None and not self._session_instance_matches(session):
                logger.warning("Kernel %s Redis 会话属于其他部署实例，拒绝中断", record_id)
                return
            if session is not None:
                try:
                    meta = sandbox.inspect_container(session.container_name, timeout=10)
                except sandbox.SandboxDockerError:
                    logger.warning("Kernel %s 无法核实会话容器归属，拒绝中断", record_id,
                                   exc_info=True)
                    return
                if meta is None or not meta.running:
                    return
                problem = self._verify_session_container(session, meta)
                if problem is not None:
                    logger.warning("Kernel %s 会话容器归属校验失败（%s），拒绝中断",
                                   record_id, problem)
                    return
                if not self._verify_recovered_lease(
                    record_id, session.resource_token, resource_factory
                ):
                    logger.warning("Kernel %s 资源租约无法核对，拒绝中断", record_id)
                    return
                if session.instance_id != self._instance_id():
                    session.instance_id = self._instance_id()
        if session and session.is_alive:
            self._adopt_resources(session, resource_factory)
            self._sessions[record_id] = session
            self._touch_resources(record_id, session)
            self._send_interrupt(session)
            self._touch_session_activity(session, strict=False)

    @staticmethod
    def _inspect_container_started_at(container_name: str) -> float | None:
        """Return container StartedAt epoch seconds, or None if unavailable."""
        from datetime import datetime, timezone
        try:
            result = subprocess.run(
                ["docker", "inspect", "-f", "{{.State.StartedAt}}", container_name],
                capture_output=True, **PROCESS_TEXT_KWARGS, timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        raw = (result.stdout or "").strip()
        if not raw or raw.startswith("0001-01-01"):
            return None
        try:
            # Docker prints RFC3339Nano like 2026-12-21T10:00:00.123456789Z
            cleaned = raw.rstrip("Z")
            if "." in cleaned:
                head, frac = cleaned.split(".", 1)
                frac = frac[:6].ljust(6, "0")
                cleaned = f"{head}.{frac}"
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None

    def _latest_db_activity_at(self, record_id: int, db=None, *, factory=None) -> float | None:
        """Return latest KernelExecution activity epoch seconds from DB, if available."""
        from datetime import timezone
        from sqlalchemy import func, select
        if record_id < 0:
            return None
        owner = db
        close_owner = False
        eff_factory = factory or self._resource_factories.get(record_id)
        try:
            if owner is None:
                if eff_factory is None:
                    return None
                owner = eff_factory()
                close_owner = True
            from app.models.kernel_exec import KernelExecution
            latest = owner.scalar(
                select(
                    func.max(
                        func.coalesce(
                            KernelExecution.finished_at,
                            KernelExecution.started_at,
                            KernelExecution.created_at,
                        )
                    )
                ).where(KernelExecution.record_id == record_id)
            )
            if latest is None:
                return None
            if latest.tzinfo is None:
                latest = latest.replace(tzinfo=timezone.utc)
            return latest.timestamp()
        except Exception:
            logger.warning("读取 kernel %s 数据库最近活动时间失败", record_id, exc_info=True)
            return None
        finally:
            if close_owner and owner is not None:
                owner.close()

    def _reclaim_dead_kernel_lease(self, record_id: int, factory) -> None:
        """Reclaim an orphaned DB lease for this record only after Docker confirms no owned/running container."""
        from app.models.lab import LabResourceLease
        from app.services.lab_resources import reclaim_stale_lease, resource_key
        key = resource_key(f"kernel:{record_id}", self.settings)
        try:
            with factory() as db:
                existing = db.get(LabResourceLease, key)
                if existing is None or existing.kind != "kernel":
                    return
                expected_token = existing.token
            try:
                containers = self._record_kernel_containers(record_id, all_states=True)
            except sandbox.SandboxDockerError:
                logger.warning("无法核实 kernel %s 容器状态，保留租约", record_id, exc_info=True)
                return
            owned: list[sandbox.ContainerRecord] = []
            expected_names = {
                self._make_container_name(record_id),
                self._legacy_container_name(record_id),
            }
            for meta in containers:
                problem = self._kernel_ownership_problem(meta, record_id)
                if problem is None:
                    owned.append(meta)
                    continue
                label_token = meta.labels.get(sandbox.LABEL_RESOURCE_TOKEN) or None
                if (meta.name in expected_names or label_token == expected_token
                        or meta.instance_id == self._instance_id()):
                    logger.warning(
                        "Kernel %s 存在其他实例或归属不明的关联容器 %s，不回收租约: %s",
                        record_id, meta.name, problem,
                    )
                    return
                # Scoped containers belonging to another deployment instance
                # are outside this instance's namespace and must not block it.
            if any(meta.running for meta in owned):
                return
            if self._has_in_flight_execution(record_id):
                return
            for meta in owned:
                try:
                    self._remove_verified_container(meta)
                except RuntimeError:
                    logger.warning("无法清理已停止的旧 kernel 容器 record=%s", record_id,
                                   exc_info=True)
                    return
            with factory() as db:
                if reclaim_stale_lease(db, key=f"kernel:{record_id}", expected_token=expected_token,
                                       settings=self.settings):
                    db.commit()
                    logger.info("已回收容器不存在的过期 kernel 租约 record=%s", record_id)
        except Exception:
            logger.warning("回收孤儿 kernel 租约失败 record=%s", record_id, exc_info=True)

    @staticmethod
    def _inspect_container_running(container_name: str) -> bool | None:
        """Return running state; None means Docker could not establish the state."""
        try:
            meta = sandbox.inspect_container(container_name, timeout=10)
        except sandbox.SandboxDockerError:
            return None
        if meta is None:
            return False
        return bool(meta.running)

    def _recoverable_device(self, record_id: int, device: str, gpu: str | None) -> bool:
        """A container may only be adopted when its device claim is still provable."""
        if device not in SUPPORTED_DEVICES:
            logger.warning("Kernel %s 的设备标签非法，不接管", record_id)
            return False
        if device == "gpu":
            if not gpu:
                logger.warning("Kernel %s 的 GPU 设备标签缺失，不接管", record_id)
                return False
            if not self.settings.lab_gpu_enabled:
                logger.warning("Kernel %s 使用 GPU 但当前节点未启用 GPU，不接管", record_id)
                return False
            configured = {item.strip() for item in (self.settings.lab_gpu_devices or "").split(",")
                          if item.strip()}
            if configured and gpu not in configured:
                logger.warning("Kernel %s 的 GPU 设备 %s 不在节点配置中，不接管", record_id, gpu)
                return False
        return True

    def _verify_recovered_lease(self, record_id: int, token: str | None, factory) -> bool:
        """Check the persisted LabResourceLease matches the container's lease token."""
        if factory is None:
            return True
        if not token:
            logger.warning("Kernel %s 缺少资源租约 token，不接管", record_id)
            return False
        try:
            from app.models.lab import LabResourceLease
            from app.services.lab_resources import resource_key
            key = resource_key(f"kernel:{record_id}", self.settings)
            with factory() as db:
                lease = db.get(LabResourceLease, key)
                if lease is None or lease.token != token or lease.kind != "kernel":
                    return False
            return True
        except Exception:  # noqa: BLE001 - 无法核对租约即 fail closed
            logger.warning("Kernel %s 资源租约核对失败", record_id, exc_info=True)
            return False

    def _restore_resource_token(self, record_id: int, factory) -> None:
        """Load an existing reservation token so confirmed container cleanup can release it."""
        if factory is None or record_id in self._resource_tokens:
            return
        try:
            from app.models.lab import LabResourceLease
            from app.services.lab_resources import resource_key
            key = resource_key(f"kernel:{record_id}", self.settings)
            with factory() as db:
                lease = db.get(LabResourceLease, key)
                if lease is not None:
                    self._resource_tokens[record_id] = lease.token
        except Exception:
            logger.warning("读取 kernel record=%s 的资源租约失败", record_id, exc_info=True)

    def stop_execution_after_worker_loss(self, record_id: int, *, resource_factory=None) -> tuple[bool, bool]:
        """Interrupt a lost worker's code and confirm the kernel is idle or stopped.

        The existing kernel is retained when it answers a probe after SIGINT. A
        hung kernel is destroyed; the caller may then mark the record state lost.
        """
        if resource_factory is not None:
            self._resource_factories[record_id] = resource_factory
        self._restore_resource_token(record_id, resource_factory)

        session = self._sessions.get(record_id)
        if session is not None and not self._session_instance_matches(session):
            logger.warning("Kernel %s 本地会话属于其他部署实例，忽略", record_id)
            session = None
        if session is not None:
            # A session owned by this process was created/adopted after strict
            # ownership checks; keep its liveness probe lightweight.
            running = self._inspect_container_running(session.container_name)
            if running is None:
                return False, False
            if running:
                if resource_factory is not None and not self._verify_recovered_lease(
                    record_id, session.resource_token, resource_factory
                ):
                    logger.warning("Kernel %s 资源租约无法核对，拒绝停止", record_id)
                    return False, False
                self._send_interrupt(session)
                if self._probe_kernel(session):
                    session.last_active_at = time.time()
                    self._touch_session_activity(session, strict=False)
                    return True, False
                try:
                    self.destroy(record_id)
                    return True, True
                except RuntimeError:
                    logger.warning("无响应 kernel record=%s 未能确认销毁", record_id,
                                   exc_info=True)
                    return False, False
        candidate_session = session
        if candidate_session is None:
            stored = self._read_session_redis(record_id)
            if stored is not None and not self._session_instance_matches(stored):
                logger.warning("Kernel %s Redis 会话属于其他部署实例，忽略", record_id)
                stored = None
            candidate_session = stored
        try:
            containers = self._record_kernel_containers(record_id, all_states=True)
        except sandbox.SandboxDockerError:
            logger.warning("无法核实 kernel %s 容器状态", record_id, exc_info=True)
            return False, False
        if (candidate_session is not None and candidate_session.container_name
                and candidate_session.container_name not in {m.name for m in containers}):
            try:
                extra = sandbox.inspect_container(candidate_session.container_name, timeout=10)
            except sandbox.SandboxDockerError:
                logger.warning("无法核实 kernel %s 会话容器状态", record_id, exc_info=True)
                return False, False
            if extra is not None:
                containers.append(extra)
        expected_names = {
            self._make_container_name(record_id),
            self._legacy_container_name(record_id),
        }
        owned: list[sandbox.ContainerRecord] = []
        conflicts: list[tuple[sandbox.ContainerRecord, str]] = []
        for meta in containers:
            problem = self._kernel_ownership_problem(meta, record_id)
            if problem is None:
                owned.append(meta)
                continue
            if (meta.name in expected_names
                    or (candidate_session is not None
                        and meta.name == candidate_session.container_name)
                    or meta.instance_id == self._instance_id()):
                conflicts.append((meta, problem))
        if conflicts:
            for meta, problem in conflicts:
                logger.warning(
                    "Kernel %s 存在其他实例或归属不明的关联容器 %s，拒绝停止: %s",
                    record_id, meta.name, problem,
                )
            return False, False
        if not owned:
            try:
                self.destroy(record_id)
                return True, True
            except RuntimeError:
                logger.warning("确认停止 kernel record=%s 失败", record_id, exc_info=True)
                return False, False
        running_owned = [meta for meta in owned if meta.running]
        if not running_owned:
            try:
                self.destroy(record_id)
                return True, True
            except RuntimeError:
                logger.warning("确认停止 kernel record=%s 失败", record_id, exc_info=True)
                return False, False
        running_names = {meta.name for meta in running_owned}
        if candidate_session is None or candidate_session.container_name not in running_names:
            try:
                self.recover_from_docker(record_id=record_id, resource_factory=resource_factory)
            except Exception:
                logger.warning("Docker 恢复 kernel record=%s 失败", record_id, exc_info=True)
            candidate_session = self._sessions.get(record_id)
            if candidate_session is None or candidate_session.container_name not in running_names:
                return False, False
        meta = next(item for item in running_owned
                    if item.name == candidate_session.container_name)
        problem = self._verify_session_container(candidate_session, meta)
        if problem is not None:
            logger.warning("Kernel %s 会话容器校验失败（%s），拒绝停止", record_id, problem)
            return False, False
        if not self._verify_recovered_lease(
            record_id, candidate_session.resource_token, resource_factory
        ):
            logger.warning("Kernel %s 资源租约无法核对，拒绝停止", record_id)
            return False, False
        if candidate_session.instance_id != self._instance_id():
            candidate_session.instance_id = self._instance_id()
        self._sessions[record_id] = candidate_session
        self._send_interrupt(candidate_session)
        if self._probe_kernel(candidate_session):
            candidate_session.last_active_at = time.time()
            self._touch_session_activity(candidate_session, strict=False)
            return True, False
        try:
            self.destroy(record_id)
            return True, True
        except RuntimeError:
            logger.warning("无响应 kernel record=%s 未能确认销毁", record_id, exc_info=True)
            return False, False

    def restart(self, record_id: int,
                lesson_storage_dir: str = "",
                *,
                image_ref: str | None = None,
                environment_version_id: int | None = None,
                memory_mb: int | None = None, cpus: float | None = None,
                resource_factory=None, device: str | None = None,
                dataset_files=None) -> KernelSession:
        if resource_factory is not None:
            self._resource_factories[record_id] = resource_factory
        existing = self._sessions.get(record_id) or self._read_session_redis(record_id)
        if existing:
            self._sessions[record_id] = existing
        if not lesson_storage_dir:
            existing = self._sessions.get(record_id)
            if existing:
                lesson_storage_dir = existing.lesson_storage_dir
        # 未显式传入环境时沿用现有 session 的环境身份（重建不丢环境）
        if image_ref is None or environment_version_id is None:
            existing = self._sessions.get(record_id)
            if existing:
                if image_ref is None:
                    image_ref = existing.image_ref
                if environment_version_id is None:
                    environment_version_id = existing.environment_version_id
            else:
                existing = self._read_session_redis(record_id)
        # 设备/数据集：调用方未传入时沿用现有 session，避免重启把 GPU 内核
        # 或只读 /course 数据集挂载悄悄降级。
        if device is None:
            device = existing.device if existing else "cpu"
        dataset_dir = existing.dataset_dir if existing and not dataset_files else ""
        dataset_digest = existing.dataset_digest if existing and not dataset_files else ""
        self.destroy(record_id)
        return self.create_session(record_id, lesson_storage_dir,
                                   image_ref=image_ref,
                                   environment_version_id=environment_version_id,
                                   memory_mb=memory_mb if memory_mb is not None else existing.memory_mb if existing else None,
                                   cpus=cpus if cpus is not None else existing.cpus if existing else None,
                                   resource_factory=resource_factory,
                                   device=device, dataset_files=dataset_files,
                                   dataset_dir=dataset_dir,
                                   dataset_digest=dataset_digest)

    def destroy(self, record_id: int, *, resource_factory=None):
        if resource_factory is not None:
            # After an API restart, Studio can invalidate a preview before
            # this process has adopted its session or lease.
            self._resource_factories[record_id] = resource_factory
            self._restore_resource_token(record_id, resource_factory)
        factory = resource_factory or self._resource_factories.get(record_id)
        self._stop_lease_keeper(record_id)
        session = self._sessions.get(record_id) or self._read_session_redis(record_id)
        session_foreign = False
        if session is not None and not self._session_instance_matches(session):
            logger.warning("Kernel %s 会话属于其他部署实例，忽略其容器与租约", record_id)
            session = None
            session_foreign = True
        session_token = session.resource_token if session is not None else None
        candidate_token = session_token or self._resource_tokens.get(record_id)
        try:
            containers = self._record_kernel_containers(record_id, all_states=True)
        except sandbox.SandboxDockerError as exc:
            raise RuntimeError("无法确认实验容器状态，计算资源暂不释放") from exc
        if session is not None and session.container_name:
            listed_names = {meta.name for meta in containers}
            if session.container_name not in listed_names:
                try:
                    extra = sandbox.inspect_container(session.container_name, timeout=10)
                except sandbox.SandboxDockerError as exc:
                    raise RuntimeError("无法确认实验容器已停止，计算资源暂不释放") from exc
                if extra is not None:
                    containers.append(extra)
        owned: list[sandbox.ContainerRecord] = []
        conflicts: list[tuple[sandbox.ContainerRecord, str]] = []
        session_conflict = False
        expected_names = {
            self._make_container_name(record_id),
            self._legacy_container_name(record_id),
        }
        for meta in containers:
            expected_generation = (
                session.kernel_generation
                if session is not None and meta.name == session.container_name
                and session.kernel_generation > 0 else None
            )
            problem = self._kernel_ownership_problem(
                meta, record_id, expected_generation=expected_generation
            )
            if problem is None:
                owned.append(meta)
                continue
            is_session_container = (
                session is not None and meta.name == session.container_name
            )
            if is_session_container:
                session_conflict = True
            label_token = meta.labels.get(sandbox.LABEL_RESOURCE_TOKEN) or None
            # Containers in another instance's scoped namespace are unrelated;
            # only shared legacy names, the recorded session name, or a
            # container claiming the lease token we would release conflict with
            # this instance's ownership domain.
            if (is_session_container or meta.name in expected_names
                    or meta.instance_id == self._instance_id()
                    or (candidate_token is not None and label_token == candidate_token)):
                conflicts.append((meta, problem))
        if session_conflict:
            for meta, problem in conflicts:
                if session is not None and meta.name == session.container_name:
                    logger.warning(
                        "Kernel %s 会话容器 %s 归属/代次校验失败（%s），拒绝删除或释放租约",
                        record_id, meta.name, problem,
                    )
            return
        for meta in owned:
            self._remove_verified_container(meta)
        for meta, problem in conflicts:
            logger.warning(
                "Kernel %s 发现其他实例或归属不明的同名容器 %s，保留不动: %s",
                record_id, meta.name, problem,
            )
        token = candidate_token
        release_allowed = not session_foreign
        if conflicts and session_token is None:
            # A restored lease token cannot be attributed to this instance
            # while a conflicting resource exists for the same record.
            release_allowed = False
            logger.warning("Kernel %s 存在归属冲突，保留数据库资源租约", record_id)
        if factory is not None and token and release_allowed:
            from app.services.lab_resources import release_resources
            with factory() as db:
                release_resources(db, f"kernel:{record_id}", token)
                db.commit()
        if session_foreign:
            return
        self._sessions.pop(record_id, None)
        self._resource_tokens.pop(record_id, None)
        self._clear_redis_keys(record_id)

    def _clear_redis_keys(self, record_id: int) -> None:
        try:
            r = self._get_redis()
            r.delete(f"kernel:session:{record_id}")
            r.delete(f"kernel:init:{record_id}")
            r.delete(self._activity_key(record_id))
        except Exception:
            logger.warning("Redis 删除 kernel 记录 %d 失败", record_id, exc_info=True)

    def _reap_orphan_db_leases(self, db, *, resource_factory=None) -> list[int]:
        """Reconcile DB kernel leases not tracked in self._sessions.

        Docker is inspected first; only containers proven to belong to this
        instance/record are adopted, stopped or used to justify reclaiming a
        lease.  Foreign or unowned resources for the same record are left
        untouched.
        """
        from sqlalchemy import func, select
        from app.services.lab_resources import (
            list_kernel_leases,
            parse_kernel_lease_record_id,
            reclaim_stale_lease,
        )
        recovered_rids: list[int] = []
        try:
            leases = list_kernel_leases(db, self.settings)
        except Exception:
            logger.warning("扫描 DB kernel 租约失败", exc_info=True)
            return recovered_rids
        if not leases:
            return recovered_rids
        db_now = db.scalar(select(func.now()))
        for lease in leases:
            rid = parse_kernel_lease_record_id(lease.key)
            if rid is None or rid in self._sessions:
                continue
            try:
                containers = self._record_kernel_containers(rid, all_states=True)
            except sandbox.SandboxDockerError:
                logger.warning("无法核实 kernel %s 容器状态，保留租约", rid, exc_info=True)
                continue
            expected_names = {
                self._make_container_name(rid),
                self._legacy_container_name(rid),
            }
            owned: list[sandbox.ContainerRecord] = []
            conflicts: list[tuple[sandbox.ContainerRecord, str]] = []
            for meta in containers:
                problem = self._kernel_ownership_problem(meta, rid)
                if problem is None:
                    owned.append(meta)
                    continue
                label_token = meta.labels.get(sandbox.LABEL_RESOURCE_TOKEN) or None
                if (meta.name in expected_names or label_token == lease.token
                        or meta.instance_id == self._instance_id()):
                    conflicts.append((meta, problem))
            if conflicts:
                for meta, problem in conflicts:
                    logger.warning(
                        "Kernel %s 存在其他实例或归属不明的关联容器 %s，保留租约: %s",
                        rid, meta.name, problem,
                    )
                continue
            running_owned = [meta for meta in owned if meta.running]
            if running_owned:
                self.recover_from_docker(record_id=rid, resource_factory=resource_factory)
                if rid in self._sessions:
                    recovered_rids.append(rid)
                    continue
                if not (lease.expires_at is not None and db_now is not None
                        and lease.expires_at < db_now):
                    continue
                if self._has_in_flight_execution(rid, db):
                    continue
            else:
                if self._has_in_flight_execution(rid, db):
                    continue
            removed_ok = True
            for meta in owned:
                try:
                    self._remove_verified_container(meta)
                except RuntimeError:
                    removed_ok = False
                    logger.warning("无法停止孤立 kernel 容器 %s record=%s", meta.name, rid,
                                   exc_info=True)
                    break
            if not removed_ok:
                continue
            if reclaim_stale_lease(db, key=f"kernel:{rid}", expected_token=lease.token,
                                   settings=self.settings):
                db.commit()
                self._clear_redis_keys(rid)
                if running_owned:
                    logger.info("已清理不可恢复的过期 kernel 容器及租约 record=%s", rid)
                else:
                    logger.info("已清理容器已停止的孤儿 kernel 租约 record=%s", rid)
        return recovered_rids

    def cleanup_idle(self, max_idle_seconds: int = 900, *, db=None,
                     resource_factory=None, scan_orphans: bool = False):
        """回收空闲 kernel session，并核对孤儿 Docker 容器与 DB 资源租约。

        正在执行（queued/running）的内核不算空闲：回收会丢掉学生内存状态，
        因此先查 kernel_executions 是否有在途执行；查不到就 fail-closed 保留。
        """
        if scan_orphans:
            try:
                self.recover_from_docker(resource_factory=resource_factory)
            except Exception:
                logger.warning("空闲清理前恢复 Docker kernel 失败", exc_info=True)

        owner_db = db
        close_owner = False
        if owner_db is None and resource_factory is not None:
            try:
                owner_db = resource_factory()
                close_owner = True
            except Exception:
                logger.warning("打开资源库会话失败，跳过孤儿租约扫描", exc_info=True)
                owner_db = None
        try:
            if owner_db is not None:
                self._reap_orphan_db_leases(owner_db, resource_factory=resource_factory)

            now = time.time()
            for rid, session in list(self._sessions.items()):
                if resource_factory is not None and rid not in self._resource_factories:
                    self._resource_factories[rid] = resource_factory
                try:
                    shared_activity = self._shared_activity_at(rid)
                except Exception:
                    logger.warning("读取 kernel %s 活动时间失败，跳过回收", rid, exc_info=True)
                    continue
                if shared_activity is None:
                    # Redis 正常可达但活动键与会话键均已过期/被清空：按本地与 DB 最近执行时间兜底，
                    # 避免 TTL 过期后内核永久泄漏。
                    db_activity = self._latest_db_activity_at(rid, owner_db, factory=resource_factory)
                    effective_activity = max(float(session.last_active_at or 0.0), float(db_activity or 0.0))
                    session.last_active_at = effective_activity
                else:
                    session.last_active_at = max(session.last_active_at, shared_activity)
                idle_limit = self._idle_seconds_for_record(rid, max_idle_seconds, owner_db)
                if idle_limit is None:
                    logger.warning("kernel %s 缺少可信空闲配置，跳过回收", rid)
                    continue
                if now - session.last_active_at <= idle_limit:
                    continue
                if self._has_in_flight_execution(rid, owner_db):
                    logger.info("内核 %s 有在途执行，跳过空闲回收", rid)
                    continue
                try:
                    self.destroy(rid)
                except RuntimeError:
                    logger.warning("空闲内核 %s 暂时无法停止，保留其资源租约", rid, exc_info=True)
        finally:
            if close_owner and owner_db is not None:
                owner_db.close()

    def _idle_seconds_for_record(self, record_id: int, fallback: int, db=None) -> int | None:
        # 教师草稿预览使用负 session ID，沿用全局空闲策略。
        if record_id < 0:
            return fallback
        factory = self._resource_factories.get(record_id)
        owner = db
        close_owner = False
        try:
            if owner is None:
                if factory is None:
                    return None
                owner = factory()
                close_owner = True
            from app.models import ExperimentRecord, NotebookTemplateVersion
            record = owner.get(ExperimentRecord, record_id)
            if record is None:
                return None
            version = owner.get(NotebookTemplateVersion, record.template_version_id)
            if version is None:
                return None
            idle_seconds = int(version.kernel_idle_seconds)
            if not 300 <= idle_seconds <= 7200:
                return None
            return idle_seconds
        except Exception:
            logger.warning("读取 kernel %s 发布空闲配置失败", record_id, exc_info=True)
            return None
        finally:
            if close_owner and owner is not None:
                owner.close()

    def _has_in_flight_execution(self, record_id: int, db=None) -> bool:
        from app.services.kernel_queue import has_in_flight_execution
        if db is not None:
            try:
                return has_in_flight_execution(db, record_id)
            except Exception:
                logger.warning("在途执行检查失败 record=%s，保留内核", record_id, exc_info=True)
                return True
        factory = self._resource_factories.get(record_id)
        if factory is None:
            # 未绑定数据库的存量调用点（教师预览/单元测试）：保持原有回收语义
            return False
        try:
            with factory() as own:
                return has_in_flight_execution(own, record_id)
        except Exception:
            logger.warning("在途执行检查失败 record=%s，保留内核", record_id, exc_info=True)
            return True

    def recover_from_docker(self, *, record_id: int | None = None, resource_factory=None):
        """从 Docker label 恢复本部署实例的内核容器，重建 Redis 元数据。

        每次接管都重新核实：容器真实存在且运行、名称属于本实例作用域
        （兼容同实例旧版未加前缀名称）、实例/任务/记录/代次/执行标识标签、
        环境版本与镜像摘要、设备与当前资源租约全部一致。其他实例或归属不明
        的容器只记录跳过，不接管也不删除。
        """
        target_record_id = record_id
        if target_record_id is not None and resource_factory is not None:
            self._resource_factories[target_record_id] = resource_factory
        try:
            containers = sandbox.list_record_containers(
                target_record_id, all_states=False
            )
        except sandbox.SandboxDockerError:
            logger.warning("列出 Docker kernel 容器失败，跳过恢复", exc_info=True)
            return
        for meta in containers:
            cid = meta.container_id or meta.name
            try:
                raw_record = meta.labels.get(sandbox.LABEL_RECORD_ID)
                try:
                    rid = int(str(raw_record).strip())
                except (TypeError, ValueError):
                    logger.warning("Kernel 容器 %s 缺少合法记录标签，跳过恢复", cid)
                    continue
                if target_record_id is not None and rid != target_record_id:
                    continue
                if rid in self._sessions:
                    continue
                problem = self._kernel_ownership_problem(meta, rid)
                if problem is not None:
                    logger.warning(
                        "Kernel 容器 %s 归属校验失败（%s），不接管", cid, problem
                    )
                    continue
                if not meta.running:
                    logger.info("Kernel 容器 %s 未运行，跳过恢复", cid)
                    continue

                labels = meta.labels
                env_label = (labels.get(sandbox.LABEL_ENVIRONMENT_VERSION) or "").strip()
                digest_label = (labels.get(sandbox.LABEL_IMAGE_DIGEST) or "").strip()
                try:
                    env_version_id = int(env_label) if env_label else None
                except ValueError:
                    env_version_id = None
                image_ref = digest_label or None
                if env_label and env_version_id is None:
                    logger.warning("Kernel 容器 %s 环境 label 非法，不接管", cid)
                    continue
                if not env_label or not digest_label:
                    # 旧版本部署的容器（无环境 label）：不接管（get_or_create 会重建）
                    logger.info("Kernel 容器 %s 缺少环境 label，跳过接管", cid)
                    continue

                # 从容器内读 conn file
                conn_info = None
                try:
                    cp_result = subprocess.run(
                        ["docker", "exec", cid, "cat", "/tmp/conn.json"],
                        capture_output=True, **PROCESS_TEXT_KWARGS, timeout=5,
                    )
                    if cp_result.returncode == 0:
                        try:
                            conn_info = json.loads(cp_result.stdout)
                        except json.JSONDecodeError:
                            conn_info = None
                except (OSError, subprocess.TimeoutExpired):
                    logger.warning("Kernel 容器 %s 读取连接文件失败", cid, exc_info=True)
                stored = self._read_session_redis(rid)
                if stored is not None and not self._session_instance_matches(stored):
                    logger.warning("Kernel %s Redis 记录属于其他实例，忽略", rid)
                    stored = None
                if not conn_info and stored:
                    conn_info = stored.conn_info
                if not conn_info:
                    logger.warning("Kernel 容器 %s 缺少连接信息，不接管", cid)
                    continue

                token = (labels.get(sandbox.LABEL_RESOURCE_TOKEN) or "").strip() or None
                device = (labels.get("dai.device") or "cpu").strip().lower()
                gpu = (labels.get("dai.gpu_device") or "").strip() or None
                if not self._recoverable_device(rid, device, gpu):
                    continue
                if not self._verify_recovered_lease(rid, token, resource_factory):
                    logger.warning("Kernel 容器 %s 资源租约无法核对，不接管", cid)
                    continue
                try:
                    generation = int(str(labels.get(sandbox.LABEL_GENERATION, "")).strip())
                    memory_mb = int(
                        labels.get("dai.memory_mb") or self.settings.judge_memory_limit_mb
                    )
                    cpus = float(labels.get("dai.cpus") or self.settings.judge_cpu_limit)
                except ValueError:
                    logger.warning("Kernel 容器 %s 资源/代次标签非法，不接管", cid)
                    continue
                if stored:
                    last_active_at = stored.last_active_at
                else:
                    started_at = sandbox.parse_started_at(meta.started_at)
                    db_activity = self._latest_db_activity_at(rid, factory=resource_factory)
                    candidates = [t for t in (started_at, db_activity) if t is not None and t > 0]
                    last_active_at = max(candidates) if candidates else time.time()
                session = KernelSession(
                    rid, meta.name, conn_info,
                    environment_version_id=env_version_id,
                    image_ref=image_ref,
                    resource_token=token,
                    memory_mb=memory_mb,
                    cpus=cpus,
                    lesson_storage_dir=labels.get("dai.course_dir", ""),
                    last_active_at=last_active_at,
                    device=device, gpu=gpu,
                    kernel_generation=generation,
                    dataset_dir=labels.get("dai.dataset_dir", ""),
                    dataset_digest=labels.get("dai.dataset_digest", ""),
                    instance_id=self._instance_id(),
                )
                if token:
                    self._resource_tokens[rid] = token
                if resource_factory is not None:
                    self._resource_factories[rid] = resource_factory
                if device == "gpu" and token:
                    # The lease was verified above; keep GPU occupancy across
                    # API process restarts too.
                    self._start_lease_keeper(rid, session)
                self._sessions[rid] = session
                # 重建 Redis 元数据
                try:
                    self._write_session_redis(rid, session)
                except Exception:
                    logger.warning("恢复 kernel session %d Redis 写入失败", rid, exc_info=True)
                logger.info("Recovered kernel session %d from Docker label", rid)
            except Exception as e:
                logger.warning("Failed to recover container %s: %s", cid, e)


_kernel_manager: Optional[KernelManager] = None


def get_kernel_manager() -> KernelManager:
    global _kernel_manager
    if _kernel_manager is None:
        _kernel_manager = KernelManager()
    return _kernel_manager
