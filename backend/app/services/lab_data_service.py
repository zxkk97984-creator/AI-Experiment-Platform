"""Dataset and artifact ingestion; storage bytes are never executed here.

Transactions belong to callers. Uploads are streamed; validation uses private
temporary files and an on-disk sample index so a dataset is not held in RAM.
``samples.csv`` is the uniform inference contract. Labels are separate objects
and are materialized only by an explicit trusted caller request.
"""
from __future__ import annotations

from contextlib import ExitStack, closing
import copy
from dataclasses import dataclass
import ast
import csv
import hashlib
import hmac
import io
import json
import math
import logging
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory
from typing import BinaryIO
import uuid
import zipfile

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.models import StorageObject
from app.models.lab_data import LabArtifact, LabDatasetVersion, LabFile
from app.services.lab_archive import (LabDataError, extract_zip, regular_files, safe_original_filename,
                                      safe_relative_path, sha256_file)
from app.services.lab_image_validation import inspect_image, inspect_image_stream
from app.services.storage_object_service import StorageObjectService
from app.storage import StorageArea, StorageError, StorageLimitExceeded, StorageService

TASK_TYPES = {"notebook", "tabular_regression", "tabular_classification", "image_classification"}
SPLITS = ("train", "validation", "test")
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
NOTEBOOK_EXTENSIONS = frozenset({".csv", ".tsv", ".txt", ".json", ".npy", ".npz", *IMAGE_EXTENSIONS})
NOTEBOOK_ROLE = "notebook_data"
NOTEBOOK_SCHEMA_VERSION = 1
MAX_DATASET_SAMPLES = 200_000
MAX_ARTIFACTS_PER_RECORD = 20
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_NOTEBOOK_CONFIG_BYTES = 64 * 1024
MAX_NOTEBOOK_JSON_BYTES = 16 * 1024 * 1024
MAX_NPY_HEADER_BYTES = 64 * 1024
MAX_NPZ_MEMBERS = 1000
MAX_NPZ_PREVIEW_ARRAYS = 200
PREVIEW_MAX_BYTES = 256 * 1024
PREVIEW_MAX_ROWS = 100
PREVIEW_MAX_COLUMNS = 256
PREVIEW_MAX_CELL_CHARS = 200
PREVIEW_MAX_EXAMPLES = 50
PREVIEW_MAX_SUGGESTIONS = 100
_NPY_MAGIC = b"\x93NUMPY"


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class _DigestReader:
    def __init__(self, source):
        self.source = source
        self.digest = hashlib.sha256()

    def read(self, size=-1):
        chunk = self.source.read(size)
        self.digest.update(chunk)
        return chunk


def _put_object(db, settings, area, stream, filename, owner_id, max_bytes):
    storage = StorageService.from_settings(settings)
    key = f"{area.value}/{uuid.uuid4().hex}"
    service = StorageObjectService(db, storage)
    obj = service.create_staging(
        namespace=f"lab-{area.value}", object_key=key, backend=storage.backend_name,
        original_filename=Path(filename).name[:255], created_by_id=owner_id,
        metadata_json={"storage_area": area.value},
    )
    reader = _DigestReader(stream)
    try:
        metadata = storage.put(area, key, reader, max_bytes=max_bytes)
    except Exception:
        service.mark_failed(obj.id)
        raise
    service.activate(obj.id, size_bytes=metadata.size, sha256=reader.digest.hexdigest(), etag=metadata.etag)
    db.flush()
    return obj


def _copy_object(db, object_id, destination: Path, settings, area):
    snapshot = _snapshot_raw_object(db, object_id, settings, area)
    _copy_raw_snapshot(snapshot, destination, settings, area)


@dataclass(frozen=True)
class _RawObjectSnapshot:
    object_key: str
    original_filename: str
    size_bytes: int
    sha256: str
    backend: str


@dataclass(frozen=True)
class _StagedStorageFile:
    object_key: str
    original_filename: str
    logical_path: str
    role: str
    size_bytes: int
    sha256: str
    etag: str | None
    backend: str


def _snapshot_raw_object(db, object_id, settings, area: StorageArea) -> _RawObjectSnapshot:
    obj = db.get(StorageObject, object_id)
    if obj is None or obj.status != "active":
        raise LabDataError("资源文件当前不可用")
    if obj.metadata_json.get("storage_area") != area.value:
        raise LabDataError("资源文件区域不匹配")
    storage = StorageService.from_settings(settings)
    if obj.backend != storage.backend_name:
        raise LabDataError("资源文件存储后端不可用")
    return _RawObjectSnapshot(
        object_key=obj.object_key,
        original_filename=obj.original_filename or "",
        size_bytes=int(obj.size_bytes or 0),
        sha256=obj.sha256 or "",
        backend=obj.backend,
    )


def _copy_raw_snapshot(snapshot: _RawObjectSnapshot, destination: Path, settings, area: StorageArea) -> None:
    storage = StorageService.from_settings(settings)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation prevents overwriting a symlink or mutable old output.
    digest = hashlib.sha256()
    total = 0
    with closing(storage.open_read(area, snapshot.object_key)) as inp, destination.open("xb") as out:
        while chunk := inp.read(1024 * 1024):
            total += len(chunk)
            if total > snapshot.size_bytes:
                raise LabDataError("资源大小完整性校验失败")
            digest.update(chunk)
            out.write(chunk)
    if total != snapshot.size_bytes or digest.hexdigest() != snapshot.sha256:
        raise LabDataError("资源哈希完整性校验失败")


def _put_storage_file(
    settings,
    area: StorageArea,
    path: Path,
    logical_path: str,
    role: str,
    max_bytes: int,
    staged_keys: list[str],
) -> _StagedStorageFile:
    """Stream a local file to object storage without holding any DB lock/transaction."""
    storage = StorageService.from_settings(settings)
    key = f"{area.value}/{uuid.uuid4().hex}"
    with path.open("rb") as stream:
        reader = _DigestReader(stream)
        metadata = storage.put(area, key, reader, max_bytes=max_bytes)
    staged_keys.append(key)
    return _StagedStorageFile(
        object_key=key,
        original_filename=Path(logical_path).name[:255],
        logical_path=logical_path,
        role=role,
        size_bytes=metadata.size,
        sha256=reader.digest.hexdigest(),
        etag=metadata.etag,
        backend=storage.backend_name,
    )


def _cleanup_staged_keys(settings, area: StorageArea, keys: list[str]) -> None:
    if not keys:
        return
    storage = StorageService.from_settings(settings)
    for key in keys:
        try:
            storage.delete(area, key)
        except Exception:
            logging.getLogger(__name__).warning(
                "清理暂存对象失败 area=%s key=%s", area.value, key, exc_info=True
            )
    keys.clear()


def _register_staged_files(
    db: Session,
    settings,
    area: StorageArea,
    owner_id: int,
    staged_files: list[_StagedStorageFile],
    *,
    dataset=None,
    artifact=None,
) -> list[dict]:
    storage = StorageService.from_settings(settings)
    service = StorageObjectService(db, storage)
    manifest: list[dict] = []
    for item in staged_files:
        obj = service.create_staging(
            namespace=f"lab-{area.value}",
            object_key=item.object_key,
            backend=item.backend,
            original_filename=item.original_filename,
            created_by_id=owner_id,
            metadata_json={"storage_area": area.value},
        )
        service.activate(
            obj.id,
            size_bytes=item.size_bytes,
            sha256=item.sha256,
            etag=item.etag,
        )
        db.add(
            LabFile(
                dataset_version_id=dataset.id if dataset is not None else None,
                artifact_id=artifact.id if artifact is not None else None,
                object_id=obj.id,
                path=item.logical_path,
                role=item.role,
            )
        )
        manifest.append(
            {
                "path": item.logical_path,
                "sha256": item.sha256,
                "size_bytes": item.size_bytes,
                "role": item.role,
            }
        )
    return manifest


def register_dataset_upload(db: Session, owner_id: int, name: str, task_type: str,
                            config: dict, filename: str, stream: BinaryIO, settings) -> LabDatasetVersion:
    if task_type not in TASK_TYPES:
        raise LabDataError("不支持的数据集任务类型")
    if not isinstance(name, str) or not name.strip() or len(name) > 160:
        raise LabDataError("数据集名称应为 1 至 160 个字符")
    if not isinstance(config, dict):
        raise LabDataError("数据集配置必须是对象")
    suffix = Path(filename).suffix.lower()
    if task_type == "image_classification":
        allowed_suffixes = {".zip"}
    elif task_type == "notebook":
        allowed_suffixes = {".zip"} | NOTEBOOK_EXTENSIONS
    else:
        allowed_suffixes = {".csv", ".zip"}
    if suffix not in allowed_suffixes:
        if task_type == "notebook":
            raise LabDataError("Notebook 数据仅支持 CSV、TSV、TXT、JSON、NPY、NPZ、PNG、JPEG、GIF、WebP 或 ZIP 压缩包")
        raise LabDataError("表格数据仅支持 CSV/ZIP，图像数据仅支持 ZIP")
    config = json.loads(_canonical(config))
    if task_type == "notebook":
        # Raw teaching data keeps original paths; no anonymization salt is
        # needed and internal keys must never be injectable by a teacher.
        config = {key: value for key, value in config.items() if not str(key).startswith("_")}
        if len(_canonical(config).encode()) > MAX_NOTEBOOK_CONFIG_BYTES:
            raise LabDataError("数据集配置过大")
    else:
        # A public fixed split seed must not make image IDs guessable from known
        # class names or the sorted class-directory order.
        config["_sample_id_salt"] = uuid.uuid4().hex
    obj = _put_object(db, settings, StorageArea.DATASETS, stream, filename, owner_id, settings.lab_upload_max_bytes)
    if task_type == "notebook":
        # Reject obviously malicious/incompatible archives before queueing; the
        # worker still performs full extraction and content validation.
        _precheck_notebook_upload(settings, obj)
    dataset = LabDatasetVersion(owner_id=owner_id, name=name.strip(), task_type=task_type,
                                config=config, summary={}, raw_object_id=obj.id, sha256=obj.sha256, status="queued")
    db.add(dataset)
    db.flush()
    return dataset


