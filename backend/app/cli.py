import argparse

from sqlalchemy import select

from app.database import Base, SessionLocal, engine
from app.models import User
from app.security import hash_password, validate_password_rules


def create_admin(username: str, password: str, real_name: str):
    username, real_name = username.strip(), real_name.strip()
    if not username or len(username) > 80 or not real_name or len(real_name) > 120:
        raise SystemExit("请检查管理员账号及姓名长度")
    try:
        validate_password_rules(password, username)
    except ValueError as exc:
        raise SystemExit(f"密码不符合要求：{exc}") from exc
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.username == username).with_for_update())
        if existing:
            if existing.role != "admin":
                raise SystemExit("该用户名已被非管理员账号占用，请选择其他用户名")
            from app.services.account_service import change_credentials, audit
            change_credentials(db, existing, hash_password(password))
            audit(db, existing.id, 'password.cli_reset', 'user', existing.id)
            existing.real_name = real_name
            existing.role = "admin"
            existing.status = "active"
            db.commit()
            print(f"Updated admin user: {username}")
            return
        user = User(
            username=username,
            real_name=real_name,
            role="admin",
            status="active",
            password_hash=hash_password(password),
        )
        db.add(user)
        db.commit()
        print(f"Created admin user: {username}")


def seed_environments(enqueue: bool):
    """初始化环境档位种子（幂等）——数据全部来自内置常量，无任意输入面。

    --enqueue 时同时把 draft/failed 版本入队构建（Redis 只负责唤醒，DB 是事实源）。
    """
    from app.config import get_settings
    from app.services.environment_seed import seed_environment_catalog

    settings = get_settings()
    redis_client = None
    if enqueue:
        import redis as _redis

        redis_client = _redis.Redis.from_url(settings.redis_url, decode_responses=True)
    with SessionLocal() as db:
        result = seed_environment_catalog(db, settings, enqueue=enqueue, redis_client=redis_client)
        print(f"Profiles created: {result.profiles_created}")
        print(f"Packages created: {result.packages_created}")
        print(f"Versions created: {result.versions_created}")
        print(f"Enqueued: {result.enqueued}")
        print(f"Already available: {result.already_available}")
        print(f"Skipped: {result.skipped}")


def import_practice_bank(path: str, *, admin_username: str, publish: bool,
                         dry_run: bool):
    """导入外部 Python 题库（solve(data: str) -> str），按题库 id 幂等。"""
    import json
    from pathlib import Path

    from app.services.practice_bank_import import import_bank

    file_path = Path(path).expanduser()
    try:
        records = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"读取题库失败：{file_path}: {exc}") from exc
    if not isinstance(records, list):
        raise SystemExit("题库顶层必须是数组")
    with SessionLocal() as db:
        actor = db.scalar(select(User).where(
            User.username == admin_username, User.role == "admin"))
        if actor is None:
            raise SystemExit(f"管理员账号不存在：{admin_username}")
        summary = import_bank(db, records, actor=actor, publish=publish,
                              dry_run=dry_run, source=file_path.name)
    print(f"题库：{file_path}（{summary['total']} 题）")
    if dry_run:
        print(f"dry-run：将新建 {summary['created']}，将更新 {summary['updated']}，"
              f"未变化 {summary['unchanged']}")
    else:
        print(f"新建 {summary['created']}，更新 {summary['updated']}，"
              f"未变化 {summary['unchanged']}，发布 {summary['published']}")
    if summary["warnings"]:
        print(f"跳过 {len(summary['warnings'])} 个超限用例：")
        for item in summary["warnings"][:20]:
            print(f"  - {item['id']} {item['case']}: {item['error']}")
        if len(summary["warnings"]) > 20:
            print(f"  ... 其余 {len(summary['warnings']) - 20} 条省略")
    if summary["errors"]:
        print(f"失败 {len(summary['errors'])} 题：")
        for item in summary["errors"][:20]:
            print(f"  - {item['id']}: {item['error']}")
        if len(summary["errors"]) > 20:
            print(f"  ... 其余 {len(summary['errors']) - 20} 条省略")
        raise SystemExit(1)


def seed_demo(reset: bool, reference_date: str | None, skip_env_check: bool, force_fixture: bool):
    """播种 Demo 演示数据（评审 3.3）：幂等、固定参考日期、仅清理 Demo 自有数据。"""
    import sys

    from app.seed_demo import DemoSeedError, run_demo_seed

    with SessionLocal() as db:
        try:
            summary = run_demo_seed(
                db,
                reference_date=reference_date,
                reset=reset,
                skip_env_check=skip_env_check,
                force_fixture=force_fixture,
            )
        except DemoSeedError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None
        print("=" * 64)
        print("人工智能基础实验平台 —— Demo 演示数据播种完成")
        print("=" * 64)
        for key, value in summary.items():
            print(f"{key:24s}: {value}")
        print("\n固定演示账号（默认密码 Demo1234!，DAI_DEMO_PASSWORD 可覆盖）：")
        print("  管理端: demo_admin")
        print("  教师端: teacher_zhang / teacher_chen / teacher_zhao")
        print("  学生端: demo_student_elite / demo_student_average /")
        print("          demo_student_struggling / demo_student_new")
        print("  背景学生: student_24621601_01 .. student_24621606_10")


