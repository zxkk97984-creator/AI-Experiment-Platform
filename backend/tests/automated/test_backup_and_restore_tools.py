"""备份、异机同步校验、隔离恢复与对账工具回归（专项 04）。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import backup_consistent  # noqa: E402
import backup_integrity  # noqa: E402
import backup_sync_and_verify  # noqa: E402
import reconcile_storage  # noqa: E402
import reconcile_teaching_data  # noqa: E402
import restore_isolated  # noqa: E402
import verify_offsite_restore  # noqa: E402


def _write_prunable_point(target: Path, name: str, *, instance_id: str, created_at: str) -> Path:
    point = target / name
    payload = b"select 1;\n"
    (point / "database").mkdir(parents=True)
    (point / "database" / "mysql.sql").write_bytes(payload)
    manifest = {
        "apiVersion": "dai.recovery-point/v1",
        "recovery_point_id": name,
        "created_at": created_at,
        "instance_id": instance_id,
        "database": {"engine": "sqlite"},
        "redis": {"strategy": "not_captured"},
        "encryption": {"required": False, "algorithm": "none", "key_ref": None},
        "files": [{
            "area": "database",
            "relative_path": "database/mysql.sql",
            "sha256": hashlib.sha256(payload).hexdigest(),
            "size": len(payload),
            "encrypted": False,
        }],
        "total_plaintext_bytes": len(payload),
    }
    manifest["manifest_self_sha256"] = backup_integrity.canonical_manifest_digest(manifest)
    (point / "recovery-point-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    return point


def _make_sqlite(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, role TEXT, status TEXT, session_version INTEGER DEFAULT 1);
            CREATE TABLE teaching_classes (id INTEGER PRIMARY KEY, academic_term_id INTEGER, code TEXT, name TEXT, status TEXT, updated_at TEXT);
            INSERT INTO users (username, role, status, session_version) VALUES ('s1', 'student', 'active', 1);
            INSERT INTO users (username, role, status, session_version) VALUES ('t1', 'teacher', 'active', 1);
            INSERT INTO teaching_classes (id, academic_term_id, code, name, status, updated_at)
                VALUES (1, 1, 'C1', '历史教学班', 'active', '2026-12-01T00:00:00+00:00');
        """)
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def key_file(tmp_path):
    key = bytes(range(32))
    path = tmp_path / "backup.key"
    path.write_text(base64.b64encode(key).decode("ascii"), encoding="utf-8")
    return path, key


def _create_point(tmp_path, key_file, *, extra_files=2, rp_id="rp-test-1"):
    db_path = tmp_path / "source.db"
    _make_sqlite(db_path)
    files_dir = tmp_path / "studio"
    files_dir.mkdir()
    (files_dir / "demo.txt").write_text("hello recovery", encoding="utf-8")
    (files_dir / "nested").mkdir()
    (files_dir / "nested" / "asset.bin").write_bytes(b"\x00\x01\x02" * 64)
    out_dir = tmp_path / "backup"
    args = SimpleNamespace(
        output_dir=str(out_dir), manifest_out=None, database_url=f"sqlite:///{db_path}",
        redis_url=None, skip_redis=True, files=[f"studio={files_dir}"],
        encrypt_key_file=str(key_file[0]), encrypt_key_env=None, key_version="k1",
        require_encryption=True, instance_id="inst-test", recovery_point_id=rp_id,
        baseline=None, rpo_minutes=15,
    )
    result = backup_consistent.create_recovery_point(args)
    assert result["ok"] is True
    assert result["encrypted"] is True
    manifest = json.loads((out_dir / "recovery-point-manifest.json").read_text(encoding="utf-8"))
    # 开启加密后说明目录内不得残留明文数据库转储
    assert not any((out_dir / "database").glob("*.sql"))
    assert not any((out_dir / "database").glob("*.sqlite"))
    return out_dir, manifest, db_path, files_dir


def test_encrypted_recovery_point_roundtrip(tmp_path, key_file):
    out_dir, manifest, db_path, files_dir = _create_point(tmp_path, key_file)
    assert manifest["recovery_point_id"] == "rp-test-1"
    assert manifest["database"]["engine"] == "sqlite"
    assert manifest["encryption"] == {"required": True, "algorithm": "AES-256-GCM", "key_ref": "k1"}
    assert manifest["redis"]["strategy"] == "not_captured"
    # 没有明文源码/答案文件落入备份：全部为 .enc 且摘要匹配
    enc_files = list(out_dir.rglob("*.enc"))
    assert len(enc_files) == 3  # sqlite + demo + asset（清单不加密）
    for entry in manifest["files"]:
        assert entry["encrypted"] is True
        assert entry["relative_path"].endswith(".enc")
        assert len(entry["sha256"]) == 64
    verify = backup_sync_and_verify.verify_files(manifest, out_dir, key_file[1], sample_restore=True)
    assert verify["ok"] is True and verify["verified_files"] == len(manifest["files"])
    assert verify["sample_restore"] is not None


