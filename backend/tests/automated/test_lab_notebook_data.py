"""Notebook raw teaching-data closure: upload, validation, preview, access.

The tests use real storage (local temporary area), real SQLAlchemy models and
the real API client.  No uploaded bytes are executed and NumPy data is never
unpickled anywhere in the ingestion/preview path.
"""
from __future__ import annotations

import io
import json
import struct
import zipfile
import zlib

import pytest
from sqlalchemy import select

import app.models.lab  # Register shared control tables before create_all.
from app.models import LabAssessment, LabDatasetVersion, LabFile, StorageObject
from app.services import lab_data_service as data
from app.services.lab_archive import LabDataError
from app.services.lab_data_service import (
    dataset_files, notebook_course_manifest, notebook_dataset_public, notebook_manifest,
    notebook_path_suggestions, notebook_read_examples, preview_dataset_file,
    register_dataset_upload, validate_dataset,
)
from app.storage import StorageLimitExceeded
from conftest import create_user
from lab_test_support import headers, make_case, record


def _zip(files, compression=zipfile.ZIP_DEFLATED):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=compression) as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    stream.seek(0)
    return stream


def _png(value=0):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, value, 0, 0]))) + chunk(b"IEND", b""))


def _npy(descr="<f8", shape=(2, 3), fortran_order=False):
    """Build a valid .npy header without importing numpy (object dtype too)."""
    body = repr({"descr": descr, "fortran_order": fortran_order, "shape": tuple(shape)}) + "\n"
    raw = body.encode("latin1")
    padding = (64 - (10 + len(raw)) % 64) % 64
    padded = raw + b" " * padding
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(padded)) + padded + b"\x00" * 16


def _csv_text(rows=5):
    return "sample_id,sepal_length,species\n" + "".join(f"{i},{i / 10},setosa\n" for i in range(rows))


@pytest.fixture()
def owner(db_session_factory):
    return create_user(db_session_factory, "notebook-data-owner", "teacher")


def _dataset(db, owner, settings, *, files=None, filename="teaching.zip", config=None, name="教学数据"):
    body = _zip(files or {"iris.csv": _csv_text()}) if filename.lower().endswith(".zip") else io.BytesIO(bytes(files))
    row = register_dataset_upload(db, owner.id, name, "notebook", config or {}, filename, body, settings)
    db.commit()
    validate_dataset(db, row.id, settings)
    db.commit()
    return row


def _failed_dataset(db, owner, settings, files):
    row = register_dataset_upload(db, owner.id, "bad", "notebook", {}, "teaching.zip",
                                  _zip(files), settings)
    db.commit()
    validate_dataset(db, row.id, settings)
    db.commit()
    assert row.status == "failed" and row.error
    assert not db.scalars(select(LabFile).where(LabFile.dataset_version_id == row.id)).all()
    return row


def test_zip_roundtrip_preserves_paths_and_mount_contract(db_session_factory, owner, test_settings):
    files = {"iris.csv": _csv_text(20), "images/flower.png": _png(1),
             "docs/notes.txt": "第一行\n第二行\n".encode()}
    with db_session_factory() as db:
        dataset = _dataset(db, owner, test_settings, files=files)
        assert dataset.status == "ready", dataset.error
        summary = dataset.summary
        assert summary["file_count"] == 3
        assert summary["formats"] == {".csv": 1, ".png": 1, ".txt": 1}
        assert summary["total_bytes"] == sum(len(body) for body in files.values())
        assert len(summary["manifest_hash"]) == 64
        assert summary["read_path"] == "/course" and summary["workspace_path"] == "/work"

        mounted = dataset_files(db, dataset.id)
        assert [path for path, _, _ in mounted] == sorted(files)
        for path, object_key, digest in mounted:
            file = db.scalar(select(LabFile).where(LabFile.dataset_version_id == dataset.id,
                                                   LabFile.path == path))
            obj = db.get(StorageObject, file.object_id)
            assert object_key == obj.object_key and digest == obj.sha256
            assert file.role == "notebook_data"

        manifest = notebook_manifest(db, dataset.id, page=1, page_size=2)
        assert manifest["total"] == 3 and manifest["has_more"] is True and len(manifest["items"]) == 2
        course = notebook_course_manifest(db, dataset.id)
        assert [item["path"] for item in course] == sorted(files)
        assert course[0]["course_path"] == "/course/" + course[0]["path"]

        examples = notebook_read_examples([item["path"] for item in course])
        by_path = {item["path"]: item["code"] for item in examples}
        assert 'pd.read_csv("/course/iris.csv")' in by_path["iris.csv"]
        assert 'Image.open("/course/images/flower.png")' in by_path["images/flower.png"]
        assert 'Path("/course/docs/notes.txt").read_text' in by_path["docs/notes.txt"]
        suggestions = {item["old"]: item["new"] for item in notebook_path_suggestions(
            [item["path"] for item in course])}
        assert suggestions["./iris.csv"] == "/course/iris.csv"
        assert suggestions["./docs/notes.txt"] == "/course/docs/notes.txt"

        public = notebook_dataset_public(db, dataset.id)
        assert public["file_count"] == 3 and len(public["files"]) == 3
        assert "object_key" not in public["files"][0] and "id" not in public["files"][0]


