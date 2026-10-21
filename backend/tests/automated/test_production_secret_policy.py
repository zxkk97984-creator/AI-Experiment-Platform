"""Production secret hygiene: placeholders, length, diversity and repr."""
import pytest

from app.config import Settings


def production_settings(**overrides):
    values = dict(
        environment="production",
        secret_key="0123456789abcdef" * 4,
        database_url="mysql+pymysql://dai:unique-password@mysql/dai_platform",
        cors_origins="https://school.example",
        judge_work_dir="/app/judge-work",
        judge_host_work_dir="/srv/dai/judge-work",
        env_base_image="python:3.12-slim@sha256:" + "a" * 64,
        judge_image="dai-judge-python@sha256:" + "b" * 64,
        kernel_image="dai-kernel-python@sha256:" + "c" * 64,
        trusted_proxy_cidrs="172.16.0.0/12",
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.mark.parametrize(
    "secret",
    [
        "change-me-in-production",
        "change-me-to-a-random-64-char-string",
        "replace-with-a-long-random-secret-value",
        "dev-only-local-secret-0123456789abcdef",
        "short-secret",
        "a" * 64,
    ],
)
def test_production_rejects_placeholder_or_weak_secret(secret):
    with pytest.raises(ValueError, match="DAI_SECRET_KEY"):
        production_settings(secret_key=secret)


def test_production_accepts_high_entropy_secret_and_hides_it_from_repr():
    secret = "0123456789abcdef" * 4
    settings = production_settings(secret_key=secret)
    assert settings.secret_key == secret
    assert secret not in repr(settings)
