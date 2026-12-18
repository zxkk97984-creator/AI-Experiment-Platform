// 作业列表进度 / 未交名单抽屉的纯数据适配层（模块 C，C01/C06）。
//
// 后端新契约（be-assignment 专题 06）：
//   GET /assignments  → 每行附带只读 progress：
//     { eligible, completed, partial, not_started, anomaly?, as_of, pending_review? }
//   旧结构兼容：submitted_count / student_count 仍在时同样换算成 已交齐 / 应交。
//   进度缺失或显式不可用时返回不可用状态，由 UI 显示「加载失败，重试」而不是长期 —。
import { formatTeachingDateTime } from '../../utils/teacherTime.js'

export const ROSTER_GROUPS = [
  { key: 'all', label: '全部' },
  { key: 'not_started', label: '未交' },
  { key: 'partial', label: '部分提交' },
  { key: 'completed', label: '已交齐' },
  { key: 'anomaly', label: '判题异常' },
]

export function rosterGroupLabel(group) {
  return ROSTER_GROUPS.find((item) => item.key === group)?.label || '全部'
}

export function toCount(value) {
  if (value === null || value === undefined || value === '') return null
  const n = Number(value)
  if (!Number.isFinite(n) || n < 0) return null
  return Math.trunc(n)
}

/**
 * 归一化单行作业的 progress。
 * 返回 { status: 'loaded'|'error', eligible, completed, partial, notStarted, anomaly, asOf, pendingReview, legacy, message }
 */
export function normalizeProgress(row) {
  const raw = row && typeof row === 'object' ? row : {}
  const p = raw.progress
  if (p && typeof p === 'object' && !Array.isArray(p)) {
    if (p.available === false || p.unavailable === true || p.error) {
      return errorProgress(p.error || p.message || '加载失败，重试')
    }
    const eligible = toCount(p.eligible ?? p.total ?? p.student_count ?? p.expected)
    const completed = toCount(p.completed ?? p.submitted ?? p.completed_count ?? p.submitted_count)
    if (eligible === null || completed === null) return errorProgress('加载失败，重试')
    const partial = toCount(p.partial ?? p.partial_count) ?? 0
    // 后端字段名为 abnormal（交叉计数，不参与 completed+partial+not_started 的拆分）；兼容旧别名。
    const anomaly = toCount(p.abnormal ?? p.anomaly ?? p.anomalies ?? p.anomaly_count ?? p.grading_abnormal ?? p.error_count) ?? 0
    let notStarted = toCount(p.not_started ?? p.not_started_count ?? p.unsubmitted ?? p.unsubmitted_count)
    if (notStarted === null) notStarted = Math.max(eligible - completed - partial, 0)
    return {
      status: 'loaded',
      eligible,
      completed,
      partial,
      notStarted,
      anomaly,
      asOf: p.as_of || p.updated_at || null,
      pendingReview: toCount(p.pending_review ?? p.pending_review_count ?? raw.pending_review_count ?? raw.pending_review) ?? 0,
      legacy: false,
      message: '',
      questionCount: toCount(p.question_count) ?? null,
      rosterBasis: p.roster_basis || 'live',
      partialRoster: p.partial_roster === true,
    }
  }
  // 旧结构：submitted_count / student_count（以前列表只显示 —）
  if (raw.submitted_count !== null && raw.submitted_count !== undefined
    && raw.student_count !== null && raw.student_count !== undefined) {
    const eligible = toCount(raw.student_count)
    const completed = toCount(raw.submitted_count)
    if (eligible !== null && completed !== null) {
      return {
        status: 'loaded',
        eligible,
        completed,
        partial: 0,
        notStarted: Math.max(eligible - completed, 0),
        anomaly: 0,
        asOf: raw.updated_at || null,
        pendingReview: toCount(raw.pending_review_count ?? raw.pending_review) ?? 0,
        legacy: true,
        message: '',
      }
    }
  }
  return errorProgress('加载失败，重试')
}

function errorProgress(message) {
  return {
    status: 'error', eligible: null, completed: null, partial: 0, notStarted: 0, anomaly: 0,
    asOf: null, pendingReview: 0, legacy: false, message: message || '加载失败，重试',
  }
}

