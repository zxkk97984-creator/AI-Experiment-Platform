#!/usr/bin/env python3
"""Trace all 48 readiness tasks from the plan checklist to the runlog (plan 08.5).

Checks that every task id in `docs/production-readiness-plan.md` has a row in
`docs/production-readiness-runlog.md`, that development/automation evidence is
recorded consistently, lists field/integration items still pending on-site
verification separately, and verifies the runlog version/commit matches the
release manifest when supplied.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TASK_RE = re.compile(r"^-\s*\[\s*[xX ]?\s*\]\s*\*\*(\d{2}\.\d+)\s*(.*?)\*\*", re.MULTILINE)
HEADER_ALIASES = {
    "编号": "id", "任务": "task", "实现状态": "implementation",
    "自动化测试": "automated_tests", "隔离集成验证": "isolated_integration",
    "现场验收": "onsite", "关联提交": "commits", "剩余问题": "remaining",
    "备注": "remaining",
}


def parse_plan_tasks(plan_path: Path) -> dict[str, str]:
    text = plan_path.read_text(encoding="utf-8")
    tasks = {}
    for match in TASK_RE.finditer(text):
        task_id = match.group(1)
        title = match.group(2).strip().rstrip("*").strip()
        tasks[task_id] = title
    return tasks


def parse_runlog(runlog_path: Path) -> tuple[dict[str, dict], dict]:
    lines = runlog_path.read_text(encoding="utf-8").splitlines()
    headers: list[str] = []
    rows: dict[str, dict] = {}
    meta: dict = {"header": {}, "malformed": []}
    for line in lines:
        if line.startswith("<!--") or line.startswith(">"):
            for key in ("版本", "提交", "环境", "生成时间"):
                match = re.search(rf"{key}\s*[:：]\s*([^;；|]+)", line)
                if match:
                    meta["header"][key] = match.group(1).strip()
        if "|" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not headers:
            if "编号" in cells:
                headers = [HEADER_ALIASES.get(c.strip(), c.strip()) for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells) or not cells:
            continue
        if len(cells) < len(headers):
            meta["malformed"].append(line[:120])
            continue
        row = dict(zip(headers, cells))
        task_id = row.get("id", "").strip("* ").strip()
        if re.fullmatch(r"\d{2}\.\d+", task_id):
            rows[task_id] = row
    return rows, meta


def evaluate_traceability(plan_tasks: dict[str, str], runlog_rows: dict[str, dict], *,
                          release_manifest: dict | None = None,
                          runlog_meta: dict | None = None,
                          head_sha: str | None = None,
                          require_complete: bool = True) -> dict:
    missing = sorted(set(plan_tasks) - set(runlog_rows), key=lambda x: [int(p) for p in x.split(".")])
    extra = sorted(set(runlog_rows) - set(plan_tasks))
    incomplete = []
    pending_onsite = []
    automation_failures = []
    missing_commits = []

    def _failed_status(text: str) -> bool:
        # Only treat status tokens as failures; parenthesized evidence notes may
        # legitimately contain words like "落库失败计数".
        stripped = re.sub(r"（[^）]*）", "", text or "")
        return "失败" in stripped
    for task_id in sorted(plan_tasks, key=lambda x: [int(p) for p in x.split(".")]):
        row = runlog_rows.get(task_id)
        if row is None:
            continue
        implementation = row.get("implementation", "")
        automated = row.get("automated_tests", "")
        isolated = row.get("isolated_integration", "")
        onsite = row.get("onsite", "")
        commits = row.get("commits", "")
        if "已完成" not in implementation:
            incomplete.append({"id": task_id, "implementation": implementation})
        if "通过" not in automated and "不适用" not in automated:
            automation_failures.append({"id": task_id, "automated": automated})
        if _failed_status(automated) or _failed_status(isolated) or _failed_status(onsite):
            automation_failures.append({"id": task_id, "detail": f"{automated} / {isolated} / {onsite}"})
        if "现场" not in onsite and "通过" not in onsite and "不适用" not in onsite:
            pending_onsite.append({"id": task_id, "onsite": onsite or "未记录"})
        elif "待现场" in onsite or "待验证" in onsite:
            pending_onsite.append({"id": task_id, "onsite": onsite})
        if not commits or commits in ("—", "-", "待提交"):
            missing_commits.append(task_id)
    version_check = {"checked": False}
    if release_manifest is not None:
        manifest_sha = str((release_manifest.get("code") or {}).get("git_sha") or "")
        target_version = str(release_manifest.get("target_version") or "")
        header = (runlog_meta or {}).get("header") or {}
        header_text = " ".join(f"{k}={v}" for k, v in header.items())
        commits_text = header_text + " " + " ".join(str(r.get("commits", "")) for r in runlog_rows.values())
        short_sha = manifest_sha[:7] if manifest_sha else ""
        head_short = (head_sha or "")[:7]
        commit_match = bool(
            short_sha and short_sha not in ("unknown", "")
            and (short_sha in commits_text or (head_short and short_sha == head_short))
        )
        version_match = bool(target_version and target_version in header_text)
        version_check = {
            "checked": True, "manifest_sha": manifest_sha,
            "target_version": target_version, "commit_match": commit_match,
            "version_match": version_match, "manifest_ok": bool(release_manifest.get("ok")),
        }
        if not release_manifest.get("ok"):
            version_check["note"] = "发布清单自身检查未全部通过"
    ok = (not missing and not incomplete and not automation_failures and not missing_commits
          and not extra and len(plan_tasks) == 48) if require_complete else not missing
    if version_check.get("checked") and not (version_check.get("commit_match")
                                             and version_check.get("version_match")
                                             and version_check.get("manifest_ok")):
        ok = False
    return {
        "ok": ok,
        "plan_task_count": len(plan_tasks),
        "runlog_row_count": len(runlog_rows),
        "missing_tasks": missing,
        "extra_tasks": extra,
        "incomplete_implementation": incomplete,
        "automation_gaps": automation_failures,
        "missing_commits": missing_commits,
        "pending_onsite": pending_onsite,
        "version_check": version_check,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=ROOT / "docs/production-readiness-plan.md")
    parser.add_argument("--runlog", type=Path, default=ROOT / "docs/production-readiness-runlog.md")
    parser.add_argument("--release-manifest", type=Path, default=None)
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args(argv)
    plan_tasks = parse_plan_tasks(args.plan)
    if not args.runlog.exists():
        report = {"ok": False, "plan_task_count": len(plan_tasks), "missing_tasks": sorted(plan_tasks),
                  "error": "runlog 不存在"}
    else:
        rows, meta = parse_runlog(args.runlog)
        manifest = json.loads(args.release_manifest.read_text(encoding="utf-8")) if args.release_manifest else None
        head_sha = None
        try:
            import subprocess

            head_sha = subprocess.run(
                ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10,
                cwd=ROOT,
            ).stdout.strip() or None
        except Exception:
            head_sha = None
        report = evaluate_traceability(plan_tasks, rows, release_manifest=manifest,
                                       runlog_meta=meta, head_sha=head_sha,
                                       require_complete=not args.allow_incomplete)
        report["runlog_meta"] = meta
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