def _csv_reader(path):
    stream = path.open("r", encoding="utf-8-sig", newline="")
    try:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        if not fields or any(not f or len(f) > 160 for f in fields) or len(set(fields)) != len(fields):
            raise LabDataError("CSV 列名必须非空且唯一")
        if len(fields) > 2048:
            raise LabDataError("CSV 列数超出限制")
        yield fields
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise LabDataError("CSV 行列数量不一致")
            yield row
    finally:
        stream.close()


def _add_sample(index, sample_id, label, features, split, digest, file_path=None):
    if index.total_changes >= MAX_DATASET_SAMPLES:
        raise LabDataError("数据集样本数量不能超过 200000")
    if not isinstance(sample_id, str) or not sample_id.strip() or len(sample_id) > 200:
        raise LabDataError("样本 ID 必须非空且不超过 200 个字符")
    if not isinstance(label, str) or not label.strip() or len(label) > 200:
        raise LabDataError("标签必须非空且不超过 200 个字符")
    if split is not None and split not in SPLITS:
        raise LabDataError("分区仅支持 train、validation、test")
    try:
        index.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?)",
                      (sample_id, label, _canonical(features), split, digest, file_path, ""))
    except sqlite3.IntegrityError as exc:
        raise LabDataError("数据集存在重复样本 ID 或重复内容，请去重后上传") from exc


def _load_tabular(index, paths, config, regression):
    target = config.get("target_column", "label")
    id_column = config.get("id_column", "sample_id")
    split_column = config.get("split_column")
    if not isinstance(target, str) or not isinstance(id_column, str) or (split_column is not None and not isinstance(split_column, str)):
        raise LabDataError("目标、ID 和分区列必须为列名")
    if target == id_column or target == split_column:
        raise LabDataError("目标列不能同时作为 ID 或分区列")
    expected_features = None
    count = 0
    for path in paths:
        with closing(_csv_reader(path)) as rows:
            fields = next(rows)
            if target not in fields or (split_column and split_column not in fields):
                raise LabDataError("CSV 缺少目标列或配置的分区列")
            if "id_column" in config and id_column not in fields:
                raise LabDataError("CSV 缺少配置的样本 ID 列")
            feature_columns = [f for f in fields if f not in {target, id_column, split_column}]
            if not feature_columns or "sample_id" in feature_columns:
                raise LabDataError("CSV 至少需要一个特征列，sample_id 为保留列名")
            if expected_features is not None and feature_columns != expected_features:
                raise LabDataError("各分区的特征列必须相同且顺序一致")
            expected_features = feature_columns
            explicit_split = path.stem if len(paths) > 1 else None
            for row in rows:
                count += 1
                sample_id = row.get(id_column, f"sample-{count}")
                label = row[target]
                if regression:
                    try:
                        value = float(label)
                    except (ValueError, TypeError) as exc:
                        raise LabDataError("回归标签必须为有限数值") from exc
                    if not math.isfinite(value):
                        raise LabDataError("回归标签必须为有限数值")
                features = {f: row[f] for f in feature_columns}
                # Targets are excluded: identical inputs across splits are leakage
                # even when the supplied labels disagree.
                digest = hashlib.sha256(_canonical(features).encode()).hexdigest()
                split = row.get(split_column) if split_column else explicit_split
                if explicit_split and split != explicit_split:
                    raise LabDataError("文件名分区与 CSV 分区列冲突")
                _add_sample(index, sample_id, label, features, split, digest)
    return expected_features or []


def _image_magic(path):
    from app.services.lab_image_validation import inspect_image
    inspect_image(path)


def _load_images(index, root, files, config):
    images = {p.relative_to(root).as_posix(): p for p in files if p.suffix.lower() in IMAGE_EXTENSIONS}
    other = [p for p in files if p.suffix.lower() not in IMAGE_EXTENSIONS and p.relative_to(root).as_posix() != "labels.csv"]
    if other or not images:
        raise LabDataError("图像压缩包只允许图片和根目录 labels.csv")
    labels_path = root / "labels.csv"
    seen = set()
    with ExitStack() as opened:
        if labels_path.is_file():
            rows = opened.enter_context(closing(_csv_reader(labels_path)))
            fields = next(rows)
            path_column = "image_path" if "image_path" in fields else "path"
            target = config.get("target_column", "label")
            if path_column not in fields or target not in fields:
                raise LabDataError("labels.csv 必须包含 image_path（或 path）和标签列")
        else:
            path_column, target = "path", "label"
            rows = []
            for relative in sorted(images):
                parts = relative.split("/")
                split = parts[0] if parts[0] in SPLITS else None
                expected_depth = 3 if split else 2
                if len(parts) != expected_depth:
                    raise LabDataError("无 labels.csv 时使用 类别/图片 或 分区/类别/图片 目录")
                rows.append({"path": relative, "label": parts[-2], "split": split})
        for number, row in enumerate(rows, 1):
            relative = safe_relative_path(row[path_column])
            path = images.get(relative)
            if path is None or relative in seen:
                raise LabDataError("图像清单引用不存在或重复的文件")
            seen.add(relative)
            _image_magic(path)
            _add_sample(index, row.get("sample_id", f"sample-{number}"), row[target], {},
                        row.get("split") or None, sha256_file(path), str(path))
    if len(seen) != len(images):
        raise LabDataError("所有图片必须在 labels.csv 中恰好出现一次")
    return ["image_path"]


def _assign_splits(index, config):
    count = index.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
    if count < 3:
        raise LabDataError("数据集至少需要 3 个不同样本")
    assigned = index.execute("SELECT COUNT(*) FROM samples WHERE split IS NOT NULL").fetchone()[0]
    if assigned not in {0, count}:
        raise LabDataError("不能混合自动划分与手动分区")
    seed = config.get("seed", 42)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise LabDataError("划分 seed 必须为整数")
    for (sample_id,) in index.execute("SELECT id FROM samples"):
        rank = hashlib.sha256(f"{seed}:{sample_id}".encode()).hexdigest()
        index.execute("UPDATE samples SET rank = ? WHERE id = ?", (rank, sample_id))
    if not assigned:
        train_end = max(1, int(count * .7))
        validation_end = min(count - 1, train_end + max(1, int(count * .15)))
        train_end = min(train_end, validation_end - 1)
        for i, (sample_id,) in enumerate(index.execute("SELECT id FROM samples ORDER BY rank, id")):
            split = "train" if i < train_end else "validation" if i < validation_end else "test"
            index.execute("UPDATE samples SET split = ? WHERE id = ?", (split, sample_id))
    counts = {split: index.execute("SELECT COUNT(*) FROM samples WHERE split = ?", (split,)).fetchone()[0] for split in SPLITS}
    if any(n == 0 for n in counts.values()):
        raise LabDataError("train、validation、test 分区均需至少一个样本")
    return counts


def _store_file(db, settings, path, logical_path, role, *, dataset=None, artifact=None):
    parent = dataset if dataset is not None else artifact
    area = StorageArea.DATASETS if dataset is not None else StorageArea.ARTIFACTS
    with path.open("rb") as stream:
        obj = _put_object(db, settings, area, stream, logical_path, parent.owner_id, settings.lab_file_max_bytes)
    file = LabFile(dataset_version_id=dataset.id if dataset else None, artifact_id=artifact.id if artifact else None,
                   object_id=obj.id, path=logical_path, role=role)
    db.add(file)
    return {"path": logical_path, "sha256": obj.sha256, "size_bytes": obj.size_bytes, "role": role}


def _write_dataset_staged(
    settings,
    config: dict,
    index,
    work: Path,
    features: list[str],
    staged_keys: list[str],
) -> list[_StagedStorageFile]:
    staged: list[_StagedStorageFile] = []
    for split in SPLITS:
        manifest_path = work / f"{split}-samples.csv"
        labels_path = work / f"{split}-labels.csv"
        with manifest_path.open("w", encoding="utf-8", newline="") as manifest, labels_path.open("w", encoding="utf-8", newline="") as labels:
            writer = csv.DictWriter(manifest, fieldnames=["sample_id", *features])
            label_writer = csv.writer(labels)
            writer.writeheader()
            label_writer.writerow(["sample_id", "label"])
            for sample_id, label, payload, file_path, rank in index.execute(
                "SELECT id,label,payload,file_path,rank FROM samples WHERE split = ? ORDER BY rank,id", (split,)
            ):
                # All exported IDs are opaque. Original paths/IDs may encode
                # labels, especially for images named after their category.
                public_id = "s-" + hmac.new(config["_sample_id_salt"].encode(), sample_id.encode(), "sha256").hexdigest()
                values = json.loads(payload)
                if file_path:
                    image_path = Path(file_path)
                    relative = f"images/{public_id}{image_path.suffix.lower()}"
                    values = {"image_path": relative}
                    staged.append(
                        _put_storage_file(
                            settings,
                            StorageArea.DATASETS,
                            image_path,
                            f"{split}/{relative}",
                            f"{split}_input",
                            settings.lab_file_max_bytes,
                            staged_keys,
                        )
                    )
                writer.writerow({"sample_id": public_id, **values})
                label_writer.writerow([public_id, label])
        staged.append(
            _put_storage_file(
                settings,
                StorageArea.DATASETS,
                manifest_path,
                f"{split}/samples.csv",
                f"{split}_input",
                settings.lab_file_max_bytes,
                staged_keys,
            )
        )
        staged.append(
            _put_storage_file(
                settings,
                StorageArea.DATASETS,
                labels_path,
                f"{split}/labels.csv",
                f"{split}_labels",
                settings.lab_file_max_bytes,
                staged_keys,
            )
        )
        # Public export is generated once per immutable dataset, not per
        # student's overview/download. Never archive the private test partition.
        if split in ("train", "validation"):
            bundle = work / f"{split}.zip"
            with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
                archive.write(manifest_path, "samples.csv")
                archive.write(labels_path, "labels.csv")
                for sample_id, file_path in index.execute("SELECT id,file_path FROM samples WHERE split=? AND file_path IS NOT NULL", (split,)):
                    public_id = "s-" + hmac.new(config["_sample_id_salt"].encode(), sample_id.encode(), "sha256").hexdigest()
                    archive.write(file_path, f"images/{public_id}{Path(file_path).suffix.lower()}")
            staged.append(
                _put_storage_file(
                    settings,
                    StorageArea.DATASETS,
                    bundle,
                    f"downloads/{split}.zip",
                    "public_bundle",
                    settings.lab_file_max_bytes,
                    staged_keys,
                )
            )
    return staged