def test_detects_corruption_wrong_key_and_missing_file(tmp_path, key_file):
    out_dir, manifest, _, _ = _create_point(tmp_path, key_file)
    # 错误密钥
    wrong = bytes(32)
    bad_key = backup_sync_and_verify.verify_files(manifest, out_dir, wrong)
    assert bad_key["ok"] is False and any("解密失败" in e for e in bad_key["errors"])
    # 未提供密钥
    no_key = backup_sync_and_verify.verify_files(manifest, out_dir, None)
    assert no_key["ok"] is False and any("缺少解密密钥" in e for e in no_key["errors"])
    # 文件损坏
    first_enc = next(out_dir.rglob("*.enc"))
    original = first_enc.read_bytes()
    first_enc.write_bytes(original[:-1] + bytes([original[-1] ^ 0xFF]))
    corrupt = backup_sync_and_verify.verify_files(manifest, out_dir, key_file[1])
    assert corrupt["ok"] is False
    first_enc.write_bytes(original)
    # 缺失文件
    first_enc.unlink()
    missing = backup_sync_and_verify.verify_files(manifest, out_dir, key_file[1])
    assert missing["ok"] is False and any("缺少文件" in e for e in missing["errors"])


def test_chain_continuity_and_previous_version_retention(tmp_path, key_file):
    prev = {"recovery_point_id": "rp-0", "database": {"engine": "mysql", "binlog_end": {"file": "binlog.000002", "pos": 900}},
            "encryption": {"required": True}, "files": []}
    good = {"recovery_point_id": "rp-1", "database": {"engine": "mysql", "binlog_start": {"file": "binlog.000002", "pos": 950}},
            "encryption": {"required": True}, "files": []}
    gap = {"recovery_point_id": "rp-2", "database": {"engine": "mysql", "binlog_start": {"file": "binlog.000005", "pos": 4}},
           "encryption": {"required": True}, "files": []}
    missing = {"recovery_point_id": "rp-3", "database": {"engine": "mysql"}, "encryption": {"required": True}, "files": []}
    assert backup_sync_and_verify.verify_chain(good, prev)["ok"] is True
    assert backup_sync_and_verify.verify_chain(gap, prev)["ok"] is False
    assert backup_sync_and_verify.verify_chain(missing, prev)["ok"] is False

    # 本地异机目标：同步并保留当前与上一恢复点，仅删除更早的已验证点
    target_dir = tmp_path / "offsite"
    for index, name in enumerate(("rp-0", "rp-old", "rp-test-1")):
        _write_prunable_point(
            target_dir, name, instance_id="default",
            created_at=f"2026-12-2{index}T00:00:00+00:00",
        )
    result = backup_sync_and_verify.prune_local(target_dir, keep_point_ids={"rp-test-1", "rp-0"})
    assert result["removed"] == ["rp-old"]
    assert (target_dir / "rp-0").exists() and (target_dir / "rp-test-1").exists()
    # 损坏/未验证的恢复点不会被自动清理
    tampered = _write_prunable_point(
        tmp_path / "offsite2", "rp-tampered", instance_id="default",
        created_at="2026-12-19T00:00:00+00:00",
    )
    (tampered / "database" / "mysql.sql").write_bytes(b"tampered-content")
    result = backup_sync_and_verify.prune_local(
        tmp_path / "offsite2", keep_point_ids={"rp-current"},
        instance_id="default", retain=0,
    )
    assert result["removed"] == []
    assert any(item.startswith("rp-tampered:") for item in result["kept_unverified"])
    assert tampered.exists()


def test_restore_rejects_unsafe_target_and_restores_isolated(tmp_path, key_file):
    out_dir, manifest, source_db, files_dir = _create_point(tmp_path, key_file)
    manifest_path = out_dir / "recovery-point-manifest.json"
    target_dir = tmp_path / "restore-target"
    target_db = tmp_path / "restored-isolated.db"
    # 缺少确认与安全标记：拒绝
    unsafe_args = SimpleNamespace(
        manifest=str(manifest_path), base_dir=str(out_dir), target_dir=str(target_dir),
        target_database_url="mysql+pymysql://u:p@localhost/prod_platform",
        key_file=str(key_file[0]), key_env=None,
        confirm_isolated_target=False, confirm_consumers_paused=False,
        audit_only=False, invalidate_sessions=False, keep_sessions=False,
        redis_data_dir=None, api_url=None, report_token_env="X",
    )
    report = restore_isolated.run_restore(unsafe_args)
    assert report["ok"] is False and len(report["errors"]) >= 2
    assert not target_dir.exists() or not any(target_dir.iterdir())

    restored_dir = tmp_path / "restore-ok"
    target_db = tmp_path / "restore-drill.db"
    ok_args = SimpleNamespace(
        manifest=str(manifest_path), base_dir=str(out_dir), target_dir=str(restored_dir),
        target_database_url=f"sqlite:///{target_db}",
        key_file=str(key_file[0]), key_env=None,
        confirm_isolated_target=True, confirm_consumers_paused=True,
        audit_only=False, invalidate_sessions=False, keep_sessions=False,
        redis_data_dir=None, api_url=None, report_token_env="X",
    )
    report = restore_isolated.run_restore(ok_args)
    assert report["ok"] is True, report.get("errors")
    assert report["files"]["restored_count"] == len(manifest["files"])
    restored_studio = restored_dir / "files" / "studio" / "demo.txt"
    assert restored_studio.read_text(encoding="utf-8") == "hello recovery"
    assert (restored_dir / "files" / "studio" / "nested" / "asset.bin").read_bytes() == b"\x00\x01\x02" * 64
    # Redis 未恢复 → 旧会话整体失效（session_version 递增）
    audit = report["post_restore_audit"]
    assert audit["sessions"]["old_sessions_revoked"] is True
    assert audit["sessions"]["invalidated_users"] == 2
    conn = sqlite3.connect(str(target_db))
    try:
        versions = [row[0] for row in conn.execute("SELECT session_version FROM users")]
        assert versions == [2, 2]
    finally:
        conn.close()
    # 重跑对同一非空目标目录拒绝
    again = restore_isolated.run_restore(ok_args)
    assert again["ok"] is False


