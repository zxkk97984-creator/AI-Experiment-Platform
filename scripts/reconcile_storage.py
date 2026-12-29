#!/usr/bin/env python3
"""CLI for read-only storage reconciliation with checksum verification (plan 04.5).

Wraps StorageReconcileService so operators can run the existing read-only scan
with `--verify-sha256` against the configured storage backend and output a
machine-readable report.  Never deletes physical objects.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def run_reconcile(database_url: str | None = None, *, settings=None,
                  dry_run: bool = True, verify_sha256: bool = True) -> dict:
    """Run the read-only storage reconciliations against an explicit database."""
    from app.config import get_settings
    from app.database import create_engine_from_url, sessionmaker_for_engine
    from app.services.storage_reconcile import StorageReconcileService
    from app.storage import StorageService

    settings = settings if settings is not None else get_settings()
    url = database_url or settings.database_url
    if not url:
        raise ValueError("未配置数据库 URL")
    engine = create_engine_from_url(url, settings=settings)
    session_factory = sessionmaker_for_engine(engine)
    try:
        with session_factory() as db:
            service = StorageReconcileService(db, StorageService.from_settings(settings))
            report = service.scan(dry_run=dry_run, verify_sha256=verify_sha256)
    finally:
        engine.dispose()

    findings = [
        {"kind": f.kind, "backend": f.backend, "area": f.area, "object_key": f.object_key,
         "object_id": f.object_id, "quarantined": f.quarantined, "details": dict(f.details)}
        for f in report.findings
    ]
    kind_counts: dict[str, int] = {}
    for finding in findings:
        kind_counts[finding["kind"]] = kind_counts.get(finding["kind"], 0) + 1
    empty_scan = report.scanned_metadata_count == 0 and report.scanned_physical_count == 0
    ok = not findings
    payload = {
        "ok": ok,
        "dry_run": report.dry_run,
        "verify_sha256": verify_sha256,
        "scanned_metadata_count": report.scanned_metadata_count,
        "scanned_physical_count": report.scanned_physical_count,
        "quarantined_count": report.quarantined_count,
        "finding_count": len(findings),
        "finding_kinds": kind_counts,
        "empty_scan": empty_scan,
        "findings": findings,
    }
    if findings:
        payload["errors"] = [f"存储对账发现 {len(findings)} 项差异"]
    elif empty_scan:
        payload["warnings"] = ["未扫描到任何元数据或物理对象"]
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--verify-sha256", dest="verify_sha256", action="store_true", default=True)
    parser.add_argument("--no-verify-sha256", dest="verify_sha256", action="store_false")
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--record-quarantine", dest="dry_run", action="store_false",
                        help="按现有服务记录隔离发现（仍不物理删除）")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        payload = run_reconcile(
            args.database_url,
            dry_run=args.dry_run,
            verify_sha256=args.verify_sha256,
        )
        code = 0 if payload["ok"] else 1
    except Exception as exc:  # noqa: BLE001
        payload = {
            "ok": False,
            "dry_run": args.dry_run,
            "verify_sha256": args.verify_sha256,
            "errors": [f"{type(exc).__name__}: {exc}"],
            "findings": [],
        }
        code = 1
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