/** 列表「已交齐 / 应交」列：草稿未发布、共享模板待安排、未分配学生、失败、真实 0 分开。 */
export function progressDisplay(row) {
  const assignment = row && typeof row === 'object' ? row : {}
  if ((assignment.status || 'draft') !== 'published') {
    return { kind: 'not_published', text: '未发布', clickable: false }
  }
  if (!assignment.offering_id) {
    return { kind: 'unassigned', text: '待安排', clickable: false }
  }
  const progress = normalizeProgress(assignment)
  if (progress.status === 'error') {
    return { kind: 'error', text: '加载失败，重试', clickable: true, message: progress.message }
  }
  if (progress.eligible === 0) {
    return { kind: 'no_scope', text: '未分配学生', clickable: true, progress }
  }
  return {
    kind: 'loaded',
    text: `${progress.completed} / ${progress.eligible} 人`,
    clickable: true,
    progress,
    percent: Math.max(0, Math.min(100, Math.round((progress.completed / progress.eligible) * 100))),
  }
}

/** 列表「待处理」列：未交 / 部分提交 / 判题异常 / 待复核 / 已处理。 */
export function pendingSummary(row, progressInput) {
  const assignment = row && typeof row === 'object' ? row : {}
  if ((assignment.status || 'draft') !== 'published') return '发布前检查'
  if (!assignment.offering_id) return '待安排'
  const progress = progressInput || normalizeProgress(assignment)
  if (progress.status === 'error') return '进度不可用'
  if (progress.eligible === 0) return '—'
  const parts = []
  if (progress.pendingReview > 0) parts.push(`${progress.pendingReview} 份待复核`)
  if (progress.notStarted > 0) parts.push(`${progress.notStarted} 人未交`)
  else if (progress.partial > 0) parts.push(`${progress.partial} 人部分提交`)
  if (!parts.length && progress.anomaly > 0) parts.push(`${progress.anomaly} 人判题异常`)
  if (!parts.length) return '已处理'
  return parts.join(' · ')
}

// ── C06 名单归一化 ─────────────────────────────────────────────────────

const GROUP_ALIASES = {
  not_started: 'not_started', notstarted: 'not_started', unsubmitted: 'not_started', missing: 'not_started',
  pending: 'not_started', none: 'not_started', not_submitted: 'not_started', '未交': 'not_started',
  partial: 'partial', in_progress: 'partial', part: 'partial', '部分提交': 'partial', '部分': 'partial',
  completed: 'completed', complete: 'completed', submitted: 'completed', done: 'completed', finished: 'completed',
  all_submitted: 'completed', '已交': 'completed', '已交齐': 'completed',
  anomaly: 'anomaly', abnormal: 'anomaly', error: 'anomaly', failed: 'anomaly', grading_error: 'anomaly',
  '异常': 'anomaly', '判题异常': 'anomaly',
}

export function normalizeGroup(value) {
  if (!value) return ''
  const key = String(value).trim().toLowerCase()
  return GROUP_ALIASES[key] || GROUP_ALIASES[String(value).trim()] || ''
}

function asArray(value) {
  if (!value) return []
  return Array.isArray(value) ? value : []
}

function questionLabel(item) {
  if (item === null || item === undefined) return ''
  if (typeof item === 'string' || typeof item === 'number') return String(item)
  return item.title || item.label || item.name || (item.id != null ? `第 ${item.id} 题` : '')
}

/**
 * 单条名单行 → 标准化结构。
 * 兼容后端可能返回的多种字段名，供 C06 抽屉显示学生、完成题数、缺哪题、最后提交。
 */
