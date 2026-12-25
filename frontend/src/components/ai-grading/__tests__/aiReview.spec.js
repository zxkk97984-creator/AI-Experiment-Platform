import { describe, expect, it } from 'vitest'
import {
  appealStatusLabel, collectedEvidenceLines, decimalSum, exactText, formatTwo, hasHiddenPrecision,
  openAppeal, overrideDiff, previewAdjustedTotal, resolveRawScore, reviewDimensions, reviewHistoryRows, reviewImpact,
} from '../aiReview.js'

const DETAIL = {
  id: 7, status: 'review_required', mode: 'active', result_revision: 3,
  functional_score: 20.0033, algorithm_score: 14.68, robustness_score: 3.33, quality_score: 6.54,
  raw_total: 44.5533, final_score_100: 44.5533, score_cap: null,
  review_reason: '部分用例未通过，需人工核对计算步骤',
  deterministic_details: { groups: [
    { id: 'F1', name: '基础用例', dimension: 'F', score: 20, max_score: 60, counts: { passed: 20, failed: 5, errors: 0 } },
    { id: 'R1', name: '边界检查', dimension: 'R', score: 3.33, max_score: 10, counts: { passed: 2, failed: 1, errors: 0 } },
  ] },
  ai_result: {
    rubric_version: 3,
    algorithm: { items: [{ criterion: '核对均值计算步骤', score: 14.68, max_score: 20, level: 'partial', code_lines: [3], evidence: '使用了 sum(valid)/len(valid)' }] },
    code_quality: { items: [{ criterion: '代码质量', score: 6.54, max_score: 10, level: 'complete', code_lines: [4], evidence: '函数逻辑清晰' }] },
  },
}

describe('AI 复核展示纯函数', () => {
  it('两位小数只用于展示，原精度精确保留', () => {
    expect(formatTwo(44.5533)).toBe('44.55')
    expect(formatTwo(14.68)).toBe('14.68')
    expect(formatTwo(null)).toBe('—')
    expect(exactText(44.5533)).toBe('44.5533')
    expect(exactText(0)).toBe('0')
    expect(hasHiddenPrecision(44.5533)).toBe(true)
    expect(hasHiddenPrecision(14.68)).toBe(false)
    expect(hasHiddenPrecision(14.675)).toBe(true)
  })

  it('F/A/R/Q 分项同时带字母与功能名，辅助名称不替代功能名', () => {
    const dimensions = reviewDimensions(DETAIL)
    expect(dimensions.map((dim) => [dim.letter, dim.name, dim.fullName])).toEqual([
      ['F', '功能', '功能正确性'], ['A', '算法', '算法关键步骤'], ['R', '稳健性', '稳健性与性能'], ['Q', '质量', '代码质量'],
    ])
    expect(dimensions[0]).toMatchObject({ score: 20.0033, max: 60, display: '20.00', exact: '20.0033', hiddenPrecision: true })
    expect(dimensions[0].explanation).toContain('基础用例')
    expect(dimensions[1]).toMatchObject({ display: '14.68', max: 20 })
    expect(dimensions[1].items[0].criterion).toBe('核对均值计算步骤')
    expect(dimensions[1].locations).toEqual(['第 3 行'])
    expect(collectedEvidenceLines(DETAIL)).toEqual([3, 4])
  })

  it('预览总分按原始精度相加，直接总分优先，不做中间取整', () => {
    expect(decimalSum(20, 3.33, 14.68, 6.54)).toBe(44.55)
    expect(previewAdjustedTotal(DETAIL, { a: 15, q: 6.54 })).toBe(44.8733)
    expect(previewAdjustedTotal(DETAIL, { useFinal: true, final: '45.125' })).toBe(45.125)
    expect(previewAdjustedTotal({ ...DETAIL, score_cap: 44.8 }, { a: 15 })).toBe(44.8)
  })

  it('修改历史合并改分与核对无误确认，不改分事件不伪装成 override', () => {
    const rows = reviewHistoryRows({
      ...DETAIL,
      overrides: [{ id: 1, original_snapshot: { algorithm_score: 14.68, final_score_100: 44.5533 }, replacement_snapshot: { algorithm_score: 15, final_score_100: 44.8733 }, reason: '补计分支', created_at: '2026-12-17T10:00:00Z' }],
      confirmations: [{ id: 2, reason: '逐项核对无误', created_at: '2026-12-17T11:00:00Z' }],
    })
    expect(rows.map((row) => row.kind)).toEqual(['confirmation', 'override'])
    expect(rows[0]).toMatchObject({ title: '核对无误（未改分）', reason: '逐项核对无误', diff: [] })
    expect(rows[1].diff).toContain('算法 14.68 → 15')
    expect(overrideDiff({ original_snapshot: { final_score_100: 88.3 }, replacement_snapshot: { final_score_100: 88.3 } })).toEqual([])
    expect(appealStatusLabel('regrading')).toBe('重评中')
  })

  it('进行中的异议被识别，影子评分影响说明不误称改写正式成绩', () => {
    expect(openAppeal({ appeal_status: 'pending' })).toBe(true)
    expect(openAppeal({ appeals: [{ status: 'regrading' }] })).toBe(true)
    expect(openAppeal({ appeal_status: 'withdrawn' })).toBe(false)
    expect(openAppeal({ status: 'completed' })).toBe(false)
    expect(reviewImpact({ mode: 'shadow' })).toContain('不影响正式成绩')
    expect(reviewImpact({ mode: 'active', assignment_manual_score_100: 0 })).toContain('人工评分（0）')
  })

  it('A02：resolveRawScore 统一派生原始分，保留 0 与四维求和，仅未评分时返回 null', () => {
    expect(resolveRawScore({ raw_total: 96.91, final_score_100: null })).toBe(96.91)
    expect(resolveRawScore({ raw_total: 0, final_score_100: null })).toBe(0)
    expect(resolveRawScore({
      status: 'review_required', raw_total: null, final_score_100: null,
      functional_score: 60, algorithm_score: 18.88, robustness_score: 10, quality_score: 8.03,
    })).toBe(96.91)
    expect(resolveRawScore({
      status: 'review_required', raw_total: null, final_score_100: null,
      functional_score: 12, algorithm_score: 6.56, robustness_score: 0, quality_score: 7.59,
    })).toBe(26.15)
    expect(resolveRawScore({
      status: 'pending', raw_total: null,
      functional_score: 0, algorithm_score: 0, robustness_score: 0, quality_score: 0,
    })).toBeNull()
    expect(resolveRawScore({ status: 'review_required', raw_total: null, functional_score: 60, algorithm_score: null })).toBeNull()
  })
})
