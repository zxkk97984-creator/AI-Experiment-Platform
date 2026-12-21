// Pure view-model helpers for the teacher workbench (A01).
// Every function tolerates legacy API payloads and prefers the optional
// fields added by newer dashboard/exam responses when they are present.

import { parseApiDateTime } from '../../utils/format.js'

const TIME_FORMAT = new Intl.DateTimeFormat('zh-CN', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
})
const CLOCK_FORMAT = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit', minute: '2-digit', hour12: false,
})
const DAY_KEY_FORMAT = new Intl.DateTimeFormat('en-CA', {
  year: 'numeric', month: '2-digit', day: '2-digit',
})

export function positiveId(value) {
  if (typeof value !== 'string' && typeof value !== 'number') return undefined
  if (!/^\d+$/.test(String(value))) return undefined
  const id = Number(value)
  return Number.isSafeInteger(id) && id > 0 ? String(id) : undefined
}

export function asItems(payload) {
  if (Array.isArray(payload)) return payload
  return Array.isArray(payload?.items) ? payload.items : []
}

export function sameId(left, right) {
  if (left == null || right == null || left === '' || right === '') return false
  return Number(left) === Number(right)
}

export function formatTime(value) {
  if (!value) return ''
  const date = parseApiDateTime(value)
  return Number.isNaN(date.getTime()) ? '' : TIME_FORMAT.format(date)
}

function timeMs(value) {
  if (!value) return NaN
  const date = parseApiDateTime(value)
  return date.getTime()
}

function finiteAmount(value) {
  if (value == null || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) && number >= 0 ? number : null
}

export function toCount(value) {
  return finiteAmount(value)
}

export function displayCount(value) {
  const number = finiteAmount(value)
  return number == null ? '—' : String(number)
}

/** Append the workbench return context while keeping every original query parameter. */
export function withDashboardContext(route, offering) {
  if (typeof route !== 'string') return ''
  if (!(route === '/teacher' || route.startsWith('/teacher/')) || route.startsWith('//')) return ''
  if (!offering?.id) return route
  const hashIndex = route.indexOf('#')
  const hash = hashIndex >= 0 ? route.slice(hashIndex) : ''
  const base = hashIndex >= 0 ? route.slice(0, hashIndex) : route
  const queryIndex = base.indexOf('?')
  const path = queryIndex >= 0 ? base.slice(0, queryIndex) : base
  const rawQuery = queryIndex >= 0 ? base.slice(queryIndex + 1) : ''
  const params = new URLSearchParams(rawQuery)
  params.set('from', 'dashboard')
  params.set('offering_id', String(offering.id))
  return `${path}?${params.toString()}${hash}`
}

function belongsToOffering(row, offering) {
  if (!offering) return true
  if (!row || typeof row !== 'object') return false
  if (Object.prototype.hasOwnProperty.call(row, 'offering_id')) {
    return row.offering_id != null && sameId(row.offering_id, offering.id)
  }
  // Legacy payloads do not attribute rows to an offering; fall back to course scope.
  return row.course_id != null && sameId(row.course_id, offering.course_id)
}

export function scopedWorkItems(items, offering) {
  if (!offering || !Array.isArray(items)) return []
  return items.filter((item) => belongsToOffering(item, offering))
}

export function scopedRecentSubmissions(rows, offering) {
  if (!Array.isArray(rows) || !offering) return []
  return rows.filter((row) => belongsToOffering(row, offering))
}

export function scopedAnnouncements(notices, offering) {
  if (!Array.isArray(notices) || !offering) return []
  return notices.filter((notice) => {
    if (!notice || typeof notice !== 'object') return false
    if (notice.scope === 'global') return true
    if (notice.scope === 'course') {
      return notice.course_id != null && sameId(notice.course_id, offering.course_id)
    }
    if (notice.scope === 'offering') {
      // Class announcements are only safe to show when the server attributed
      // them to this offering; otherwise they may belong to a sibling class.
      return notice.offering_id != null && sameId(notice.offering_id, offering.id)
    }
    return false
  })
}

