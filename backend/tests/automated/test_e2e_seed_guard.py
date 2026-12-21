"""The browser fixtures reset records and must not pick up an implicit database."""

import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("missing", ["environment", "mode", "url"])
def test_seed_e2e_requires_explicit_disposable_development_db(tmp_path, missing):
    script = Path(__file__).resolve().parents[3] / "scripts" / "seed_e2e.py"
    env = {k: v for k, v in os.environ.items() if not k.startswith("DAI_")}
    env.update(
        PYTHONUTF8="1",
        DAI_ENVIRONMENT="production" if missing == "environment" else "development",
        DAI_MIGRATION_MODE="production" if missing == "mode" else "disposable",
        DAI_DATABASE_URL="" if missing == "url" else "sqlite:///must-not-open.db",
        DAI_ENV_FILE="",
    )
    result = subprocess.run(
        [sys.executable, str(script)], cwd=tmp_path, env=env, capture_output=True,
        encoding="utf-8", timeout=15, check=False,
    )
    assert result.returncode != 0
    assert "DAI_MIGRATION_MODE=disposable" in result.stderr
    assert not (tmp_path / "must-not-open.db").exists()
