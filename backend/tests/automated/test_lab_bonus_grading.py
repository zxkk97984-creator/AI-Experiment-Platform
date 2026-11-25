"""P7 optional-bonus grading: Decimal composition, cap and failure isolation.

The tests exercise the real ``grade_evidence`` entry point and the pure bonus
helpers.  Legacy assessments (no ``progression``) must keep the exact previous
result shape; optional failures or unsubmitted optional stages may only lower
the bonus, never the required score.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.lab_grading import (
    LabGradingNeedsReview, _bonus_criteria_config, compose_grade_totals,
    evaluate_bonus_criteria, grade_evidence,
)


def _assessment(config):
    return SimpleNamespace(config=config)


def _config(*, required_score=100, bonus=None, stages=None):
    config = {
        'criteria': [{'id': 'method', 'name': '方法', 'source': 'check',
                      'max_score': required_score}],
        'requirements': '完成实验',
    }
    if bonus is not None:
        config['progression'] = {
            'schema_version': 1, 'mode': 'linear',
            'stages': stages or [
                {'id': 'stage-1', 'title': '必做', 'cell_ids': ['c1'], 'required': True,
                 'check_ids': ['k1'], 'report_cell_ids': []},
                {'id': 'stage-2', 'title': '选做', 'cell_ids': ['c2'], 'required': False,
                 'check_ids': [], 'report_cell_ids': []},
            ],
            'checks': [], 'feedback': {'enabled': False, 'criteria': []},
            'bonus_criteria': bonus, 'runtime': {},
        }
    return config


def _bonus(criterion_id='bonus-1', *, stage='stage-2', max_score=20.0, levels=None):
    return {'id': criterion_id, 'name': f'选做项 {criterion_id}',
            'description': '选做内容', 'stage_id': stage, 'max_score': max_score,
            'levels': levels or []}


def _checks(passed=True):
    return {'method': {'passed': passed, 'message': '检查完成'}}


def _grade(config, *, snapshot=None, bonus_results=None, optional_stage_ids=None,
           required_passed=True):
    return grade_evidence(None, _assessment(config), snapshot or {}, {}, _checks(required_passed),
                          SimpleNamespace(ai_ready=False),
                          bonus_results=bonus_results, optional_stage_ids=optional_stage_ids)


def test_legacy_assessment_result_shape_is_fully_unchanged():
    result = _grade(_config())
    assert set(result) == {'total', 'items', 'feedback', 'metrics'}
    assert result['total'] == 100
    assert result['items'][0]['score'] == 100
    # Legacy assessments ignore bonus arguments entirely.
    ignored = _grade(_config(), bonus_results={'bonus-1': {'passed': True}},
                     optional_stage_ids=['stage-2'])
    assert ignored == result


def test_progression_without_bonus_adds_breakdown_same_total():
    result = _grade(_config(bonus=[]))
    assert result['total'] == 100
    assert result['required_score'] == 100 and result['bonus_score'] == 0
    assert result['bonus_items'] == [] and result['max_bonus'] == 0
    assert result['total_before_cap'] == 100 and result['final'] == 100
    assert result['cap_applied'] is False
    assert set(result) >= {'required_score', 'bonus_items', 'bonus_score', 'max_bonus',
                           'total_before_cap', 'final', 'cap_applied'}


def test_bonus_is_capped_at_100_and_breakdown_is_exact():
    bonus = [_bonus('b1', max_score=30), _bonus('b2', max_score=20)]
    results = {'b1': {'passed': True}, 'b2': {'passed': True}}
    capped = _grade(_config(required_score=85, bonus=bonus), bonus_results=results)
    assert (capped['required_score'], capped['bonus_score']) == (85.0, 50.0)
    assert capped['total_before_cap'] == 135.0
    assert capped['final'] == 100.0 == capped['total']
    assert capped['cap_applied'] is True

    exact = _grade(_config(required_score=60, bonus=[_bonus(max_score=40)]),
                   bonus_results={'bonus-1': {'passed': True}})
    assert exact['total_before_cap'] == 100.0 and exact['final'] == 100.0
    assert exact['cap_applied'] is False


def test_bonus_sums_use_decimal_not_binary_float():
    bonus = [
        _bonus('b1', max_score=0.1,
               levels=[{'id': 'zero', 'description': '未完成', 'points': 0},
                       {'id': 'full', 'description': '完成', 'points': 0.1}]),
        _bonus('b2', max_score=0.2,
               levels=[{'id': 'zero', 'description': '未完成', 'points': 0},
                       {'id': 'full', 'description': '完成', 'points': 0.2}]),
    ]
    result = _grade(_config(required_score=70, bonus=bonus),
                    bonus_results={'b1': {'passed': True}, 'b2': {'passed': True}})
    assert result['bonus_score'] == 0.3  # float summation would yield 0.30000000000000004
    assert result['final'] == 70.3
    totals = compose_grade_totals(90, {'bonus_score': 0.005, 'bonus_items': []})
    assert totals['bonus_score'] == 0.01 and totals['final'] == 90.01


def test_optional_failure_and_missing_evidence_only_affect_bonus():
    bonus = [_bonus('b1', max_score=20), _bonus('b2', max_score=10)]
    failed = _grade(_config(required_score=100, bonus=bonus),
                    bonus_results={'b1': {'passed': False}, 'b2': {'status': 'skipped'}})
    assert failed['total'] == 100.0 and failed['bonus_score'] == 0.0
    assert [item['status'] for item in failed['bonus_items']] == ['zero', 'skipped']
    assert [item['score'] for item in failed['bonus_items']] == [0.0, 0.0]
    assert failed['items'][0]['score'] == 100  # required evidence untouched

    partial = _grade(_config(required_score=80, bonus=bonus),
                     bonus_results={'b1': {'passed': True}})
    assert partial['required_score'] == 80.0 and partial['bonus_score'] == 20.0
    assert partial['final'] == 100.0
    assert partial['bonus_items'][1]['status'] == 'skipped'


def test_unselected_optional_stage_never_awards_bonus():
    bonus = [_bonus('b1', stage='stage-2', max_score=20),
             _bonus('b2', stage='stage-3', max_score=10)]
    result = _grade(_config(required_score=70, bonus=bonus,
                            stages=[
                                {'id': 'stage-1', 'title': '必做', 'cell_ids': ['c1'],
                                 'required': True, 'check_ids': [], 'report_cell_ids': []},
                                {'id': 'stage-2', 'title': '选做一', 'cell_ids': ['c2'],
                                 'required': False, 'check_ids': [], 'report_cell_ids': []},
                                {'id': 'stage-3', 'title': '选做二', 'cell_ids': ['c3'],
                                 'required': False, 'check_ids': [], 'report_cell_ids': []},
                            ]),
                    bonus_results={'b1': {'passed': True}, 'b2': {'passed': True}},
                    optional_stage_ids=['stage-2'])
    assert result['bonus_score'] == 20.0
    assert result['bonus_items'][0]['status'] == 'awarded'
    assert result['bonus_items'][1]['status'] == 'not_selected'
    assert result['bonus_items'][1]['score'] == 0.0


def test_published_levels_and_explicit_scores():
    levels = [{'id': 'zero', 'description': '未完成', 'points': 0},
              {'id': 'half', 'description': '部分完成', 'points': 8},
              {'id': 'full', 'description': '完成', 'points': 20}]
    bonus = [_bonus('b1', max_score=20, levels=levels)]
    config = _config(required_score=60, bonus=bonus)
    explicit_level = _grade(config, bonus_results={'b1': {'level_id': 'half'}})
    assert (explicit_level['bonus_score'], explicit_level['bonus_items'][0]['level_id']) == (8.0, 'half')
    passed = _grade(config, bonus_results={'b1': {'passed': True}})
    assert passed['bonus_score'] == 20.0
    failed = _grade(config, bonus_results={'b1': {'passed': False}})
    assert failed['bonus_score'] == 0.0 and failed['bonus_items'][0]['status'] == 'zero'
    scored = _grade(config, bonus_results={'b1': {'score': 5.5}})
    assert scored['bonus_score'] == 5.5


def test_infrastructure_error_enters_review_instead_of_zero_score():
    config = _config(required_score=90, bonus=[_bonus(max_score=10)])
    for result in ({'error': True, 'infrastructure': True},
                   {'status': 'error'},
                   {'passed': True, 'error': True}):
        with pytest.raises(LabGradingNeedsReview):
            _grade(config, bonus_results={'bonus-1': result})


@pytest.mark.parametrize('result', [
    {'passed': 'yes'},
    {'level_id': 'invented'},
    {'score': 999},
    {'score': float('nan')},
    {'score': -1},
])
def test_invalid_bonus_evidence_enters_review(result):
    with pytest.raises(LabGradingNeedsReview):
        _grade(_config(required_score=90, bonus=[_bonus(max_score=10)]),
               bonus_results={'bonus-1': result})


def test_configured_bonus_total_over_100_is_reviewed():
    bonus = [_bonus('b1', max_score=60), _bonus('b2', max_score=50)]
    with pytest.raises(LabGradingNeedsReview, match='100'):
        _grade(_config(required_score=90, bonus=bonus))


def test__bonus_criteria_config_reads_only_progression():
    assert _bonus_criteria_config(_assessment(_config())) == []
    bonus = [_bonus(max_score=10)]
    assert _bonus_criteria_config(_assessment(_config(bonus=bonus))) == bonus
    with pytest.raises(LabGradingNeedsReview):
        evaluate_bonus_criteria([_bonus(max_score=10)], ['not-a-mapping'])


def test_bonus_helper_contract_for_backend_pipeline():
    """The helper API backend-core calls to freeze optional results."""
    bonus = [_bonus('b1', max_score=20), _bonus('b2', max_score=10)]
    summary = evaluate_bonus_criteria(bonus, {'b1': {'passed': True}}, optional_stage_ids=['stage-2'])
    assert summary['bonus_score'] == 20.0 and summary['max_bonus'] == 30.0
    assert summary['bonus_criteria_count'] == 2 and summary['bonus_awarded_count'] == 1
    totals = compose_grade_totals(95, summary)
    assert totals['final'] == 100.0 and totals['cap_applied'] is True