/** Announcement must already be effective and not yet expired. */
export function isEffectiveNotice(notice, nowMs = Date.now()) {
  if (!notice) return false
  const published = timeMs(notice.published_at)
  if (!Number.isFinite(published) || published > nowMs) return false
  if (notice.expires_at) {
    const expires = timeMs(notice.expires_at)
    if (Number.isFinite(expires) && expires <= nowMs) return false
  }
  return true
}

export function taskStatus(item) {
  return item?.status_group || item?.status || ''
}

export function taskType(item) {
  if (item?.task_type) return String(item.task_type)
  if (item?.kind === 'ai_review') {
    const match = /[?&]kind=([^&]+)/.exec(String(item.route || ''))
    return match && decodeURIComponent(match[1]) === 'exam' ? 'exam' : 'assignment'
  }
  return {
    experiment_review: 'experiment',
    assignment_grading: 'assignment',
    deadline: 'assignment',
    exam_release: 'exam',
  }[item?.kind] || ''
}

export function taskTypeLabel(item) {
  return { experiment: '实验', assignment: '作业', exam: '考试' }[taskType(item)] || '任务'
}

export function taskName(item) {
  if (!item) return ''
  if (item.task_title) return String(item.task_title)
  if (item.entry_title) return String(item.entry_title)
  const title = String(item.title || '').trim()
  if (item.kind === 'ai_review') {
    const detail = String(item.detail || '').replace(/\s*·\s*模型已给出建议分\s*$/, '').trim()
    if (detail) return detail
    return title.replace(/\s*·\s*\d+\s*份?$/, '').trim() || '未命名任务'
  }
  return title
    .replace(/\s*·\s*\d+\s*份(?:提交)?待(?:评分|复核|人工评定)$/, '')
    .replace(/\s*·\s*待发布成绩$/, '')
    .trim() || '未命名任务'
}

export function workCount(item) {
  return finiteAmount(item?.total ?? item?.count)
}

function deadlineFor(item) {
  if (!item) return null
  if (item.due_at) return item.due_at
  // Grading queues use time_at for ordering by oldest submission.
  return item.kind === 'deadline' || item.kind === 'exam_release' ? item.time_at : null
}

export function submissionTextOf(item) {
  if (!item) return '—'
  if (item.submission_text) return String(item.submission_text)
  if (item.kind === 'deadline') {
    if (item.detail) {
      const detail = String(item.detail)
      return detail.replace(/^(\d+)\s*\/\s*(\d+)\s*已提交$/, '$1/$2 人已交')
    }
    if (item.submitted_count != null && item.expected_count != null) {
      return `${item.submitted_count}/${item.expected_count} 已提交`
    }
    return '—'
  }
  if (item.kind === 'ai_review') {
    const detail = String(item.detail || '')
    const name = taskName(item)
    if (detail.startsWith(name)) {
      const rest = detail.slice(name.length).replace(/^\s*·\s*/, '').trim()
      return rest || '—'
    }
    return '—'
  }
  return item.detail ? String(item.detail) : '—'
}

export function pendingTextOf(item) {
  if (!item) return '—'
  if (item.pending_text) return String(item.pending_text)
  const status = taskStatus(item)
  const amount = workCount(item)
  if (status === 'pending_grading') return amount == null ? '—' : `${amount} 份待批改`
  if (status === 'review_required') return amount == null ? '—' : `${amount} 份待复核`
  if (item.kind === 'deadline') {
    const unsubmitted = finiteAmount(item.unsubmitted_count ?? item.pending_count)
    if (unsubmitted != null) return `${unsubmitted} 人未交`
    const match = /(\d+)\s*\/\s*(\d+)\s*已提交/.exec(String(item.detail || ''))
    if (match) return `${Math.max(0, Number(match[2]) - Number(match[1]))} 人未交`
    return '待跟进'
  }
  if (item.kind === 'exam_release' || status === 'pending_release') return '待发布'
  return amount == null ? '—' : `${amount} 项待处理`
}

