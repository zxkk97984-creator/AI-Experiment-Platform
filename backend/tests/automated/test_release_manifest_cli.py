"""A release gate must verify the target deployment, not an empty/offline report."""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session

from app.models import OpsBackupHeartbeat, OpsWorkerHeartbeat

SCRIPT = Path(__file__).resolve().parents[3] / "scripts/generate_release_manifest.py"


def run_manifest(tmp_path, *args, database=None, strict=True):
    # Standalone CLI, no backend PYTHONPATH, inherited dotenv, or external CI database.
    env = {k: v for k, v in os.environ.items() if not k.startswith("DAI_") and k != "PYTHONPATH"}
    env.update(DAI_ENV_FILE="", DAI_INSTANCE_ID="current-campus", DAI_AI_ENABLED="false",
               DAI_LAB_ENABLED="true", DAI_APP_VERSION="1.2.3")
    digest = "sha256:" + "ab" * 32
    for name in ("BACKEND", "FRONTEND", "JUDGE", "KERNEL", "MYSQL", "REDIS"):
        env[f"DAI_{name}_IMAGE"] = f"example.invalid/{name.lower()}@{digest}"
    env["DAI_BASIC_ENVIRONMENT_IMAGE_DIGEST"] = digest
    if database is not None:
        env["DAI_DATABASE_URL"] = database
    output = tmp_path / "manifest.json"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--output", str(output),
         *(["--require-ok"] if strict else []), *args],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False, timeout=30,
    )
    assert output.is_file(), (proc.stdout, proc.stderr)
    return proc.returncode, json.loads(output.read_text(encoding="utf-8"))


def create_heartbeats(tmp_path, instance):
    url = f"sqlite:///{tmp_path / 'worker-evidence.sqlite'}"
    engine = create_engine(url)
    try:
        OpsWorkerHeartbeat.__table__.create(engine)
        OpsBackupHeartbeat.__table__.create(engine)
        with Session(engine) as db:
            for role, queues in {
                "judge": ["judge:queue", "judge:exam:queue", "judge:ai:queue"],
                "account": ["account-batches"], "lab": ["lab-runs"], "kernel": ["kernel-executions"],
                "practice": ["practice:judge:queue", "practice:ai:queue"],
                "environment_builder": ["environment:build:queue"],
            }.items():
                db.add(OpsWorkerHeartbeat(instance_id=instance, role=role, boot_id=f"boot-{role}",
                                          state="idle", app_version="1.2.3", queues=queues))
            db.add(OpsBackupHeartbeat(instance_id=instance, batch_id="sample", kind="verify",
                                      status="ok", recovery_point_id="point", reported_at=datetime.now(timezone.utc)))
            db.commit()
    finally:
        engine.dispose()
    return url


@pytest.mark.parametrize("strict", [True, False])
def test_manifest_without_database_is_never_verified(tmp_path, strict):
    code, manifest = run_manifest(tmp_path, strict=strict)
    assert code == (1 if strict else 0)
    assert not manifest["ok"]
    assert not manifest["replicas"]["checked"]
    assert not manifest["checks"]["replica_mismatches"]
    assert all(manifest["checks"][k] for k in ("single_alembic_head", "images_pinned", "config_digest_present"))


def test_unreachable_environment_database_fails_closed(tmp_path):
    url = f"sqlite:///{tmp_path / 'nonexistent-directory' / 'db.sqlite'}"
    code, manifest = run_manifest(tmp_path, database=url)
    assert code == 1 and not manifest["ok"]
    assert not manifest["replicas"]["checked"]
    assert manifest["replicas"]["issues"]


@pytest.mark.parametrize("source", ["argument", "environment"])
def test_reads_valid_worker_evidence_in_a_fresh_cli_process(tmp_path, source):
    url = create_heartbeats(tmp_path, "current-campus")
    code, manifest = (run_manifest(tmp_path, "--database-url", url, database="sqlite:///:memory:") if source == "argument"
                      else run_manifest(tmp_path, database=url))
    assert code == 0 and manifest["ok"], manifest["replicas"]
    assert manifest["replicas"]["checked"]
    assert len(manifest["replicas"]["replicas"]) == 6
    assert manifest["backup"]["verify"]["batch_id"] == "sample"


def test_other_deployment_cannot_supply_our_release_evidence(tmp_path):
    url = create_heartbeats(tmp_path, "different-campus")
    code, manifest = run_manifest(tmp_path, "--database-url", url)
    assert code == 1 and not manifest["ok"]
    assert manifest["replicas"]["checked"]
    assert not manifest["replicas"]["replicas"]
    assert any("judge" in issue for issue in manifest["replicas"]["issues"])
    assert not manifest["backup"]


@pytest.mark.parametrize(("change", "flag"), [
    ({"queues": []}, "queue_mismatch"),
    ({"queues": ["judge:queue", "judge:ai:queue"]}, "queue_mismatch"),
    ({"app_version": ""}, "version_mismatch"),
])
def test_online_worker_must_report_its_version_and_all_assigned_queues(tmp_path, change, flag):
    url = create_heartbeats(tmp_path, "current-campus")
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            conn.execute(update(OpsWorkerHeartbeat).where(OpsWorkerHeartbeat.role == "judge").values(**change))
    finally:
        engine.dispose()
    code, manifest = run_manifest(tmp_path, database=url)
    assert code == 1 and not manifest["ok"]
    assert manifest["replicas"]["checked"]
    judge = next(row for row in manifest["replicas"]["replicas"] if row["role"] == "judge")
    assert judge[flag]
    assert any("judge" in message for message in manifest["replicas"]["issues"])
