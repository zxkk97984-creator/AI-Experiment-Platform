# -*- coding: utf-8 -*-
"""课程资料：真实写入隔离本地存储的 Markdown/CSV/代码模板文件与元数据。"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Chapter, CourseMaterial, StorageObject, User

from .content_courses import COURSES
from .rng import make_rng

logger = logging.getLogger("dai.seed_realistic.materials")

COURSE_DEF_BY_CODE = {c["code"]: c for c in COURSES}
CATEGORIES = ["lecture", "dataset", "guide", "template", "case"]
CATEGORY_TITLES = {
    "lecture": "章节讲义", "dataset": "示例数据集", "guide": "实验指导",
    "template": "代码模板", "case": "教学案例",
}


def _as_utc(v):
    if v is None:
        return None
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)


def create_course_materials(db: Session, cfg, ctx, people: dict) -> dict:
    """生成课程资料（真实文件字节 + storage_objects + course_materials 行）。"""
    settings = get_settings()
    if db.get_bind().dialect.name == "sqlite":
        root = (Path(tempfile.gettempdir()) / "dai_realistic_materials" / cfg.batch_id).resolve()
    else:
        root = Path(settings.material_storage_path).resolve()
    root.mkdir(parents=True, exist_ok=True)
    ctx["material_root"] = str(root)
    anchor = cfg.anchor
    profiles = people["profiles"]
    target = int(cfg.profile.get("materials_target", 0))
    if target <= 0:
        return {"materials": 0, "files": 0}
    # 可挂载的当前/历史课程行
    course_rows = [(key, off) for key, off in ctx["offerings"].items()
                   if off["term_key"] in ("closed", "current") and off["course_def"]["status"] == "published"]
    # 去重到 (course_id, offering info)
    seen_courses: dict[int, dict] = {}
    for key, off in course_rows:
        seen_courses.setdefault(off["course_id"], off)
    course_items = list(seen_courses.items())
    if not course_items:
        return {"materials": 0, "files": 0}
    rng = make_rng(cfg.seed, "materials")
    written_files: list[str] = ctx.setdefault("written_files", [])
    materials = []
    used_titles = set()
    per_course_counter: dict[int, int] = {}
    for i in range(target):
        course_id, off = course_items[i % len(course_items)]
        course_def = off["course_def"]
        chapters = ctx["chapters_by_course"].get(course_id) or []
        chapter = chapters[(i // max(1, len(course_items))) % len(chapters)] if chapters else None
        category = CATEGORIES[i % len(CATEGORIES)]
        if category == "dataset":
            category = "dataset"
        chapter_title = chapter.title if chapter is not None else course_def["title"]
        base_title = f"{course_def['title']} · {CATEGORY_TITLES[category]}：{chapter_title}"
        title = base_title[:200]
        suffix = 2
        while (course_id, title) in used_titles:
            title = (base_title[:190] + f"（{suffix}）")
            suffix += 1
        used_titles.add((course_id, title))
        per_course_counter[course_id] = per_course_counter.get(course_id, 0) + 1
        idx = per_course_counter[course_id]
        seq = i + 1
        status = "draft" if (category == "guide" and i % 17 == 5) else ("archived" if (category == "case" and i % 29 == 7) else "published")
        # 文件内容（真实可读文本）
        if category == "dataset":
            content = "student_no,study_hours,attendance,homework_score,lab_score,exam_score\n"
            local_rng = rng.sub("dataset", i)
            for row_no in range(1, 16):
                hours = local_rng.randint(2, 18)
                attendance = local_rng.randint(60, 100)
                hw = local_rng.randint(45, 100)
                lab = local_rng.randint(40, 100)
                exam = min(100, max(20, int(hw * 0.4 + lab * 0.3 + attendance * 0.2 + hours)))
                content += f"2026{row_no:04d},{hours},{attendance},{hw},{lab},{exam}\n"
            filename = f"course-{course_def['code'].lower()}-dataset-{seq:04d}.csv"
            content_type = "text/csv"
            description = f"围绕“{chapter_title}”的小型教学合成数据集，包含学习时长、出勤与成绩字段（2 个以上数值特征）。"
        elif category == "template":
            content = (
                f"# -*- coding: utf-8 -*-\n\"\"\"{course_def['title']} · {chapter_title} 代码模板\"\"\"\n\n"
                "def main():\n"
                "    # TODO: 按实验要求补全实现\n"
                "    data = [1, 2, 3, 4, 5]\n"
                "    print('average =', sum(data) / len(data))\n\n"
                "if __name__ == '__main__':\n    main()\n"
            )
            filename = f"course-{course_def['code'].lower()}-template-{seq:04d}.py"
            content_type = "text/x-python"
            description = f"{course_def['title']} 第 {chapter.order_index + 1 if chapter else idx} 章配套代码模板，包含入口函数与待补全步骤。"
        elif category == "case":
            content = (
                f"# 教学案例：{chapter_title}\n\n## 场景说明\n本案例属于《{course_def['title']}》，"
                f"围绕 {chapter_title} 设计一个小型数据分析与模型实践任务。\n\n"
                "## 背景数据\n- 样本量：150 条教学合成记录\n- 特征：4 个数值特征 + 1 个类别标签\n- 数据划分：训练集 75%，测试集 25%\n\n"
                "## 分析步骤\n1. 读取并检查数据质量；\n2. 完成缺失值处理与特征缩放；\n3. 训练基线模型并记录评估指标；\n"
                "4. 对比不同参数下的结果，撰写结论。\n\n## 示例代码\n```python\n"
                "records = [{'score': 82}, {'score': 91}, {'score': 76}]\nprint(sum(r['score'] for r in records) / len(records))\n```\n"
            )
            filename = f"course-{course_def['code'].lower()}-case-{seq:04d}.md"
            content_type = "text/markdown"
            description = f"《{course_def['title']}》“{chapter_title}”教学案例，包含背景说明、分析步骤与示例代码。"
        else:
            content = (
                f"# {course_def['title']} · {chapter_title}\n\n## 学习目标\n- 理解 {chapter_title} 的核心概念\n"
                f"- 能够完成课堂示例并解释运行结果\n\n## 知识点梳理\n{chapter_title}是课程的重要组成部分。"
                f"本讲义从基本概念、操作步骤与常见错误三个方面展开，建议结合教材章节与在线练习同步学习。\n\n"
                f"## 示例\n```python\nvalues = [3, 1, 4, 1, 5]\nprint(sorted(set(values)))\n```\n\n"
                "## 常见错误\n- 忽略空输入与边界条件；\n- 变量命名不一致导致引用错误；\n- 忘记检查返回值类型。\n\n"
                "## 课后练习\n完成本章课后题目，并在 Notebook 或实验报告中记录关键输出与思考。\n"
            )
            filename = f"course-{course_def['code'].lower()}-{category}-{seq:04d}.md"
            content_type = "text/markdown"
            description = f"《{course_def['title']}》“{chapter_title}”{CATEGORY_TITLES[category]}，含学习目标、示例与常见错误。"
        data_bytes = content.encode("utf-8")
        digest = hashlib.sha256(data_bytes).hexdigest()
        key = f"realistic/{cfg.batch_id}/{course_def['code'].lower()}-{category}-{seq:04d}.{'csv' if category == 'dataset' else ('py' if category == 'template' else 'md')}"
        target_path = (root / key).resolve()
        if root not in target_path.parents:
            raise RuntimeError("课程资料目标路径越界")
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_bytes(data_bytes)
        written_files.append(str(target_path))
        created_at = anchor - timedelta(days=rng.randint(5, 210), hours=rng.randint(1, 9), minutes=rng.randint(0, 55))
        if status == "archived":
            created_at = anchor - timedelta(days=rng.randint(60, 180), hours=3)
        if created_at > anchor:
            created_at = anchor - timedelta(days=3)
        author = off["teacher"]
        obj = StorageObject(
            namespace="course-materials", object_key=key, backend="local", status="active",
            original_filename=filename, content_type=content_type, size_bytes=len(data_bytes),
            sha256=digest, etag=digest[:32], metadata_json={"seed_realistic": True, "batch_id": cfg.batch_id, "title": title},
            created_by_id=author.id, created_at=created_at, updated_at=created_at, version=1,
        )
        db.add(obj)
        db.flush()
        material = CourseMaterial(
            course_id=course_id, chapter_id=chapter.id if chapter is not None else None,
            title=title, description=description, category=category, source="file",
            status=status, external_url=None, storage_object_id=obj.id,
            order_index=idx, version=1, history=[], created_by_id=author.id,
            created_at=created_at, updated_at=created_at,
        )
        db.add(material)
        db.flush()
        materials.append({"material_id": material.id, "file": str(target_path), "category": category, "status": status})
    logger.info("课程资料 %s 项（真实文件 %s 个，写入 %s）", len(materials), len(written_files), root)
    return {"materials": len(materials), "files": len(written_files),
            "published": sum(1 for m in materials if m["status"] == "published"),
            "draft": sum(1 for m in materials if m["status"] == "draft"),
            "archived": sum(1 for m in materials if m["status"] == "archived")}


def remove_material_files(paths: list[str], root: Path | None = None) -> int:
    """仅删除隔离材料目录内、由本生成器创建的文件。"""
    if not paths:
        return 0
    if root is None:
        root = Path(get_settings().material_storage_path).resolve()
    removed = 0
    for path in paths:
        try:
            p = Path(path).resolve()
            if root not in p.parents:
                continue
            if p.is_file():
                p.unlink()
            # 向上清理空的批次/命名空间子目录（不越出隔离材料根目录）
            parent = p.parent.resolve()
            root_resolved = Path(root).resolve()
            while parent != root_resolved and (root_resolved == parent or root_resolved in parent.parents):
                try:
                    if parent.is_dir() and not any(parent.iterdir()):
                        parent.rmdir()
                    else:
                        break
                except OSError:
                    break
                parent = parent.parent
            removed += 1
        except OSError:
            continue
    return removed