export function actionOf(item) {
  const status = taskStatus(item)
  if (item?.kind === 'deadline') return { kind: 'roster', label: '看名单' }
  if (status === 'pending_grading') return { kind: 'grade', label: '批改' }
  if (
    status === 'review_required'
    && (item?.kind === 'assignment_manual_review' || item?.filter?.review_kind === 'manual')
  ) return { kind: 'review', label: '人工评定' }
  if (status === 'review_required') return { kind: 'review', label: '复核' }
  if (status === 'pending_release' || item?.kind === 'exam_release') return { kind: 'view-grades', label: '查看成绩' }
  return { kind: 'view', label: '查看' }
}

function contextRoute(path, params, offering) {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params || {})) {
    if (value == null || value === '') continue
    search.set(key, String(value))
  }
  const query = search.toString()
  return withDashboardContext(query ? `${path}?${query}` : path, offering)
}

/** Entity id used by secondary workbench actions (assignment/exam/experiment entry). */
export function taskEntityId(item) {
  const filter = item?.filter && typeof item.filter === 'object' ? item.filter : null
  const filtered = positiveId(filter?.entry_id)
  if (filtered) return filtered
  if (['deadline', 'assignment_grading', 'exam_release'].includes(item?.kind)) {
    return positiveId(item?.id) || null
  }
  if (item?.kind === 'experiment_review') {
    const match = /[?&]entry_id=([^&]+)/.exec(String(item?.route || ''))
    if (match) return positiveId(decodeURIComponent(match[1])) || null
    return positiveId(item?.id) || null
  }
  // AI review rows carry the code-grade id in `id`; only `filter.entry_id`
  // reliably points at the assignment/exam, so legacy rows stay generic.
  return null
}

function unifiedAllRoute(item, offering) {
  const route = typeof item?.route === 'string' ? item.route : ''
  if (!route.startsWith('/teacher/submissions/unified')) return ''
  const hashIndex = route.indexOf('#')
  const hash = hashIndex >= 0 ? route.slice(hashIndex) : ''
  const base = hashIndex >= 0 ? route.slice(0, hashIndex) : route
  const queryIndex = base.indexOf('?')
  const path = queryIndex >= 0 ? base.slice(0, queryIndex) : base
  const params = new URLSearchParams(queryIndex >= 0 ? base.slice(queryIndex + 1) : '')
  params.set('status', 'all')
  params.delete('review_status')
  return withDashboardContext(`${path}?${params.toString()}${hash}`, offering)
}

/**
 * A08 row overflow actions. The common primary action stays outside the menu;
 * only secondary entry points and destructive actions live here. Every target
 * is an existing teacher route and keeps `from=dashboard&offering_id=<id>`.
 */
export function buildMoreMenu(item, { offering, readonly = false } = {}) {
  if (!item) return []
  const type = taskType(item)
  const targetId = taskEntityId(item)
  const items = []
  const add = (entry) => {
    if (!entry) return
    if (entry.kind === 'navigate' && !entry.target) return
    items.push({ ...entry, disabled: Boolean(entry.disabled) })
  }

  if (type === 'assignment') {
    if (item.kind === 'ai_review') {
      add({
        key: 'all-ai-review',
        label: '查看全部复核记录',
        kind: 'navigate',
        target: contextRoute('/teacher/ai-grading', { kind: 'assignment', status: 'all' }, offering),
      })
    }
    if (targetId) {
      add({
        key: 'edit-assignment',
        label: '编辑作业',
        kind: 'navigate',
        target: contextRoute(`/teacher/assignments/${targetId}/edit`, {}, offering),
        disabled: readonly,
      })
      add({
        key: 'adjust-deadline',
        label: '调整截止时间',
        kind: 'navigate',
        target: contextRoute(`/teacher/assignments/${targetId}/edit`, { panel: 'schedule' }, offering),
        disabled: readonly,
      })
    }
    if (item.kind === 'deadline' || item.kind === 'assignment_grading'
      || (item.kind === 'ai_review' && targetId)) {
      const params = { kind: 'assignment' }
      if (targetId) params.entry_id = targetId
      params.status = 'all'
      add({
        key: 'view-submissions',
        label: '查看提交',
        kind: 'navigate',
        target: contextRoute('/teacher/submissions/unified', params, offering),
      })
    }
    if (item.kind === 'deadline') {
      add({
        key: 'unpublish-assignment',
        label: '取消发布',
        kind: 'unpublish',
        danger: true,
        dividerBefore: true,
        disabled: readonly,
      })
    }
  } else if (type === 'experiment') {
    if (item.kind === 'experiment_review') {
      const allRoute = unifiedAllRoute(item, offering)
        || contextRoute('/teacher/submissions/unified', {
          kind: 'experiment', status: 'all', entry_id: targetId || undefined,
        }, offering)
      add({ key: 'view-all-submissions', label: '查看全部提交', kind: 'navigate', target: allRoute })
    }
    add({
      key: 'experiment-list',
      label: '查看实验列表',
      kind: 'navigate',
      target: contextRoute('/teacher/experiments', {}, offering),
    })
  } else if (type === 'exam') {
    if (item.kind === 'ai_review') {
      add({
        key: 'all-ai-review',
        label: '查看全部复核记录',
        kind: 'navigate',
        target: contextRoute('/teacher/ai-grading', { kind: 'exam', status: 'all' }, offering),
      })
    }
    if (targetId) {
      if (item.kind === 'ai_review') {
        add({
          key: 'exam-grades',
          label: '查看考试成绩',
          kind: 'navigate',
          target: contextRoute(`/teacher/exams/${targetId}/grades`, {}, offering),
        })
      }
      add({
        key: 'exam-proctor',
        label: '查看监考记录',
        kind: 'navigate',
        target: contextRoute(`/teacher/exams/${targetId}/proctor`, {}, offering),
      })
    }
    add({
      key: 'exam-list',
      label: '查看考试列表',
      kind: 'navigate',
      target: contextRoute('/teacher/exams', {}, offering),
    })
  }
  return items
}

