"""Student question summaries are per-version, but policy is per question."""
from sqlalchemy import event, select

from app.models import (
    Assignment, Course, EnvironmentProfile, EnvironmentVersion, JudgeQuestion,
    PackageCatalog, ProfileVersionPackage,
)
from conftest import auth_header, create_user, grant_teaching_fixture, login


def _student_questions(client, factory, teacher, student):
    with factory() as db:
        profile = EnvironmentProfile(slug="qa-summary", display_name="课程环境", status="active")
        db.add(profile)
        db.flush()

        def version(number, spec, built=True):
            entry = EnvironmentVersion(
                profile_id=profile.id, version_number=number,
                status="available" if built else "draft", resolved_spec=spec,
                base_image_ref="fixture-only-base", image_digest="sha256:" + "a" * 64 if built else None,
                python_version="3.12", minimum_memory_mb=256, manifest_sha256="d" * 64,
            )
            db.add(entry)
            db.flush()
            return entry.id

        legacy = version(1, None)
        locked = version(2, {"import_names": ["pandas", "numpy", "pandas"]})
        empty = version(3, {"import_names": []})
        unavailable = version(4, None, built=False)
        package = PackageCatalog(
            normalized_name="fixture-legacy", pip_name="fixture-legacy", source_key="pypi",
            locked_version="1.0", import_names=["legacy_import"],
        )
        db.add(package)
        course = Course(teacher_id=teacher.id, title="环境摘要", status="published")
        db.add(course)
        db.flush()
        for vid in (legacy, locked, empty):
            db.add(ProfileVersionPackage(environment_version_id=vid, package_catalog_id=package.id, display_order=0))
        task = Assignment(course_id=course.id, title="练习", status="published",
                          environment_version_id=legacy, import_policy_mode="restricted",
                          allowed_imports=["legacy_import"])
        db.add(task)
        db.flush()
        grant_teaching_fixture(db, course, [student.id])
        db.commit()
    token, _ = login(client, student.username)
    return task.id, auth_header(token), locked, empty, unavailable


def test_bulk_question_summaries_preserve_inheritance_and_overrides(client, db_session_factory):
    teacher = create_user(db_session_factory, "summary_t", "teacher")
    student = create_user(db_session_factory, "summary_s", "student")
    task, auth, locked, empty, unavailable = _student_questions(client, db_session_factory, teacher, student)
    engine = db_session_factory.kw["bind"]

    def add_questions(start, end):
        with db_session_factory() as db:
            for i in range(start, end):
                variant = i % 3
                db.add(JudgeQuestion(
                    assignment_id=task, title=f"Q{i}", function_name="demo", hidden_tests="private-marker",
                    environment_version_id=locked if variant == 2 else None,
                    import_policy_mode=("inherit", "unrestricted", "restricted")[variant],
                    allowed_imports=["pandas"] if variant == 2 else [],
                ))
            db.commit()

    def read():
        queries = []

        def count(conn, cursor, statement, params, context, many):
            if statement.lstrip().upper().startswith("SELECT"):
                queries.append(statement.lower())

        event.listen(engine, "before_cursor_execute", count)
        try:
            result = client.get(f"/api/v1/assignments/{task}/questions", headers=auth)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert result.status_code == 200
        assert "private-marker" not in result.text and "fixture-only-base" not in result.text
        env_queries = [s for s in queries if any(name in s for name in (
            "environment_versions", "environment_profiles", "profile_version_packages", "package_catalog"))]
        return result.json()["items"], len(queries), len(env_queries)

    add_questions(0, 3)
    small, small_total, small_env = read()
    add_questions(3, 30)
    large, large_total, large_env = read()
    assert len(large) == 30 and large[:3] == small
    for index, item in enumerate(large):
        summary = item["environment_summary"]
        variant = index % 3
        assert summary == {
            "display_name": "课程环境", "version_label": "v2" if variant == 2 else "v1",
            "python_version": "3.12",
            "imports": ["numpy", "pandas"] if variant == 2 else ["legacy_import"],
            "import_policy_mode": ("restricted", "unrestricted", "restricted")[variant],
            "allowed_imports": (["legacy_import"], [], ["pandas"])[variant],
        }

    with db_session_factory() as db:
        first, second = db.scalars(select(JudgeQuestion).where(
            JudgeQuestion.assignment_id == task).order_by(JudgeQuestion.id).limit(2)).all()
        first.environment_version_id, second.environment_version_id = empty, unavailable
        db.commit()
    changed, _, _ = read()
    assert changed[0]["environment_summary"]["imports"] == []
    assert changed[1]["environment_summary"] is None
    assert (small_env, large_env) == (2, 2), (small_total, large_total, small_env, large_env)
    assert large_total == small_total