def test_reconcile_teaching_data_classification(tmp_path):
    baseline = {
        "tables": {
            "submissions": {
                "spec": {"revision": "result_revision", "unique": ("question_id", "student_id"),
                         "state_order": {"pending": 0, "queued": 1, "grading": 2, "completed": 3}},
                "records": {
                    "1": {"question_id": 1, "student_id": 1, "score": 100, "result_revision": 3, "status": "completed", "finished_at": "2026-12-01T10:00:00+00:00"},
                    "2": {"question_id": 1, "student_id": 2, "score": 50, "result_revision": 2, "status": "completed", "finished_at": "2026-12-01T10:00:00+00:00"},
                    "3": {"question_id": 1, "student_id": 3, "score": 20, "result_revision": 1, "status": "completed", "finished_at": "2026-12-20T10:00:00+00:00"},
                    "4": {"question_id": 1, "student_id": 4, "score": 10, "result_revision": 1, "status": "completed", "finished_at": "2026-12-01T09:00:00+00:00"},
                },
                "duplicates": {},
            }
        },
        "files": {"studio/a.txt": {"sha256": "aaa", "size": 3, "mtime": "2026-12-01T00:00:00+00:00"}},
    }
    restored = {
        "tables": {
            "submissions": {
                "spec": {"revision": "result_revision", "unique": ("question_id", "student_id"),
                         "state_order": {"pending": 0, "queued": 1, "grading": 2, "completed": 3}},
                "records": {
                    "1": {"question_id": 1, "student_id": 1, "score": 100, "result_revision": 2, "status": "graded", "finished_at": "2026-12-01T10:00:00+00:00"},
                    "2": {"question_id": 1, "student_id": 2, "score": 50, "result_revision": 2, "status": "queued", "finished_at": "2026-12-01T10:00:00+00:00"},
                },
                "duplicates": {"1|1": ["9", "10"]},
            }
        },
        "files": {"studio/a.txt": {"sha256": "bbb", "size": 3, "mtime": "2026-12-01T00:00:00+00:00"}},
    }
    report = reconcile_teaching_data.compare_snapshots(
        baseline, restored, allow_loss_since="2026-12-15T00:00:00+00:00")
    assert report["ok"] is False
    cats = {d["category"] for d in report["blocking_diffs"]}
    assert {"version_regression", "state_conflict", "duplicate_record", "file_hash_mismatch", "missing_record"} <= cats
    # 2026-12-20 的记录在允许损失窗口内，不算阻断缺失
    missing3 = [d for d in report["diffs"] if d["table"] == "submissions" and d.get("id") == "3"]
    assert missing3 and missing3[0]["severity"] == "allowed_loss"
    # 同一基准修复后复测通过
    repaired = {
        "tables": {"submissions": {
            "spec": baseline["tables"]["submissions"]["spec"],
            "records": {k: dict(v) for k, v in baseline["tables"]["submissions"]["records"].items()},
            "duplicates": {},
        }},
        "files": baseline["files"],
    }
    ok = reconcile_teaching_data.compare_snapshots(baseline, repaired, allow_loss_since="2026-12-15T00:00:00+00:00")
    assert ok["ok"] is True


def test_offsite_restore_drill_measures_rpo_rto(tmp_path, key_file):
    db_path = tmp_path / "drill-source.db"
    _make_sqlite(db_path)
    files_dir = tmp_path / "studio"
    files_dir.mkdir()
    (files_dir / "demo.txt").write_text("hello recovery", encoding="utf-8")
    backup_dir = tmp_path / "backup"
    backup_consistent.create_recovery_point(SimpleNamespace(
        output_dir=str(backup_dir), manifest_out=None, database_url=f"sqlite:///{db_path}",
        redis_url=None, skip_redis=True, files=[f"studio={files_dir}"],
        encrypt_key_file=str(key_file[0]), encrypt_key_env=None, key_version="k1",
        require_encryption=True, instance_id="inst-drill", recovery_point_id="rp-drill",
        baseline=None, rpo_minutes=15,
    ))
    # 源端在备份后新增了一条记录，构成 RPO 窗口内的合法损失
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("INSERT INTO teaching_classes (id, academic_term_id, code, name, status, updated_at) "
                     "VALUES (2, 1, 'C2', '备份后新班', 'active', '2026-12-29T10:00:00+00:00')")
        conn.commit()
    finally:
        conn.close()
    baseline = reconcile_teaching_data.snapshot_database(f"sqlite:///{db_path}")
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(json.dumps(baseline, ensure_ascii=False), encoding="utf-8")
    target_dir = tmp_path / "drill-restore"
    target_db = tmp_path / "drill-restored.db"
    result = verify_offsite_restore.run_drill(SimpleNamespace(
        manifest=str(backup_dir / "recovery-point-manifest.json"), base_dir=str(backup_dir),
        previous_manifest=None, target_dir=str(target_dir), target_database_url=f"sqlite:///{target_db}",
        key_file=str(key_file[0]), key_env=None,
        confirm_isolated_target=True, confirm_consumers_paused=True,
        invalidate_sessions=False, keep_sessions=False, redis_data_dir=None,
        source_snapshot=str(baseline_path), allow_loss_since="2026-12-29T09:55:00+00:00",
        restored_snapshot_out=str(tmp_path / "restored.json"),
        rpo_minutes=15.0, rto_minutes=120.0, api_url=None, report_token_env="X",
    ))
    assert result["ok"] is True, result["errors"]
    assert result["rpo"]["measured_loss_seconds"] is not None
    assert result["rpo"]["within_target"] is True
    assert result["rto"]["within_target"] is True
    assert result["reconciliation"]["ok"] is True
    assert result["reconciliation"]["counts"]["blocking"] == 0
    assert any(c["name"] == "old_sessions_revoked" and c["ok"] for c in result["checks"])