def _write_dataset(db, settings, dataset, index, work, features):
    for split in SPLITS:
        manifest_path = work / f"{split}-samples.csv"
        labels_path = work / f"{split}-labels.csv"
        with manifest_path.open("w", encoding="utf-8", newline="") as manifest, labels_path.open("w", encoding="utf-8", newline="") as labels:
            writer = csv.DictWriter(manifest, fieldnames=["sample_id", *features])
            label_writer = csv.writer(labels)
            writer.writeheader()
            label_writer.writerow(["sample_id", "label"])
            for sample_id, label, payload, file_path, rank in index.execute(
                "SELECT id,label,payload,file_path,rank FROM samples WHERE split = ? ORDER BY rank,id", (split,)
            ):
                # All exported IDs are opaque. Original paths/IDs may encode
                # labels, especially for images named after their category.
                public_id = "s-" + hmac.new(dataset.config["_sample_id_salt"].encode(), sample_id.encode(), "sha256").hexdigest()
                values = json.loads(payload)
                if file_path:
                    image_path = Path(file_path)
                    relative = f"images/{public_id}{image_path.suffix.lower()}"
                    values = {"image_path": relative}
                    _store_file(db, settings, image_path, f"{split}/{relative}", f"{split}_input", dataset=dataset)
                writer.writerow({"sample_id": public_id, **values})
                label_writer.writerow([public_id, label])
        _store_file(db, settings, manifest_path, f"{split}/samples.csv", f"{split}_input", dataset=dataset)
        _store_file(db, settings, labels_path, f"{split}/labels.csv", f"{split}_labels", dataset=dataset)
        # Public export is generated once per immutable dataset, not per
        # student's overview/download. Never archive the private test partition.
        if split in ("train", "validation"):
            bundle = work / f"{split}.zip"
            with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
                archive.write(manifest_path, "samples.csv")
                archive.write(labels_path, "labels.csv")
                for sample_id, file_path in index.execute("SELECT id,file_path FROM samples WHERE split=? AND file_path IS NOT NULL", (split,)):
                    public_id = "s-" + hmac.new(dataset.config["_sample_id_salt"].encode(), sample_id.encode(), "sha256").hexdigest()
                    archive.write(file_path, f"images/{public_id}{Path(file_path).suffix.lower()}")
            _store_file(db, settings, bundle, f"downloads/{split}.zip", "public_bundle", dataset=dataset)


class _StorageRangeReader:
    """Seekable read-only view over a storage object using bounded ranges.

    The API process never materializes a large teaching-data file on local disk
    just to preview it.  ``read`` opens exactly one storage range request; the
    interface matches the subset of the file protocol used by ``zipfile`` and
    the image header inspector.
    """

    def __init__(self, storage, area, object_key, size):
        self.storage, self.area, self.object_key = storage, area, object_key
        self.size = int(size or 0)
        self._offset = 0

    def tell(self):
        return self._offset

    def seek(self, offset, whence=0):
        if whence == 0:
            target = offset
        elif whence == 1:
            target = self._offset + offset
        elif whence == 2:
            target = self.size + offset
        else:
            raise ValueError("invalid whence")
        if target < 0:
            raise OSError("negative seek position")
        self._offset = int(target)
        return self._offset

    def read(self, size=-1):
        remaining = max(0, self.size - self._offset)
        length = remaining if size is None or size < 0 else min(int(size), remaining)
        if length <= 0:
            return b""
        with closing(self.storage.open_read(self.area, self.object_key,
                                            offset=self._offset, length=length)) as stream:
            data = stream.read(length)
        self._offset += len(data)
        return data

    def readable(self):
        return True

    def seekable(self):
        return True

    def writable(self):
        return False

    def close(self):
        return None

    @property
    def closed(self):
        return False


def _npy_descr_has_object(descr) -> bool:
    if isinstance(descr, str):
        return descr.lstrip("<>=|").startswith("O")
    if isinstance(descr, list):
        # Structured dtype fields are (name, type) or (name, type, shape); an
        # object field is unpicklable even when the field has a shape.
        return any(isinstance(item, (tuple, list)) and len(item) >= 2
                   and _npy_descr_has_object(item[1]) for item in descr)
    return True


def _npy_dtype_label(descr) -> str:
    if isinstance(descr, str):
        return descr
    if isinstance(descr, list):
        names = [str(item[0]) for item in descr if isinstance(item, (tuple, list)) and item]
        return "structured(" + ",".join(names) + ")"
    return "unknown"


def _parse_npy_header(prefix: bytes, *, source="NumPy 文件") -> dict:
    """Read .npy metadata from a bounded prefix; object dtypes are rejected.

    The header is a Python dict literal.  ``ast.literal_eval`` parses it without
    importing or unpickling anything, and ``allow_pickle`` semantics are
    enforced before any array bytes are consumed.
    """
    if not prefix.startswith(_NPY_MAGIC):
        raise LabDataError(f"{source} 不是有效的 NPY 数据")
    if len(prefix) < 10:
        raise LabDataError(f"{source} 头部不完整")
    major = prefix[6]
    if major == 1:
        start, header_len = 10, int.from_bytes(prefix[8:10], "little")
    elif major in {2, 3}:
        if len(prefix) < 12:
            raise LabDataError(f"{source} 头部不完整")
        start, header_len = 12, int.from_bytes(prefix[8:12], "little")
    else:
        raise LabDataError(f"{source} 版本不受支持")
    if header_len > MAX_NPY_HEADER_BYTES:
        raise LabDataError(f"{source} 头部超出限制")
    if len(prefix) < start + header_len:
        raise LabDataError(f"{source} 头部不完整")
    try:
        header = ast.literal_eval(prefix[start:start + header_len].decode("latin1").strip())
    except (ValueError, SyntaxError, MemoryError, RecursionError) as exc:
        raise LabDataError(f"{source} 头部无法解析") from exc
    if not isinstance(header, dict) or set(header) != {"descr", "fortran_order", "shape"}:
        raise LabDataError(f"{source} 头部结构无效")
    if _npy_descr_has_object(header["descr"]):
        raise LabDataError(f"{source} 含对象数组，平台拒绝需要对象反序列化（pickle/allow_pickle）的 NumPy 数据")
    if not isinstance(header["fortran_order"], bool):
        raise LabDataError(f"{source} 头部结构无效")
    shape = header["shape"]
    if (not isinstance(shape, tuple) or len(shape) > 32
            or any(isinstance(dim, bool) or not isinstance(dim, int) or dim < 0 for dim in shape)):
        raise LabDataError(f"{source} 形状无效")
    return {"descr": header["descr"], "dtype": _npy_dtype_label(header["descr"]),
            "fortran_order": header["fortran_order"], "shape": list(shape)}


def _validate_npy_file(path: Path) -> None:
    with path.open("rb") as stream:
        prefix = stream.read(MAX_NPY_HEADER_BYTES + 64)
    _parse_npy_header(prefix)


def _validate_npz_archive(archive, settings) -> None:
    """Validate an opened .npz archive (ZIP of .npy members); never unpickle."""
    infos = archive.infolist()
    if len(infos) > MAX_NPZ_MEMBERS:
        raise LabDataError("NPZ 数组成员数量超出限制")
    if sum(info.file_size for info in infos) > settings.lab_expanded_max_bytes:
        raise LabDataError("NPZ 展开大小超出限制")
    seen = set()
    for info in infos:
        relative = safe_relative_path(info.orig_filename)
        if not relative.lower().endswith(".npy"):
            raise LabDataError("NPZ 只能包含 .npy 数组成员")
        if relative.casefold() in seen:
            raise LabDataError("NPZ 包含重复成员路径")
        seen.add(relative.casefold())
        mode = info.external_attr >> 16
        kind = stat.S_IFMT(mode)
        if info.flag_bits & 1 or kind not in {0, stat.S_IFREG}:
            raise LabDataError("不支持加密、链接或特殊类型的 NPZ 成员")
        if info.file_size > settings.lab_file_max_bytes:
            raise LabDataError("NPZ 成员大小超出限制")
        with archive.open(info) as member:
            prefix = member.read(MAX_NPY_HEADER_BYTES + 64)
        _parse_npy_header(prefix, source=f"NPZ 成员 {relative}")


def _validate_npz_file(path: Path, settings) -> None:
    """An .npz is a ZIP of .npy members; no member is ever unpickled."""
    try:
        with zipfile.ZipFile(path) as archive:
            _validate_npz_archive(archive, settings)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as exc:
        raise LabDataError("NPZ 数据文件无效或已损坏") from exc


def _validate_notebook_json_file(path: Path) -> None:
    if path.stat().st_size > MAX_NOTEBOOK_JSON_BYTES:
        raise LabDataError("JSON 数据文件不能超过 16 MiB")
    try:
        raw = path.read_text(encoding="utf-8")
    except UnicodeError as exc:
        raise LabDataError("JSON 数据文件必须使用 UTF-8 编码") from exc
    try:
        json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise LabDataError("JSON 数据文件不是有效的 JSON 文档") from exc


def _validate_notebook_entries(source: Path, paths: list[Path], settings) -> list[dict]:
    entries = []
    total = 0
    for path in sorted(paths, key=lambda item: item.relative_to(source).as_posix()):
        relative = safe_relative_path(path.relative_to(source).as_posix())
        suffix = path.suffix.lower()
        if suffix not in NOTEBOOK_EXTENSIONS:
            raise LabDataError("Notebook 数据集仅支持 CSV、TSV、TXT、JSON、NPY、NPZ、PNG、JPEG、GIF、WebP")
        size = path.stat().st_size
        if size > settings.lab_file_max_bytes:
            raise LabDataError("数据文件超过单文件大小限制（默认 500 MiB）")
        total += size
        if total > settings.lab_expanded_max_bytes:
            raise LabDataError("数据文件总大小超过展开限制（默认 2 GiB）")
        if suffix == ".npy":
            _validate_npy_file(path)
        elif suffix == ".npz":
            _validate_npz_file(path, settings)
        elif suffix == ".json":
            _validate_notebook_json_file(path)
        elif suffix in IMAGE_EXTENSIONS:
            inspect_image(path)
        entries.append({"source": path, "path": relative, "size_bytes": size})
    if not entries:
        raise LabDataError("Notebook 数据集至少需要一个数据文件")
    return entries