/** Rows used by the task table; actions keep the original server route. */
export function buildTaskRow(item, { offering, readonly = false, index = 0 } = {}) {
  const action = actionOf(item)
  const target = withDashboardContext(item?.route, offering)
  const actionDisabled = !target || (readonly && (action.kind === 'grade' || action.kind === 'review'))
  const actionTitle = !target
    ? '该任务暂无可用入口'
    : actionDisabled
      ? '只读状态下不可批改或复核'
      : action.label
  return {
    raw: item,
    key: `${item?.kind || 'task'}-${item?.id ?? index}-${taskStatus(item)}-${index}`,
    typeLabel: taskTypeLabel(item),
    name: taskName(item),
    deadlineText: formatTime(deadlineFor(item)) || '—',
    submissionText: submissionTextOf(item),
    pendingText: pendingTextOf(item),
    status: taskStatus(item),
    actionKind: action.kind,
    actionLabel: action.label,
    target,
    actionDisabled,
    actionTitle,
    menuItems: buildMoreMenu(item, { offering, readonly }),
  }
}

function taskEntryType(item) {
  const filtered = item?.filter?.entry_type
  if (filtered === 'lesson' || filtered === 'module') return filtered
  const match = /[?&]entry_type=([^&]+)/.exec(String(item?.route || ''))
  if (match) {
    try {
      const value = decodeURIComponent(match[1])
      if (value === 'lesson' || value === 'module') return value
    } catch { /* ignore malformed legacy route */ }
  }
  return ''
}

/** Stable identity for grouping workbench rows; titles are never identities. */
export function taskGroupKey(item) {
  const type = taskType(item) || 'task'
  const targetId = ['deadline', 'assignment_grading', 'exam_release'].includes(item?.kind)
    ? (positiveId(item?.id) || taskEntityId(item))
    : taskEntityId(item)
  if (item?.kind === 'experiment_review') {
    return `${type}:${taskEntryType(item) || 'experiment'}:${targetId || `${item?.kind}-${item?.id ?? ''}`}`
  }
  return `${type}:${targetId || `${item?.kind}-${item?.id ?? ''}`}`
}

function taskActionRank(action) {
  if (
    action.kind === 'review'
    && (action.raw?.kind === 'assignment_manual_review' || action.raw?.filter?.review_kind === 'manual')
  ) return 0
  return { grade: 1, review: 2, roster: 3, 'view-grades': 4, view: 5 }[action.kind] ?? 6
}

/**
 * Build task rows for the teacher workbench. One row represents one stable
 * teaching task (type + entry type + ID) and keeps every independent action
 * as its own destination. Same-name tasks and lesson/module ID collisions are
 * deliberately not merged.
 */
