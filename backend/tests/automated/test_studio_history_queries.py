"""Studio history must preserve empty manifests and old directories without N+1."""

from sqlalchemy import event

from app.models import NotebookTemplateVersion, StudioAssetManifest
from app.services.studio_asset_service import StudioAssetBundleService
from app.storage import StorageService
from test_studio import _headers, studio_context as studio_context_fixture
from test_studio_asset_manifests import _template_from_import


def test_history_batches_manifests_without_changing_legacy_versions(
    client, db_session_factory, request, test_settings
):
    studio_context = request.getfixturevalue("studio_context_fixture")
    template_id = _template_from_import(client, studio_context)["id"]
    route = f"/api/v1/studio/templates/{template_id}"
    headers = _headers(studio_context, "studio_teacher")
    with db_session_factory() as db:
        engine = db.get_bind()

    def history(size):
        queries = []

        def count(conn, cursor, statement, parameters, context, executemany):
            sql = statement.lower().lstrip()
            if sql.startswith("select") and "studio_asset_manifest" in sql:
                queries.append(sql)

        event.listen(engine, "before_cursor_execute", count)
        try:
            response = client.get(f"{route}/versions", headers=headers)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert response.status_code == 200, response.text
        data = response.json()
        assert [v["version_number"] for v in data] == list(range(1, size + 1))
        return data, len(queries)

    assert history(0) == ([], 0)
    published = client.post(f"{route}/publish", headers=headers)
    assert published.status_code == 201, published.text
    first = published.json()
    initial, count_one = history(1)
    assert initial == [first]
    prefix = f"templates/{template_id}/legacy-assets"
    StudioAssetBundleService(StorageService.from_settings(test_settings)).put(
        prefix, (("assets/legacy.csv", b"legacy\n"),)
    )

    counts = [count_one]
    start = 2
    for size in (20, 60, 501):
        with db_session_factory() as db:
            versions = [
                NotebookTemplateVersion(
                    template_id=template_id, version_number=n, sha256=first["sha256"],
                    published_by_id=first["published_by_id"],
                    environment_version_id=first["environment_version_id"],
                    assets_dir=prefix if n in (2, 3) else None,
                )
                for n in range(start, size + 1)
            ]
            db.add_all(versions)
            db.flush()
            # Versions 2 and 3 have the same directory. Only 3 lacks a manifest.
            db.add_all([
                StudioAssetManifest(version_id=v.id) for v in versions if v.version_number != 3
            ])
            db.commit()
        start = size + 1

        data, queries = history(size)
        counts.append(queries)
        assert data[0] == first
        assert data[1]["asset_manifest_id"] is not None and not data[1]["assets"]
        assert data[2]["asset_manifest_id"] is None
        assert [a["relative_path"] for a in data[2]["assets"]] == ["assets/legacy.csv"]
        assert all(v["asset_manifest_id"] and not v["assets"] for v in data[3:])

    assert 0 < count_one <= 2 and counts[:3] == [count_one] * 3, counts
    assert counts[3] <= 4, counts
