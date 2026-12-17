import pytest

from conftest import _external_test_url


@pytest.mark.parametrize("missing", ["DAI_ENVIRONMENT", "DAI_MIGRATION_MODE", "DAI_ALLOW_TEST_DB_RESET"])
def test_external_reset_requires_explicit_disposable_database(monkeypatch, missing):
    url = "mysql+pymysql://test:private@localhost/disposable"
    monkeypatch.setenv("DAI_ENVIRONMENT", "development")
    monkeypatch.setenv("DAI_MIGRATION_MODE", "disposable")
    monkeypatch.setenv("DAI_ALLOW_TEST_DB_RESET", "1")
    monkeypatch.setenv("DAI_DATABASE_URL", url)
    assert _external_test_url() == url
    monkeypatch.delenv(missing)
    with pytest.raises(pytest.UsageError) as error:
        _external_test_url()
    assert "private" not in str(error.value)
    monkeypatch.delenv("DAI_DATABASE_URL")
    assert not _external_test_url()