def _validate_notebook_dataset(db: Session, settings, dataset: LabDatasetVersion, raw: Path, source: Path) -> None:
    """Store raw teaching data verbatim, preserving names and directories."""
    obj = db.get(StorageObject, dataset.raw_object_id)
    if obj is None:
        raise LabDataError("原始上传文件不存在")
    if Path(obj.original_filename or "").suffix.lower() == ".zip":
        paths = extract_zip(raw, source, settings)
    else:
        name = safe_original_filename(obj.original_filename or "")
        suffix = Path(name).suffix.lower()
        if suffix not in NOTEBOOK_EXTENSIONS:
            raise LabDataError("Notebook 数据仅支持 CSV、TSV、TXT、JSON、NPY、NPZ、PNG、JPEG、GIF、WebP 或 ZIP")
        if raw.stat().st_size > min(settings.lab_file_max_bytes, settings.lab_expanded_max_bytes):
            raise LabDataError("数据文件大小超出限制")
        target = source / name
        raw.rename(target)
        paths = [target]
    entries = _validate_notebook_entries(source, paths, settings)
    manifest = [_store_file(db, settings, entry["source"], entry["path"], NOTEBOOK_ROLE, dataset=dataset)
                for entry in entries]
    formats: dict[str, int] = {}
    for entry in manifest:
        suffix = Path(entry["path"]).suffix.lower()
        formats[suffix] = formats.get(suffix, 0) + 1
    dataset.summary = {
        "schema_version": NOTEBOOK_SCHEMA_VERSION,
        "kind": "notebook_dataset",
        "file_count": len(manifest),
        "total_bytes": sum(entry["size_bytes"] for entry in manifest),
        "formats": dict(sorted(formats.items())),
        "root_entries": sorted({entry["path"].split("/")[0] for entry in manifest})[:100],
        "manifest_hash": hashlib.sha256(_canonical(sorted(
            (entry["path"], entry["sha256"]) for entry in manifest)).encode()).hexdigest(),
        "read_path": "/course",
        "workspace_path": "/work",
    }
    dataset.status, dataset.error = "ready", None
    db.flush()


def _precheck_notebook_zip(reader: "_StorageRangeReader", settings) -> None:
    """Fail a malicious archive at upload time using central-directory metadata.

    Full content validation still runs in the worker (``extract_zip``); this
    rejects traversal, links, duplicates, unsupported formats and claimed
    oversize before an obviously invalid upload is queued.
    """
    try:
        with zipfile.ZipFile(reader) as archive:
            infos = archive.infolist()
            if len(infos) > settings.lab_max_files:
                raise LabDataError("压缩包文件数量超出限制")
            if sum(info.file_size for info in infos) > settings.lab_expanded_max_bytes:
                raise LabDataError("压缩包展开大小超出限制")
            seen = set()
            files = 0
            for info in infos:
                name = info.orig_filename
                relative = safe_relative_path(name.rstrip("/") if info.is_dir() else name)
                if relative.casefold() in seen:
                    raise LabDataError("压缩包含重复文件路径")
                seen.add(relative.casefold())
                mode = info.external_attr >> 16
                kind = stat.S_IFMT(mode)
                if kind not in {0, stat.S_IFREG, stat.S_IFDIR} or info.flag_bits & 1:
                    raise LabDataError("不支持链接、特殊文件或加密压缩包")
                if info.is_dir():
                    if kind not in {0, stat.S_IFDIR}:
                        raise LabDataError("压缩包目录类型不一致")
                    continue
                if kind == stat.S_IFDIR or info.file_size > settings.lab_file_max_bytes:
                    raise LabDataError("压缩包单文件大小或类型无效")
                suffix = Path(relative).suffix.lower()
                if suffix not in NOTEBOOK_EXTENSIONS:
                    raise LabDataError("Notebook 数据集仅支持 CSV、TSV、TXT、JSON、NPY、NPZ、PNG、JPEG、GIF、WebP")
                files += 1
            if not files:
                raise LabDataError("Notebook 数据集至少需要一个数据文件")
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError,
            FileExistsError, NotADirectoryError, IsADirectoryError) as exc:
        raise LabDataError("无法读取有效的 ZIP 压缩包") from exc


def _precheck_notebook_npz(reader: "_StorageRangeReader", settings) -> None:
    try:
        with zipfile.ZipFile(reader) as archive:
            _validate_npz_archive(archive, settings)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as exc:
        raise LabDataError("NPZ 数据文件无效或已损坏") from exc


def _precheck_notebook_upload(settings, obj: StorageObject) -> None:
    """Immediate metadata/content-header check before a dataset version is queued."""
    filename = Path(obj.original_filename or "").name
    suffix = Path(filename).suffix.lower()
    size = int(obj.size_bytes or 0)
    storage = StorageService.from_settings(settings)
    reader = _StorageRangeReader(storage, StorageArea.DATASETS, obj.object_key, size)
    try:
        if suffix == ".zip":
            _precheck_notebook_zip(reader, settings)
        elif suffix == ".npy":
            _parse_npy_header(reader.read(min(size, MAX_NPY_HEADER_BYTES + 64)))
        elif suffix == ".npz":
            _precheck_notebook_npz(reader, settings)
        elif suffix in IMAGE_EXTENSIONS:
            inspect_image_stream(reader, size, suffix)
    except StorageError as exc:
        raise LabDataError("上传文件当前不可用") from exc


def _prepare_notebook_dataset_staged(
    settings,
    original_filename: str,
    raw: Path,
    source: Path,
    staged_keys: list[str],
) -> tuple[list[_StagedStorageFile], dict]:
    """Validate and upload raw teaching data verbatim without holding any DB lock."""
    if Path(original_filename or "").suffix.lower() == ".zip":
        paths = extract_zip(raw, source, settings)
    else:
        name = safe_original_filename(original_filename or "")
        suffix = Path(name).suffix.lower()
        if suffix not in NOTEBOOK_EXTENSIONS:
            raise LabDataError("Notebook 数据仅支持 CSV、TSV、TXT、JSON、NPY、NPZ、PNG、JPEG、GIF、WebP 或 ZIP")
        if raw.stat().st_size > min(settings.lab_file_max_bytes, settings.lab_expanded_max_bytes):
            raise LabDataError("数据文件大小超出限制")
        target = source / name
        raw.rename(target)
        paths = [target]
    entries = _validate_notebook_entries(source, paths, settings)
    staged_files = [
        _put_storage_file(
            settings,
            StorageArea.DATASETS,
            entry["source"],
            entry["path"],
            NOTEBOOK_ROLE,
            settings.lab_file_max_bytes,
            staged_keys,
        )
        for entry in entries
    ]
    formats: dict[str, int] = {}
    for item in staged_files:
        suffix = Path(item.logical_path).suffix.lower()
        formats[suffix] = formats.get(suffix, 0) + 1
    summary = {
        "schema_version": NOTEBOOK_SCHEMA_VERSION,
        "kind": "notebook_dataset",
        "file_count": len(staged_files),
        "total_bytes": sum(item.size_bytes for item in staged_files),
        "formats": dict(sorted(formats.items())),
        "root_entries": sorted({item.logical_path.split("/")[0] for item in staged_files})[:100],
        "manifest_hash": hashlib.sha256(
            _canonical(sorted((item.logical_path, item.sha256) for item in staged_files)).encode()
        ).hexdigest(),
        "read_path": "/course",
        "workspace_path": "/work",
    }
    return staged_files, summary


