import { describe, expect, it } from 'vitest'
import { courseOfferingLabel } from '../courseOffering.js'

describe('courseOfferingLabel', () => {
  it('shows term, teaching class and teacher once', () => {
    expect(courseOfferingLabel({ term_name: '2026 秋季', class_name: 'Python A班', teacher_name: '张老师' }))
      .toBe('2026 秋季 · Python A班 · 张老师')
  })

  it('does not duplicate a legacy class name that already contains the term', () => {
    expect(courseOfferingLabel({
      term_name: '2026-2027 学年第一学期（秋季）',
      class_name: '2026-2027 学年第一学期（秋季） 24621601班',
      teacher_name: '张明远',
    })).toBe('2026-2027 学年第一学期（秋季） 24621601班 · 张明远')
  })
})
