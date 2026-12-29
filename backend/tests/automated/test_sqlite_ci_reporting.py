"""The SQLite gate must keep the full suite's verdict and its evidence on a red run."""
from pathlib import Path
import shlex
import subprocess
import sys
from xml.etree import ElementTree as ET

import yaml


ROOT = Path(__file__).resolve().parents[3]


def test_sqlite_ci_preserves_failed_test_and_report(tmp_path):
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["backend-test-sqlite"]
    step = next(s for s in job["steps"] if "python -m pytest" in s.get("run", ""))
    # Exercise the actual pytest options without executing workflow shell fragments.
    command = shlex.split(step["run"])
    assert command[:3] == ["python", "-m", "pytest"]
    (tmp_path / "test_sample.py").write_text(
        "import pytest\n"
        "def test_first(): assert False, 'expected failure'\n"
        "def test_second(): pytest.skip('expected skip')\n"
        "def test_third(): pass\n"
    )
    result = subprocess.run(
        [sys.executable, *command[1:]], cwd=tmp_path, capture_output=True,
        text=True, timeout=30, check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    for name, outcome in (("first", "FAILED"), ("second", "SKIPPED"), ("third", "PASSED")):
        assert f"test_sample.py::test_{name} {outcome}" in result.stdout
    assert not step.get("continue-on-error")

    upload = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["if"] == "always()"
    # actions/upload-artifact resolves path at repo root; pytest writes in backend.
    backend = Path(job["defaults"]["run"]["working-directory"])
    report = tmp_path / Path(upload["with"]["path"]).relative_to(backend)
    cases = {c.get("name"): c for c in ET.parse(report).iter("testcase")}
    assert set(cases) == {"test_first", "test_second", "test_third"}
    assert cases["test_first"].find("failure") is not None
    assert cases["test_second"].find("skipped") is not None
    assert not list(cases["test_third"])