def validate_dataset(db: Session, dataset_id: int, settings, *, release_read_transaction=False) -> LabDatasetVersion:
    # Phase 1: non-locking metadata snapshot; the worker releases its read transaction before heavy I/O.
    initial = db.get(LabDatasetVersion, dataset_id)
    if initial is None:
        raise LabDataError("数据集不存在")
    if initial.status == "ready":
        return initial
    if initial.status not in {"queued", "validating"}:
        raise LabDataError("请重新上传修正后的数据集")
    task_type = initial.task_type
    config = copy.deepcopy(initial.config or {})
    raw_object_id = initial.raw_object_id
    phase2_error: Exception | None = None
    raw_snapshot: _RawObjectSnapshot | None = None
    try:
        raw_snapshot = _snapshot_raw_object(db, raw_object_id, settings, StorageArea.DATASETS)
    except LabDataError as exc:
        phase2_error = exc
    # Only the worker owns a known read-only transaction. Flushed caller writes
    # are still uncommitted even when db.new, db.dirty and db.deleted are empty.
    if release_read_transaction:
        db.rollback()

    # Phase 2: heavy file I/O (download, extract, index, zip, storage.put) outside the metadata lock.
    staged_keys: list[str] = []
    staged_files: list[_StagedStorageFile] = []
    summary: dict | None = None
    if phase2_error is None and raw_snapshot is not None:
        try:
            with TemporaryDirectory(prefix="dai-dataset-") as temp:
                work = Path(temp)
                raw = work / "raw-upload"
                _copy_raw_snapshot(raw_snapshot, raw, settings, StorageArea.DATASETS)
                source = work / "source"
                source.mkdir()
                if task_type == "notebook":
                    staged_files, summary = _prepare_notebook_dataset_staged(
                        settings, raw_snapshot.original_filename, raw, source, staged_keys
                    )
                else:
                    if Path(raw_snapshot.original_filename or "").suffix.lower() == ".zip":
                        paths = extract_zip(raw, source, settings)
                    else:
                        if raw.stat().st_size > min(settings.lab_file_max_bytes, settings.lab_expanded_max_bytes):
                            raise LabDataError("CSV 文件大小超出限制")
                        target = source / "data.csv"
                        raw.rename(target)
                        paths = [target]
                    with closing(sqlite3.connect(work / "samples.sqlite")) as index:
                        index.execute("CREATE TABLE samples (id TEXT PRIMARY KEY, label TEXT, payload TEXT, split TEXT, digest TEXT UNIQUE, file_path TEXT, rank TEXT)")
                        if task_type == "image_classification":
                            features = _load_images(index, source, paths, config)
                        else:
                            if len(paths) > 1 and {p.relative_to(source).as_posix() for p in paths} != {f"{s}.csv" for s in SPLITS}:
                                raise LabDataError("表格 ZIP 应包含一个 CSV 或 train.csv、validation.csv、test.csv")
                            if not paths or any(p.suffix.lower() != ".csv" for p in paths):
                                raise LabDataError("表格 ZIP 只能包含 CSV 文件")
                            features = _load_tabular(index, sorted(paths), config, task_type == "tabular_regression")
                        counts = _assign_splits(index, config)
                        classes = [] if task_type == "tabular_regression" else [row[0] for row in index.execute("SELECT DISTINCT label FROM samples ORDER BY label LIMIT 10001")]
                        if task_type != "tabular_regression" and (len(classes) < 2 or len(classes) > 10000):
                            raise LabDataError("分类数据需要 2 至 10000 个类别")
                        configured_classes = config.get("class_labels")
                        if configured_classes is not None:
                            if not isinstance(configured_classes, list) or any(not isinstance(label, (str, int)) for label in configured_classes):
                                raise LabDataError("class_labels 必须是类别值列表")
                            if set(map(str, configured_classes)) != set(classes):
                                raise LabDataError("配置的类别与数据标签不一致")
                        staged_files = _write_dataset_staged(settings, config, index, work, features, staged_keys)
                        summary = {
                            "splits": counts,
                            "sample_count": sum(counts.values()),
                            "feature_columns": features,
                            "class_labels": classes,
                            "seed": config.get("seed", 42),
                            "input_manifest": "samples.csv",
                            "labels_manifest": "labels.csv",
                        }
        except (LabDataError, UnicodeError, csv.Error, StorageLimitExceeded) as exc:
            _cleanup_staged_keys(settings, StorageArea.DATASETS, staged_keys)
            phase2_error = exc
        except Exception:
            _cleanup_staged_keys(settings, StorageArea.DATASETS, staged_keys)
            raise

    # Phase 3: short atomic lock transaction to verify state and persist metadata only.
    try:
        dataset = db.scalar(
            select(LabDatasetVersion)
            .where(LabDatasetVersion.id == dataset_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if dataset is None:
            _cleanup_staged_keys(settings, StorageArea.DATASETS, staged_keys)
            raise LabDataError("数据集不存在")
        if dataset.status == "ready":
            _cleanup_staged_keys(settings, StorageArea.DATASETS, staged_keys)
            return dataset
        if dataset.status not in {"queued", "validating"}:
            _cleanup_staged_keys(settings, StorageArea.DATASETS, staged_keys)
            raise LabDataError("请重新上传修正后的数据集")
        if phase2_error is not None:
            dataset.status = "failed"
            dataset.error = str(phase2_error)[:500] if isinstance(phase2_error, LabDataError) else "数据格式、编码或大小校验失败"
            db.flush()
            return dataset
        with db.begin_nested():
            _register_staged_files(db, settings, StorageArea.DATASETS, dataset.owner_id, staged_files, dataset=dataset)
            dataset.summary = summary
            dataset.status, dataset.error = "ready", None
            db.flush()
        return dataset
    except Exception:
        _cleanup_staged_keys(settings, StorageArea.DATASETS, staged_keys)
        raise


def _safe_destination(destination):
    path = Path(destination)
    if path.is_symlink():
        raise LabDataError("目标目录不能为符号链接")
    path.mkdir(parents=True, exist_ok=True)
    if any(path.iterdir()):
        raise LabDataError("资源只允许写入空目录")
    return path


def materialize_dataset(db: Session, dataset_id: int, split: str, destination, settings,
                        include_labels: bool = False) -> Path:
    """Trusted worker operation, NOT a user-authorized download API.

Use include_labels=True only for public training/validation or the trusted
scorer after inference ends. Student inference must never receive test labels.
"""
    if split not in SPLITS:
        raise LabDataError("无效数据分区")
    dataset = db.get(LabDatasetVersion, dataset_id)
    if dataset is None or dataset.status != "ready":
        raise LabDataError("数据集尚未通过校验")
    destination = _safe_destination(destination)
    roles = [f"{split}_input"] + ([f"{split}_labels"] if include_labels else [])
    files = db.scalars(select(LabFile).where(LabFile.dataset_version_id == dataset_id, LabFile.role.in_(roles))).all()
    for file in files:
        prefix = f"{split}/"
        if not file.path.startswith(prefix):
            raise LabDataError("数据清单分区不一致")
        relative = safe_relative_path(file.path[len(prefix):])
        _copy_object(db, file.object_id, destination / relative, settings, StorageArea.DATASETS)
    manifest = destination / "samples.csv"
    if not manifest.is_file():
        raise LabDataError("缺少样本清单")
    return manifest


def dataset_projection(dataset: LabDatasetVersion, *, teacher: bool = False) -> dict:
    result = {"id": dataset.id, "name": dataset.name, "task_type": dataset.task_type,
              "status": dataset.status, "summary": dataset.summary, "created_at": dataset.created_at}
    if teacher:
        result.update(config={key: value for key, value in dataset.config.items() if not key.startswith("_")},
                      error=dataset.error, owner_id=dataset.owner_id, sha256=dataset.sha256)
    return result


def _notebook_dataset(db: Session, dataset_id: int) -> LabDatasetVersion:
    dataset = db.get(LabDatasetVersion, dataset_id)
    if dataset is None or dataset.task_type != "notebook":
        raise LabDataError("Notebook 数据集不存在")
    if dataset.status != "ready":
        raise LabDataError("数据集尚未通过校验")
    return dataset


def dataset_files(db: Session, dataset_id: int) -> list[tuple[str, str, str]]:
    """Kernel-runtime mount contract for read-only ``/course``.

    Returns ``(path, object_key, sha256)`` in stable path order.  The runtime
    streams each object through ``StorageService`` (S3 included) and verifies
    the digest; original teaching-data paths and directory structure are kept.
    Raises ``LabDataError`` when the dataset is missing, not a Notebook dataset
    or not validated yet, so an unmountable course is never silently empty.
    """
    _notebook_dataset(db, dataset_id)
    rows = db.execute(
        select(LabFile.path, StorageObject.object_key, StorageObject.sha256)
        .join(StorageObject, StorageObject.id == LabFile.object_id)
        .where(LabFile.dataset_version_id == dataset_id, LabFile.role == NOTEBOOK_ROLE,
               StorageObject.status == "active")
        .order_by(LabFile.path)).all()
    if not rows:
        raise LabDataError("数据集文件清单为空")
    return [(path, object_key, sha256) for path, object_key, sha256 in rows]


def notebook_course_manifest(db: Session, dataset_id: int, *, limit: int | None = None) -> list[dict]:
    """Public ``/course`` file listing; object keys and owner IDs stay private."""
    _notebook_dataset(db, dataset_id)
    query = (select(LabFile.path, StorageObject.size_bytes, StorageObject.sha256)
             .join(StorageObject, StorageObject.id == LabFile.object_id)
             .where(LabFile.dataset_version_id == dataset_id, LabFile.role == NOTEBOOK_ROLE)
             .order_by(LabFile.path))
    if limit is not None:
        query = query.limit(max(0, int(limit)))
    return [{"path": path, "size_bytes": int(size or 0), "sha256": sha256, "course_path": "/course/" + path}
            for path, size, sha256 in db.execute(query).all()]


def notebook_manifest(db: Session, dataset_id: int, *, page: int = 1, page_size: int = 200) -> dict:
    """Teacher-visible ready-file manifest with stable identifiers."""
    _notebook_dataset(db, dataset_id)
    total = db.scalar(select(func.count()).select_from(LabFile).where(
        LabFile.dataset_version_id == dataset_id, LabFile.role == NOTEBOOK_ROLE)) or 0
    rows = db.execute(
        select(LabFile, StorageObject).join(StorageObject, StorageObject.id == LabFile.object_id)
        .where(LabFile.dataset_version_id == dataset_id, LabFile.role == NOTEBOOK_ROLE)
        .order_by(LabFile.path).offset((page - 1) * page_size).limit(page_size)).all()
    items = [{"id": file.id, "path": file.path, "size_bytes": int(obj.size_bytes or 0),
              "sha256": obj.sha256, "role": file.role} for file, obj in rows]
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "has_more": (page - 1) * page_size + len(items) < total}


def _course_quoted(path: str) -> str:
    return json.dumps("/course/" + path, ensure_ascii=False)


def notebook_read_examples(paths, *, limit: int = PREVIEW_MAX_EXAMPLES) -> list[dict]:
    """Copyable read snippets for the read-only ``/course`` mount."""
    examples = []
    for path in list(paths)[:limit]:
        suffix = Path(str(path)).suffix.lower()
        quoted = _course_quoted(str(path))
        if suffix == ".csv":
            code = f"import pandas as pd\nframe = pd.read_csv({quoted})"
        elif suffix == ".tsv":
            code = f'import pandas as pd\nframe = pd.read_csv({quoted}, sep="\\t")'
        elif suffix == ".txt":
            code = f'from pathlib import Path\ntext = Path({quoted}).read_text(encoding="utf-8")'
        elif suffix == ".json":
            code = ('import json\nfrom pathlib import Path\n'
                    f'payload = json.loads(Path({quoted}).read_text(encoding="utf-8"))')
        elif suffix == ".npy":
            code = f"import numpy as np\narray = np.load({quoted}, allow_pickle=False)"
        elif suffix == ".npz":
            code = (f"import numpy as np\nwith np.load({quoted}, allow_pickle=False) as arrays:\n"
                    "    print(arrays.files)")
        elif suffix in IMAGE_EXTENSIONS:
            code = f"from PIL import Image\nimage = Image.open({quoted})\nwidth, height = image.size"
        else:
            continue
        examples.append({"path": str(path), "course_path": "/course/" + str(path),
                         "format": suffix.lstrip("."), "code": code})
    return examples


def notebook_path_suggestions(paths, *, limit: int = PREVIEW_MAX_SUGGESTIONS) -> list[dict]:
    """Legacy ``./x.csv`` → read-only ``/course/x.csv`` migration hints."""
    return [{"old": "./" + str(path), "new": "/course/" + str(path),
             "message": f'数据文件位于只读挂载目录，将 "./{path}" 改为 "/course/{path}"'}
            for path in list(paths)[:limit]]


def dataset_file_for_download(db: Session, dataset_id: int, file_id: int):
    """Load a validated notebook data file for an authorized streaming download."""
    dataset = db.get(LabDatasetVersion, dataset_id)
    if dataset is None or dataset.task_type != "notebook":
        raise LabDataError("Notebook 数据集不存在")
    if dataset.status != "ready":
        raise LabDataError("数据集尚未通过校验")
    file = db.get(LabFile, file_id)
    if file is None or file.dataset_version_id != dataset.id or file.role != NOTEBOOK_ROLE:
        raise LabDataError("数据文件不存在")
    obj = db.get(StorageObject, file.object_id)
    if obj is None or obj.status != "active":
        raise LabDataError("数据文件当前不可用")
    return dataset, file, obj


def _preview_head(reader: _StorageRangeReader) -> tuple[bytes, bool]:
    length = min(reader.size, PREVIEW_MAX_BYTES)
    data = reader.read(length)
    return data, reader.size > len(data)


def _decode_preview_text(data: bytes) -> str:
    return data.decode("utf-8-sig", errors="replace")


def _preview_table(reader: _StorageRangeReader, suffix: str, rows: int) -> dict:
    data, truncated = _preview_head(reader)
    text = _decode_preview_text(data)
    delimiter = "," if suffix == ".csv" else "\t"
    lines = text.splitlines()
    if truncated and lines:
        lines = lines[:-1]
    try:
        parsed = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))
    except csv.Error:
        parsed = [line.split(delimiter) for line in lines]
    columns = [str(cell)[:PREVIEW_MAX_CELL_CHARS]
               for cell in (parsed[0][:PREVIEW_MAX_COLUMNS] if parsed else [])]
    body = [[str(cell)[:PREVIEW_MAX_CELL_CHARS] for cell in row[:PREVIEW_MAX_COLUMNS]]
            for row in parsed[1:rows + 1]]
    return {"kind": "table", "delimiter": delimiter, "columns": columns, "rows": body,
            "row_count": len(body), "total_rows": None if truncated else max(0, len(parsed) - 1),
            "truncated": truncated}


