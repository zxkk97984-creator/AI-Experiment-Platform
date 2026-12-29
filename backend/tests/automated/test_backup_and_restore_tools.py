"""备份、异机同步校验、隔离恢复与对账工具回归（专项 04）。"""
from __future__ import annotations

import base64
import json
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import backup_consistent  # noqa: E402
import backup_sync_and_verify  # noqa: E402
import reconcile_teaching_data  # noqa: E402
import restore_isolated  # noqa: E402
import verify_offsite_restore  # noqa: E402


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
    for name in ("rp-0", "rp-old", "rp-test-1"):
        d = target_dir / name
        d.mkdir(parents=True)
        (d / "recovery-point-manifest.json").write_text("{}", encoding="utf-8")
    result = backup_sync_and_verify.prune_local(target_dir, keep_point_ids={"rp-test-1", "rp-0"})
    assert result["removed"] == ["rp-old"]
    assert (target_dir / "rp-0").exists() and (target_dir / "rp-test-1").exists()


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
    ]:
        d = target / name
        d.mkdir(parents=True)
        (d / "recovery-point-manifest.json").write_text(json.dumps({
            "recovery_point_id": name, "instance_id": inst, "created_at": created,
        }), encoding="utf-8")
    (target / "rp-broken" / "recovery-point-manifest.json").write_text("not-json", encoding="utf-8")
    result = backup_sync_and_verify.prune_local(
        target, keep_point_ids={"rp-c", "rp-b"}, prefix=None, instance_id="inst-1", retain=2,
    )
    assert sorted(result["removed"]) == ["rp-a"]
    assert (target / "rp-b").exists() and (target / "rp-c").exists()
    assert (target / "rp-foreign").exists() and (target / "rp-broken").exists()
