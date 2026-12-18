"""Task 10: 教师复核测试——权限、覆盖审计、重试、统一重评"""
import pytest

from app.schemas.ai_grading import GradeOverrideCreate


def test_override_requires_reason():
    """覆盖操作必须提供理由"""
    with pytest.raises(Exception):  # ValidationError
        GradeOverrideCreate(
            algorithm_score=15,
            expected_result_revision=0,
            reason="ab",  # 太短
        )


def test_override_at_least_one_field():
    """覆盖至少指定一项"""
    with pytest.raises(Exception):
        GradeOverrideCreate(
            expected_result_revision=0,
            reason="至少需要指定一项分数",
        )


def test_override_valid_request():
    """合法的覆盖请求"""
    override = GradeOverrideCreate(
        algorithm_score=18,
        expected_result_revision=0,
        reason="学生实际完成了正确算法，AI 误判",
    )
    assert override.algorithm_score == 18
    assert override.quality_score is None
    assert override.final_score_100 is None


def test_override_final_score_solo():
    """仅覆盖最终分"""
    override = GradeOverrideCreate(
        final_score_100=85,
        expected_result_revision=0,
        reason="综合评估后调整总分",
    )
    assert override.final_score_100 == 85


def test_override_score_bounds():
    """覆盖分数必须在合法范围内"""
    with pytest.raises(Exception):
        GradeOverrideCreate(
            algorithm_score=25,  # A 上限 20
            expected_result_revision=0,
            reason="超出算法分上限",
        )

    with pytest.raises(Exception):
        GradeOverrideCreate(
            quality_score=15,  # Q 上限 10
            expected_result_revision=0,
            reason="超出质量分上限",
        )

    with pytest.raises(Exception):
        GradeOverrideCreate(
            final_score_100=150,  # 超出总分上限
            expected_result_revision=0,
            reason="超出总分上限",
        )


def test_override_requires_result_revision():
    with pytest.raises(Exception):
        GradeOverrideCreate(final_score_100=85, reason="缺少修订号")


def test_override_rejects_excess_decimal_precision_and_non_finite():
    with pytest.raises(Exception):
        GradeOverrideCreate(final_score_100="44.12345", expected_result_revision=0,
                            reason="超过四位小数")
    with pytest.raises(Exception):
        GradeOverrideCreate(final_score_100="NaN", expected_result_revision=0,
                            reason="非有限数值")


def test_override_accepts_fixed_point_decimal_string():
    override = GradeOverrideCreate(final_score_100="44.8733", expected_result_revision=2,
                                   reason="按原始精度复核")
    assert str(override.final_score_100) == "44.8733"
    assert override.expected_result_revision == 2