def seed_realistic(args):
    """仿真测试数据生成 / 预览 / 校验 / 安全清理入口。"""
    import sys

    from app.seed_realistic import (
        RealisticSeedError, print_summary, reset_realistic_data,
        run_realistic_seed, verify_existing,
    )

    with SessionLocal() as db:
        try:
            if args.verify_only:
                report = verify_existing(db, args.batch_id)
                print_summary(report)
                raise SystemExit(0 if report.get("passed") else 1)
            summary = run_realistic_seed(
                db,
                scale=args.scale, seed=args.seed, reference_date=args.reference_date,
                dry_run=args.dry_run, verify=args.verify, reset=args.reset_realistic,
                reset_only=args.reset_only, force_fixture=args.force_fixture,
                batch_id=args.batch_id,
                progress=(lambda step, msg: print(f"[seed-realistic] {step}: {msg}", flush=True)),
            )
            if args.verify and summary.get("batch_id") and not summary.get("dry_run") and not args.reset_only:
                # run_verify 始终执行；--verify 额外调用一次只读校验展示细节
                if "verification" not in summary:
                    summary["verification"] = verify_existing(db, summary.get("batch_id"))
            print_summary(summary)
        except RealisticSeedError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(1) from None


def main():
    import sys

    # Windows consoles may default to GBK; diagnostics and Chinese seed output
    # are explicitly UTF-8 even when redirected to a log file.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="DAI backend management commands")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("audit-student-identities", help="只读列出缺失学号或登录名与学号不一致的旧学生")
    admin_parser = subparsers.add_parser("create-admin")
    admin_parser.add_argument("--username", required=True)
    admin_parser.add_argument("--password", required=True)
    admin_parser.add_argument("--real-name", default="Administrator")
    seed_parser = subparsers.add_parser("seed-environments", help="初始化环境档位种子（幂等）")
    seed_parser.add_argument("--enqueue", action="store_true", help="同时入队构建任务")
    demo_parser = subparsers.add_parser("seed-demo", help="播种 Demo 演示数据（幂等，仅清理 Demo 自有数据）")
    demo_parser.add_argument("--reset-demo", action="store_true",
                             help="先按所有权登记表清理既有 Demo 数据再播种")
    demo_parser.add_argument("--reference-date",
                             help="参考日期：now|today 取运行当日，YYYY-MM-DD 钉死；缺省用固定默认（2026-12-07）")
    demo_parser.add_argument("--skip-env-check", action="store_true",
                             help="跳过 basic 环境版本前置校验（仅供测试）")
    demo_parser.add_argument("--force-fixture", action="store_true",
                             help="强制全部提交使用 seed_fixture（不做真实 Docker 判题）")
    realistic_parser = subparsers.add_parser(
        "seed-realistic",
        help="仿真测试数据：可配置规模/种子/参考日期；隔离库生成、校验与安全清理",
    )
    realistic_parser.add_argument("--scale", choices=["small", "standard", "large"], default="standard",
                                  help="规模档位：small / standard（默认）/ large")
    realistic_parser.add_argument("--seed", type=int, default=20261223,
                                  help="固定随机种子（默认 20261223）")
    realistic_parser.add_argument("--reference-date", default="now",
                                  help="参考时间锚点：now（默认，取当前时间）或 YYYY-MM-DD（固定可复现）")
    realistic_parser.add_argument("--dry-run", action="store_true",
                                  help="只预览规模/批次/将清理内容，不写数据库")
    realistic_parser.add_argument("--verify", action="store_true",
                                  help="生成后输出完整一致性校验报告（生成前始终校验，失败回滚）")
    realistic_parser.add_argument("--reset-realistic", action="store_true",
                                  help="先按所有权 marks 清理既有 realistic 批次再生成")
    realistic_parser.add_argument("--reset-only", action="store_true",
                                  help="只安全清理 realistic 批次，不生成数据")
    realistic_parser.add_argument("--verify-only", action="store_true",
                                  help="只读校验已有 realistic 批次，不生成")
    realistic_parser.add_argument("--batch-id", default=None,
                                  help="配合 --verify-only / --reset-only 指定批次")
    realistic_parser.add_argument("--force-fixture", action="store_true",
                                  help="显式标记历史判题/AI 评分使用合成 Fixture（realistic 生成默认即 Fixture）")
    bank_parser = subparsers.add_parser(
        "import-practice-bank",
        help="导入外部 Python 题库 JSON（solve(data: str) -> str）")
    bank_parser.add_argument("--file", required=True, help="题库 JSON 文件")
    bank_parser.add_argument("--admin", default="admin", help="导入操作人（管理员用户名）")
    bank_parser.add_argument("--draft", action="store_true",
                             help="新建题目只保存为草稿（已发布题目的更新仍会重新发布）")
    bank_parser.add_argument("--dry-run", action="store_true", help="只校验，不写数据库")
    args = parser.parse_args()
    if args.command == 'audit-student-identities':
        import json
        from sqlalchemy import or_
        with SessionLocal() as db:
            rows = db.scalars(select(User).where(User.role == 'student', or_(
                User.student_no.is_(None), User.student_no == '', User.username != User.student_no))).all()
            print(json.dumps([{'id': row.id, 'username': row.username, 'student_no': row.student_no}
                              for row in rows], ensure_ascii=False))
    elif args.command == "create-admin":
        create_admin(args.username, args.password, args.real_name)
    elif args.command == "seed-environments":
        seed_environments(args.enqueue)
    elif args.command == "seed-demo":
        seed_demo(args.reset_demo, args.reference_date, args.skip_env_check, args.force_fixture)
    elif args.command == "seed-realistic":
        seed_realistic(args)
    elif args.command == "import-practice-bank":
        import_practice_bank(args.file, admin_username=args.admin,
                             publish=not args.draft, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
