"""Immutable, public-only teaching workspaces for interactive kernels.

Files are copied through StorageService (including S3), never by interpreting
an object-store key as a host path. Finished cache directories are atomically
published and retained while kernels may still mount them.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import mkdtemp

from sqlalchemy.orm import sessionmaker

from app.models import EnvironmentVersion, LabDatasetVersion, LabFile, StorageObject
from app.services.lab_data_service import dataset_files, materialize_dataset
from app.services.studio_asset_manifest_service import StudioAssetManifestService, validate_relative_asset_path
from app.storage import StorageArea, StorageService


def prepare_course_workspace(db, settings, *, version=None, template=None, dataset_id=None):
    if (version is None) == (template is None):
        raise ValueError("请选择一个固定模板版本或预览草稿")
    storage = StorageService.from_settings(settings)
    assets_service = StudioAssetManifestService(storage)
    if version is not None:
        manifest_id, assets = assets_service.version_assets(db, version.id, version.assets_dir)
        identity = ["version", version.id, version.sha256, manifest_id]
        legacy_prefix = version.assets_dir
    else:
        manifest_id, assets = assets_service.draft_assets(db, template)
        identity = ["draft", template.id, template.draft_revision, manifest_id]
        legacy_prefix = template.draft_assets_dir
    if manifest_id is None and legacy_prefix and not assets:
        raise RuntimeError("历史教材资源暂不可用，请检查存储配置")
    # Include legacy object's metadata so changing a legacy draft cannot reuse
    # a previous cache merely because its directory key stayed the same.
    asset_fingerprints = []
    for asset in assets:
        if asset.storage_object_id:
            obj = db.get(StorageObject, asset.storage_object_id)
            if obj is None or obj.status != "active" or obj.backend != storage.backend_name:
                raise RuntimeError("教材资源暂不可用")
        relative = validate_relative_asset_path(asset.relative_path)
        if dataset_id and relative.split("/")[0] in {"train", "validation", "test"}:
            raise RuntimeError("启用数据集时教材资源不能占用 train、validation 或 test 目录")
        metadata = storage.head(StorageArea.STUDIO, asset.object_key)
        asset_fingerprints.append([relative, asset.storage_object_id, asset.sha256, metadata.size,
                                   metadata.etag if not asset.sha256 else None])
    dataset = db.get(LabDatasetVersion, dataset_id) if dataset_id is not None else None
    if dataset_id and (dataset is None or dataset.status != "ready"):
        raise RuntimeError("实验数据集尚未通过校验")
    fingerprint = hashlib.sha256(json.dumps([identity, asset_fingerprints,
        [dataset.id, dataset.sha256] if dataset else None], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    root = Path(settings.lab_work_path) / "course-cache"
    root.mkdir(parents=True, exist_ok=True)
    destination = root / fingerprint
    if destination.is_symlink():
        raise RuntimeError("教材缓存目录异常")
    if destination.is_dir():
        return destination
    required_bytes = sum(item[3] for item in asset_fingerprints)
    if dataset:
        from sqlalchemy import select, func
        from app.services.lab_data_service import NOTEBOOK_ROLE

        if dataset.task_type == "notebook":
            # Notebook 原始教学数据按文件清单挂载到只读 /course，不参与
            # train/validation 划分；容量只按原始文件大小核算。
            roles = [NOTEBOOK_ROLE]
        else:
            roles = ["train_input", "train_labels", "validation_input", "validation_labels"]
        required_bytes += db.scalar(select(func.coalesce(func.sum(StorageObject.size_bytes), 0))
            .join(LabFile, LabFile.object_id == StorageObject.id).where(
                LabFile.dataset_version_id == dataset.id,
                LabFile.role.in_(roles)))
    if shutil.disk_usage(root).free < required_bytes + settings.lab_min_free_disk_mb * 1024 * 1024:
        raise RuntimeError("实验磁盘剩余空间不足，请联系管理员")
    staged = Path(mkdtemp(prefix=".pending-", dir=root))
    try:
        for asset in assets:
            relative = validate_relative_asset_path(asset.relative_path)
            target = staged / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            digest, total = hashlib.sha256(), 0
            with closing(storage.open_read(StorageArea.STUDIO, asset.object_key)) as inp, target.open("xb") as out:
                while chunk := inp.read(1024 * 1024):
                    total += len(chunk)
                    if total > (asset.size_bytes if asset.size_bytes is not None else settings.lab_file_max_bytes):
                        raise RuntimeError("教材资源大小完整性校验失败")
                    digest.update(chunk)
                    out.write(chunk)
            if asset.sha256 and digest.hexdigest() != asset.sha256:
                raise RuntimeError("教材资源哈希完整性校验失败")
            if asset.size_bytes is not None and total != asset.size_bytes:
                raise RuntimeError("教材资源大小完整性校验失败")
        if dataset and dataset.task_type != "notebook":
            # 模型类数据集：把划分好的样本物化到 course cache。Notebook 数据集
            # 保持原始文件结构，由 kernel_manager 依据 dataset_files 清单另行
            # 挂载到只读 /course（见 lab_runtime.prepare_notebook_course）。
            for split in ("train", "validation"):
                materialize_dataset(db, dataset.id, split, staged / split, settings, include_labels=True)
        # Sandbox UID 1000 needs read/execute permission through mkdtemp's
        # otherwise private root. Docker additionally mounts this tree :ro.
        for directory, _, files in os.walk(staged):
            os.chmod(directory, 0o755)
            for name in files:
                os.chmod(Path(directory) / name, 0o444)
        try:
            staged.rename(destination)
        except OSError:
            if not destination.is_dir() or destination.is_symlink():
                raise
        return destination
    finally:
        if staged.exists():
            shutil.rmtree(staged)


def ensure_record_kernel(manager, record, version, db, *, image_ref=None, environment_version_id=None, restart=False):
    """Bind live sessions to the caller's database, never the global DB."""
    from app.services.kernel_manager import KernelManager
    from app.services.lab_assessment_service import record_assessment

    kwargs = ({"image_ref": image_ref, "environment_version_id": environment_version_id}
              if image_ref is not None or environment_version_id is not None else {})
    if isinstance(manager, KernelManager) and environment_version_id is not None:
        assessment = record_assessment(db, record.id)
        config = assessment.config if assessment else {}
        kwargs.update(_kernel_context(manager, db, environment_version_id, config))
        kwargs["device"] = _runtime_device(config)
        dataset_files = _notebook_dataset_files(db, config)
        if dataset_files:
            # Notebook 原始教学数据以只读 /course 挂载（学生写 /work）。
            kwargs["dataset_files"] = dataset_files
        if version is not None:
            kwargs["lesson_storage_dir"] = str(prepare_course_workspace(db, manager.settings,
                version=version, dataset_id=config.get("dataset_id")))
    if restart:
        return manager.restart(record.id, **kwargs) if isinstance(manager, KernelManager) else manager.restart(record.id)
    return manager.get_or_create_session(record.id, **kwargs)