export function normalizeRosterRow(raw, index = 0) {
  const row = raw && typeof raw === 'object' ? raw : {}
  const student = row.student && typeof row.student === 'object' ? row.student : {}
  const studentId = row.student_id ?? row.user_id ?? student.id ?? row.id ?? null
  const name = row.student_name ?? row.real_name ?? row.name ?? student.real_name ?? student.name ?? student.nickname
    ?? (studentId != null ? `学生 #${studentId}` : `学生 ${index + 1}`)
  const studentNo = row.student_no ?? row.username ?? row.student_number ?? student.student_no ?? student.username ?? ''
  const completedCount = toCount(row.completed_count ?? row.completed_questions ?? row.submitted_count ?? row.completed ?? row.done_count)
  const totalQuestions = toCount(row.total_questions ?? row.question_count ?? row.required_count ?? row.total ?? row.total_count)
  let missingRaw = row.missing_questions ?? row.missing ?? row.missing_question_ids ?? row.missing_titles ?? row.unfinished_questions ?? []
  if (!Array.isArray(missingRaw)) {
    if (typeof missingRaw === 'string') missingRaw = missingRaw.split(/[,，、]/).map((item) => item.trim()).filter(Boolean)
    else if (missingRaw && typeof missingRaw === 'object') missingRaw = Object.values(missingRaw)
    else missingRaw = []
  }
  const missing = missingRaw.map(questionLabel).filter(Boolean)
  let group = normalizeGroup(row.group ?? row.roster_group ?? row.category ?? row.bucket)
  const status = normalizeGroup(row.state ?? row.status ?? row.submission_status)
  const abnormal = Boolean(row.abnormal === true || row.has_anomaly === true || row.anomaly === true
    || row.grading_abnormal === true || status === 'anomaly')
  if (status === 'anomaly') group = 'anomaly'
  if (!group && status) group = status
  if (!group) {
    if (totalQuestions != null && completedCount != null) {
      if (completedCount <= 0) group = 'not_started'
      else if (totalQuestions > 0 && completedCount >= totalQuestions) group = 'completed'
      else group = 'partial'
    } else {
      group = 'not_started'
    }
  }
  const lastSubmissionAt = row.last_submission_at ?? row.last_submitted_at ?? row.last_submit_at
    ?? row.latest_submission_at ?? row.submitted_at ?? row.last_submission_time ?? null
  const anomalyReason = row.anomaly_reason ?? row.grading_message ?? row.error_message ?? row.remark ?? ''
  const abnormalQuestions = asArray(row.abnormal_questions).map((item) => questionLabel(item)).filter(Boolean)
  return {
    key: `${studentId ?? 'row'}-${index}`,
    studentId,
    name,
    studentNo,
    group,
    abnormal,
    abnormalCount: abnormalQuestions.length || toCount(row.abnormal_count) || (abnormal ? 1 : 0),
    abnormalQuestions,
    completedCount,
    totalQuestions,
    missing,
    missingCount: missing.length || toCount(row.missing_count) || 0,
    lastSubmissionAt,
    anomalyReason,
  }
}

function summaryFromRows(rows) {
  const summary = { eligible: rows.length, completed: 0, partial: 0, not_started: 0, anomaly: 0 }
  for (const row of rows) {
    if (row.group === 'completed') summary.completed += 1
    else if (row.group === 'partial') summary.partial += 1
    else if (row.group === 'not_started') summary.not_started += 1
    if (row.abnormal || row.group === 'anomaly') summary.anomaly += 1
  }
  return summary
}

function normalizeSummary(input, rows) {
  const raw = input && typeof input === 'object' ? input : {}
  const fallback = summaryFromRows(rows)
  const pick = (...keys) => {
    for (const key of keys) {
      const n = toCount(raw[key])
      if (n !== null) return n
    }
    return null
  }
  const eligible = pick('eligible', 'total', 'student_count', 'expected', 'denominator')
  const completed = pick('completed', 'submitted', 'completed_count', 'submitted_count')
  const partial = pick('partial', 'partial_count')
  const notStarted = pick('not_started', 'not_started_count', 'unsubmitted', 'unsubmitted_count')
  const anomaly = pick('anomaly', 'anomalies', 'anomaly_count', 'abnormal', 'error_count')
  return {
    eligible: eligible ?? fallback.eligible,
    completed: completed ?? fallback.completed,
    partial: partial ?? fallback.partial,
    not_started: notStarted ?? fallback.not_started,
    anomaly: anomaly ?? fallback.anomaly,
  }
}