def test_single_csv_upload_keeps_original_name(db_session_factory, owner, test_settings):
    with db_session_factory() as db:
        dataset = _dataset(db, owner, test_settings,
                           files=_csv_text(8).encode(), filename="iris.csv")
        assert dataset.status == "ready", dataset.error
        assert dataset.summary["file_count"] == 1
        assert dataset_files(db, dataset.id)[0][0] == "iris.csv"


@pytest.mark.parametrize("path", ["../escape.csv", "/etc/data.csv", "a\\b.csv", "a/../../x.csv", "C:/x.csv"])
def test_upload_precheck_rejects_zip_path_traversal(db_session_factory, owner, test_settings, path):
    if zipfile.ZipInfo(path).filename != path:
        pytest.skip("The host ZIP writer normalizes this fixture name")
    with db_session_factory() as db:
        with pytest.raises(LabDataError, match="路径"):
            register_dataset_upload(db, owner.id, "unsafe", "notebook", {}, "teaching.zip",
                                    _zip({path: "a\n1\n"}), test_settings)
        assert db.scalar(select(LabDatasetVersion).where(LabDatasetVersion.name == "unsafe")) is None


def test_upload_precheck_rejects_zip_link_duplicate_empty_and_non_data_file(db_session_factory, owner, test_settings):
    link = io.BytesIO()
    with zipfile.ZipFile(link, "w") as archive:
        info = zipfile.ZipInfo("link.csv")
        info.create_system = 3
        info.external_attr = (0o120777) << 16
        archive.writestr(info, "/etc/passwd")

    duplicate = io.BytesIO()
    with zipfile.ZipFile(duplicate, "w") as archive:
        archive.writestr("a.csv", "x\n1\n")
        archive.writestr("A.csv", "y\n2\n")

    with db_session_factory() as db:
        for stream in (link, duplicate):
            stream.seek(0)
            with pytest.raises(LabDataError):
                register_dataset_upload(db, owner.id, "unsafe", "notebook", {}, "teaching.zip",
                                        stream, test_settings)
            db.rollback()
        for files in ({}, {"runner.py": "print('never run')"}, {"archive.tar": b"not-a-zip-member"}):
            with pytest.raises(LabDataError):
                register_dataset_upload(db, owner.id, "unsafe", "notebook", {}, "teaching.zip",
                                        _zip(files), test_settings)
            db.rollback()


def test_upload_precheck_enforces_expansion_file_count_and_file_size_limits(db_session_factory, owner, test_settings):
    small = test_settings.model_copy(update={"lab_expanded_max_bytes": 64})
    limited = test_settings.model_copy(update={"lab_max_files": 2})
    per_file = test_settings.model_copy(update={"lab_file_max_bytes": 8})
    with db_session_factory() as db:
        for settings, files in (
                (small, {"data.csv": "x\n" + "1\n" * 200}),
                (limited, {f"file-{index}.csv": "x\n1\n" for index in range(3)}),
                (per_file, {"data.csv": "x\n" + "1\n" * 20})):
            with pytest.raises(LabDataError):
                register_dataset_upload(db, owner.id, "limited", "notebook", {}, "teaching.zip",
                                        _zip(files), settings)
            db.rollback()
        # The streaming upload limit is enforced before any bytes are committed.
        upload = test_settings.model_copy(update={"lab_upload_max_bytes": 10})
        with pytest.raises(StorageLimitExceeded):
            register_dataset_upload(db, owner.id, "big", "notebook", {}, "iris.csv",
                                    io.BytesIO(b"x" * 4096), upload)
        assert db.scalar(select(LabDatasetVersion).where(LabDatasetVersion.name == "big")) is None