def test_prune_respects_instance_and_retained_points(tmp_path):
    target = tmp_path / "offsite"
    for name, inst, created in [
        ("rp-a", "inst-1", "2026-12-20T00:00:00+00:00"),
        ("rp-b", "inst-1", "2026-12-21T00:00:00+00:00"),
        ("rp-c", "inst-1", "2026-12-22T00:00:00+00:00"),
        ("rp-foreign", "inst-2", "2026-12-19T00:00:00+00:00"),
        ("rp-broken", "inst-1", "2026-12-18T00:00:00+00:00"),
        ("rp-tampered", "inst-1", "2026-12-17T00:00:00+00:00"),
    ]:
        _write_prunable_point(target, name, instance_id=inst, created_at=created)
    (target / "rp-broken" / "recovery-point-manifest.json").write_text("not-json", encoding="utf-8")
    (target / "rp-tampered" / "database" / "mysql.sql").write_bytes(b"broken-bytes")
    result = backup_sync_and_verify.prune_local(
        target, keep_point_ids={"rp-c", "rp-b"}, prefix=None, instance_id="inst-1", retain=2,
    )
    assert sorted(result["removed"]) == ["rp-a"]
    assert (target / "rp-b").exists() and (target / "rp-c").exists()
    assert (target / "rp-foreign").exists() and (target / "rp-broken").exists()
    assert (target / "rp-tampered").exists()