def _preview_text(reader: _StorageRangeReader, rows: int) -> dict:
    data, truncated = _preview_head(reader)
    lines = _decode_preview_text(data).splitlines()
    shown = lines[:rows]
    return {"kind": "text", "columns": ["行号", "内容"],
            "rows": [[str(index + 1), line[:PREVIEW_MAX_CELL_CHARS]] for index, line in enumerate(shown)],
            "row_count": len(shown), "total_rows": None if truncated else len(lines),
            "lines": [line[:PREVIEW_MAX_CELL_CHARS] for line in shown], "truncated": truncated}


def _preview_cell(value) -> str:
    if isinstance(value, str):
        return value[:PREVIEW_MAX_CELL_CHARS]
    try:
        return json.dumps(value, ensure_ascii=False)[:PREVIEW_MAX_CELL_CHARS]
    except (TypeError, ValueError):
        return str(value)[:PREVIEW_MAX_CELL_CHARS]


def _json_preview_table(payload, rows: int) -> tuple[list, list, int | None]:
    if isinstance(payload, list):
        if payload and all(isinstance(item, dict) for item in payload):
            columns = []
            for item in payload[:rows]:
                for key in item:
                    value = str(key)[:PREVIEW_MAX_CELL_CHARS]
                    if value not in columns:
                        columns.append(value)
                    if len(columns) >= PREVIEW_MAX_COLUMNS:
                        break
            return columns, [[_preview_cell(item.get(column)) for column in columns]
                              for item in payload[:rows]], len(payload)
        return ["value"], [[_preview_cell(item)] for item in payload[:rows]], len(payload)
    if isinstance(payload, dict):
        return (["key", "value"],
                [[str(key)[:PREVIEW_MAX_CELL_CHARS], _preview_cell(value)]
                 for key, value in list(payload.items())[:rows]], len(payload))
    return ["value"], [[_preview_cell(payload)]], 1


def _json_preview_summary(payload) -> dict:
    summary: dict = {"type": type(payload).__name__}
    if isinstance(payload, dict):
        summary.update(length=len(payload), keys=[str(key)[:200] for key in list(payload)[:100]])
    elif isinstance(payload, list):
        summary.update(length=len(payload),
                       item_types=sorted({type(item).__name__ for item in payload[:200]}))
    elif isinstance(payload, (int, float, bool)) or payload is None:
        summary.update(value=payload)
    else:
        summary.update(value=str(payload)[:200])
    try:
        summary["preview"] = json.dumps(payload, ensure_ascii=False)[:4000]
    except (TypeError, ValueError):
        summary["preview"] = None
    return summary


def _preview_json(reader: _StorageRangeReader, rows: int) -> dict:
    data, truncated = _preview_head(reader)
    text = _decode_preview_text(data)
    if truncated:
        head_lines = text.splitlines()[:rows]
        return {"kind": "json", "columns": ["内容"],
                "rows": [[line[:PREVIEW_MAX_CELL_CHARS]] for line in head_lines],
                "row_count": len(head_lines), "total_rows": None, "truncated": True,
                "head": text[:4000],
                "note": "JSON 文件较大，仅展示开头；请在 Notebook 中通过 /course 完整读取"}
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise LabDataError("JSON 数据文件无法解析") from exc
    columns, body, total = _json_preview_table(payload, rows)
    return {"kind": "json", "truncated": False, **_json_preview_summary(payload),
            "columns": columns, "rows": body, "row_count": len(body), "total_rows": total}


def _preview_npy(reader: _StorageRangeReader) -> dict:
    prefix = reader.read(min(reader.size, MAX_NPY_HEADER_BYTES + 64))
    header = _parse_npy_header(prefix)
    return {"kind": "ndarray", "shape": header["shape"], "dtype": header["dtype"],
            "fortran_order": header["fortran_order"], "columns": [], "rows": [],
            "row_count": 0, "total_rows": None, "truncated": False}


def _preview_npz(reader: _StorageRangeReader) -> dict:
    arrays = []
    total = 0
    try:
        with zipfile.ZipFile(reader) as archive:
            names = archive.namelist()
            total = len(names)
            for name in names[:MAX_NPZ_PREVIEW_ARRAYS]:
                with archive.open(name) as member:
                    prefix = member.read(MAX_NPY_HEADER_BYTES + 64)
                header = _parse_npy_header(prefix, source=f"NPZ 成员 {name}")
                arrays.append({"name": name, "shape": header["shape"], "dtype": header["dtype"]})
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as exc:
        raise LabDataError("NPZ 数据文件无法解析") from exc
    return {"kind": "npz", "arrays": arrays, "total_arrays": total,
            "columns": [], "rows": [], "row_count": 0, "total_rows": None,
            "truncated": total > MAX_NPZ_PREVIEW_ARRAYS}


def preview_dataset_file(db: Session, dataset_id: int, file_id: int, settings, *,
                         rows: int = PREVIEW_MAX_ROWS) -> dict:
    """Bounded, non-executing preview of one ready notebook data file.

    Text/JSON previews read at most 256 KiB and always return the shared
    ``columns/rows/total_rows/truncated`` table contract.  ``total_rows`` is
    ``None`` when the file was truncated (the exact count is unknown without
    scanning the whole object).  NumPy metadata is parsed with
    ``allow_pickle=False`` semantics (object dtypes are rejected). Images are
    header-inspected for dimensions only; pixels are never decoded.

    Note: JSON preview reads only the prefix of large files, so a truncated
    JSON document is reported as ``truncated=True`` with a text head instead of
    an error.
    """
    dataset, file, obj = dataset_file_for_download(db, dataset_id, file_id)
    size = int(obj.size_bytes or 0)
    suffix = Path(file.path).suffix.lower()
    storage = StorageService.from_settings(settings)
    reader = _StorageRangeReader(storage, StorageArea.DATASETS, obj.object_key, size)
    rows = min(max(1, int(rows)), PREVIEW_MAX_ROWS)
    try:
        if suffix in {".csv", ".tsv"}:
            result = _preview_table(reader, suffix, rows)
        elif suffix == ".txt":
            result = _preview_text(reader, rows)
        elif suffix == ".json":
            result = _preview_json(reader, rows)
        elif suffix == ".npy":
            result = _preview_npy(reader)
        elif suffix == ".npz":
            result = _preview_npz(reader)
        elif suffix in IMAGE_EXTENSIONS:
            width, height = inspect_image_stream(reader, size, suffix)
            result = {"kind": "image", "width": width, "height": height,
                      "columns": [], "rows": [], "row_count": 0, "total_rows": None,
                      "truncated": False}
        else:
            raise LabDataError("该格式不支持预览")
    except StorageError as exc:
        raise LabDataError("数据文件当前不可用") from exc
    return {"dataset_id": dataset.id,
            "file": {"id": file.id, "path": file.path, "size_bytes": size, "sha256": obj.sha256},
            "format": suffix.lstrip("."), "course_path": "/course/" + file.path, **result}


def notebook_dataset_public(db: Session, dataset_id: int, *, file_limit: int = 500) -> dict | None:
    """Read model for learner overview pages: public files plus read hints."""
    dataset = db.get(LabDatasetVersion, dataset_id)
    if dataset is None or dataset.task_type != "notebook" or dataset.status != "ready":
        return None
    files = notebook_course_manifest(db, dataset_id, limit=file_limit)
    paths = [item["path"] for item in files]
    return {"id": dataset.id, "name": dataset.name, "task_type": dataset.task_type,
            "status": dataset.status, "summary": dataset.summary, "files": files,
            "file_count": int(dataset.summary.get("file_count", len(files))) if isinstance(dataset.summary, dict) else len(files),
            "files_truncated": isinstance(dataset.summary, dict) and int(dataset.summary.get("file_count", 0)) > len(files),
            "read_path": "/course", "workspace_path": "/work",
            "read_examples": notebook_read_examples(paths),
            "path_suggestions": notebook_path_suggestions(paths)}


