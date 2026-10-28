import { describe, expect, it } from 'vitest'
import {
  cellEntryState, cellHint, cellIssue, cellReason, cellTone, formatWeight, gradeChoices, gradeChoiceDisplay, sourceLabel,
} from '../gradebook.js'

const manual = { source_kind: 'manual' }
const exam = { source_kind: 'exam' }

describe('成绩单元格状态', () => {
  it('人工分项没有录入时默认直接展示分数输入', () => {
    const cell = { state: 'pending', score: null, entry_state: null, message: '人工成绩待录入' }
    expect(cellIssue(cell, manual)).toBe('manual')
    expect(cellEntryState(cell, manual)).toBe('scored')
    expect(cellHint(cell, manual)).toBe('待录入')
  })

  it('自动来源未公开时保持自动状态，不误判成教师待评分', () => {
    const cell = { state: 'pending', score: null, entry_state: null, message: '考试成绩尚未公开' }
    expect(cellIssue(cell, exam)).toBe('source_pending')
    expect(cellEntryState(cell, exam)).toBe('auto')
    expect(cellHint(cell, exam)).toBe('考试成绩尚未公开')
  })

  it('教师显式标记自动分项待评分时才显示待评分', () => {
    const cell = { state: 'pending', score: null, entry_state: 'pending', message: '教师标记为待评分' }
    expect(cellIssue(cell, exam)).toBe('pending')
    expect(cellTone(cell, exam)).toBe('pending')
  })

  it('自动分项人工调分显示为覆盖状态', () => {
    const cell = { state: 'scored', score: '88.00', entry_state: 'scored', source: { kind: 'manual', reason: '复核' } }
    expect(cellIssue(cell, exam)).toBe('override')
    expect(cellTone(cell, exam)).toBe('override')
    expect(cellHint(cell, exam)).toBe('人工覆盖')
  })

  it('确认缺交的自动分项记 0 分但仍标记为缺交', () => {
    const cell = { state: 'scored', score: '0.00', entry_state: 'missing', source: { confirmed_missing: true, missing_confirmation_reason: '未提交' } }
    expect(cellIssue(cell, exam)).toBe('missing')
    expect(cellTone(cell, exam)).toBe('missing')
    expect(cellHint(cell, exam)).toBe('已记 0 分')
  })

  it('来源不可用时即使已有覆盖也按当前有效状态显示', () => {
    const cell = { state: 'pending', score: null, entry_state: 'scored', entry_score: '88.00', entry_reason: '复核',
      message: '原成绩来源不可用，请重新确认分项；官方历史版本保留' }
    expect(cellIssue(cell, exam)).toBe('source_pending')
    expect(cellTone(cell, exam)).toBe('source-pending')
    expect(cellEntryState(cell, exam)).toBe('scored')
    expect(cellReason(cell, 'scored')).toBe('复核')
  })
})

describe('成绩展示辅助', () => {
  it('下拉仅列出一级栏目名称，显示汇总并兼容旧快照', () => {
    const config = [{ key: 'labs', title: '实验成绩', weight: '30', columns: [
      { key: 'a', title: '实验一', source_kind: 'manual' },
      { key: 'b', title: '实验二', source_kind: 'manual' },
    ] }, { key: 'regular', title: '平时成绩', weight: '20', columns: [
      { key: 'regular-main', title: '平时成绩', source_kind: 'manual' },
    ] }]
    const choices = gradeChoices(config)
    expect(choices.map(choice => choice.key)).toEqual(['category:labs', 'category:regular'])
    expect(choices.map(choice => choice.title)).toEqual(['实验成绩', '平时成绩'])
    const learner = { categories: [{ key: 'labs', score: '75.00', weighted_points: '22.50' }], cells: {
      a: { state: 'scored', score: '50.00' }, b: { state: 'scored', score: '100.00' },
      'regular-main': { state: 'scored', score: '0.00' },
    } }
    expect(gradeChoiceDisplay(learner, choices[0]).label).toBe('75.00')
    expect(gradeChoiceDisplay(learner, choices[1]).label).toBe('0.00')
    expect(gradeChoiceDisplay({ ...learner, categories: [] }, choices[0]).label).toBe('—')
  })

  it('汇总待处理时定位栏目内首个待处理分项', () => {
    const choices = gradeChoices([{ key: 'labs', title: '实验', weight: '100', columns: [
      { key: 'a', title: '一', source_kind: 'manual' }, { key: 'b', title: '二', source_kind: 'exam' },
    ] }])
    const learner = { categories: [{ key: 'labs', score: null }], cells: {
      a: { state: 'scored', score: '90' }, b: { state: 'pending', message: '考试成绩尚未公开' },
    } }
    expect(gradeChoiceDisplay(learner, choices[0])).toMatchObject({ label: '待完成', focusKey: 'b', tone: 'pending' })
  })

  it('同名一级栏目保持原名称，并使用各自的键区分', () => {
    const choices = gradeChoices(['a', 'b'].map(key => ({ key, title: '平时成绩', weight: '50', columns: [
      { key: `${key}-1`, title: '作业', source_kind: 'manual' },
      { key: `${key}-2`, title: '作业', source_kind: 'manual' },
    ] })))
    expect(choices.map(choice => choice.title)).toEqual(['平时成绩', '平时成绩'])
    expect(new Set(choices.map(choice => choice.key)).size).toBe(choices.length)
  })

  it('去除数据库权重尾随零', () => {
    expect(formatWeight('20.0000')).toBe('20')
    expect(formatWeight(99.5)).toBe('99.5')
  })

  it('同名来源补充发布日期或编号便于区分', () => {
    const duplicates = new Set(['作业一'])
    expect(sourceLabel({ title: '作业一', created_at: '2026-09-01T08:00:00Z' }, duplicates)).toBe('作业一 · 2026-09-01')
    expect(sourceLabel({ title: '作业一', id: 7 }, duplicates)).toBe('作业一 · #7')
    expect(sourceLabel({ title: '作业二' }, duplicates)).toBe('作业二')
  })
})
