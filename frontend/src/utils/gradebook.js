// 成绩册展示用的纯函数与文案，页面、录入抽屉与跨课程统计共用，避免多处判断漂移。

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
  if (cell.state === 'not_assigned') return 'not_assigned'
  if (cell.state === 'missing_pending') return 'missing_pending'
  if (cell.state === 'missing') return 'missing'
  if (cell.state === 'exempt') return 'exempt'
  if (cell.state === 'scored') {
    if (column?.source_kind === 'manual') return 'scored'
    if (entryState === 'missing') return 'missing'
    if (entryState === 'scored') return 'override'
    return 'auto_scored'
  }
  if (cell.state === 'pending') {
    if (column?.source_kind === 'manual') return 'manual'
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
  if (column?.source_kind !== 'manual' && cell.source?.kind === 'manual') return 'scored'
  return null
}

export function cellEntryState(cell, column) {
  if (!cell) return column?.source_kind === 'manual' ? 'scored' : 'auto'
  if (column?.source_kind === 'manual') {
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
  if (issue === 'not_assigned') return 'not-assigned'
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
  if (issue === 'not_assigned') return '未安排，不计入'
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

/* ───────────────────────── 成绩分项状态与发布阻塞 ───────────────────────── */

// 后端会同时返回 code/group/label；这里保留同一份文案兜底旧数据。
export const BLOCKER_LABELS = {
  MISSING_CONFIRMATION_PENDING: '缺交待确认',
  SOURCE_NOT_READY: '来源未就绪',
  MANUAL_PENDING: '人工待录入',
  PENDING: '待评分',
  UNALLOCATED_WEIGHTS: '分项比例待分配',
  CATEGORY_WEIGHTS_INCOMPLETE: '栏目内比例未满 100%',
  CATEGORY_UNALLOCATED: '栏目比例待分配',
  CATEGORY_ALL_EXEMPT: '整栏全部免修',
  CATEGORY_ALL_NOT_ASSIGNED: '整栏均未安排',
  CATEGORY_NO_SCORABLE_ITEMS: '整栏无可计分项',
  CATEGORY_BLOCKER: '栏目计分设置待修正',
  COLUMN_BLOCKER: '分项配置待处理',
  OTHER: '其他发布阻塞',
}

export const BLOCKER_ORDER = [
  'MISSING_CONFIRMATION_PENDING', 'SOURCE_NOT_READY', 'MANUAL_PENDING', 'PENDING',
  'UNALLOCATED_WEIGHTS', 'CATEGORY_WEIGHTS_INCOMPLETE', 'CATEGORY_UNALLOCATED',
  'CATEGORY_ALL_EXEMPT', 'CATEGORY_ALL_NOT_ASSIGNED', 'CATEGORY_NO_SCORABLE_ITEMS',
  'CATEGORY_BLOCKER', 'COLUMN_BLOCKER', 'OTHER',
]

// 能归属到具体学生/分项、可以在成绩明细里逐项定位的阻塞原因码。
export const STUDENT_BLOCKER_CODES = ['MISSING_CONFIRMATION_PENDING', 'SOURCE_NOT_READY', 'MANUAL_PENDING', 'PENDING']

export const STATUS_LABELS = {
  missing_confirmation_pending: '缺交待确认',
  source_not_ready: '来源未就绪',
  manual_pending: '人工待录/待评分',
  not_assigned: '未安排',
  missing: '已记缺交',
  exempt: '免修',
  scored: '已评分',
  empty: '未录入',
}

// 非阻塞的互斥状态：与发布阻塞分开统计，不能直接相加。
export const NON_BLOCKING_STATUS_CODES = ['not_assigned', 'missing', 'exempt', 'scored']

export const STATUS_BLOCKING_CODES = ['missing_confirmation_pending', 'source_not_ready', 'manual_pending', 'empty']

/** 每个分项只落入一个当前状态，用于「其他分项状态」分布，避免重复相加。 */
export function statusKeyForCell(cell, column) {
  const issue = cellIssue(cell, column)
  if (issue === 'manual' || issue === 'pending') return 'manual_pending'
  if (issue === 'missing_pending') return 'missing_confirmation_pending'
  if (issue === 'source_pending') return 'source_not_ready'
  if (issue === 'not_assigned') return 'not_assigned'
  if (issue === 'missing') return 'missing'
  if (issue === 'exempt') return 'exempt'
  if (issue === 'scored' || issue === 'auto_scored' || issue === 'override') return 'scored'
  return 'empty'
}

/** 分项当前状态 → 发布阻塞原因码；非阻塞状态返回空字符串。 */
export function blockerCodeForIssue(issue) {
  if (issue === 'missing_pending') return 'MISSING_CONFIRMATION_PENDING'
  if (issue === 'source_pending') return 'SOURCE_NOT_READY'
  if (issue === 'manual' || issue === 'pending' || issue === 'empty') return 'MANUAL_PENDING'
  return ''
}

/**
 * 分项是否阻塞发布。新后端直接给出 blocker_code（非阻塞为 null），必须以其为准：
 * 例如被人工覆盖的自动分项可能因来源未就绪而阻塞，即使当前有效状态是已评分；
 * 权重为 0 的栏目即使待录入也不阻塞。旧数据没有该字段时按当前状态推导。
 */
export function cellBlockerCode(cell, column) {
  if (cell && Object.prototype.hasOwnProperty.call(cell, 'blocker_code')) return cell.blocker_code || ''
  return blockerCodeForIssue(cellIssue(cell, column))
}

/** 分项当前互斥状态：优先使用新后端 status_code，旧数据按单元格推导。 */
export function cellStatusKey(cell, column) {
  if (cell && cell.status_code) return normalizeStatusCode(cell.status_code)
  return statusKeyForCell(cell, column)
}

function blockerOrderIndex(code) {
  const index = BLOCKER_ORDER.indexOf(code)
  return index === -1 ? BLOCKER_ORDER.length : index
}

function statusOrderIndex(code) {
  const order = ['missing_confirmation_pending', 'source_not_ready', 'manual_pending', 'empty', 'not_assigned', 'missing', 'exempt', 'scored']
  const index = order.indexOf(code)
  return index === -1 ? order.length : index
}

function normalizeStatusCode(value) {
  return String(value || '').toLowerCase()
}

function legacyBlockerCode(blocker, rowMap, columnMap) {
  const columnKey = String(blocker.column || blocker.column_key || '')
  if (blocker.student_id != null) {
    const row = rowMap.get(String(blocker.student_id))
    const column = columnMap.get(columnKey)
    const cell = row?.cells?.[columnKey]
    if (column && cell) {
      const code = blockerCodeForIssue(cellIssue(cell, column))
      if (code) return code
    }
    const text = String(blocker.message || '')
    if (/待分配|比例|权重/.test(text)) return 'UNALLOCATED_WEIGHTS'
    if (/免修/.test(text)) return 'CATEGORY_ALL_EXEMPT'
    if (/来源|公开|尚未就绪|评分中/.test(text)) return 'SOURCE_NOT_READY'
    if (/未安排/.test(text)) return 'CATEGORY_ALL_NOT_ASSIGNED'
    return 'MANUAL_PENDING'
  }
  const text = String(blocker.message || '')
  if (blocker.code) return String(blocker.code)
  if (blocker.column || blocker.column_key) {
    if (/比例|权重|分配/.test(text)) return 'UNALLOCATED_WEIGHTS'
    return 'COLUMN_BLOCKER'
  }
  if (blocker.category || blocker.category_key) {
    if (/待分配/.test(text)) return 'UNALLOCATED_WEIGHTS'
    if (/免修/.test(text)) return 'CATEGORY_ALL_EXEMPT'
    if (/未安排/.test(text)) return 'CATEGORY_ALL_NOT_ASSIGNED'
    if (/可计分|全部/.test(text)) return 'CATEGORY_NO_SCORABLE_ITEMS'
    return 'CATEGORY_BLOCKER'
  }
  return 'OTHER'
}

/**
 * 发布阻塞汇总。优先使用后端 draft.blocker_summary（全量统计、不受分页截断影响）；
 * 旧后端没有该字段时，按真实 blockers 与单元格状态推导，且不把同一学生/分项重复计数。
 */
export function summarizeBlockers(draft, rows = [], columns = []) {
  const empty = { total: 0, studentCount: 0, groups: [], derived: false }
  if (!draft) return empty
  const blockers = Array.isArray(draft.blockers) ? draft.blockers : []
  const summary = draft.blocker_summary
  if (summary && Array.isArray(summary.groups)) {
    const groups = summary.groups.map(item => {
      const code = String(item.code || item.group || 'OTHER')
      return {
        code,
        label: item.label || BLOCKER_LABELS[code] || code,
        count: Number(item.count || 0),
        studentCount: Number(item.student_count ?? item.studentCount ?? 0),
      }
    }).filter(item => item.count > 0).sort((a, b) => blockerOrderIndex(a.code) - blockerOrderIndex(b.code))
    const total = Number(summary.total ?? groups.reduce((sum, item) => sum + item.count, 0))
    let studentCount = Number(summary.student_count ?? summary.studentCount ?? 0)
    if (!studentCount && Array.isArray(summary.students)) studentCount = summary.students.length
    return { total, studentCount, groups, derived: false }
  }

  const rowMap = new Map((rows || []).map(row => [String(row.student_id), row]))
  const columnMap = new Map((columns || []).map(column => [column.key, column]))
  const counts = new Map()
  const studentsByCode = new Map()
  const allStudents = new Set()
  const covered = new Set()
  const add = (code, studentId) => {
    if (!code) return
    counts.set(code, (counts.get(code) || 0) + 1)
    if (studentId !== null && studentId !== undefined) {
      if (!studentsByCode.has(code)) studentsByCode.set(code, new Set())
      studentsByCode.get(code).add(String(studentId))
      allStudents.add(String(studentId))
    }
  }
  for (const blocker of blockers) {
    const code = blocker.code || legacyBlockerCode(blocker, rowMap, columnMap)
    const columnKey = String(blocker.column || blocker.column_key || '')
    add(code, blocker.student_id)
    if (blocker.student_id != null && columnKey) covered.add(`${blocker.student_id}:${columnKey}`)
  }
  // 旧接口/旧夹具的 blockers 可能不完整：再补齐尚无 blocker 的待处理单元格。
  for (const row of rows || []) {
    for (const column of columns || []) {
      const code = cellBlockerCode(row.cells?.[column.key], column)
      if (!code) continue
      if (covered.has(`${row.student_id}:${column.key}`)) continue
      add(code, row.student_id)
    }
  }
  const groups = [...counts.entries()]
    .map(([code, count]) => ({ code, label: BLOCKER_LABELS[code] || code, count, studentCount: studentsByCode.get(code)?.size || 0 }))
    .sort((a, b) => blockerOrderIndex(a.code) - blockerOrderIndex(b.code) || a.label.localeCompare(b.label, 'zh-CN'))
  return {
    total: groups.reduce((sum, item) => sum + item.count, 0),
    studentCount: allStudents.size,
    groups,
    derived: true,
  }
}

/**
 * 分项状态分布。优先使用后端 draft.status_summary；旧后端按「每格恰好一个状态」统计。
 * 未安排、已记缺交、免修等非阻塞状态与发布阻塞互斥，不得混入待处理总数。
 */
export function summarizeStatuses(draft, rows = [], columns = []) {
  const empty = { total: 0, groups: [], derived: false }
  if (!draft) return empty
  const summary = draft.status_summary
  if (summary && Array.isArray(summary.groups)) {
    const groups = summary.groups.map(item => {
      const code = normalizeStatusCode(item.code || item.group || item.status)
      return {
        code,
        label: item.label || STATUS_LABELS[code] || code || '未知状态',
        count: Number(item.count || 0),
        studentCount: Number(item.student_count ?? item.studentCount ?? 0),
        blocking: item.blocking !== undefined ? Boolean(item.blocking) : STATUS_BLOCKING_CODES.includes(code),
      }
    }).filter(item => item.count > 0).sort((a, b) => statusOrderIndex(a.code) - statusOrderIndex(b.code))
    return { total: Number(summary.total ?? groups.reduce((sum, item) => sum + item.count, 0)), groups, derived: false }
  }
  const counts = new Map()
  const students = new Map()
  let total = 0
  for (const row of rows || []) {
    for (const column of columns || []) {
      const code = cellStatusKey(row.cells?.[column.key], column)
      counts.set(code, (counts.get(code) || 0) + 1)
      if (!students.has(code)) students.set(code, new Set())
      students.get(code).add(String(row.student_id))
      total += 1
    }
  }
  const groups = [...counts.entries()]
    .map(([code, count]) => ({
      code,
      label: STATUS_LABELS[code] || code,
      count,
      studentCount: students.get(code)?.size || 0,
      blocking: STATUS_BLOCKING_CODES.includes(code),
    }))
    .sort((a, b) => statusOrderIndex(a.code) - statusOrderIndex(b.code))
  return { total, groups, derived: true }
}

/* ───────────────────────── 分项录入的折算与草稿隔离 ───────────────────────── */

/** 分项在本栏目内的有效占比（%）。优先使用后端按免修/未安排重新分配后的 effective_weights。 */
export function effectiveColumnWeight(category, column, student) {
  const effective = student?.categories?.find(item => item.key === category?.key)?.effective_weights?.[column?.key]
  if (effective !== undefined && effective !== null && effective !== '') return Number(effective)
  if (!category || !column) return 0
  if (category.weight_mode === 'custom') return Number(column.weight ?? 0)
  const count = (category.columns || []).length || 1
  return roundScore(100 / count)
}

/** 分项到总评的折算依据与影响，抽屉中逐项展示，避免教师把「栏目内占比」误当「总评占比」。 */
export function entryConversion(category, column, student, state, score) {
  const categoryWeight = Number(category?.weight || 0)
  const share = effectiveColumnWeight(category, column, student)
  const totalShare = roundScore(categoryWeight * share / 100)
  const count = (category?.columns || []).length || 1
  const mode = category?.weight_mode === 'custom' ? '自定义比例' : '等权'
  const weightText = `${mode}：本栏目内占 ${formatWeight(share)}%（${count} 项），栏目占总评 ${formatWeight(categoryWeight)}%，折算到总评 ${formatWeight(totalShare)}%`
  let impactText
  if (state === 'exempt') impactText = '免修后本栏目按其余分项重新分配比例，总评占比会随剩余分项变化'
  else if (state === 'missing') impactText = '确认缺交按 0 分计入本栏目，会拉低栏目均分'
  else if (state === 'pending') impactText = '暂缓评分时总评暂不完整，不能发布正式总评'
  else if (state === 'auto') {
    const autoNumber = Number(score)
    impactText = score !== '' && score !== null && score !== undefined && Number.isFinite(autoNumber)
      ? `跟随来源取分，按当前来源分数约占课程总评 ${formatWeight(roundScore(totalShare * autoNumber / 100))} 分（满分 100 分）`
      : '跟随来源取分；来源未就绪时该项暂不计入总评，当前为空值而非 0 分'
  }
  else {
    const number = Number(score)
    impactText = score !== '' && score !== null && score !== undefined && Number.isFinite(number)
      ? `按当前分数折算，约占课程总评 ${formatWeight(roundScore(totalShare * number / 100))} 分（满分 100 分）`
      : `占课程总评 ${formatWeight(totalShare)}%，录入分数后计入总评`
  }
  return { categoryWeight, share, totalShare, weightText, impactText }
}

/** 未保存分项草稿 key：教师 + 教学任务（成绩簿/班级）+ 学生，三者任一变化都不共用草稿。 */
export function gradebookDraftKey(teacherId, offeringId, studentId) {
  return ['gb', teacherId ?? 'anonymous', offeringId ?? 'none', studentId ?? 'none'].map(value => String(value)).join(':')
}

/** 草稿是否有改动：按单个分项的签名比较，不把未改动的默认分数写回。 */
export function entrySignature(row) {
  const score = row?.state === 'scored' ? (row?.score === '' || row?.score === null || row?.score === undefined ? '' : String(Number(row.score))) : ''
  const reason = ['scored', 'missing', 'exempt'].includes(row?.state) ? String(row?.reason || '').trim() : ''
  return JSON.stringify([row?.state || '', score, reason])
}

/* ───────────────────────── 跨课程成绩统计 G05 ───────────────────────── */

export const STATISTICS_REASON_LABELS = {
  no_graded_attempts: '尚无评分',
  missing_raw_scores: '暂无可统计的原始分',
  missing_score_baseline: '缺少评分基线（原始满分）',
}

export const STATISTICS_REASON_SHORT = {
  no_graded_attempts: '尚无评分',
  missing_raw_scores: '暂无原始分',
  missing_score_baseline: '缺满分',
}

export const STATISTICS_STATUS_LABELS = {
  published: '已发布',
  draft: '草稿',
  closed: '已结束',
  active: '进行中',
  ongoing: '进行中',
  archived: '已归档',
  ended: '已结束',
  scheduled: '未开始',
}

/**
 * 单场/总览统计的可计算性。
 * 兼容三种契约：
 *  - 新后端：calculable / reason / valid_count / missing_baseline_count；
 *  - 旧后端：classified_count 为 0 时 average_percentage=null、pass_rate=0（必须视为不可计算）；
 *  - 更旧的缺省夹具：没有 classified_count，但 average_percentage 与 pass_rate 有值（视为可计算）。
 * 真实 0 分（valid_count > 0 且 pass_rate = 0）必须按 0% 展示，不能与「无样本」混同。
 */
export function statisticsAvailability(item = {}) {
  const source = item || {}
  const graded = Number(source.graded_count ?? 0)
  const explicit = typeof source.calculable === 'boolean' ? source.calculable : null
  const classifiedRaw = source.valid_count ?? source.classified_count
  const legacyImplicit = classifiedRaw === undefined || classifiedRaw === null
  const valid = Number(classifiedRaw ?? (legacyImplicit && source.average_percentage !== null && source.average_percentage !== undefined ? Math.max(1, graded) : 0))
  const missingRaw = source.missing_baseline_count ?? source.unclassified_count
  const missing = Number(missingRaw ?? Math.max(0, graded - valid))
  const averageRaw = source.average_percentage
  const passRaw = source.pass_rate
  const hasAverageValue = averageRaw !== null && averageRaw !== undefined && Number.isFinite(Number(averageRaw))
  const hasPassValue = passRaw !== null && passRaw !== undefined && Number.isFinite(Number(passRaw))
  const canAverage = explicit !== null ? explicit && hasAverageValue : valid > 0 && hasAverageValue
  const canPass = explicit !== null ? explicit && hasPassValue : valid > 0 && hasPassValue
  const computable = explicit !== null ? explicit : canAverage && canPass
  let reason = source.reason || null
  if (!reason && !computable) {
    if (graded === 0) reason = 'no_graded_attempts'
    else if (missing > 0) reason = 'missing_score_baseline'
    else if (!canAverage || !canPass) reason = hasAverageValue || hasPassValue ? 'missing_raw_scores' : 'missing_score_baseline'
  }
  const reasonShort = STATISTICS_REASON_SHORT[reason] || (computable ? '' : '暂不可算')
  const reasonLabel = STATISTICS_REASON_LABELS[reason] || source.reason_label || (computable ? '' : '暂不可统计')
  const averageValue = canAverage ? Number(averageRaw) : null
  const passRateValue = canPass ? Number(passRaw) : null
  return {
    gradedCount: graded,
    validCount: valid,
    missingCount: missing,
    computable,
    canAverage,
    canPass,
    reason,
    reasonLabel,
    reasonShort,
    averageValue,
    passRateValue,
    passCount: Number(source.pass_count ?? 0),
    excellentRateValue: source.excellent_rate !== null && source.excellent_rate !== undefined && Number.isFinite(Number(source.excellent_rate)) && computable ? Number(source.excellent_rate) : null,
    hasValid: valid > 0,
    zeroPass: computable && passRateValue === 0,
    averageText: averageValue !== null ? String(averageValue) : '—',
    passRateText: passRateValue !== null ? `${passRateValue}%` : '暂不可算',
    averageCellText: averageValue !== null ? String(averageValue) : reasonShort,
  }
}

/** 把若干场次（已按权限与当前筛选过滤）聚合成总览，避免把不可计算场次的分母算成 0。 */
export function aggregateStatistics(exams = []) {
  let gradedCount = 0
  let validCount = 0
  let missingCount = 0
  let passCount = 0
  let weightedSum = 0
  let weightedValid = 0
  let anyComputable = false
  for (const exam of exams || []) {
    const view = statisticsAvailability(exam)
    gradedCount += view.gradedCount
    validCount += view.validCount
    missingCount += view.missingCount
    passCount += view.passCount
    if (view.computable) anyComputable = true
    if (view.averageValue !== null && view.validCount > 0) {
      weightedSum += view.averageValue * view.validCount
      weightedValid += view.validCount
    }
  }
  const computable = anyComputable && validCount > 0 && weightedValid > 0
  const averageValue = computable ? Math.round((weightedSum / weightedValid) * 10) / 10 : null
  const passRateValue = computable ? Math.round((passCount * 100 / validCount) * 10) / 10 : null
  const allNoGraded = gradedCount === 0
  const reason = computable ? null : (allNoGraded ? 'no_graded_attempts' : (missingCount > 0 ? 'missing_score_baseline' : 'missing_raw_scores'))
  return {
    gradedCount, validCount, missingCount, passCount, computable, averageValue, passRateValue, reason,
    averageText: averageValue !== null ? averageValue.toFixed(1) : '暂不可算',
    passRateText: passRateValue !== null ? `${passRateValue}%` : '暂不可算',
  }
}

function csvCell(value) {
  let text = value === null || value === undefined ? '' : String(value)
  if (/^[=+\-@]/.test(text)) text = `'${text}`
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text
}

/** 跨课程统计导出（当前筛选结果）。不可计算的均分/及格率写成空或「暂不可算」，绝不写成 0。 */
export function buildStatisticsCsv(exams = [], { includeHeader = true } = {}) {
  const hasOfferingCols = (exams || []).some(exam => Boolean(exam?.term_name || exam?.offering_code || exam?.class_name || exam?.offering_name))
  const headers = [
    '场次', '课程', '状态', '应考人数', '已评分', '有效成绩', '缺满分/基线份数', '百分制均分', '及格率', '通过人数', '统计说明',
    ...(hasOfferingCols ? ['学期', '教学班', '教学班编码'] : []),
  ]
  const lines = []
  if (includeHeader) lines.push(headers.map(csvCell).join(','))
  for (const exam of exams || []) {
    const view = statisticsAvailability(exam)
    const notes = []
    if (!view.computable) notes.push(view.reasonLabel || '暂不可统计')
    if (view.missingCount > 0 && view.computable) notes.push(`${view.missingCount} 份缺满分基线未计入`)
    if (view.zeroPass) notes.push('有有效样本且无人及格，及格率 0%')
    const row = [
      exam.title || '',
      exam.course_title || '',
      STATISTICS_STATUS_LABELS[exam.status] || exam.status || '',
      exam.expected_count ?? '',
      view.gradedCount,
      view.validCount,
      view.missingCount,
      view.averageValue !== null ? view.averageValue : '',
      view.passRateValue !== null ? `${view.passRateValue}%` : '暂不可算',
      view.passCount,
      notes.join('；'),
    ]
    if (hasOfferingCols) {
      row.push(
        exam.term_name || '',
        exam.class_name || exam.offering_name || '',
        exam.offering_code || '',
      )
    }
    lines.push(row.map(csvCell).join(','))
  }
  return lines.join('\r\n')
}