/** 把名单接口响应归一化为 { items, total, page, pageSize, summary, asOf, hasServerPaging }。 */
export function normalizeRosterResponse(data, params = {}) {
  const payload = data && typeof data === 'object' ? data : {}
  const rawItems = Array.isArray(payload) ? payload
    : (Array.isArray(payload.items) ? payload.items
      : (Array.isArray(payload.students) ? payload.students
        : (Array.isArray(payload.rows) ? payload.rows : [])))
  const items = rawItems.map((item, index) => normalizeRosterRow(item, index))
  const rawSummary = payload.summary ?? payload.counts ?? payload.progress ?? payload.statistics ?? null
  const summary = normalizeSummary(rawSummary, items)
  // 分母与分组汇总字段也可能平铺在根上
  if (rawSummary == null) {
    const rootEligible = toCount(payload.eligible ?? payload.total_students ?? payload.student_count)
    const rootTotal = toCount(payload.total)
    if (rootEligible !== null) summary.eligible = rootEligible
    else if (Array.isArray(payload.items) === false && toCount(payload.total) !== null) summary.eligible = toCount(payload.total)
    void rootTotal
  }
  const page = Math.max(1, toCount(payload.page ?? payload.current_page) ?? toCount(params.page) ?? 1)
  const pageSize = Math.max(1, toCount(payload.page_size ?? payload.pageSize ?? payload.per_page) ?? toCount(params.page_size) ?? 10)
  const total = toCount(payload.total ?? payload.filtered_total ?? payload.count) ?? items.length
  return {
    items,
    total,
    page,
    pageSize,
    summary,
    asOf: payload.as_of ?? payload.generated_at ?? null,
    hasServerPaging: payload.page != null || payload.page_size != null || payload.total != null,
    groups: payload.groups && typeof payload.groups === 'object' ? payload.groups : null,
  }
}

/** 旧结构兼容路径：按分组/搜索在本地过滤整班名单。 */
export function filterRosterRows(rows, { group = 'all', q = '' } = {}) {
  const keyword = String(q || '').trim().toLowerCase()
  return (rows || []).filter((row) => {
    if (group === 'anomaly') {
      if (!(row.abnormal || row.group === 'anomaly')) return false
    } else if (group && group !== 'all' && row.group !== group) return false
    if (!keyword) return true
    return `${row.name || ''} ${row.studentNo || ''}`.toLowerCase().includes(keyword)
  })
}

function csvCell(value) {
  const text = value === null || value === undefined ? '' : String(value)
  if (/[",\r\n]/.test(text)) return `"${text.replaceAll('"', '""')}"`
  return text
}

/** 生成当前名单 CSV（带 BOM，Excel 可直接打开）。 */
export function buildRosterCsv(rows, { timeZone } = {}) {
  const header = ['姓名', '学号', '完成题数', '应交题数', '缺交题目', '最后提交时间', '状态', '异常/备注']
  const lines = [header.map(csvCell).join(',')]
  for (const row of rows || []) {
    const countText = `${row.completedCount ?? ''}/${row.totalQuestions ?? ''}`
    lines.push([
      row.name, row.studentNo, countText, row.totalQuestions ?? '',
      (row.missing || []).join('、'),
      row.lastSubmissionAt ? formatTeachingDateTime(row.lastSubmissionAt, { timeZone }) : '',
      rosterGroupLabel(row.group),
      row.anomalyReason || '',
    ].map(csvCell).join(','))
  }
  return `\uFEFF${lines.join('\r\n')}\r\n`
}

/** 触发浏览器真实下载（Blob + <a download>）。 */
export function triggerBlobDownload(blob, filename) {
  const target = blob instanceof Blob ? blob : new Blob([blob])
  const url = URL.createObjectURL(target)
  try {
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = filename
    anchor.style.display = 'none'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
  } finally {
    // 部分浏览器在 click 的同步阶段仍需 object URL 存活，延迟回收。
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

export function rosterFilename(assignment, group) {
  const safeTitle = String(assignment?.title || '作业').replace(/[\\/:*?"<>|]/g, '_').slice(0, 60)
  return `${safeTitle}-${rosterGroupLabel(group)}名单.csv`
}
