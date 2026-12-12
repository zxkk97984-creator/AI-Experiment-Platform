// 成绩册展示用的纯函数与文案，页面和录入抽屉共用，避免两处判断漂移。

export const SOURCE_KIND_LABELS = { manual: '人工录入', assignment: '作业', exam: '考试', experiment: '实验' }
export const PENDING_ISSUES = ['manual', 'pending', 'missing_pending', 'source_pending', 'empty']

export const CELL_STATE_LABELS = {
  not_assigned: '未安排',
  scored: '已评分',
  pending: '待评分',
  missing: '确认缺交',
  missing_pending: '缺交待确认',
  exempt: '免修',
  auto: '自动取分',
}

/**
 * 单元格的「问题类型」。自动来源尚未就绪时不能算成教师待评分，
 * 否则会把来源状态误保存成人工覆盖。
 */
export function cellIssue(cell, column) {
  if (!cell) return 'empty'
  const entryState = cell.entry_state ?? legacyEntryState(cell, column)
  // 先按「当前有效状态」判断。来源不可用时后端会返回 pending，
  // 即使教师之前保存过覆盖状态，也不能在表格里显示成已评分或缺交。
  if (cell.state === 'missing_pending') return 'missing_pending'
  if (cell.state === 'missing') return 'missing'
  if (cell.state === 'exempt') return 'exempt'
  if (cell.state === 'scored') {
    if (column.source_kind === 'manual') return 'scored'
    if (entryState === 'missing') return 'missing'
    if (entryState === 'scored') return 'override'
    return 'auto_scored'
  }
  if (cell.state === 'pending') {
    if (column.source_kind === 'manual') return 'manual'
    if (entryState === 'pending') return 'pending'
    return 'source_pending'
  }
  return cell.state || 'pending'
}

/** 旧快照没有 entry_state，只能从来源证据推断教师是否覆盖过。 */
export function legacyEntryState(cell, column) {
  if (!cell) return null
  if (cell.source?.confirmed_missing) return 'missing'
  if (cell.message === '教师标记为待评分') return 'pending'
  if (column.source_kind !== 'manual' && cell.source?.kind === 'manual') return 'scored'
  return null
}

export function cellEntryState(cell, column) {
  if (!cell) return column.source_kind === 'manual' ? 'scored' : 'auto'
  if (column.source_kind === 'manual') {
    // 人工分项没有独立的自动来源状态；没有录入记录时直接呈现分数输入框，
    // 避免教师为 240 个空分项逐项多选一次「录入分数」。
    if (cell.entry_state === 'pending') return 'pending'
    if (['scored', 'missing', 'exempt'].includes(cell.entry_state)) return cell.entry_state
    if (['scored', 'missing', 'exempt'].includes(cell.state)) return cell.state
    return 'scored'
  }
  const state = cell.entry_state ?? legacyEntryState(cell, column)
  if (!state || state === 'auto') return 'auto'
  return state
}

export function cellReason(cell, state) {
  if (!cell) return ''
  if (cell.entry_reason) return cell.entry_reason
  if (state === 'missing') return cell.source?.missing_confirmation_reason || cell.source?.reason || ''
  return cell.source?.reason || ''
}

export function cellTone(cell, column) {
  const issue = cellIssue(cell, column)
  if (issue === 'missing') return 'missing'
  if (issue === 'missing_pending') return 'pending'
  if (issue === 'exempt') return 'exempt'
  if (issue === 'source_pending') return 'source-pending'
  if (issue === 'override') return 'override'
  if (issue === 'manual' || issue === 'pending') return 'pending'
  if (issue === 'auto_scored' || issue === 'scored') return 'scored'
  return 'empty'
}

export function cellHint(cell, column) {
  const issue = cellIssue(cell, column)
  if (issue === 'manual') return '待录入'
  if (issue === 'pending') return '待评分'
  if (issue === 'source_pending') return cell?.message || '来源未就绪'
  if (issue === 'missing_pending') return '待确认缺交'
  if (issue === 'missing') return '已记 0 分'
  if (issue === 'exempt') return '免修'
  if (issue === 'override') return '人工覆盖'
  if (issue === 'auto_scored') return SOURCE_KIND_LABELS[cell?.source?.kind] || '自动'
  return ''
}

export function cellLabel(cell) {
  if (!cell) return '—'
  if (cell.state === 'scored') return cell.score ?? '—'
  return CELL_STATE_LABELS[cell.state] || '—'
}

// 下拉仅显示一级栏目，二级分项仍用于计算汇总和定位待处理项。
export function gradeChoices(categories) {
  return (categories || []).map(category => ({
    key: `category:${category.key}`, category, columns: category.columns || [], title: category.title,
  }))
}

export function gradeChoiceDisplay(student, choice) {
  if (!choice) return { label: '—', tone: 'empty', hint: '', tooltip: '', focusKey: '' }
  const individual = column => {
    const cell = student.cells?.[column.key]
    const issue = cellIssue(cell, column)
    return {
      label: cellLabel(cell), tone: cellTone(cell, column), hint: cellHint(cell, column),
      tooltip: [cell?.message, cell?.source?.reason, cell?.source?.missing_confirmation_reason].filter(Boolean).join('；'),
      focusKey: PENDING_ISSUES.includes(issue) ? column.key : '',
    }
  }
  const categoryResult = student.categories?.find(category => category.key === choice.category.key)
  const pending = choice.columns.filter(column => PENDING_ISSUES.includes(cellIssue(student.cells?.[column.key], column)))
  if (categoryResult?.score !== null && categoryResult?.score !== undefined) {
    const single = choice.columns.length === 1 ? individual(choice.columns[0]) : null
    return { label: categoryResult.score, tone: 'scored', hint: single?.hint || '', tooltip: single?.tooltip || '', focusKey: '' }
  }
  if (choice.columns.length === 1) return individual(choice.columns[0])
  if (!categoryResult) return { label: '—', tone: 'empty', hint: '', tooltip: '历史记录没有栏目汇总', focusKey: '' }
  return {
    label: Number(choice.category.weight) === 0 ? '—' : '待完成', tone: pending.length ? 'pending' : 'empty',
    hint: pending.length ? `${pending.length} 项待处理` : '',
    tooltip: pending.map(column => `${column.title}：${cellHint(student.cells?.[column.key], column) || '待处理'}`).join('；'),
    focusKey: pending[0]?.key || '',
  }
}

export function roundScore(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return 0
  return Math.round(number * 10000) / 10000
}

export function formatWeight(value) {
  const number = roundScore(value)
  return String(number)
}

export function sourceLabel(source, duplicates = new Set()) {
  if (!source) return ''
  if (!duplicates.has(source.title)) return source.title
  const created = source.created_at ? String(source.created_at).slice(0, 10) : ''
  return created ? `${source.title} · ${created}` : `${source.title} · #${source.id}`
}