def test_object_numpy_payload_is_rejected_but_numeric_arrays_preview(db_session_factory, owner, test_settings, monkeypatch):
    # Upload-time precheck rejects object arrays immediately.
    with db_session_factory() as db, pytest.raises(LabDataError, match="对象"):
        register_dataset_upload(db, owner.id, "objects", "notebook", {}, "objects.npy",
                                io.BytesIO(_npy("|O", (2,))), test_settings)
    # Extraction-time validation rejects the same payload even if the precheck
    # is bypassed (defense in depth, e.g. an object array hidden inside a ZIP).
    monkeypatch.setattr(data, "_precheck_notebook_upload", lambda settings, obj: None)
    with db_session_factory() as db:
        object_row = _failed_dataset(db, owner, test_settings, {"objects.npy": _npy("|O", (2,))})
        assert "对象" in object_row.error
        _failed_dataset(db, owner, test_settings, {
            "bad.npz": _zip({"member.npy": _npy("|O", (1,))},
                            compression=zipfile.ZIP_STORED).getvalue()})

        dataset = _dataset(db, owner, test_settings, files={
            "features.npy": _npy("<f8", (150, 4)),
            "matrices.npz": _zip({"a.npy": _npy("<f8", (3, 2)),
                                  "labels.npy": _npy("|i8", (150,))},
                                 compression=zipfile.ZIP_STORED).getvalue()})
        assert dataset.status == "ready", dataset.error
        files = {file.path: file for file in db.scalars(
            select(LabFile).where(LabFile.dataset_version_id == dataset.id))}
        array_preview = preview_dataset_file(db, dataset.id, files["features.npy"].id, test_settings)
        assert array_preview["kind"] == "ndarray"
        assert array_preview["shape"] == [150, 4] and array_preview["dtype"] == "<f8"
        npz_preview = preview_dataset_file(db, dataset.id, files["matrices.npz"].id, test_settings)
        assert npz_preview["kind"] == "npz" and npz_preview["total_arrays"] == 2
        assert {item["name"] for item in npz_preview["arrays"]} == {"a.npy", "labels.npy"}


def test_image_and_json_validation_and_safe_preview(db_session_factory, owner, test_settings, monkeypatch):
    broken = bytearray(_png(1))
    broken[:8] = b"NOTAPNG!"
    with db_session_factory() as db, pytest.raises(LabDataError, match="PNG"):
        register_dataset_upload(db, owner.id, "broken", "notebook", {}, "broken.png",
                                io.BytesIO(bytes(broken)), test_settings)
    # ZIP members are content-validated during extraction.
    monkeypatch.setattr(data, "_precheck_notebook_upload", lambda settings, obj: None)
    with db_session_factory() as db:
        corrupted = _failed_dataset(db, owner, test_settings, {"broken.png": bytes(broken)})
        assert "PNG" in corrupted.error
        invalid_json = _failed_dataset(db, owner, test_settings, {"data.json": b"{not-json"})
        assert "JSON" in invalid_json.error

        dataset = _dataset(db, owner, test_settings, files={
            "images/one.png": _png(2),
            "meta.json": json.dumps({"count": 150, "labels": ["a", "b"]}).encode(),
            "table.csv": _csv_text(30),
            "notes.txt": "第一行\n第二行\n".encode(),
        })
        assert dataset.status == "ready", dataset.error
        files = {file.path: file for file in db.scalars(
            select(LabFile).where(LabFile.dataset_version_id == dataset.id))}
        image = preview_dataset_file(db, dataset.id, files["images/one.png"].id, test_settings)
        assert image["kind"] == "image" and (image["width"], image["height"]) == (1, 1)
        payload = preview_dataset_file(db, dataset.id, files["meta.json"].id, test_settings)
        assert payload["kind"] == "json" and payload["type"] == "dict"
        assert payload["keys"] == ["count", "labels"]
        table = preview_dataset_file(db, dataset.id, files["table.csv"].id, test_settings, rows=5)
        assert table["columns"] == ["sample_id", "sepal_length", "species"]
        assert len(table["rows"]) == 5 and table["truncated"] is False
        text = preview_dataset_file(db, dataset.id, files["notes.txt"].id, test_settings)
        assert text["lines"][:2] == ["第一行", "第二行"]


