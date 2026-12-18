import { describe, expect, it } from 'vitest'
import {
  cellEntryState, cellHint, cellIssue, cellReason, cellTone, formatWeight, gradeChoices, gradeChoiceDisplay, sourceLabel,
  blockerCodeForIssue, statusKeyForCell, summarizeBlockers, summarizeStatuses, entryConversion, gradebookDraftKey,
  entrySignature, statisticsAvailability, aggregateStatistics, buildStatisticsCsv,
  cellBlockerCode, cellStatusKey,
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

describe('分项状态、阻塞与折算辅助（G01–G03/G05）', () => {
  const columns = [
    { key: 'm', title: '人工', source_kind: 'manual' },
    { key: 'a', title: '作业', source_kind: 'assignment', source_id: 5 },
    { key: 'e', title: '考试', source_kind: 'exam', source_id: 7 },
  ]

  it('未安排与免修是与待处理互斥的非阻塞状态', () => {
    const notAssigned = { state: 'not_assigned', score: null, message: '未安排，不计入本栏权重' }
    expect(cellIssue(notAssigned, columns[1])).toBe('not_assigned')
    expect(cellTone(notAssigned, columns[1])).toBe('not-assigned')
    expect(cellHint(notAssigned, columns[1])).toBe('未安排，不计入')
    expect(blockerCodeForIssue('not_assigned')).toBe('')
    expect(statusKeyForCell(notAssigned, columns[1])).toBe('not_assigned')
    const exempt = { state: 'exempt', score: null, entry_state: 'exempt', source: { kind: 'manual' } }
    expect(cellIssue(exempt, columns[0])).toBe('exempt')
    expect(cellHint(exempt, columns[0])).toBe('免修')
    expect(statusKeyForCell(exempt, columns[0])).toBe('exempt')
    const zero = { state: 'scored', score: '0.00', entry_state: 'scored', source: { kind: 'manual' } }
    expect(cellIssue(zero, columns[0])).toBe('scored')
    expect(statusKeyForCell(zero, columns[0])).toBe('scored')
    const missing = { state: 'scored', score: '0.00', entry_state: 'missing', source: { confirmed_missing: true } }
    expect(cellIssue(missing, columns[1])).toBe('missing')
    expect(statusKeyForCell(missing, columns[1])).toBe('missing')
  })

  it('优先使用后端全量 blocker_summary，分页截断不影响计数并补齐标签', () => {
    const draft = {
      blockers: [{ student_id: 1, column: 'a', code: 'MISSING_CONFIRMATION_PENDING', message: '...' }],
      blocker_summary: { total: 184, student_count: 60, groups: [
        { code: 'SOURCE_NOT_READY', label: '来源未就绪', count: 72, student_count: 45 },
        { code: 'MISSING_CONFIRMATION_PENDING', label: '缺交待确认', count: 112, student_count: 60 },
        { code: 'UNALLOCATED_WEIGHTS', count: 0, student_count: 0 },
      ] },
    }
    const summary = summarizeBlockers(draft, [], columns)
    expect(summary.derived).toBe(false)
    expect(summary.total).toBe(184)
    expect(summary.studentCount).toBe(60)
    expect(summary.groups.map(group => [group.code, group.label, group.count, group.studentCount])).toEqual([
      ['MISSING_CONFIRMATION_PENDING', '缺交待确认', 112, 60],
      ['SOURCE_NOT_READY', '来源未就绪', 72, 45],
    ])
  })

  it('旧后端按 blockers 与单元格推导阻塞，不把未安排/免修/已记缺交/已评分计入，也不重复计数', () => {
    const rows = [
      { student_id: 1, cells: { m: { state: 'pending', score: null, message: '人工成绩待录入' }, a: { state: 'missing_pending', score: null, message: '待确认' }, e: { state: 'scored', score: '88', entry_state: 'scored' } } },
      { student_id: 2, cells: { m: { state: 'exempt', entry_state: 'exempt' }, a: { state: 'not_assigned', score: null }, e: { state: 'scored', score: '0', entry_state: 'missing', source: { confirmed_missing: true } } } },
    ]
    // 旧接口 blockers 只有缺交待确认一条；人工待录由单元格补齐，不应重复缺交待确认。
    const draft = { blockers: [{ student_id: 1, column: 'a', message: '需要教师确认缺交' }] }
    const summary = summarizeBlockers(draft, rows, columns)
    expect(summary.derived).toBe(true)
    expect(summary.total).toBe(2)
    expect(summary.studentCount).toBe(1)
    expect(summary.groups.map(group => [group.code, group.count])).toEqual([
      ['MISSING_CONFIRMATION_PENDING', 1],
      ['MANUAL_PENDING', 1],
    ])
    const statuses = summarizeStatuses({}, rows, columns)
    expect(statuses.derived).toBe(true)
    expect(statuses.total).toBe(6)
    expect(Object.fromEntries(statuses.groups.map(group => [group.code, group.count]))).toEqual({
      missing_confirmation_pending: 1, manual_pending: 1, not_assigned: 1, missing: 1, exempt: 1, scored: 1,
    })
  })

  it('状态汇总优先采用后端 status_summary 的 blocking 标记，且四种互斥状态不混入阻塞', () => {
    const draft = { status_summary: { total: 9, groups: [
      { code: 'scored', label: '已评分', count: 3, student_count: 2, blocking: false },
      { code: 'exempt', label: '免修', count: 1, student_count: 1, blocking: false },
      { code: 'missing', label: '已记缺交', count: 2, student_count: 1, blocking: false },
      { code: 'missing_confirmation_pending', label: '缺交待确认', count: 2, student_count: 2, blocking: true },
      { code: 'source_not_ready', label: '来源未就绪', count: 1, student_count: 1, blocking: true },
    ] } }
    const statuses = summarizeStatuses(draft, [], columns)
    expect(statuses.derived).toBe(false)
    expect(statuses.total).toBe(9)
    expect(statuses.groups.filter(group => group.blocking).map(group => group.code)).toEqual(['missing_confirmation_pending', 'source_not_ready'])
    expect(statuses.groups.filter(group => !group.blocking).map(group => [group.code, group.count])).toEqual([['missing', 2], ['exempt', 1], ['scored', 3]])
    expect(statuses.groups.filter(group => !group.blocking).reduce((sum, group) => sum + group.count, 0)).toBe(6)
  })

  it('分项折算展示有效权重、等权/自定义模式及免修/缺交/空值/自动影响', () => {
    const equal = { key: 'regular', title: '平时', weight: '40', weight_mode: 'equal', columns: [{ key: 'a', title: '一' }, { key: 'b', title: '二' }, { key: 'c', title: '三' }, { key: 'd', title: '四' }] }
    const student = { categories: [{ key: 'regular', effective_weights: { a: '33.3333' } }] }
    const basis = entryConversion(equal, equal.columns[0], student, 'scored', 90)
    expect(basis.share).toBe(33.3333)
    expect(basis.totalShare).toBe(13.3333)
    expect(basis.weightText).toContain('等权：本栏目内占 33.3333%（4 项）')
    expect(basis.weightText).toContain('栏目占总评 40%，折算到总评 13.3333%')
    expect(basis.impactText).toContain('约占课程总评 12 分')
    // 实得 0 分：折算贡献为 0，但仍是已评分样本。
    expect(entryConversion(equal, equal.columns[0], student, 'scored', 0).impactText).toContain('约占课程总评 0 分')
    // 无有效权重记录时等权按分项数均分。
    expect(entryConversion(equal, equal.columns[1], {}, 'scored', 80).share).toBe(25)
    const custom = { key: 'labs', weight: '30', weight_mode: 'custom', columns: [{ key: 'lab', title: '报告', weight: '100' }] }
    expect(entryConversion(custom, custom.columns[0], {}, 'exempt').weightText).toContain('自定义比例：本栏目内占 100%（1 项）')
    expect(entryConversion(custom, custom.columns[0], {}, 'exempt').impactText).toContain('免修后本栏目按其余分项重新分配比例')
    expect(entryConversion(custom, custom.columns[0], {}, 'missing').impactText).toContain('确认缺交按 0 分计入')
    expect(entryConversion(custom, custom.columns[0], {}, 'pending').impactText).toContain('总评暂不完整')
    expect(entryConversion(custom, custom.columns[0], {}, 'auto', null).impactText).toContain('当前为空值而非 0 分')
    expect(entryConversion(custom, custom.columns[0], {}, 'scored', '').impactText).toContain('录入分数后计入总评')
  })

  it('未保存草稿按教师、教学任务（班级/成绩簿）与学生隔离，签名区分 0 分与空值', () => {
    const a = gradebookDraftKey(7, 10, 9)
    expect(gradebookDraftKey(7, 10, 9)).toBe(a)
    expect(new Set([a, gradebookDraftKey(8, 10, 9), gradebookDraftKey(7, 20, 9), gradebookDraftKey(7, 10, 10)]).size).toBe(4)
    const zero = { state: 'scored', score: 0, reason: '' }
    const empty = { state: 'pending', score: '', reason: '' }
    expect(entrySignature(zero)).not.toBe(entrySignature(empty))
    expect(entrySignature(zero)).toBe(entrySignature({ state: 'scored', score: '0.00', reason: '' }))
    expect(entrySignature({ state: 'scored', score: '', reason: '' })).not.toBe(entrySignature(zero))
    expect(entrySignature({ state: 'scored', score: 80, reason: '  ' })).toBe(entrySignature({ state: 'scored', score: '80.00', reason: '' }))
    expect(entrySignature({ state: 'scored', score: 80, reason: '仅改评语' })).not.toBe(entrySignature({ state: 'scored', score: 80, reason: '' }))
    expect(entrySignature({ state: 'exempt', score: null, reason: '免修' })).not.toBe(entrySignature({ state: 'missing', score: null, reason: '免修' }))
  })
})

describe('跨课程成绩统计可计算性（G05）', () => {
  const noGraded = { graded_count: 0, classified_count: 0, valid_count: 0, unclassified_count: 0, average_percentage: null, pass_rate: null, calculable: false, reason: 'no_graded_attempts' }
  const missingBaseline = { graded_count: 60, classified_count: 0, valid_count: 0, unclassified_count: 60, missing_baseline_count: 60, average_percentage: null, pass_rate: null, calculable: false, reason: 'missing_score_baseline' }

  it('无人交卷显示尚无评分，不显示 0% 或失败圆环所需数值', () => {
    const view = statisticsAvailability(noGraded)
    expect(view.gradedCount).toBe(0)
    expect(view.validCount).toBe(0)
    expect(view.computable).toBe(false)
    expect(view.reason).toBe('no_graded_attempts')
    expect(view.averageValue).toBeNull()
    expect(view.passRateValue).toBeNull()
    expect(view.passRateText).toBe('暂不可算')
    expect(view.averageCellText).toBe('尚无评分')
    expect(view.averageText).toBe('—')
    expect(view.zeroPass).toBe(false)
  })

  it('缺满分基线时给出原因与缺失份数，不把旧后端的 pass_rate=0 当成 0%', () => {
    const legacy = { graded_count: 60, classified_count: 0, unclassified_count: 60, average_percentage: null, pass_rate: 0 }
    const view = statisticsAvailability(legacy)
    expect(view.computable).toBe(false)
    expect(view.missingCount).toBe(60)
    expect(view.passRateValue).toBeNull()
    expect(view.passRateText).toBe('暂不可算')
    expect(view.averageCellText).toBe('缺满分')
    expect(view.reason).toBe('missing_score_baseline')
    expect(view.zeroPass).toBe(false)
    expect(statisticsAvailability(missingBaseline).passRateText).toBe('暂不可算')
  })

  it('真实 0 分与真实 0% 及格率仍参与统计', () => {
    const zero = { graded_count: 10, classified_count: 10, valid_count: 10, unclassified_count: 0, pass_count: 0, average_percentage: 0, pass_rate: 0, calculable: true, reason: null }
    const view = statisticsAvailability(zero)
    expect(view.computable).toBe(true)
    expect(view.validCount).toBe(10)
    expect(view.averageValue).toBe(0)
    expect(view.passRateValue).toBe(0)
    expect(view.averageText).toBe('0')
    expect(view.passRateText).toBe('0%')
    expect(view.averageCellText).toBe('0')
    expect(view.zeroPass).toBe(true)
    expect(view.reason).toBeNull()
  })

  it('非百分制按原始满分折算，部分缺基线只排除缺失份数', () => {
    const nonHundred = { graded_count: 1, classified_count: 1, valid_count: 1, average_percentage: 60, pass_rate: 0, pass_count: 0, calculable: true }
    expect(statisticsAvailability(nonHundred)).toMatchObject({ averageValue: 60, passRateValue: 0, passRateText: '0%', computable: true })
    const partial = { graded_count: 10, classified_count: 8, valid_count: 8, unclassified_count: 2, missing_baseline_count: 2, pass_count: 6, average_percentage: 80, pass_rate: 75, calculable: true, warnings: ['partial_missing_score_baseline'] }
    const view = statisticsAvailability(partial)
    expect(view).toMatchObject({ validCount: 8, missingCount: 2, computable: true, averageText: '80', passRateText: '75%', passCount: 6 })
  })

  it('旧数据无 calculable 但给出有效 classified_count 时仍可计算', () => {
    const legacyValid = { graded_count: 10, classified_count: 10, unclassified_count: 0, pass_count: 8, average_percentage: 79.5, pass_rate: 80 }
    const view = statisticsAvailability(legacyValid)
    expect(view.computable).toBe(true)
    expect(view.averageValue).toBe(79.5)
    expect(view.passRateText).toBe('80%')
  })

  it('筛选范围聚合不把无有效样本或不可计算场次算成 0%，真实 0 分样本参与', () => {
    const empty = aggregateStatistics([missingBaseline])
    expect(empty.computable).toBe(false)
    expect(empty.averageValue).toBeNull()
    expect(empty.passRateValue).toBeNull()
    expect(empty.averageText).toBe('暂不可算')
    expect(empty.passRateText).toBe('暂不可算')
    expect(empty.gradedCount).toBe(60)
    expect(empty.missingCount).toBe(60)

    const mixed = aggregateStatistics([
      { graded_count: 5, classified_count: 5, valid_count: 5, pass_count: 0, average_percentage: 0, pass_rate: 0, calculable: true },
      { graded_count: 5, classified_count: 5, valid_count: 5, pass_count: 5, average_percentage: 80, pass_rate: 100, calculable: true },
    ])
    expect(mixed.computable).toBe(true)
    expect(mixed.validCount).toBe(10)
    expect(mixed.passCount).toBe(5)
    expect(mixed.averageValue).toBe(40)
    expect(mixed.passRateValue).toBe(50)
    expect(mixed.averageText).toBe('40.0')
    expect(mixed.passRateText).toBe('50%')
  })

  it('统计导出不把 null 写成 0，真实 0% 明确说明', () => {
    const zeroPass = { id: 3, title: '机房测验', course_title: '数据结构', status: 'published', expected_count: 10, graded_count: 10, classified_count: 10, valid_count: 10, pass_count: 0, average_percentage: 0, pass_rate: 0, calculable: true }
    const csv = buildStatisticsCsv([missingBaseline, zeroPass])
    const lines = csv.split('\r\n')
    expect(lines).toHaveLength(3)
    expect(lines[0]).toContain('百分制均分,及格率')
    const missing = lines[1].split(',')
    expect(missing[4]).toBe('60')
    expect(missing[5]).toBe('0')
    expect(missing[6]).toBe('60')
    expect(missing[7]).toBe('')            // 均分不可计算：空，不写成 0
    expect(missing[8]).toBe('暂不可算')      // 及格率不可计算：不写成 0%
    expect(lines[1]).not.toContain('0%')
    expect(lines[1]).toContain('缺少评分基线（原始满分）')
    const zero = lines[2].split(',')
    expect(zero[7]).toBe('0')
    expect(zero[8]).toBe('0%')
    expect(lines[2]).toContain('有有效样本且无人及格，及格率 0%')
    // 含逗号/引号/公式前缀的标题按 CSV 规则转义。
    const quoted = buildStatisticsCsv([{ id: 1, title: '=SUM(A1), "测验"', course_title: '课程,一', status: 'published', graded_count: 0, classified_count: 0, calculable: false, reason: 'no_graded_attempts' }])
    expect(quoted.split('\r\n')[1].startsWith("\"'=SUM(A1), \"\"测验\"\"")).toBe(true)
  })
})

describe('新后端 blocker_code/status_code 消费', () => {
  const columns = [
    { key: 'a', title: '自动作业（已被人工覆盖）', source_kind: 'assignment', source_id: 5 },
    { key: 'z', title: '权重为 0 的人工分项', source_kind: 'manual' },
  ]

  it('以 blocker_code 为准：已评分的人工覆盖可因来源未就绪阻塞；权重为 0 的待录入不阻塞', () => {
    const overridden = { state: 'scored', score: '88.00', entry_state: 'scored', source: { kind: 'manual' }, status_code: 'scored', blocker_code: 'SOURCE_NOT_READY', blocking: true }
    const weightZeroPending = { state: 'pending', score: null, entry_state: null, status_code: 'manual_pending', blocker_code: null, blocking: false }
    expect(cellIssue(overridden, columns[0])).toBe('override')
    expect(cellBlockerCode(overridden, columns[0])).toBe('SOURCE_NOT_READY')
    expect(cellStatusKey(overridden, columns[0])).toBe('scored')
    expect(cellBlockerCode(weightZeroPending, columns[1])).toBe('')
    expect(cellStatusKey(weightZeroPending, columns[1])).toBe('manual_pending')
    const rows = [{ student_id: 1, cells: { a: overridden, z: weightZeroPending } }]
    // 没有 blocker_summary 的旧读模型也按分项 blocker_code 推导，不把权重 0 的待录入算进去。
    const summary = summarizeBlockers({ blockers: [] }, rows, columns)
    expect(summary.groups.map(group => [group.code, group.count])).toEqual([['SOURCE_NOT_READY', 1]])
    const statuses = summarizeStatuses({}, rows, columns)
    expect(Object.fromEntries(statuses.groups.map(group => [group.code, group.count]))).toEqual({ scored: 1, manual_pending: 1 })
  })

  it('旧数据没有 blocker_code 时仍按状态推导，互不破坏', () => {
    const pending = { state: 'pending', score: null, entry_state: null, message: '人工成绩待录入' }
    expect(cellBlockerCode(pending, { key: 'm', source_kind: 'manual' })).toBe('MANUAL_PENDING')
    expect(cellBlockerCode(undefined, { key: 'm', source_kind: 'manual' })).toBe('MANUAL_PENDING')
    expect(cellBlockerCode({ state: 'exempt', entry_state: 'exempt' }, { key: 'm', source_kind: 'manual' })).toBe('')
    expect(cellStatusKey(pending, { key: 'm', source_kind: 'manual' })).toBe('manual_pending')
  })
})
