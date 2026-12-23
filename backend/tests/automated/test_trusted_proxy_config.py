"""可信代理白名单：生产必填、必须可解析且拒绝信任全部地址。"""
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
        account_security_keys="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_production_requires_trusted_proxy_cidrs():
    with pytest.raises(ValueError, match="DAI_TRUSTED_PROXY_CIDRS 未设置"):
        production_settings(trusted_proxy_cidrs="")


@pytest.mark.parametrize(
    "value",
    ["0.0.0.0/0", "::/0", "10.0.0.0/0", "172.16.0.1/0"],
)
def test_production_rejects_trust_everything_networks(value):
    with pytest.raises(ValueError, match="禁止信任全部地址"):
        production_settings(trusted_proxy_cidrs=value)


@pytest.mark.parametrize("value", ["172.16.0.0/33", "not-a-network/12", "10.0.0.0/x"])
def test_production_rejects_malformed_cidr(value):
    with pytest.raises(ValueError, match="非法 IP/CIDR"):
        production_settings(trusted_proxy_cidrs=value)


def test_production_accepts_private_proxy_list():
    settings = production_settings(
        trusted_proxy_cidrs="172.16.0.0/12, 10.20.0.0/16, 192.168.1.10",
    )
    assert settings.trusted_proxy_cidrs == "172.16.0.0/12, 10.20.0.0/16, 192.168.1.10"


def test_production_rejects_literal_hostname_entries():
    with pytest.raises(ValueError, match="非法 IP/CIDR"):
        production_settings(trusted_proxy_cidrs="nginx")


def test_development_allows_empty_and_testclient_peer():
    assert Settings(_env_file=None).trusted_proxy_cidrs == ""
    settings = Settings(_env_file=None, trusted_proxy_cidrs="testclient,10.0.0.0/8")
    assert settings.trusted_proxy_cidrs == "testclient,10.0.0.0/8"


def test_development_still_rejects_wildcard_networks():
    with pytest.raises(ValueError, match="禁止信任全部地址"):
        Settings(_env_file=None, trusted_proxy_cidrs="0.0.0.0/0")