def test_preview_is_bounded_for_large_text_and_json(db_session_factory, owner, test_settings):
    large_text = ("line-内容\n" * 40_000).encode()
    large_json = json.dumps({"rows": list(range(40_000))}).encode()
    assert len(large_json) > data.PREVIEW_MAX_BYTES
    with db_session_factory() as db:
        dataset = _dataset(db, owner, test_settings, files={"big.txt": large_text, "big.json": large_json})
        assert dataset.status == "ready", dataset.error
        files = {file.path: file for file in db.scalars(
            select(LabFile).where(LabFile.dataset_version_id == dataset.id))}
        text = preview_dataset_file(db, dataset.id, files["big.txt"].id, test_settings)
        assert text["truncated"] is True and len(text["lines"]) <= data.PREVIEW_MAX_ROWS
        payload = preview_dataset_file(db, dataset.id, files["big.json"].id, test_settings)
        assert payload["kind"] == "json" and payload["truncated"] is True and payload["head"]


def test_mount_contract_rejects_unvalidated_and_non_notebook_datasets(db_session_factory, owner, test_settings):
    with db_session_factory() as db:
        pending = register_dataset_upload(db, owner.id, "pending", "notebook", {}, "iris.csv",
                                          io.BytesIO(_csv_text().encode()), test_settings)
        db.commit()
        with pytest.raises(LabDataError, match="尚未通过校验"):
            dataset_files(db, pending.id)
        with pytest.raises(LabDataError, match="尚未通过校验"):
            notebook_course_manifest(db, pending.id)
        assert notebook_dataset_public(db, pending.id) is None

        tabular = register_dataset_upload(
            db, owner.id, "table", "tabular_classification", {}, "data.csv",
            io.BytesIO(("sample_id,value,label\n" + "".join(f"{i},{i},{i % 2}\n" for i in range(6))).encode()),
            test_settings)
        db.commit()
        validate_dataset(db, tabular.id, test_settings)
        db.commit()
        assert tabular.status == "ready"
        with pytest.raises(LabDataError, match="Notebook 数据集不存在"):
            dataset_files(db, tabular.id)


def test_upload_api_creates_validation_run_and_serves_manifest(client, db_session_factory, test_settings):
    teacher = create_user(db_session_factory, "notebook-api-teacher", "teacher")
    other = create_user(db_session_factory, "notebook-api-other", "teacher")
    response = client.post("/api/v1/labs/notebook-datasets",
                           data={"name": "Iris 教学数据"},
                           files={"file": ("iris.zip", _zip({"iris.csv": _csv_text(15), "readme.txt": "说明\n"}).getvalue(),
                                           "application/zip")},
                           headers=headers(teacher, test_settings))
    assert response.status_code == 202, response.text
    created = response.json()
    assert created["task_type"] == "notebook" and created["status"] == "queued"
    assert created["validation_run_id"]
    dataset_id = created["id"]
    from app.models import LabRun
    from app.services.lab_processing import process_run
    from app.services.lab_queue import claim_run

    with db_session_factory() as db:
        run = db.get(LabRun, created["validation_run_id"])
        assert run.kind == "dataset_validate" and run.dataset_id == dataset_id
        claimed = claim_run(db, test_settings)
        assert claimed is not None and claimed[0] == run.id
    process_run(db_session_factory, *claimed, test_settings)
    with db_session_factory() as db:
        assert db.get(LabRun, created["validation_run_id"]).status == "succeeded"

    detail = client.get(f"/api/v1/labs/notebook-datasets/{dataset_id}",
                        headers=headers(teacher, test_settings))
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "ready"
    assert body["manifest"]["total"] == 2
    assert len(body["files"]) == 2 and body["files_truncated"] is False
    assert {file["path"]: file["kind"] for file in body["files"]} == {"iris.csv": "csv", "readme.txt": "txt"}
    assert body["checksum"] and body["error"] is None
    assert body["read_examples"] and body["path_suggestions"]

    listing = client.get("/api/v1/labs/notebook-datasets", headers=headers(teacher, test_settings))
    assert listing.status_code == 200 and listing.json()["total"] == 1
    assert client.get(f"/api/v1/labs/notebook-datasets/{dataset_id}",
                      headers=headers(other, test_settings)).status_code == 404
    # Invalid extensions are rejected before the bytes are stored.
    rejected = client.post("/api/v1/labs/notebook-datasets",
                           data={"name": "bad"},
                           files={"file": ("run.py", b"print('never executed')", "text/x-python")},
                           headers=headers(teacher, test_settings))
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "LAB_INVALID_DATASET"