def register_artifact_upload(db: Session, owner_id: int, filename: str, stream: BinaryIO,
                             code_snapshot: dict, settings, *, record_id=None, assessment_id=None,
                             source="external", require_predict=True) -> LabArtifact:
    if Path(filename).suffix.lower() != ".zip":
        raise LabDataError("成果上传需要 ZIP 文件")
    if source not in {"external", "reference"} or not isinstance(code_snapshot, dict):
        raise LabDataError("成果来源或代码快照无效")
    remaining = _artifact_budget(db, record_id, settings, creating=True)
    try:
        obj = _put_object(db, settings, StorageArea.ARTIFACTS, stream, filename, owner_id,
                          min(settings.lab_upload_max_bytes, remaining))
    except StorageLimitExceeded as exc:
        raise LabDataError("成果上传超过单次上传限制或本实验剩余存储额度") from exc
    artifact = LabArtifact(owner_id=owner_id, record_id=record_id, assessment_id=assessment_id, source=source,
                           raw_object_id=obj.id, code_snapshot=json.loads(_canonical(code_snapshot)), status="queued")
    db.add(artifact)
    db.flush()
    return artifact


@dataclass(frozen=True)
class PreparedArtifactUpload:
    object_key: str
    backend: str
    filename: str
    size_bytes: int
    sha256: str
    etag: str | None


def discard_prepared_artifact(prepared, settings):
    """Physical cleanup runs after metadata rollback, never under policy locks."""
    try:
        StorageService.from_settings(settings).delete(StorageArea.ARTIFACTS, prepared.object_key)
    except Exception:
        # Reconciliation also discovers these unbound physical objects.
        logging.getLogger(__name__).warning('Artifact staging cleanup deferred: %s', prepared.object_key)


def prepare_artifact_upload(filename, stream, settings, *, max_bytes):
    """Copy and hash untrusted bytes without any application DB transaction."""
    if Path(filename).suffix.lower() != '.zip':
        raise LabDataError('成果上传需要 ZIP 文件')
    storage = StorageService.from_settings(settings)
    key = f'artifacts/{uuid.uuid4().hex}'
    reader = _DigestReader(stream)
    try:
        physical = storage.put(StorageArea.ARTIFACTS, key, reader, max_bytes=max_bytes)
    except Exception:
        discard_prepared_artifact(PreparedArtifactUpload(key, storage.backend_name, '', 0, '', None), settings)
        raise
    return PreparedArtifactUpload(key, storage.backend_name, Path(filename).name[:255],
                                  physical.size, reader.digest.hexdigest(), physical.etag)


def bind_prepared_artifact(db, owner_id, prepared, settings, *, record_id, assessment_id):
    """Bind previously copied bytes only after current scope/quota admission."""
    remaining = _artifact_budget(db, record_id, settings, creating=True)
    if prepared.size_bytes > min(settings.lab_upload_max_bytes, remaining):
        raise LabDataError('成果上传超过单次上传限制或本实验剩余存储额度')
    service = StorageObjectService(db, StorageService.from_settings(settings))
    obj = service.create_staging(namespace='lab-artifacts', object_key=prepared.object_key,
        backend=prepared.backend, original_filename=prepared.filename, created_by_id=owner_id,
        size_bytes=prepared.size_bytes, sha256=prepared.sha256, etag=prepared.etag,
        metadata_json={'storage_area': StorageArea.ARTIFACTS.value})
    service.activate(obj.id, size_bytes=prepared.size_bytes, sha256=prepared.sha256, etag=prepared.etag)
    artifact = LabArtifact(owner_id=owner_id, record_id=record_id, assessment_id=assessment_id,
                           source='external', raw_object_id=obj.id, code_snapshot={}, status='queued')
    db.add(artifact); db.flush()
    return artifact


def _lock_artifact_record(db, record_id):
    """Same record-before-artifact lock order as formal submission admission."""
    if record_id is None:
        return
    from app.models import ExperimentRecord, LabRecord
    locked = db.execute(update(LabRecord).where(LabRecord.record_id == record_id)
                        .values(generation=LabRecord.generation)).rowcount
    if not locked:
        # Existing manual-only records have no LabRecord yet.
        locked = db.execute(update(ExperimentRecord).where(ExperimentRecord.id == record_id)
                            .values(record_revision=ExperimentRecord.record_revision)).rowcount
        if not locked:
            raise LabDataError("成果关联的实验记录不存在")


def _artifact_budget(db, record_id, settings, *, creating=False, check_pending=True):
    """Serialize admission with a no-op row UPDATE; do not change grade generation."""
    quota = getattr(settings, "lab_artifact_quota_bytes", 2 * 1024 * 1024 * 1024)
    if record_id is None:
        return quota
    _lock_artifact_record(db, record_id)
    condition = (LabArtifact.record_id == record_id) & (LabArtifact.status != "deleted")
    artifacts = db.scalars(select(LabArtifact).where(condition).with_for_update()
                           .execution_options(populate_existing=True)).all()
    if creating:
        if len(artifacts) >= MAX_ARTIFACTS_PER_RECORD:
            raise LabDataError("每个实验最多保留 20 份成果，请先删除未被提交引用的成果")
        if check_pending and any(row.status in ('queued', 'validating') for row in artifacts):
            raise LabDataError("已有成果等待校验，请等待完成后再上传或训练")
    # Current locking reads avoid a stale RR count/size after waiting for
    # another upload. Stream file metadata instead of loading large manifests.
    raw_ids = [row.raw_object_id for row in artifacts if row.raw_object_id]
    artifact_ids = [row.id for row in artifacts]
    objects = select(StorageObject.id, StorageObject.size_bytes).outerjoin(LabFile, LabFile.object_id == StorageObject.id).where(
        or_(StorageObject.id.in_(raw_ids), LabFile.artifact_id.in_(artifact_ids))).distinct().with_for_update()
    used = sum(int(size or 0) for _, size in db.execute(objects.execution_options(yield_per=1000)))
    remaining = quota - used
    if remaining <= 0:
        raise LabDataError("本实验成果存储额度已用尽，请先删除未被提交引用的成果")
    return remaining


def _validate_source_files(files):
    sources = [path for path in files if path.suffix.lower() in {".py", ".ipynb"}]
    if sum(path.stat().st_size for path in sources) > MAX_SOURCE_BYTES:
        raise LabDataError("成果中的 Python 与 Notebook 源文件合计不能超过 2 MiB")
    for path in sources:
        try:
            raw = path.read_text(encoding="utf-8")
        except UnicodeError as exc:
            raise LabDataError("Python 和 Notebook 源文件必须使用 UTF-8 编码") from exc
        if "\x00" in raw:
            raise LabDataError("源文件不能包含空字节")
        if path.suffix.lower() != ".ipynb":
            continue
        try:
            notebook = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise LabDataError("Notebook 必须是有效的 JSON 文档") from exc
        if not isinstance(notebook, dict) or not isinstance(notebook.get("cells"), list) or len(notebook["cells"]) > 1000:
            raise LabDataError("Notebook 必须包含 cells 列表，且最多 1000 个单元格")
        for cell in notebook["cells"]:
            if not isinstance(cell, dict) or cell.get("cell_type") not in {"code", "markdown", "raw"}:
                raise LabDataError("Notebook 单元格类型无效")
            source = cell.get("source")
            if not isinstance(source, str) and not (isinstance(source, list) and all(isinstance(line, str) for line in source)):
                raise LabDataError("Notebook 单元格 source 必须是文本或文本列表")


def _archive_directory(db, artifact, directory, settings, require_predict):
    files = regular_files(directory, settings)
    if sum(path.stat().st_size for path in files) > _artifact_budget(db, artifact.record_id, settings):
        raise LabDataError("解包后成果超过本实验剩余存储额度（原始包与归档文件均计入）")
    _validate_source_files(files)
    paths = {p.relative_to(directory).as_posix() for p in files}
    if not files or (require_predict and "predict.py" not in paths):
        raise LabDataError("模型成果必须在根目录提供 predict.py")
    if not artifact.code_snapshot and not any(p.endswith(".ipynb") or (p.endswith(".py") and p != "predict.py") for p in paths):
        raise LabDataError("成果必须包含训练代码或 Notebook")
    manifest = []
    for path in files:
        relative = path.relative_to(directory).as_posix()
        role = "code" if path.suffix.lower() in {".py", ".ipynb"} else "output"
        manifest.append(_store_file(db, settings, path, relative, role, artifact=artifact))
    artifact.manifest_hash = hashlib.sha256(_canonical(sorted(manifest, key=lambda item: item["path"])).encode()).hexdigest()
    artifact.status, artifact.error = "ready", None
    db.flush()