def test_encrypted_archive_integrity_and_fail_closed_backup(tmp_path, key_file):
    out_dir, manifest, _, _ = _create_point(tmp_path, key_file)
    key = key_file[1]
    encrypted_files = sorted(out_dir.rglob("*.enc"))
    assert encrypted_files
    target = encrypted_files[0]
    original = target.read_bytes()
    # 末尾追加垃圾数据必须被发现
    target.write_bytes(original + b"garbage")
    report = backup_sync_and_verify.verify_files(manifest, out_dir, key, sample_restore=False)
    assert report["ok"] is False
    with pytest.raises(ValueError):
        backup_consistent.decrypt_file(target, tmp_path / "trailing.bin", key)
    # 截断密文也必须被发现
    target.write_bytes(original[:-1])
    report = backup_sync_and_verify.verify_files(manifest, out_dir, key, sample_restore=False)
    assert report["ok"] is False
    target.write_bytes(original)

    # 清单被篡改（未同步更新自校验摘要）必须被拒绝
    tampered = json.loads(json.dumps(manifest))
    tampered["files"][0]["sha256"] = "0" * 64
    tampered_path = tmp_path / "tampered-manifest.json"
    tampered_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        backup_sync_and_verify.load_manifest(tampered_path)
    verify = backup_sync_and_verify.verify_files(tampered, out_dir, key)
    assert verify["ok"] is False
    assert any("自校验" in error for error in verify["errors"])

    # 空清单/无数据库条目不得通过
    empty_manifest = {"recovery_point_id": "empty", "files": []}
    assert backup_sync_and_verify.verify_files(empty_manifest, out_dir, key)["ok"] is False
    empty_path = tmp_path / "empty-manifest.json"
    empty_path.write_text(json.dumps(empty_manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        backup_sync_and_verify.load_manifest(empty_path)

    # 请求归档的目录缺失时必须失败，且不残留明文数据库转储或清单
    missing_out = tmp_path / "missing-backup"
    with pytest.raises(FileNotFoundError):
        backup_consistent.create_recovery_point(SimpleNamespace(
            output_dir=str(missing_out), manifest_out=None, database_url=f"sqlite:///{tmp_path / 'source.db'}",
            redis_url=None, skip_redis=True, files=[f"studio={tmp_path / 'does-not-exist'}"],
            encrypt_key_file=str(key_file[0]), encrypt_key_env=None, key_version="k1",
            require_encryption=True, instance_id="inst-test", recovery_point_id="rp-missing",
            baseline=None, rpo_minutes=15,
        ))
    assert not (missing_out / "recovery-point-manifest.json").exists()
    assert not any((missing_out / "database").glob("*")) if (missing_out / "database").exists() else True


def test_verify_rejects_plaintext_entries_when_encryption_required(tmp_path):
    db_path = tmp_path / "source.db"
    _make_sqlite(db_path)
    out_dir = tmp_path / "plain-backup"
    backup_consistent.create_recovery_point(SimpleNamespace(
        output_dir=str(out_dir), manifest_out=None, database_url=f"sqlite:///{db_path}",
        redis_url=None, skip_redis=True, files=[], encrypt_key_file=None, encrypt_key_env=None,
        key_version="v1", require_encryption=False, instance_id="inst-test",
        recovery_point_id="rp-plain", baseline=None, rpo_minutes=15,
    ))
    manifest_path = out_dir / "recovery-point-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["encryption"] = {"required": True, "algorithm": "AES-256-GCM", "key_ref": "k1"}
    manifest["manifest_self_sha256"] = backup_integrity.canonical_manifest_digest(manifest)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    report = backup_sync_and_verify.run_verify(SimpleNamespace(
        manifest=str(manifest_path), base_dir=str(out_dir), key_file=None, key_env=None,
        previous_manifest=None, no_sample_restore=False,
    ))
    assert report["ok"] is False
    assert any("要求加密" in error or "未加密" in error for error in report["errors"])


def test_chain_and_sftp_validation_edges():
    base_prev = {
        "recovery_point_id": "rp-0",
        "database": {"engine": "mysql", "binlog_end": {"file": "binlog.000002", "pos": 900}},
    }
    mismatched = {"recovery_point_id": "rp-1", "database": {"engine": "sqlite"}}
    wrong_prefix = {
        "recovery_point_id": "rp-2",
        "database": {"engine": "mysql", "binlog_start": {"file": "mysql-bin.000003", "pos": 4}},
    }
    invalid_pos = {
        "recovery_point_id": "rp-3",
        "database": {"engine": "mysql", "binlog_start": {"file": "binlog.000003", "pos": 0}},
    }
    backwards_time = {
        "recovery_point_id": "rp-4",
        "created_at": "2026-12-01T00:00:00+00:00",
        "database": {"engine": "mysql", "binlog_start": {"file": "binlog.000003", "pos": 4}},
    }
    prev_with_time = dict(base_prev, created_at="2026-12-02T00:00:00+00:00")
    assert backup_sync_and_verify.verify_chain(mismatched, base_prev)["ok"] is False
    assert backup_sync_and_verify.verify_chain(wrong_prefix, base_prev)["ok"] is False
    assert backup_sync_and_verify.verify_chain(invalid_pos, base_prev)["ok"] is False
    assert backup_sync_and_verify.verify_chain(backwards_time, prev_with_time)["ok"] is False
    mysql_no_coord = {"recovery_point_id": "rp-5", "database": {"engine": "mysql"}}
    assert backup_sync_and_verify.verify_chain(mysql_no_coord, None)["ok"] is False
    assert backup_sync_and_verify.verify_chain(
        {"recovery_point_id": "rp-6", "database": {"engine": "sqlite"}}, None
    )["ok"] is True
    assert backup_sync_and_verify._parse_sftp_target("user@host:/srv/backups") == ("user@host", "/srv/backups")
    assert backup_sync_and_verify._parse_sftp_target("host:relative/path") is None
    assert backup_sync_and_verify._parse_sftp_target("-oProxy=evil:/srv/backups") is None


def test_verify_s3_detects_tampering_and_missing_digest(tmp_path, key_file):
    boto3 = pytest.importorskip("boto3")
    from moto import mock_aws

    out_dir, manifest, _, _ = _create_point(tmp_path, key_file)
    key = key_file[1]
    args = SimpleNamespace(
        s3_bucket="backup-bucket", s3_prefix=None, s3_endpoint_url=None, s3_region="us-east-1",
        s3_access_key_env="DAI_BACKUP_S3_ACCESS_KEY_ID",
        s3_secret_key_env="DAI_BACKUP_S3_SECRET_ACCESS_KEY",
    )
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="backup-bucket")
        point_id = manifest["recovery_point_id"]
        for name in ("recovery-point-manifest.json", *[e["relative_path"] for e in manifest["files"]]):
            client.upload_file(str(out_dir / name), "backup-bucket", f"{point_id}/{name}")
        ok = backup_sync_and_verify.verify_s3(manifest, args, key=key)
        assert ok["ok"] is True, ok["errors"]
        assert ok["verified_files"] == len(manifest["files"])
        # 篡改异机对象后校验必须失败
        first = manifest["files"][0]["relative_path"]
        payload = (out_dir / first).read_bytes()
        client.put_object(Bucket="backup-bucket", Key=f"{point_id}/{first}", Body=payload + b"x")
        broken = backup_sync_and_verify.verify_s3(manifest, args, key=key)
        assert broken["ok"] is False
        # 清单缺失摘要字段（即使更新了自校验）也不得假通过
        stripped = json.loads(json.dumps(manifest))
        stripped["files"][0].pop("encrypted_sha256", None)
        stripped["manifest_self_sha256"] = backup_integrity.canonical_manifest_digest(stripped)
        assert backup_sync_and_verify.verify_s3(stripped, args, key=key)["ok"] is False


def test_restore_target_isolation_and_preflight_protects_target(tmp_path, key_file):
    out_dir, manifest, source_db, _ = _create_point(tmp_path, key_file)
    manifest_path = out_dir / "recovery-point-manifest.json"
    target_dir = tmp_path / "restore-isolated-target"
    target_db = tmp_path / "restore-isolated.db"

    def make_args(**overrides):
        values = dict(
            manifest=str(manifest_path), base_dir=str(out_dir), target_dir=str(target_dir),
            target_database_url=f"sqlite:///{target_db}", key_file=str(key_file[0]), key_env=None,
            confirm_isolated_target=True, confirm_consumers_paused=True, audit_only=False,
            invalidate_sessions=False, keep_sessions=False, redis_data_dir=None,
            api_url=None, report_token_env="X",
        )
        values.update(overrides)
        return SimpleNamespace(**values)

    # 标记只出现在主机/密码中不算目标数据库隔离
    bad_marker = restore_isolated.validate_target(make_args(
        target_database_url="mysql+pymysql://prod:test@test-host/prod_platform",
    ), manifest)
    assert any("目标数据库名必须包含" in error for error in bad_marker)
    # sqlite 目标同样需要 isolation marker
    no_marker_sqlite = restore_isolated.validate_target(make_args(
        target_database_url=f"sqlite:///{tmp_path / 'prod.db'}",
    ), manifest)
    assert any("目标数据库名必须包含" in error for error in no_marker_sqlite)
    # 目标目录/数据库不得位于恢复点目录内
    inside = restore_isolated.validate_target(make_args(
        target_dir=str(out_dir / "nested-restore"), target_db_unused=None,
    ), manifest)
    assert any("重叠" in error for error in inside)
    # 目标数据库不能指向源库
    manifest_same = json.loads(json.dumps(manifest))
    manifest_same["database"]["source"] = str(target_db)
    same_source = restore_isolated.validate_target(make_args(), manifest_same)
    assert any("源数据库文件" in error for error in same_source)
    # 可用空间不足
    original_usage = shutil.disk_usage
    try:
        restore_isolated.shutil.disk_usage = lambda _path: SimpleNamespace(total=1, used=1, free=1)
        low_space = restore_isolated.validate_target(make_args(), manifest)
        assert any("可用空间不足" in error for error in low_space)
    finally:
        restore_isolated.shutil.disk_usage = original_usage

    # 源文件被篡改：预检必须在创建目标目录/数据库前失败
    tampered_file = out_dir / "files" / "studio" / "demo.txt.enc"
    original = tampered_file.read_bytes()
    tampered_file.write_bytes(original[:-1] + bytes([original[-1] ^ 0xFF]))
    report = restore_isolated.run_restore(make_args())
    assert report["ok"] is False
    assert report.get("files", {}).get("restored_count") == 0
    assert not target_db.exists()
    assert not target_dir.exists() or not any(target_dir.iterdir())
    tampered_file.write_bytes(original)

    # 错误密钥同样在触碰目标前失败
    wrong_key = tmp_path / "wrong.key"
    wrong_key.write_text(base64.b64encode(bytes(32)).decode("ascii"), encoding="utf-8")
    wrong = restore_isolated.run_restore(make_args(key_file=str(wrong_key)))
    assert wrong["ok"] is False and not target_db.exists()

    # 恶意清单路径（穿越恢复目标）必须被拒绝
    evil_manifest = json.loads(json.dumps(manifest))
    evil_manifest["files"][1]["area"] = "../evil"
    evil_manifest["files"][1]["source_name"] = "../evil.txt"
    evil_manifest["manifest_self_sha256"] = backup_integrity.canonical_manifest_digest(evil_manifest)
    evil_path = tmp_path / "evil-manifest.json"
    evil_path.write_text(json.dumps(evil_manifest, ensure_ascii=False), encoding="utf-8")
    evil = restore_isolated.run_restore(make_args(manifest=str(evil_path)))
    assert evil["ok"] is False
    assert not (tmp_path / "evil.txt").exists()
    assert not target_db.exists()


def test_restore_audit_only_is_read_only_and_redis_freshness_forces_revocation(tmp_path, key_file):
    out_dir, manifest, _, _ = _create_point(tmp_path, key_file)
    manifest_path = out_dir / "recovery-point-manifest.json"
    target_dir = tmp_path / "restore-ok"
    target_db = tmp_path / "restore-drill.db"
    args = SimpleNamespace(
        manifest=str(manifest_path), base_dir=str(out_dir), target_dir=str(target_dir),
        target_database_url=f"sqlite:///{target_db}", key_file=str(key_file[0]), key_env=None,
        confirm_isolated_target=True, confirm_consumers_paused=True, audit_only=False,
        invalidate_sessions=False, keep_sessions=False, redis_data_dir=None,
        api_url=None, report_token_env="X",
    )
    restored = restore_isolated.run_restore(args)
    assert restored["ok"] is True, restored.get("errors")
    conn = sqlite3.connect(str(target_db))
    try:
        assert [row[0] for row in conn.execute("SELECT session_version FROM users")] == [2, 2]
    finally:
        conn.close()
    # audit-only 在已有恢复结果上运行，允许非空目标目录且不重复递增会话版本
    audit_only_args = SimpleNamespace(**{**vars(args), "audit_only": True,
                                         "confirm_isolated_target": False,
                                         "confirm_consumers_paused": False})
    audit_report = restore_isolated.run_restore(audit_only_args)
    assert audit_report["ok"] is True, audit_report.get("errors")
    audit = audit_report["post_restore_audit"]
    assert audit["sessions"]["old_sessions_revoked"] is False
    assert "audit-only" in audit["sessions"]["reason"]
    assert Path(audit_report["audit_file"]).is_file()
    conn = sqlite3.connect(str(target_db))
    try:
        assert [row[0] for row in conn.execute("SELECT session_version FROM users")] == [2, 2]
    finally:
        conn.close()

    # Redis 快照存在但本次未实际恢复 RDB：旧会话必须整体失效
    redis_manifest = json.loads(json.dumps(manifest))
    redis_manifest["redis"] = {"strategy": "rdb_snapshot"}
    redis_manifest["manifest_self_sha256"] = backup_integrity.canonical_manifest_digest(redis_manifest)
    redis_manifest_path = tmp_path / "redis-manifest.json"
    redis_manifest_path.write_text(json.dumps(redis_manifest, ensure_ascii=False), encoding="utf-8")
    redis_target_dir = tmp_path / "restore-redis"
    redis_target_db = tmp_path / "restore-redis.db"
    redis_report = restore_isolated.run_restore(SimpleNamespace(**{
        **vars(args), "manifest": str(redis_manifest_path), "target_dir": str(redis_target_dir),
        "target_database_url": f"sqlite:///{redis_target_db}",
    }))
    assert redis_report["ok"] is True, redis_report.get("errors")
    assert redis_report["post_restore_audit"]["sessions"]["old_sessions_revoked"] is True
    conn = sqlite3.connect(str(redis_target_db))
    try:
        assert [row[0] for row in conn.execute("SELECT session_version FROM users")] == [2, 2]
    finally:
        conn.close()


def test_restore_rejects_empty_database_snapshot(tmp_path, key_file):
    empty_db = tmp_path / "empty-source.db"
    conn = sqlite3.connect(str(empty_db))
    try:
        conn.execute("CREATE TABLE placeholder (id INTEGER PRIMARY KEY)")
        conn.commit()
    finally:
        conn.close()
    out_dir = tmp_path / "empty-backup"
    backup_consistent.create_recovery_point(SimpleNamespace(
        output_dir=str(out_dir), manifest_out=None, database_url=f"sqlite:///{empty_db}",
        redis_url=None, skip_redis=True, files=[], encrypt_key_file=str(key_file[0]),
        encrypt_key_env=None, key_version="k1", require_encryption=True,
        instance_id="inst-test", recovery_point_id="rp-empty", baseline=None, rpo_minutes=15,
    ))
    target_dir = tmp_path / "restore-empty"
    target_db = tmp_path / "restore-empty-drill.db"
    report = restore_isolated.run_restore(SimpleNamespace(
        manifest=str(out_dir / "recovery-point-manifest.json"), base_dir=str(out_dir),
        target_dir=str(target_dir), target_database_url=f"sqlite:///{target_db}",
        key_file=str(key_file[0]), key_env=None,
        confirm_isolated_target=True, confirm_consumers_paused=True,
        audit_only=False, invalidate_sessions=False, keep_sessions=False,
        redis_data_dir=None, api_url=None, report_token_env="X",
    ))
    assert report["ok"] is False
    assert any("users" in error for error in report["database"]["errors"])
    assert not target_db.exists()


def test_reconcile_teaching_data_rejects_empty_and_structural_gaps(tmp_path):
    empty = reconcile_teaching_data.compare_snapshots({}, {})
    assert empty["ok"] is False
    assert any(d["category"] in ("invalid_snapshot", "empty_baseline") for d in empty["blocking_diffs"])
    baseline = {
        "tables": {
            "submissions": {
                "spec": {"revision": "result_revision"},
                "records": {"1": {"question_id": 1, "student_id": 1, "result_revision": 1,
                                  "status": "completed", "finished_at": "2026-12-28T10:00:00+00:00"}},
                "duplicates": {},
            }
        },
        "files": {},
    }
    missing_table = reconcile_teaching_data.compare_snapshots(
        baseline, {"tables": {}, "files": {}}, allow_loss_since="2026-12-20T00:00:00+00:00",
    )
    assert missing_table["ok"] is False
    assert any(d["category"] == "missing_table" and d["severity"] == "blocking"
               for d in missing_table["blocking_diffs"])
    with pytest.raises(FileNotFoundError):
        reconcile_teaching_data.snapshot_files([("studio", tmp_path / "missing-dir")])

    # 覆盖真实表结构字段（administrative_classes.entry_year / grade_appeals.target_kind）
    db_path = tmp_path / "teaching.db"
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, role TEXT, status TEXT, session_version INTEGER DEFAULT 1);
            CREATE TABLE administrative_classes (id INTEGER PRIMARY KEY, major_id INTEGER, code TEXT, name TEXT,
                entry_year INTEGER, status TEXT, updated_at TEXT);
            CREATE TABLE grade_appeals (id INTEGER PRIMARY KEY, target_kind TEXT, target_id INTEGER, student_id INTEGER,
                status TEXT, result_revision_snapshot INTEGER, updated_at TEXT);
            INSERT INTO users VALUES (1, 's1', 'student', 'active', 1);
            INSERT INTO administrative_classes VALUES (1, 1, 'AC1', '行政班', 2026, 'active', '2026-12-01T00:00:00+00:00');
            INSERT INTO grade_appeals VALUES (1, 'exam_answer', 5, 1, 'pending', 2, '2026-12-01T00:00:00+00:00');
        """)
        conn.commit()
    finally:
        conn.close()
    snap = reconcile_teaching_data.snapshot_database(f"sqlite:///{db_path}")
    admin_record = snap["tables"]["administrative_classes"]["records"]["1"]
    assert admin_record["entry_year"] == 2026
    appeal_record = snap["tables"]["grade_appeals"]["records"]["1"]
    assert appeal_record["target_kind"] == "exam_answer"


def test_offsite_drill_requires_baseline_and_rpo_ignores_restore_mtime(tmp_path, key_file, monkeypatch):
    out_dir, manifest, _, _ = _create_point(tmp_path, key_file)
    target_dir = tmp_path / "drill-no-baseline"
    target_db = tmp_path / "drill-no-baseline.db"
    args = SimpleNamespace(
        manifest=str(out_dir / "recovery-point-manifest.json"), base_dir=str(out_dir),
        previous_manifest=None, target_dir=str(target_dir), target_database_url=f"sqlite:///{target_db}",
        key_file=str(key_file[0]), key_env=None,
        confirm_isolated_target=True, confirm_consumers_paused=True,
        invalidate_sessions=False, keep_sessions=False, redis_data_dir=None,
        source_snapshot=None, allow_loss_since=None, restored_snapshot_out=None,
        rpo_minutes=15.0, rto_minutes=120.0, api_url=None, report_token_env="X",
    )
    result = verify_offsite_restore.run_drill(args)
    assert result["ok"] is False
    assert any(c["name"] == "source_snapshot_provided" and not c["ok"] for c in result["checks"])
    assert not target_dir.exists() and not target_db.exists()

    baseline = {"tables": {"t": {"records": {"1": {"updated_at": "2026-12-29T10:00:00+00:00"}}}}, "files": {}}
    restored = {
        "tables": {"t": {"records": {"1": {"updated_at": "2026-12-29T09:00:00+00:00"}}}},
        "files": {"a.txt": {"sha256": "a" * 64, "size": 1, "mtime": "2026-12-30T00:00:00+00:00"}},
    }
    rpo = verify_offsite_restore.measure_rpo_seconds(baseline, restored, "2026-12-29T09:55:00+00:00")
    assert rpo["measured_loss_seconds"] == 300.0
    no_ts = verify_offsite_restore.measure_rpo_seconds(
        {"tables": {"t": {"records": {"1": {"status": "completed"}}}}, "files": {}},
        {"tables": {}, "files": {}},
    )
    assert no_ts["measured_loss_seconds"] is None and no_ts["reason"] == "no_source_timestamps"
    empty = verify_offsite_restore.measure_rpo_seconds({}, {})
    assert empty["measured_loss_seconds"] is None

    # 空基准教训：即使恢复成功也必须判定对账失败
    empty_baseline = tmp_path / "empty-baseline.json"
    empty_baseline.write_text("{}", encoding="utf-8")
    drill_dir = tmp_path / "drill-empty-baseline"
    drill_db = tmp_path / "drill-empty-baseline.db"
    empty_result = verify_offsite_restore.run_drill(SimpleNamespace(**{
        **vars(args), "target_dir": str(drill_dir), "target_database_url": f"sqlite:///{drill_db}",
        "source_snapshot": str(empty_baseline),
    }))
    assert empty_result["ok"] is False
    assert any(c["name"] == "teaching_data_reconciled" and not c["ok"] for c in empty_result["checks"])
    assert any(c["name"] == "rpo_within_target" and not c["ok"] for c in empty_result["checks"])


def test_reconcile_storage_cli_reports_findings(tmp_path, db_session_factory, test_settings, monkeypatch):
    from app.models import Course, StorageObject
    from app.storage import StorageArea, StorageService

    monkeypatch.setattr("app.config.get_settings", lambda: test_settings)
    storage = StorageService.from_settings(test_settings)
    key = "covers/77/active.png"
    payload = b"cover-bytes"
    storage.put(StorageArea.COVERS, key, BytesIO(payload))
    with db_session_factory() as db:
        obj = StorageObject(
            namespace="course-covers",
            object_key=key,
            backend=storage.backend_name,
            status="active",
            size_bytes=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(),
            metadata_json={"storage_area": "covers"},
        )
        db.add(obj)
        db.flush()
        db.add(Course(
            title="reconcile course", status="draft", visibility="class",
            default_score=100, cover=key, cover_object_id=obj.id,
        ))
        db.commit()

    out = tmp_path / "storage-report.json"
    rc = reconcile_storage.main([
        "--database-url", test_settings.database_url, "--json-out", str(out),
    ])
    assert rc == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["ok"] is True
    assert report["verify_sha256"] is True
    assert report["dry_run"] is True
    assert report["findings"] == []
    assert report["scanned_metadata_count"] == 1

    storage.delete(StorageArea.COVERS, key)
    out2 = tmp_path / "storage-report-missing.json"
    rc2 = reconcile_storage.main([
        "--database-url", test_settings.database_url, "--json-out", str(out2),
    ])
    assert rc2 == 1
    missing = json.loads(out2.read_text(encoding="utf-8"))
    assert missing["ok"] is False
    assert "missing_physical" in {finding["kind"] for finding in missing["findings"]}
    assert missing["errors"]