def test_download_and_preview_permissions(client, db_session_factory, test_settings):
    case = make_case(db_session_factory, test_settings)
    with db_session_factory() as db:
        dataset = _dataset(db, case.teacher, test_settings, files={"iris.csv": _csv_text(12),
                                                                   "images/one.png": _png(3)})
        dataset_id = dataset.id
        assessment = db.get(LabAssessment, case.assessment_id)
        assessment.config = {**assessment.config, "dataset_id": dataset_id, "task_type": "notebook"}
        db.commit()
        files = {file.path: file.id for file in db.scalars(
            select(LabFile).where(LabFile.dataset_version_id == dataset_id))}
    row = record(client, case, test_settings)
    assert row["id"]

    teacher = headers(case.teacher, test_settings)
    other_teacher = headers(case.other_teacher, test_settings)
    student = headers(case.student, test_settings)
    download = client.get(f"/api/v1/labs/notebook-datasets/{dataset_id}/files/{files['iris.csv']}",
                          headers=teacher)
    assert download.status_code == 200, download.text
    assert download.content == _csv_text(12).encode()
    assert "attachment" in download.headers["content-disposition"]
    assert client.get(f"/api/v1/labs/notebook-datasets/{dataset_id}/files/{files['iris.csv']}",
                      headers=other_teacher).status_code == 403

    # A learner without a bound experiment record never reaches the bytes.
    stranger = create_user(db_session_factory, "notebook-data-stranger", "student")
    assert client.get(f"/api/v1/labs/notebook-datasets/{dataset_id}/files/{files['iris.csv']}",
                      headers=headers(stranger, test_settings)).status_code == 403
    # A bound learner of the published experiment may read public data.
    assert client.get(f"/api/v1/labs/notebook-datasets/{dataset_id}/files/{files['iris.csv']}",
                      headers=student).status_code == 200

    preview = client.post(f"/api/v1/labs/notebook-datasets/{dataset_id}/preview",
                          json={"file_id": files["images/one.png"], "row_limit": 20},
                          headers=teacher)
    assert preview.status_code == 200, preview.text
    assert preview.json()["kind"] == "image" and preview.json()["width"] == 1
    assert {key for key in ("columns", "rows", "total_rows", "truncated")} <= preview.json().keys()
    assert client.post(f"/api/v1/labs/notebook-datasets/{dataset_id}/preview",
                       json={"file_id": files["images/one.png"], "row_limit": 20},
                       headers=student).status_code == 403


def test_lab_disabled_blocks_notebook_dataset_api(app, client, db_session_factory, test_settings):
    from app.config import get_settings
    app.dependency_overrides[get_settings] = lambda: test_settings.model_copy(update={"lab_enabled": False})
    teacher = create_user(db_session_factory, "notebook-disabled-teacher", "teacher")
    response = client.get("/api/v1/labs/notebook-datasets", headers=headers(teacher, test_settings))
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "LAB_DISABLED"


def test_upload_api_rejects_malicious_archive_and_object_numpy_immediately(client, db_session_factory, test_settings):
    teacher = create_user(db_session_factory, "notebook-precheck-teacher", "teacher")
    auth = headers(teacher, test_settings)

    def upload(filename, body):
        return client.post("/api/v1/labs/notebook-datasets",
                           files={"file": (filename, body, "application/octet-stream")},
                           headers=auth)

    traversal = upload("evil.zip", _zip({"../evil.csv": "x", "iris.csv": _csv_text()}).getvalue())
    assert traversal.status_code == 422, traversal.text
    assert traversal.json()["detail"]["code"] == "LAB_INVALID_DATASET"
    duplicate = io.BytesIO()
    with zipfile.ZipFile(duplicate, "w") as archive:
        archive.writestr("iris.csv", "a\n")
        archive.writestr("iris.csv", "b\n")
    assert upload("duplicate.zip", duplicate.getvalue()).status_code == 422
    objects = upload("objects.npy", _npy("|O", (2,)))
    assert objects.status_code == 422
    assert "pickle" in objects.text.lower() or "对象" in objects.text
    assert not client.get("/api/v1/labs/notebook-datasets", headers=auth).json()["items"]