export function buildTaskRows(items, { offering, readonly = false } = {}) {
  if (!Array.isArray(items) || !offering) return []
  const groups = new Map()
  items.forEach((item, index) => {
    if (!item || typeof item !== 'object') return
    const key = taskGroupKey(item)
    if (!groups.has(key)) groups.set(key, { key, items: [] })
    groups.get(key).items.push({ item, index })
  })
  const rows = []
  for (const group of groups.values()) {
    const rawItems = group.items.map(entry => entry.item)
    const subrows = group.items.map(({ item, index }) => (
      buildTaskRow(item, { offering, readonly, index })
    ))
    const gradingCount = sumWorkItems(rawItems, 'pending_grading')
    const reviewItems = rawItems.filter(item => taskStatus(item) === 'review_required')
    const manualItems = reviewItems.filter(item => (
      item?.kind === 'assignment_manual_review' || item?.filter?.review_kind === 'manual'
    ))
    const manualReviewCount = sumWorkItems(manualItems)
    const reviewCount = sumWorkItems(reviewItems)
    const aiReviewCount = Math.max(0, reviewCount - manualReviewCount)
    const deadlineItem = rawItems.find(item => item?.kind === 'deadline')
    const submissionSource = subrows.find(row => row.raw?.kind === 'deadline')
      || subrows.find(row => row.submissionText && row.submissionText !== '—')
    const deadlineSource = subrows.find(row => row.deadlineText && row.deadlineText !== '—')

    const pendingParts = []
    if (gradingCount > 0) pendingParts.push(`${gradingCount} 份待批改`)
    if (aiReviewCount > 0) pendingParts.push(`${aiReviewCount} 份待复核`)
    if (manualReviewCount > 0) pendingParts.push(`${manualReviewCount} 份待人工评定`)
    if (deadlineItem) {
      const deadlinePending = pendingTextOf(deadlineItem)
      if (deadlinePending && deadlinePending !== '—') pendingParts.push(deadlinePending)
    }
    if (rawItems.some(item => item?.kind === 'exam_release' || taskStatus(item) === 'pending_release')) {
      pendingParts.push('待发布')
    }

    const actionList = subrows
      .filter(row => row.target)
      .map(row => ({
        key: `${row.raw?.kind}-${row.raw?.id}-${row.actionKind}-${row.target}`,
        label: row.actionLabel,
        target: row.target,
        disabled: row.actionDisabled,
        title: row.actionTitle,
        kind: row.actionKind,
        raw: row.raw,
      }))
    const seenActions = new Set()
    const actions = actionList
      .sort((left, right) => taskActionRank(left) - taskActionRank(right))
      .filter(action => {
        const signature = `${action.kind}|${action.label}|${action.target}`
        if (seenActions.has(signature)) return false
        seenActions.add(signature)
        return true
      })
    const seenMenu = new Set()
    const menuItems = subrows.flatMap(row => row.menuItems || []).filter(choice => {
      const signature = `${choice.key || choice.label}|${choice.target || ''}`
      if (seenMenu.has(signature)) return false
      seenMenu.add(signature)
      return true
    })
    const primary = actions[0] || null
    const nameSource = group.items.find(({ item }) => item?.kind !== 'ai_review')?.item
      || rawItems[0]
    const raw = deadlineItem || rawItems[0]
    rows.push({
      raw,
      key: `group-${group.key}`,
      groupKey: group.key,
      typeLabel: taskTypeLabel(rawItems[0]),
      name: taskName(nameSource),
      deadlineText: deadlineSource?.deadlineText || '—',
      submissionText: submissionSource?.submissionText || '—',
      pendingText: pendingParts.length ? pendingParts.join(' · ') : '—',
      status: primary?.raw?.status || taskStatus(rawItems[0]),
      actionKind: primary?.kind || '',
      actionLabel: primary?.label || '查看',
      target: primary?.target || '',
      actionDisabled: primary?.disabled ?? true,
      actionTitle: primary?.title || '该任务暂无可用入口',
      actions,
      menuItems,
      workItems: rawItems,
      gradingCount,
      reviewCount,
      manualReviewCount,
      aiReviewCount,
    })
  }
  return rows
}