def _runtime_device(config) -> str:
    """设备类型来自分关运行配置（progression.runtime.device），缺省 CPU。"""
    progression = (config or {}).get("progression") or {}
    runtime = progression.get("runtime") or {}
    device = runtime.get("device")
    return device if device in {"cpu", "gpu"} else "cpu"


def _notebook_dataset_files(db, config):
    """Read the frozen Notebook dataset manifest from the data-pipeline service."""
    dataset_id = (config or {}).get("dataset_id")
    if not dataset_id:
        return None
    dataset = db.get(LabDatasetVersion, dataset_id)
    if dataset is None or dataset.task_type != "notebook":
        # 模型类数据集仍走 train/validation 物化路径，不使用原始文件清单挂载。
        return None
    from app.services.lab_archive import LabDataError
    try:
        return dataset_files(db, dataset_id)
    except LabDataError as exc:
        raise RuntimeError(f"实验数据集暂不可用：{exc}") from exc


def _preview_dataset_id(db, template):
    """Resolve the bound entry, preferring the owner's saved wizard selection."""
    from app.models import NotebookTemplateVersion
    from app.models.lab import LabWizardDraft
    from app.services.lab_assessment_service import entry_key, get_assessments
    from app.services.studio_service import _binding_ids

    lesson_id, module_id, _ = _binding_ids(db, template.id)
    if not (lesson_id or module_id):
        return None
    kind, ident = ("lesson", lesson_id) if lesson_id else ("module", module_id)
    wizard = db.get(LabWizardDraft, (template.owner_id, entry_key(kind, ident)))
    state = wizard.state if wizard else {}
    if state and state.get("base", 0) == (template.current_version_id or 0):
        if state.get("mode") != "auto":
            return None
        config = state.get("config") or {}
    else:
        draft, published = get_assessments(db, kind, ident)
        row = draft or published
        if not row or not row.template_version_id:
            return None
        version = db.get(NotebookTemplateVersion, row.template_version_id)
        if not version or version.template_id != template.id:
            return None
        if not draft and version.id != template.current_version_id:
            return None
        config = row.config
    ident = config.get("dataset_id")
    if ident is None or config.get("task_type", "notebook") != "notebook":
        return None
    # Wizard state is unvalidated JSON. Never mount another owner's private files.
    dataset = db.get(LabDatasetVersion, ident) if type(ident) is int and ident > 0 else None
    if not dataset or dataset.owner_id != template.owner_id or dataset.task_type != "notebook":
        raise RuntimeError("Notebook 数据集不存在或无权使用")
    return ident