def validate_artifact(db: Session, artifact_id: int, settings, *, require_predict=True,
                      release_read_transaction=False) -> LabArtifact:
    # Phase 1: non-locking metadata snapshot; the worker releases its read transaction before heavy I/O.
    initial = db.get(LabArtifact, artifact_id)
    if initial is None:
        raise LabDataError("成果不存在")
    if initial.status == "ready":
        return initial
    if initial.status not in {"queued", "validating"} or initial.raw_object_id is None:
        raise LabDataError("请重新上传修正后的成果")
    record_id = initial.record_id
    has_code_snapshot = bool(initial.code_snapshot)
    raw_object_id = initial.raw_object_id
    phase2_error: Exception | None = None
    raw_snapshot: _RawObjectSnapshot | None = None
    try:
        raw_snapshot = _snapshot_raw_object(db, raw_object_id, settings, StorageArea.ARTIFACTS)
    except LabDataError as exc:
        phase2_error = exc
    # Only the worker owns a known read-only transaction. Flushed caller writes
    # are still uncommitted even when db.new, db.dirty and db.deleted are empty.
    if release_read_transaction:
        db.rollback()

    # Phase 2: download, extract, validate source files & upload to storage outside the metadata lock.
    staged_keys: list[str] = []
    staged_files: list[_StagedStorageFile] = []
    total_expanded_bytes = 0
    manifest_hash: str | None = None
    if phase2_error is None and raw_snapshot is not None:
        try:
            with TemporaryDirectory(prefix="dai-artifact-") as temp:
                work = Path(temp)
                raw = work / "raw.zip"
                _copy_raw_snapshot(raw_snapshot, raw, settings, StorageArea.ARTIFACTS)
                directory = work / "files"
                extract_zip(raw, directory, settings)
                files = regular_files(directory, settings)
                total_expanded_bytes = sum(path.stat().st_size for path in files)
                _validate_source_files(files)
                paths = {p.relative_to(directory).as_posix() for p in files}
                if not files or (require_predict and "predict.py" not in paths):
                    raise LabDataError("模型成果必须在根目录提供 predict.py")
                if not has_code_snapshot and not any(
                    p.endswith(".ipynb") or (p.endswith(".py") and p != "predict.py") for p in paths
                ):
                    raise LabDataError("成果必须包含训练代码或 Notebook")
                manifest: list[dict] = []
                for path in files:
                    relative = path.relative_to(directory).as_posix()
                    role = "code" if path.suffix.lower() in {".py", ".ipynb"} else "output"
                    staged = _put_storage_file(
                        settings,
                        StorageArea.ARTIFACTS,
                        path,
                        relative,
                        role,
                        settings.lab_file_max_bytes,
                        staged_keys,
                    )
                    staged_files.append(staged)
                    manifest.append(
                        {
                            "path": relative,
                            "sha256": staged.sha256,
                            "size_bytes": staged.size_bytes,
                            "role": role,
                        }
                    )
                manifest_hash = hashlib.sha256(
                    _canonical(sorted(manifest, key=lambda item: item["path"])).encode()
                ).hexdigest()
        except (LabDataError, StorageLimitExceeded) as exc:
            _cleanup_staged_keys(settings, StorageArea.ARTIFACTS, staged_keys)
            phase2_error = exc
        except Exception:
            _cleanup_staged_keys(settings, StorageArea.ARTIFACTS, staged_keys)
            raise

    # Phase 3: short atomic lock transaction (record -> artifact) for quota check and metadata commit.
    try:
        if record_id is not None:
            _lock_artifact_record(db, record_id)
        artifact = db.scalar(
            select(LabArtifact)
            .where(LabArtifact.id == artifact_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if artifact is None:
            _cleanup_staged_keys(settings, StorageArea.ARTIFACTS, staged_keys)
            raise LabDataError("成果不存在")
        if artifact.status == "ready":
            _cleanup_staged_keys(settings, StorageArea.ARTIFACTS, staged_keys)
            return artifact
        if artifact.status not in {"queued", "validating"} or artifact.raw_object_id is None:
            _cleanup_staged_keys(settings, StorageArea.ARTIFACTS, staged_keys)
            raise LabDataError("请重新上传修正后的成果")
        if phase2_error is not None:
            artifact.status, artifact.error = "failed", str(phase2_error)[:500]
            db.flush()
            return artifact
        try:
            with db.begin_nested():
                if total_expanded_bytes > _artifact_budget(db, artifact.record_id, settings):
                    raise LabDataError("解包后成果超过本实验剩余存储额度（原始包与归档文件均计入）")
                _register_staged_files(
                    db,
                    settings,
                    StorageArea.ARTIFACTS,
                    artifact.owner_id,
                    staged_files,
                    artifact=artifact,
                )
                artifact.manifest_hash = manifest_hash
                artifact.status, artifact.error = "ready", None
                db.flush()
        except (LabDataError, StorageLimitExceeded) as exc:
            _cleanup_staged_keys(settings, StorageArea.ARTIFACTS, staged_keys)
            artifact.status, artifact.error = "failed", str(exc)[:500]
            db.flush()
        return artifact
    except Exception:
        _cleanup_staged_keys(settings, StorageArea.ARTIFACTS, staged_keys)
        raise


def archive_artifact(db: Session, owner_id: int, directory, code_snapshot: dict, settings, *,
                     record_id=None, assessment_id=None, run_id=None, source="platform", require_predict=True) -> LabArtifact:
    if source not in {"platform", "reference"}:
        raise LabDataError("本地归档成果来源无效")
    # Platform outputs become ready within this transaction; a separately
    # queued upload must not discard a completed training run's result.
    _artifact_budget(db, record_id, settings, creating=True, check_pending=False)
    artifact = LabArtifact(owner_id=owner_id, record_id=record_id, assessment_id=assessment_id,
                           run_id=run_id, source=source, code_snapshot=json.loads(_canonical(code_snapshot)), status="queued")
    db.add(artifact)
    db.flush()
    _archive_directory(db, artifact, Path(directory), settings, require_predict)
    return artifact


def materialize_artifact(db: Session, artifact_id: int, destination, settings) -> Path:
    artifact = db.get(LabArtifact, artifact_id)
    if artifact is None or artifact.status != "ready":
        raise LabDataError("成果尚未通过校验")
    destination = _safe_destination(destination)
    manifest = []
    for file in db.scalars(select(LabFile).where(LabFile.artifact_id == artifact_id).order_by(LabFile.path)):
        relative = safe_relative_path(file.path)
        _copy_object(db, file.object_id, destination / relative, settings, StorageArea.ARTIFACTS)
        obj = db.get(StorageObject, file.object_id)
        manifest.append({"path": relative, "sha256": obj.sha256, "size_bytes": obj.size_bytes, "role": file.role})
    if hashlib.sha256(_canonical(sorted(manifest, key=lambda item: item["path"])).encode()).hexdigest() != artifact.manifest_hash:
        raise LabDataError("成果清单完整性校验失败")
    return destination


def artifact_files(db, artifact_id, *, page=1, page_size=50):
    query = select(LabFile, StorageObject).join(StorageObject, LabFile.object_id == StorageObject.id).where(LabFile.artifact_id == artifact_id)
    total = db.scalar(select(func.count()).select_from(LabFile).where(LabFile.artifact_id == artifact_id))
    rows = db.execute(query.order_by(LabFile.path).offset((page-1)*page_size).limit(page_size))
    items = [{"id":file.id,"path":file.path,"size_bytes":obj.size_bytes,"sha256":obj.sha256,"role":file.role} for file,obj in rows]
    return {"items":items,"total":total,"page":page,"page_size":page_size}


def artifact_projection(db, artifact: LabArtifact) -> dict:
    return _artifact_summary(artifact, artifact_files(db, artifact.id))


def artifact_summaries(db, artifacts):
    """First page per artifact, not 20 individual count/list pairs."""
    if not artifacts:
        return []
    previews = {a.id: {"total": 0, "items": []} for a in artifacts}
    ranked = select(
        LabFile.id, LabFile.artifact_id, LabFile.path, LabFile.role, LabFile.object_id,
        func.count().over(partition_by=LabFile.artifact_id).label("file_count"),
        func.row_number().over(partition_by=LabFile.artifact_id,
                               order_by=LabFile.path).label("position"),
    ).where(LabFile.artifact_id.in_(previews.keys())).subquery()
    rows = db.execute(
        select(ranked, StorageObject.size_bytes, StorageObject.sha256)
        .join(StorageObject, StorageObject.id == ranked.c.object_id)
        .where(ranked.c.position <= 50)
        .order_by(ranked.c.artifact_id, ranked.c.position)
    ).mappings()
    for row in rows:
        preview = previews[row["artifact_id"]]
        preview["total"] = row["file_count"]
        preview["items"].append({k: row[k] for k in ("id", "path", "size_bytes", "sha256", "role")})
    return [_artifact_summary(a, previews[a.id]) for a in artifacts]


def _artifact_summary(artifact, files):
    return {"id": artifact.id, "record_id": artifact.record_id, "assessment_id": artifact.assessment_id,
            "run_id": artifact.run_id, "source": artifact.source, "status": artifact.status,
            "manifest_hash": artifact.manifest_hash, "error": artifact.error, "files": files["items"],
            "file_count": files["total"], "files_truncated": files["total"] > len(files["items"]),
            "created_at": artifact.created_at, "log_trust": "platform" if artifact.source == "platform" else "student_provided"}


def delete_unsubmitted_artifact(db: Session, artifact_id: int, user, settings) -> LabArtifact:
    """Unbind an unused artifact; retention-aware storage GC owns byte deletion.

This transaction never removes physical data or retires shared objects. Once
committed, the existing reconciler discovers newly unreferenced objects and
the collector rechecks all business references before deleting their bytes.
"""
    from app.errors import api_error
    from app.models import AuditEvent, LabAssessment, LabRun, LabSubmission

    artifact = db.get(LabArtifact, artifact_id)
    if artifact is None:
        raise api_error(404, "LAB_ARTIFACT_NOT_FOUND", "成果不存在")
    if user.role != "admin" and artifact.owner_id != user.id:
        raise api_error(403, "LAB_ARTIFACT_FORBIDDEN", "只能删除本人的未提交成果")
    _lock_artifact_record(db, artifact.record_id)
    # Publishers lock the assessment first. Match their order for references,
    # including generated baseline artifacts that exist only in run.result.
    reference_runs = select(LabRun.id).where(or_(
        LabRun.artifact_id == artifact_id, LabRun.result["artifact_id"].as_integer() == artifact_id))
    assessments = db.scalars(select(LabAssessment).where(or_(
        LabAssessment.config["reference_artifact_id"].as_integer() == artifact_id,
        LabAssessment.validation_run_id.in_(reference_runs)))
        .order_by(LabAssessment.id).with_for_update().execution_options(populate_existing=True)).all()
    # An UPDATE also serializes the subsequent latest-state read on SQLite.
    db.execute(update(LabArtifact).where(LabArtifact.id == artifact_id).values(status=LabArtifact.status))
    db.refresh(artifact)
    if artifact.status == "deleted":
        return artifact
    referenced_submission = db.scalar(select(LabSubmission.submission_id).where(LabSubmission.artifact_id == artifact_id).limit(1))
    active_run = db.scalar(select(LabRun.id).where(LabRun.status.in_(["queued", "running", "recovering"]), or_(
        LabRun.artifact_id == artifact_id,
        LabRun.snapshot["assessment_config"]["reference_artifact_id"].as_integer() == artifact_id)).limit(1))
    if referenced_submission or active_run or any(row.status == "published" for row in assessments):
        raise api_error(409, "LAB_ARTIFACT_IN_USE", "成果已被提交、运行任务或已发布的参考试评引用，不能删除")
    object_ids = set(db.scalars(select(LabFile.object_id).where(LabFile.artifact_id == artifact_id)))
    if artifact.raw_object_id is not None:
        object_ids.add(artifact.raw_object_id)
    previous_status = artifact.status
    db.execute(delete(LabFile).where(LabFile.artifact_id == artifact_id))
    artifact.raw_object_id = None
    artifact.status = "deleted"
    db.add(AuditEvent(actor_id=user.id, action="lab.artifact.delete", target_type="lab_artifact",
        target_id=str(artifact.id), changes={"previous_status": previous_status,
            "manifest_hash": artifact.manifest_hash, "detached_object_ids": sorted(object_ids)}))
    db.flush()
    return artifact
