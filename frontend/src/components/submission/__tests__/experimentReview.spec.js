import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import {
  buildExperimentDraftKey, displayExactScore, isHalfStep, newOperationId, parseApiError,
  parseReviewConflict, readExperimentDraft, removeExperimentDraft, reviewSnapshot, validateScoreInput,
  writeExperimentDraft,
} from '../experimentReview.js'

describe('普通实验评分纯函数', () => {
  beforeEach(() => localStorage.clear())
  afterEach(() => localStorage.clear())

  it('0 是真实分数，空输入与 0 必须区分', () => {
    expect(validateScoreInput('', null)).toMatchObject({ ok: true, changed: false, empty: true })
    expect(validateScoreInput('0', null)).toMatchObject({ ok: true, changed: true, value: 0 })
    expect(validateScoreInput('0', 0)).toMatchObject({ ok: true, changed: false, value: 0 })
    expect(validateScoreInput('', 70)).toMatchObject({ ok: false })
    expect(validateScoreInput('', 70).error).toContain('不能留空')
  })

  it('0.5 步长只约束新的改分，历史 88.3 仅改评语时原样保留', () => {
    expect(isHalfStep(88.5)).toBe(true)
    expect(isHalfStep(88.3)).toBe(false)
    expect(validateScoreInput('88.30', 88.3)).toMatchObject({ ok: true, changed: false })
    const invalid = validateScoreInput('88.3', 70)
    expect(invalid.ok).toBe(false)
    expect(invalid.error).toContain('88 / 88.5')
    expect(invalid.error).toContain('不会自动取整')
    expect(validateScoreInput('88.5', 70)).toMatchObject({ ok: true, changed: true, value: 88.5 })
    expect(validateScoreInput('100.5', null).ok).toBe(false)
    expect(validateScoreInput('-0.5', null).ok).toBe(false)
    expect(displayExactScore(88.3)).toBe('88.3')
    expect(displayExactScore(0)).toBe('0')
    expect(displayExactScore(null)).toBe('未评分')
  })

  it('解析 409 REVIEW_CONFLICT 的当前版本、修订号与权限丢失', () => {
    const conflict = parseReviewConflict({
      response: {
        status: 409,
        data: {
          detail: {
            code: 'REVIEW_CONFLICT', message: '已更新',
            fields: {
              expected_revision: 3, current_revision: 4,
              current: { id: 21, score: 88.3, feedback: '当前评语', review_revision: 4, reviewed_by_name: '李老师' },
            },
          },
        },
      },
    })
    expect(conflict.code).toBe('REVIEW_CONFLICT')
    expect(conflict.currentRevision).toBe(4)
    expect(conflict.current.score).toBe(88.3)
    expect(conflict.current.reviewed_by_name).toBe('李老师')
    expect(conflict.permissionLost).toBe(false)

    const lost = parseReviewConflict({
      response: { status: 409, data: { detail: { code: 'REVIEW_CONFLICT', fields: { current_visible: false } } } },
    })
    expect(lost.current).toBeNull()
    expect(lost.permissionLost).toBe(true)
  })

  it('兼容旧式/字符串 error details，不静默丢字段', () => {
    const legacy = parseReviewConflict({
      response: { status: 409, data: { detail: JSON.stringify({ code: 'REVIEW_CONFLICT', fields: { current_revision: 5, current: { score: 90 } } }) } },
    })
    expect(legacy.currentRevision).toBe(5)
    expect(legacy.current.score).toBe(90)

    const detailsShape = parseReviewConflict({ details: { current_revision: 6, current: { score: 0, feedback: '当前' } } })
    expect(detailsShape.current.score).toBe(0)
    expect(detailsShape.currentRevision).toBe(6)

    const plain = parseApiError({ response: { status: 422, data: { detail: { code: 'INVALID_SCORE', message: '分数不合规' } } } })
    expect(plain).toMatchObject({ status: 422, code: 'INVALID_SCORE', message: '分数不合规' })
  })

  it('草稿按教师 + 提交 + 来源隔离并可失效清理', () => {
    const keyA = buildExperimentDraftKey({ teacherId: 1, submissionId: 21, source: 'unified' })
    const keyB = buildExperimentDraftKey({ teacherId: 1, submissionId: 21, source: 'experiment-queue' })
    const keyOtherTeacher = buildExperimentDraftKey({ teacherId: 2, submissionId: 21, source: 'unified' })
    expect(keyA).not.toBe(keyB)
    expect(keyA).not.toBe(keyOtherTeacher)
    writeExperimentDraft(keyA, {
      version: 1, savedAt: new Date().toISOString(), teacherId: 1, submissionId: 21, source: 'unified',
      scoreInput: '70', feedback: '本页草稿', reason: '',
    })
    expect(readExperimentDraft({ key: keyA, teacherId: 1, submissionId: 21, source: 'unified' }).feedback).toBe('本页草稿')
    expect(readExperimentDraft({ key: keyA, teacherId: 2, submissionId: 21, source: 'unified' })).toBeNull()
    expect(readExperimentDraft({ key: keyA, teacherId: 1, submissionId: 22, source: 'unified' })).toBeNull()
    removeExperimentDraft(keyA)
    expect(readExperimentDraft({ key: keyA, teacherId: 1, submissionId: 21, source: 'unified' })).toBeNull()
  })

  it('snapshot 保留原精度并生成可用的操作 ID', () => {
    const snap = reviewSnapshot({ id: 21, score: 88.3, feedback: '旧评语', review_revision: 5, reviewed_by_name: '王老师', attempt_number: 2, entry_name: '列表与字典' })
    expect(snap).toMatchObject({ score: 88.3, revision: 5, reviewerName: '王老师', attemptNumber: 2 })
    expect(newOperationId()).toMatch(/[0-9a-f-]{20,}/i)
  })
})
