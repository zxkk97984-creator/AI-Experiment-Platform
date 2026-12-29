#!/usr/bin/env python3
"""Off-host restore drill verifier (plan 04.6).

Starts from the off-host recovery point, measures RTO from restore start to a
verified running environment, restores into an isolated target, audits
sessions/leases/tasks, compares reconciled teaching data against the source
snapshot and reports measured RPO against the declared targets.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from backup_sync_and_verify import load_manifest, verify_chain, verify_files  # noqa: E402
from reconcile_teaching_data import compare_snapshots, snapshot as take_snapshot  # noqa: E402
from restore_isolated import run_restore  # noqa: E402


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def measure_rpo_seconds(baseline: dict | None, restored: dict | None,
                        loss_window_start=None) -> dict:
    """Estimate the newest source-record time not present in the restore.

    `loss_window_start` is the verified recovery point time (or the scenario's
    allowed-loss boundary); when the newest source record is newer than the
    restored state, the measured RPO is that record time minus the recovery
    point time.
    """
    if not isinstance(baseline, dict) or not isinstance(restored, dict):
        return {"measured_loss_seconds": None, "reason": "missing_snapshot"}
    baseline_tables = baseline.get("tables") if isinstance(baseline.get("tables"), dict) else {}
    restored_tables = restored.get("tables") if isinstance(restored.get("tables"), dict) else {}
    baseline_files = baseline.get("files") if isinstance(baseline.get("files"), dict) else {}
    newest_base = None
    for table in baseline_tables.values():
        if not isinstance(table, dict):
            continue
        for rec in (table.get("records") or {}).values():
            if not isinstance(rec, dict):
                continue
            for key in ("updated_at", "finished_at", "created_at", "submitted_at", "manual_score_at"):
                stamp = _parse_time(rec.get(key))
                if stamp and (newest_base is None or stamp > newest_base):
                    newest_base = stamp
    newest_restored = None
    for table in restored_tables.values():
        if not isinstance(table, dict):
            continue
        for rec in (table.get("records") or {}).values():
            if not isinstance(rec, dict):
                continue
            for key in ("updated_at", "finished_at", "created_at", "submitted_at", "manual_score_at"):
                stamp = _parse_time(rec.get(key))
                if stamp and (newest_restored is None or stamp > newest_restored):
                    newest_restored = stamp
    for item in baseline_files.values():
        if not isinstance(item, dict):
            continue
        stamp = _parse_time(item.get("mtime"))
        if stamp and (newest_base is None or stamp > newest_base):
            newest_base = stamp
    # Restored file mtimes reflect the restore/copy time, not the source write
    # time, so they must never be used to claim a smaller RPO.
    if newest_base is None:
        has_baseline_data = any(
            isinstance(t, dict) and (t.get("records") or {}) for t in baseline_tables.values()
        ) or bool(baseline_files)
        return {
            "measured_loss_seconds": None,
            "newest_source_at": None,
            "newest_restored_at": newest_restored.isoformat() if newest_restored else None,
            "reason": "no_source_timestamps" if has_baseline_data else "empty_baseline",
        }
    if newest_restored is None:
        return {"measured_loss_seconds": None, "newest_source_at": newest_base.isoformat(),
                "newest_restored_at": None, "reason": "no_restored_timestamps"}
    cutoff = _parse_time(loss_window_start)
    if newest_base <= newest_restored:
        loss = 0.0
        reference = newest_restored
    elif cutoff is not None and cutoff <= newest_base:
        loss = max(0.0, (newest_base - cutoff).total_seconds())
        reference = cutoff
    else:
        loss = max(0.0, (newest_base - newest_restored).total_seconds())
        reference = newest_restored
    return {"measured_loss_seconds": round(loss, 1),
            "newest_source_at": newest_base.isoformat(),
            "newest_restored_at": newest_restored.isoformat(),
            "loss_window_start": reference.isoformat() if reference else None}


def run_drill(args) -> dict:
    started = time.monotonic()
    manifest_path = Path(args.manifest)
    base_dir = Path(args.base_dir) if args.base_dir else manifest_path.parent
    report: dict = {
        "ok": False, "recovery_point_id": None, "checks": [], "errors": [],
    }

    def add_check(name: str, ok: bool, detail: str = ""):
        report["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            report["errors"].append(f"{name}: {detail}")

    try:
        manifest = load_manifest(manifest_path)
    except Exception as exc:  # noqa: BLE001
        add_check("recovery_point_manifest_valid", False, f"{type(exc).__name__}: {exc}")
        return report
    report["recovery_point_id"] = manifest.get("recovery_point_id")

    key = None
    if args.key_file or args.key_env:
        from backup_consistent import load_encryption_key
        try:
            if args.key_file:
                key = load_encryption_key(Path(args.key_file).read_text(encoding="utf-8"))
            else:
                import os

                value = os.environ.get(args.key_env, "")
                if not value:
                    add_check("decryption_key", False, f"环境变量 {args.key_env} 未设置")
                    return report
                key = load_encryption_key(value)
        except Exception as exc:  # noqa: BLE001
            add_check("decryption_key", False, f"{type(exc).__name__}: {exc}")
            return report

    verify = verify_files(manifest, base_dir, key, sample_restore=True)
    add_check("recovery_point_readable_and_decryptable", verify["ok"],
              f"verified={verify['verified_files']} errors={verify['errors'][:3]}")
    if args.previous_manifest:
        try:
            previous = load_manifest(Path(args.previous_manifest))
            chain = verify_chain(manifest, previous)
            add_check("incremental_chain_continuous", chain["ok"], "; ".join(chain["errors"]))
        except Exception as exc:  # noqa: BLE001
            add_check("incremental_chain_continuous", False, f"{type(exc).__name__}: {exc}")
    if not verify["ok"]:
        return report
    if not args.source_snapshot:
        add_check("source_snapshot_provided", False,
                  "必须提供 --source-snapshot 对账基准快照，否则无法证明教学数据与 RPO")
        return report

    restore_args = SimpleNamespace(
        manifest=str(manifest_path), base_dir=str(base_dir),
        target_dir=args.target_dir, target_database_url=args.target_database_url,
        key_file=args.key_file, key_env=args.key_env,
        confirm_isolated_target=args.confirm_isolated_target,
        confirm_consumers_paused=args.confirm_consumers_paused,
        audit_only=False, invalidate_sessions=args.invalidate_sessions,
        keep_sessions=args.keep_sessions, redis_data_dir=args.redis_data_dir,
        api_url=args.api_url, report_token_env=args.report_token_env,
    )
    restore = run_restore(restore_args)
    restore_elapsed = round(time.monotonic() - started, 2)
    report["restore"] = restore
    add_check("isolated_restore_succeeded", bool(restore.get("ok")), "; ".join(restore.get("errors") or []))
    if not restore.get("ok"):
        report["rto"] = {"seconds": restore_elapsed, "target_seconds": args.rto_minutes * 60, "within_target": False}
        return report
    audit = restore.get("post_restore_audit") or {}
    sessions = audit.get("sessions") or {}
    add_check("old_sessions_revoked", bool(sessions.get("old_sessions_revoked")),
              f"invalidated_users={sessions.get('invalidated_users')}")
    add_check("post_restore_audit_written", bool(restore.get("audit_file")), restore.get("audit_file") or "")

    try:
        baseline = json.loads(Path(args.source_snapshot).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        add_check("source_snapshot_readable", False, f"{type(exc).__name__}: {exc}")
        report["rto"] = {"seconds": round(time.monotonic() - started, 2),
                         "target_seconds": args.rto_minutes * 60, "within_target": False}
        return report
    restore_roots = []
    if isinstance(baseline, dict) and baseline.get("files"):
        areas = sorted({
            entry.get("area") for entry in (manifest.get("files") or [])
            if isinstance(entry, dict) and entry.get("area") not in (None, "database", "redis")
        })
        for area in areas:
            root = Path(args.target_dir) / "files" / str(area)
            if root.is_dir():
                restore_roots.append((str(area), root))
    try:
        restored_snapshot = take_snapshot(args.target_database_url, restore_roots)
    except Exception as exc:  # noqa: BLE001
        add_check("restored_snapshot_readable", False, f"{type(exc).__name__}: {exc}")
        report["rto"] = {"seconds": round(time.monotonic() - started, 2),
                         "target_seconds": args.rto_minutes * 60, "within_target": False}
        return report
    if args.restored_snapshot_out:
        Path(args.restored_snapshot_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.restored_snapshot_out).write_text(
            json.dumps(restored_snapshot, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    reconciliation = compare_snapshots(baseline, restored_snapshot, allow_loss_since=args.allow_loss_since)
    report["reconciliation"] = {k: reconciliation[k] for k in ("ok", "counts", "summary")}
    add_check("teaching_data_reconciled", reconciliation["ok"],
              f"blocking={reconciliation['counts']['blocking']}")
    rpo = measure_rpo_seconds(baseline, restored_snapshot, args.allow_loss_since)
    rpo["target_minutes"] = args.rpo_minutes
    rpo["within_target"] = (rpo.get("measured_loss_seconds") is not None
                            and rpo["measured_loss_seconds"] <= args.rpo_minutes * 60)
    add_check("rpo_within_target", rpo["within_target"],
              f"measured={rpo.get('measured_loss_seconds')}s target={args.rpo_minutes}m")
    report["rpo"] = rpo

    rto_seconds = round(time.monotonic() - started, 2)
    target_seconds = args.rto_minutes * 60
    report["rto"] = {"seconds": rto_seconds, "restore_seconds": restore_elapsed,
                     "target_seconds": target_seconds, "within_target": rto_seconds <= target_seconds}
    add_check("rto_within_target", rto_seconds <= target_seconds,
              f"elapsed={rto_seconds}s target={target_seconds}s")
    report["ok"] = not report["errors"]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--base-dir", default=None)
    parser.add_argument("--previous-manifest", default=None)
    parser.add_argument("--target-dir", required=True)
    parser.add_argument("--target-database-url", required=True)
    parser.add_argument("--key-file", default=None)
    parser.add_argument("--key-env", default=None)
    parser.add_argument("--confirm-isolated-target", action="store_true")
    parser.add_argument("--confirm-consumers-paused", action="store_true")
    parser.add_argument("--invalidate-sessions", action="store_true")
    parser.add_argument("--keep-sessions", action="store_true")
    parser.add_argument("--redis-data-dir", default=None)
    parser.add_argument("--source-snapshot", default=None)
    parser.add_argument("--allow-loss-since", default=None)
    parser.add_argument("--restored-snapshot-out", default=None)
    parser.add_argument("--rpo-minutes", type=float, default=15.0)
    parser.add_argument("--rto-minutes", type=float, default=120.0)
    parser.add_argument("--api-url", default=None)
    parser.add_argument("--report-token-env", default="DAI_OPS_REPORT_TOKEN")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        report = run_drill(args)
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "errors": [f"{type(exc).__name__}: {exc}"], "checks": []}
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