def ensure_preview_kernel(manager, template, session_id, db, *, image_ref=None, environment_version_id=None):
    from app.services.kernel_manager import KernelManager

    kwargs = ({"image_ref": image_ref, "environment_version_id": environment_version_id}
              if image_ref is not None or environment_version_id is not None else {})
    if isinstance(manager, KernelManager) and db is not None:
        kwargs.update(_kernel_context(manager, db, environment_version_id, {}))
        dataset_id = _preview_dataset_id(db, template)
        if dataset_id:
            kwargs["dataset_files"] = dataset_files(db, dataset_id)
        kwargs["lesson_storage_dir"] = str(prepare_course_workspace(
            db, manager.settings, template=template, dataset_id=dataset_id))
    return manager.get_or_create_session(session_id, **kwargs)


def execute_kernel_code(manager, record_id, code, *, timeout_seconds=None, interrupt_event=None,
                        observations=None, cell_id=None):
    """按真实 KernelManager 的扩展签名执行；fake/duck-typed manager 保持旧签名。

    学生执行、隐藏初始化与教师预览共用这一个入口，避免三条路径的超时语义漂移。
    observations 是本次执行冻结的结构化观察声明，cell_id 仅用于证据关联。
    duck-typed 替身只接收其签名声明过的扩展参数，既有测试替身无需改写。
    """
    import inspect

    from app.services.kernel_manager import KernelManager

    extra = {}
    if observations:
        extra["observations"] = observations
    if cell_id:
        extra["cell_id"] = cell_id
    if isinstance(manager, KernelManager):
        return manager.execute(record_id, code, timeout_seconds=timeout_seconds,
                               interrupt_event=interrupt_event, **extra)

    # Fake managers in tests (and third-party workers) keep the legacy positional
    # call unless their signature explicitly accepts the extra arguments.
    accepted: dict = {}
    try:
        parameters = inspect.signature(manager.execute).parameters
    except (TypeError, ValueError):
        parameters = {}
    accepts_kwargs = any(param.kind is inspect.Parameter.VAR_KEYWORD
                         for param in parameters.values())
    for name, value in (("timeout_seconds", timeout_seconds),
                        ("interrupt_event", interrupt_event),
                        ("observations", observations or None),
                        ("cell_id", cell_id)):
        if value is None:
            continue
        if name in parameters or accepts_kwargs:
            accepted[name] = value
    return manager.execute(record_id, code, **accepted)


def initialize_hidden_cells(manager, record, version, db, *, image_ref=None,
                            environment_version_id=None, timeout_seconds=None) -> None:
    """按 order 执行隐藏初始化 cell（同一模板版本只执行一次）。

    隐藏单元格只承载脚手架（初始化与教学演示）；答案、私有测试与评分逻辑留在
    独立评测环境。失败即销毁 kernel 并抛 RuntimeError（fail-closed，不留半初始化状态）。
    API 与 worker 共用本实现，保证两条路径语义一致。
    """
    hidden_cells = sorted(
        [c for c in (version.cells if version else [])
         if c.get("source_hidden") and c.get("type") == "code"],
        key=lambda c: c.get("order", 0),
    )

    try:
        ensure_record_kernel(manager, record, version, db, image_ref=image_ref,
                             environment_version_id=environment_version_id)
    except Exception as e:
        raise RuntimeError(f"Kernel 创建失败：{e}") from e

    if not hidden_cells:
        return

    version_id = record.template_version_id
    if manager.is_template_initialized(record.id, version_id):
        return

    for cell in hidden_cells:
        try:
            res = execute_kernel_code(manager, record.id, cell["source"], timeout_seconds=timeout_seconds)
        except Exception as e:
            manager.destroy(record.id)
            raise RuntimeError(
                f"隐藏初始化 cell {cell['id']} 执行失败，Kernel 已销毁"
            ) from e
        if isinstance(res, dict) and (
            res.get("state_lost")
            or ("outcome" in res and res.get("outcome") != "succeeded")
        ):
            manager.destroy(record.id)
            detail = res.get("error_message") or res.get("message") or res.get("outcome") or "state_lost"
            raise RuntimeError(
                f"隐藏初始化 cell {cell['id']} 执行失败（{detail}），Kernel 已销毁"
            )

    try:
        manager.mark_template_initialized(record.id, version_id)
    except Exception as e:
        manager.destroy(record.id)
        raise RuntimeError(f"Kernel 初始化状态保存失败，Kernel 已销毁：{e}") from e


def _kernel_context(manager, db, environment_version_id, config):
    environment = db.get(EnvironmentVersion, environment_version_id) if environment_version_id else None
    resources = config.get("resources") or {}
    return {"memory_mb": max(int(environment.minimum_memory_mb) if environment else manager.settings.judge_memory_limit_mb,
                              int(resources.get("memory_mb", 128))),
            "cpus": float(resources.get("cpus", manager.settings.judge_cpu_limit)),
            "resource_factory": sessionmaker(bind=db.get_bind(), expire_on_commit=False)}
