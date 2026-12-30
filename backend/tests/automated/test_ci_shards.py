"""The CI matrix must cover every test, including the unsharded MySQL checks."""
from collections import Counter
import os
from pathlib import Path
import re
import shlex
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import yaml

from conftest import pytest_collection_modifyitems as partition


WORKFLOW = Path(__file__).resolve().parents[3] / ".github/workflows/ci.yml"


@pytest.mark.parametrize("database", ["sqlite", "mysql"])
def test_ci_matrix_partitions_whole_files_once(monkeypatch, database):
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"][f"backend-test-{database}"]
    matrix = job["strategy"]["matrix"]["shard"]
    assert job["strategy"]["fail-fast"] is False
    assert sorted(matrix) == list(range(1, len(matrix) + 1))
    step = next(s for s in job["steps"] if f"{database}-suite-junit.xml" in s.get("run", ""))
    assert step["env"]["DAI_PYTEST_SHARD"] == "${{ matrix.shard }}/${{ strategy.job-total }}"
    upload = next(s for s in job["steps"] if s.get("with", {}).get("path") == f"backend/{database}-suite-junit.xml")
    assert "${{ matrix.shard }}" in upload["with"]["name"]
    assert upload["if"] == "always()"

    paths = [Path(f"test_{i}.py") for i in range(len(matrix) * 2 + 1)]
    items = [SimpleNamespace(path=p, nodeid=f"{p}::test_{i}") for p in paths for i in range(3)]
    ran = Counter()
    for index in matrix:
        monkeypatch.setenv("DAI_PYTEST_SHARD", f"{index}/{len(matrix)}")
        shard = list(reversed(items)) if index % 2 else items.copy()
        config = Mock()
        partition(config, shard)
        assert "DAI_PYTEST_SHARD" not in os.environ
        assert shard
        excluded = config.hook.pytest_deselected.call_args.kwargs["items"]
        assert not {item.path for item in shard}.intersection(item.path for item in excluded)
        assert len(shard) + len(excluded) == len(items)
        ran.update(item.nodeid for item in shard)
    assert ran == Counter(item.nodeid for item in items)


@pytest.mark.parametrize("value", ["", "0/4", "5/4", "1/0", "bad", "2/4"])
def test_invalid_or_empty_shard_fails(monkeypatch, value):
    monkeypatch.setenv("DAI_PYTEST_SHARD", value)
    with pytest.raises(pytest.UsageError):
        partition(Mock(), [SimpleNamespace(path=Path("only.py"))])


def test_mysql_exclusions_are_run_exactly_once_with_zero_skips():
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["backend-test-mysql"]
    critical = next(s for s in job["steps"] if "mysql-concurrency-junit.xml" in s.get("run", ""))
    assert critical["if"] == "matrix.shard == 1"
    assert "check_runtime_junit.py mysql-concurrency-junit.xml" in critical["run"]
    assert "DAI_PYTEST_SHARD" not in critical["env"]
    assert "DAI_CAPACITY_REDIS_URL" in critical["env"]
    paths = re.findall(r"tests/automated/[\w_]+\.py", critical["run"])
    suite = next(s for s in job["steps"] if "mysql-suite-junit.xml" in s.get("run", ""))
    ignored = [arg.removeprefix("--ignore=") for arg in shlex.split(suite["run"]) if arg.startswith("--ignore=")]
    assert len(paths) == len(set(paths))
    assert sorted(paths) == sorted(ignored)
    assert "tests/automated/test_exam_deadline_mysql_concurrency.py" in paths
    assert "tests/automated/test_practice_social_capacity_mysql.py" in paths
