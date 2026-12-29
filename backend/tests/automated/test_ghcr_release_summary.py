"""Exercise the release-summary step as a local shell command; never publish images."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml


WORKFLOW = Path(__file__).resolve().parents[3] / ".github/workflows/ci.yml"
ROLES = ("backend", "frontend", "judge", "kernel")
PREFIX = "ghcr.io/example/experiment-platform"
EXPRESSION = re.compile(r"\$\{\{\s*steps\.(\w+)\.outputs\.(\w+)\s*\}\}")


def summary_step():
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["publish-images"]["steps"]
    return next(step for step in steps if "GITHUB_STEP_SUMMARY" in step.get("run", ""))


def render_summary(tmp_path, overrides=None):
    # Supply the build-push action output contract, then execute the same workflow
    # entry point that GitHub executes, writing only to a temporary summary.
    values = {role: "sha256:" + f"{i:064x}" for i, role in enumerate(ROLES, start=1)}
    values.update(overrides or {})
    lookup = {("repo", "prefix"): PREFIX, **{(r, "digest"): d for r, d in values.items()}}

    def render(value):
        return EXPRESSION.sub(lambda m: lookup[m.group(1), m.group(2)], value)

    step = summary_step()
    summary = tmp_path / "summary.md"
    summary.write_text("existing diagnostics\n", encoding="utf-8")
    env = {**os.environ, **{k: render(v) for k, v in step.get("env", {}).items()},
           "GITHUB_STEP_SUMMARY": str(summary)}
    shell = step.get("shell", "bash")  # Ubuntu runner default
    commands = {"python": [sys.executable, "-c"], "bash": ["bash", "-euo", "pipefail", "-c"]}
    result = subprocess.run([*commands[shell], render(step["run"])],
                            env=env, capture_output=True, text=True)
    return result, summary.read_text(encoding="utf-8"), values


def test_release_summary_requires_success_of_preceding_pushes():
    step = summary_step()
    # Default Actions step condition is success(). Partial failed publications
    # may expose individual action outputs, but must not get deployment advice.
    assert step.get("if", "success()").strip() == "success()"


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("bad", ["", "latest", "sha256:" + "a" * 63])
def test_incomplete_publication_never_writes_deployable_summary(tmp_path, role, bad):
    result, summary, _ = render_summary(tmp_path, {role: bad})
    assert result.returncode != 0, role
    assert summary == "existing diagnostics\n"


def test_complete_publication_emits_all_four_pinned_references(tmp_path):
    result, summary, digests = render_summary(tmp_path)
    assert result.returncode == 0, result.stderr
    for role, digest in digests.items():
        assert summary.count(f"DAI_{role.upper()}_IMAGE={PREFIX}/dai-{role}@{digest}\n") == 1
