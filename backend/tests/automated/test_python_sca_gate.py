"""A failed audit must not be mistaken for a clean dependency report."""
import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess

import pytest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('check_sca', ROOT / 'scripts/check_sca.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


@pytest.mark.parametrize('status,report,expected', [
    (0, {'dependencies': [{'name': 'safe', 'version': '1', 'vulns': []}]}, 0),
    (1, {'dependencies': [{'name': 'unsafe', 'version': '1', 'vulns': [{'id': 'test-advisory'}]}]}, 1),
    (2, {'dependencies': [{'name': 'safe', 'version': '1', 'vulns': []}]}, 1),
    (1, {'dependencies': [{'name': 'safe', 'version': '1', 'vulns': []}]}, 1),
    (0, {'dependencies': []}, 1),
    (0, [], 1),
])
def test_audit_exit_status_and_complete_result_are_both_required(monkeypatch, status, report, expected):
    monkeypatch.setattr(gate, 'load_accepted', lambda: {})
    monkeypatch.setattr(gate.subprocess, 'run', lambda *args, **kwargs:
                        CompletedProcess([], status, json.dumps(report), ''))
    assert gate.main() == expected


def test_expired_acceptances_are_removed():
    assert gate.load_accepted() == {}


def test_gate_policy_reference_points_to_an_existing_document():
    document, _, anchor = gate.DOC.partition('#')
    policy = ROOT / document
    assert policy.is_file()
    if anchor:
        assert f'## {anchor}' in policy.read_text(encoding='utf-8')


@pytest.mark.parametrize("bad_row", [
    {"name": "local", "skip_reason": "Dependency not found on PyPI"},
    {"name": "local", "version": "1", "skip_reason": "source unavailable", "vulns": []},
    {"name": "local", "version": "1"},
    {"name": "local", "vulns": []},
    {"name": "local", "version": "1", "vulns": None},
    {"name": "local", "version": "1", "vulns": {}},
    {"name": "local", "version": "1", "vulns": [{}]},
    None,
])
def test_partially_audited_dependency_blocks_even_with_an_accepted_finding(monkeypatch, capsys, bad_row):
    monkeypatch.setattr(gate, "load_accepted", lambda: {"safe-exception": ["1"], "local": ["1"]})
    audited = {"name": "safe-exception", "version": "1", "vulns": [{"id": "test-advisory"}]}
    report = {"dependencies": [audited, bad_row]}
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs:
                        CompletedProcess([], 1, json.dumps(report), ""))
    assert gate.main() == 1
    captured = capsys.readouterr()
    assert "不能放行" in captured.err
    assert "SCA 与接受记录一致" not in captured.out


@pytest.mark.parametrize("name,label", [("local", "local"), ("https://PRIVATE/fixture", "第 2 个依赖")])
def test_skipped_dependency_blocks_a_successful_audit_with_actionable_diagnostic(monkeypatch, capsys, name, label):
    report = {"dependencies": [{"name": "safe", "version": "1", "vulns": []},
                               {"name": name, "skip_reason": "unavailable at https://PRIVATE/registry"}]}
    monkeypatch.setattr(gate, "load_accepted", lambda: {})
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs:
                        CompletedProcess([], 0, json.dumps(report), ""))
    assert gate.main() == 1
    diagnostic = capsys.readouterr().err
    assert label in diagnostic
    assert "PRIVATE" not in diagnostic


@pytest.mark.parametrize("out,err", [
    ("", "private index https://PRIVATE/registry"),
    ("could not resolve https://PRIVATE/registry", ""),
])
def test_invalid_audit_output_does_not_echo_registry_details(monkeypatch, capsys, out, err):
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs: CompletedProcess([], 2, out, err))
    assert gate.main() != 0
    captured = capsys.readouterr()
    assert "PRIVATE" not in captured.out + captured.err
    assert "不能放行" in captured.err


@pytest.mark.parametrize("field", ["name", "version", "id"])
def test_malformed_finding_cannot_print_private_urls(monkeypatch, capsys, field):
    dep = {"name": "demo", "version": "1.0+cpu", "vulns": [{"id": "test-advisory"}]}
    target = dep["vulns"][0] if field == "id" else dep
    target[field] = "https://PRIVATE/registry"
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs:
                        CompletedProcess([], 1, json.dumps({"dependencies": [dep]}), ""))
    assert gate.main() == 1
    captured = capsys.readouterr()
    assert "PRIVATE" not in captured.out + captured.err
    assert "不能放行" in captured.err


def test_a_complete_accepted_finding_still_passes(monkeypatch):
    report = {"dependencies": [{"name": "safe-exception", "version": "1",
                                "vulns": [{"id": "test-advisory"}]}]}
    monkeypatch.setattr(gate, "load_accepted", lambda: {"safe-exception": ["1"]})
    monkeypatch.setattr(gate.subprocess, "run", lambda *args, **kwargs:
                        CompletedProcess([], 1, json.dumps(report), ""))
    assert gate.main() == 0
