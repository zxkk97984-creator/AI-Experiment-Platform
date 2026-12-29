#!/usr/bin/env python3
"""CLI for read-only storage reconciliation with checksum verification (plan 04.5).

Wraps StorageReconcileService so operators can run the existing read-only scan
with `--verify-sha256` against the configured storage backend and output a
machine-readable report.  Never deletes physical objects.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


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
    if args.database_url:
        os.environ["DAI_DATABASE_URL"] = args.database_url
    from app.config import get_settings
    from app.database import SessionLocal
    from app.services.storage_reconcile import StorageReconcileService
    from app.storage import StorageService

    settings = get_settings()
    with SessionLocal() as db:
        service = StorageReconcileService(db, StorageService.from_settings(settings))
        report = service.scan(dry_run=args.dry_run, verify_sha256=args.verify_sha256)
    payload = {
        "ok": True,
        "dry_run": report.dry_run,
        "verify_sha256": args.verify_sha256,
        "scanned_metadata_count": report.scanned_metadata_count,
        "scanned_physical_count": report.scanned_physical_count,
        "quarantined_count": report.quarantined_count,
        "findings": [
            {"kind": f.kind, "backend": f.backend, "area": f.area, "object_key": f.object_key,
             "object_id": f.object_id, "quarantined": f.quarantined, "details": dict(f.details)}
            for f in report.findings
        ],
    }
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