export function sumWorkItems(items, status = '') {
  return (Array.isArray(items) ? items : []).reduce((total, item) => {
    if (status && taskStatus(item) !== status) return total
    return total + (workCount(item) ?? 1)
  }, 0)
}

export function isWritableOffering(offering, userId = null) {
  if (!offering || offering.id == null) return false
  if (offering.can_write === false) return false
  if (offering.read_only === true || offering.readonly === true || offering.is_readonly === true) return false
  if (offering.status && offering.status !== 'active') return false
  if (offering.can_write === true) return true
  if (offering.teacher_id != null && userId != null && !sameId(offering.teacher_id, userId)) return false
  // Legacy options expose read_only instead of can_write; teacher-scoped feeds
  // only contain the caller's own offerings.
  return offering.read_only === false || (offering.read_only == null && offering.status === 'active')
}

// ── Exams ───────────────────────────────────────────────────────────────

export function examPhase(exam, nowMs = Date.now()) {
  if (!exam) return 'none'
  if (exam.status && exam.status !== 'published') return 'draft'
  const start = timeMs(exam.start_at)
  const end = timeMs(exam.end_at)
  const hasStart = Number.isFinite(start)
  const hasEnd = Number.isFinite(end)
  if (hasEnd && end <= nowMs) return 'ended'
  if (hasStart && start > nowMs) return 'upcoming'
  if (!hasStart && !hasEnd) return 'unscheduled'
  return 'ongoing'
}

export function examKindLabel(exam) {
  return { quiz: '随堂测验', midterm: '期中考试', final: '期末考试', other: '考试' }[exam?.exam_kind] || '考试'
}

export function pickCurrentExam(exams, offeringId, nowMs = Date.now()) {
  const list = (Array.isArray(exams) ? exams : []).filter((exam) => (
    exam && exam.status === 'published'
    && (offeringId == null || sameId(exam.offering_id, offeringId))
  ))
  const rank = { ongoing: 0, upcoming: 1, unscheduled: 2, ended: 3 }
  const ranked = list
    .map((exam) => ({ exam, phase: examPhase(exam, nowMs) }))
    .filter((entry) => rank[entry.phase] != null)
  ranked.sort((left, right) => {
    if (rank[left.phase] !== rank[right.phase]) return rank[left.phase] - rank[right.phase]
    const leftStart = timeMs(left.exam.start_at)
    const rightStart = timeMs(right.exam.start_at)
    const leftEnd = timeMs(left.exam.end_at)
    const rightEnd = timeMs(right.exam.end_at)
    const leftId = Number(left.exam.id || 0)
    const rightId = Number(right.exam.id || 0)
    if (left.phase === 'ongoing') {
      // The exam closing soonest is the one a teacher most urgently monitors.
      return ((leftEnd || Infinity) - (rightEnd || Infinity))
        || ((rightStart || 0) - (leftStart || 0))
        || leftId - rightId
    }
    if (left.phase === 'upcoming') {
      return ((leftStart || Infinity) - (rightStart || Infinity)) || leftId - rightId
    }
    if (left.phase === 'ended') {
      return ((rightEnd || 0) - (leftEnd || 0)) || leftId - rightId
    }
    return leftId - rightId
  })
  return ranked[0]?.exam || null
}

export function examScheduleText(exam) {
  if (!exam) return ''
  const startDate = exam.start_at ? parseApiDateTime(exam.start_at) : null
  const endDate = exam.end_at ? parseApiDateTime(exam.end_at) : null
  const hasStart = startDate && !Number.isNaN(startDate.getTime())
  const hasEnd = endDate && !Number.isNaN(endDate.getTime())
  const closing = exam.timing_mode === 'per_student' ? '最晚入场' : '统一收卷'
  if (hasStart && hasEnd) {
    if (DAY_KEY_FORMAT.format(startDate) === DAY_KEY_FORMAT.format(endDate)) {
      return `${CLOCK_FORMAT.format(startDate)} 开考 – ${CLOCK_FORMAT.format(endDate)} ${closing}`
    }
    return `${TIME_FORMAT.format(startDate)} 开考 – ${TIME_FORMAT.format(endDate)} ${closing}`
  }
  if (hasStart) return `${TIME_FORMAT.format(startDate)} 开考`
  if (hasEnd) return `${TIME_FORMAT.format(endDate)} ${closing}`
  return '未设置考试时间'
}

