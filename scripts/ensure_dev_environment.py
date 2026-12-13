#!/usr/bin/env python3
"""确保开发库的 basic 环境版本对应真实可运行的本地镜像。

`scripts/bootstrap_database.py` 在 empty -> b4c5d6e7f890 阶段必须先写入一条
basic available 记录，迁移才能继续。disposable 模式使用的
`sha256:dddd...` 只是迁移占位值，不是真实镜像。

本脚本在迁移完成后执行一次真实构建（Dockerfile + import smoke），再把
basic v1 的 image_digest 更新为本地镜像 ID。后续启动检测到镜像仍存在时直接
跳过，因此不会每次启动重新构建。

仅用于隔离开发/测试环境。生产必须使用已审计的 registry digest。
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.environ.setdefault("DAI_ENV_FILE", str(BACKEND / ".env"))
os.environ.setdefault("DAI_ENVIRONMENT", "development")
os.environ.setdefault("DAI_MIGRATION_MODE", "disposable")

from sqlalchemy import select

from app.config import get_settings
from app.database import SessionLocal
from app.models import (
    EnvironmentProfile,
    EnvironmentVersion,
    PackageCatalog,
    ProfileVersionPackage,
)
from app.services.environment_builder import (
    canonical_build_spec,
    execute_build,
    render_dockerfile,
    spec_dockerfile_sha256,
)
from app.services.environment_seed import SEED_PACKAGES, SEED_PROFILES, seed_environment_catalog

DISPOSABLE_DIGEST = "sha256:" + "d" * 64


def image_exists(image_ref: str) -> bool:
    if not image_ref:
        return False
    result = subprocess.run(
        ["docker", "image", "inspect", image_ref],
        capture_output=True,
        text=True,
        timeout=30,
    )
    return result.returncode == 0


def main() -> int:
    settings = get_settings()
    if settings.environment == "production":
        print("拒绝在 production 环境执行开发镜像补全", file=sys.stderr)
        return 2

    with SessionLocal() as db:
        # 包目录 + data/torch 草稿档位：与管理员环境页的目录保持一致。
        seed_environment_catalog(db, settings, enqueue=False)
        profile = db.scalar(select(EnvironmentProfile).where(EnvironmentProfile.slug == "basic"))
        if profile is None:
            print("basic 环境档位不存在，请先执行数据库 bootstrap", file=sys.stderr)
            return 1
        version = db.scalar(
            select(EnvironmentVersion).where(
                EnvironmentVersion.profile_id == profile.id,
                EnvironmentVersion.version_number == 1,
            )
        )
        if version is None:
            print("basic v1 不存在，请先执行数据库 bootstrap", file=sys.stderr)
            return 1

        current = version.image_digest or ""
        if current and current != DISPOSABLE_DIGEST and image_exists(current):
            print(f"basic v1 已可用：{current}")
            changed = False
            if profile.current_version_id != version.id:
                profile.current_version_id = version.id
                changed = True
            if (version.base_image_ref or "").endswith("sha256:" + "0" * 64):
                version.base_image_ref = settings.env_base_image
                changed = True
            if changed:
                db.commit()
            return 0

        # disposable 迁移占位值只允许存在于首次迁移和首次构建之间。
        if current and current != DISPOSABLE_DIGEST:
            print(f"basic v1 记录的镜像已不存在，重新构建：{current}")

        package_specs = next(p for p in SEED_PROFILES if p["slug"] == "basic")["packages"]
        packages: list[PackageCatalog] = []
        for pip_name in package_specs:
            seed_pkg = next(p for p in SEED_PACKAGES if p["pip_name"] == pip_name)
            pkg = db.scalar(
                select(PackageCatalog).where(
                    PackageCatalog.normalized_name == seed_pkg["pip_name"].lower(),
                    PackageCatalog.locked_version == seed_pkg["locked_version"],
                    PackageCatalog.source_key == seed_pkg["source_key"],
                )
            )
            if pkg is None:
                raise SystemExit(f"缺少包目录记录：{pip_name}")
            relation = db.scalar(
                select(ProfileVersionPackage).where(
                    ProfileVersionPackage.environment_version_id == version.id,
                    ProfileVersionPackage.package_catalog_id == pkg.id,
                )
            )
            if relation is None:
                relation = ProfileVersionPackage(
                    environment_version_id=version.id,
                    package_catalog_id=pkg.id,
                    display_order=len(packages),
                )
                db.add(relation)
                db.flush()
            packages.append(pkg)

        base_image_ref = version.base_image_ref or settings.env_base_image
        if base_image_ref.endswith("sha256:" + "0" * 64) or base_image_ref.endswith("sha256:" + "1" * 64):
            # 分阶段 bootstrap 在 disposable 模式允许写入占位基础镜像引用；
            # 真实构建必须替换为开发配置中的有效镜像。
            base_image_ref = settings.env_base_image
        spec = canonical_build_spec(
            base_image_ref=base_image_ref,
            profile_slug="basic",
            version_number=version.version_number,
            packages=packages,
            settings=settings,
        )
        dockerfile = render_dockerfile(spec)
        print(f"构建开发 basic 镜像：{spec.base_image} -> {spec.image_tag}")
        result = execute_build(
            spec,
            settings,
            on_log=lambda line: print(line, flush=True),
            temp_tag=spec.image_tag,
            dockerfile_text=dockerfile,
        )
        if not image_exists(result.image_digest):
            raise SystemExit(f"构建返回的镜像不存在：{result.image_digest}")

        version.status = "available"
        version.base_image_ref = base_image_ref
        version.image_digest = result.image_digest
        version.image_tag = spec.image_tag
        version.python_version = spec.python_version
        version.dockerfile_sha256 = spec_dockerfile_sha256(dockerfile)
        version.resolved_packages = result.resolved_packages
        version.available_at = datetime.now(timezone.utc)
        profile.current_version_id = version.id
        db.commit()
        print(f"basic v1 已绑定真实镜像：{result.image_digest}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