export function examUpdatedLabel(exam, fetchedAtMs) {
  let date = exam?.as_of || exam?.server_now ? parseApiDateTime(exam.as_of || exam.server_now) : null
  if (!date || Number.isNaN(date.getTime())) date = fetchedAtMs ? new Date(fetchedAtMs) : null
  if (!date || Number.isNaN(date.getTime())) return ''
  return `${TIME_FORMAT.format(date)} 更新`
}

/** Prefer unified exam snapshot fields; fill gaps from optional proctor summary. */
export function normalizeExamCounts(exam, proctorData = null) {
  const counts = exam?.counts || {}
  const summary = proctorData?.summary || proctorData?.totals || null
  const inProgress = toCount(
    exam?.in_progress_count ?? counts.in_progress
      ?? summary?.in_progress_count ?? summary?.in_progress,
  )
  const submitted = toCount(
    exam?.submitted_total ?? exam?.participant_count ?? exam?.submitted_count
      ?? counts.submitted_total
      ?? summary?.submitted_total ?? summary?.submitted,
  )
  const explicitNotEntered = toCount(
    exam?.not_entered_count ?? counts.not_entered ?? exam?.unentered_count
      ?? summary?.not_entered_count ?? summary?.not_entered,
  )
  const expected = toCount(
    exam?.eligible_count ?? exam?.expected_count
      ?? summary?.eligible_count ?? summary?.expected_count,
  )
  let notEntered = explicitNotEntered
  if (notEntered == null && expected != null && inProgress != null && submitted != null) {
    notEntered = Math.max(0, expected - inProgress - submitted)
  }
  return { inProgress, submitted, notEntered }
}

export function needsProctorCounts(exam) {
  if (!exam) return false
  const counts = normalizeExamCounts(exam)
  return counts.inProgress == null || counts.submitted == null || counts.notEntered == null
}

/**
 * Allocate progress cells (≤ maxCells) from real counts only.
 * Returns [] unless all three counts are known so a partial snapshot is never
 * presented as zero or as a complete distribution.
 */
export function buildProgressCells(counts, maxCells = 72) {
  const parts = [
    { key: 'in-progress', count: counts?.inProgress },
    { key: 'submitted', count: counts?.submitted },
    { key: 'not-entered', count: counts?.notEntered },
  ]
  if (parts.some((part) => !Number.isFinite(part.count) || part.count < 0)) return []
  const total = parts.reduce((sum, part) => sum + part.count, 0)
  if (total <= 0) return []
  if (total <= maxCells) {
    return parts.flatMap((part) => Array.from({ length: part.count }, () => part.key))
  }
  const exact = parts.map((part) => (part.count * maxCells) / total)
  const allocations = exact.map((value) => Math.floor(value))
  let remaining = maxCells - allocations.reduce((sum, value) => sum + value, 0)
  const order = exact
    .map((value, index) => ({
      index,
      // Round tiny float noise so equal remainders are allocated by index.
      fraction: Math.round((value - Math.floor(value)) * 1e9) / 1e9,
    }))
    .sort((left, right) => right.fraction - left.fraction || left.index - right.index)
  for (let index = 0; remaining > 0 && index < order.length; index += 1) {
    allocations[order[index].index] += 1
    remaining -= 1
  }
  return parts.flatMap((part, index) => Array.from({ length: allocations[index] }, () => part.key))
}

export function examCountsAria(counts) {
  return `作答中 ${displayCount(counts?.inProgress)} 人，已交卷 ${displayCount(counts?.submitted)} 人，未入场 ${displayCount(counts?.notEntered)} 人`
}

export function errorMessage(error, fallback = '操作失败，请稍后重试') {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string' && detail.message.trim()) return detail.message
    if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg)
  }
  return fallback
}

export function errorCode(error) {
  const detail = error?.response?.data?.detail
  return detail && typeof detail === 'object' ? String(detail.code || '') : ''
}
