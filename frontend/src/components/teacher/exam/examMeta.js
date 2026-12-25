// Exam-only presentation helpers shared by E01–E10 views and components.
// New backend snapshot fields (task-06) are preferred; legacy fields stay as fallbacks.
import { parseApiDateTime } from '../../../utils/format.js'
import { DEFAULT_TEACHING_TIMEZONE, formatTeachingDateTime, zonedParts } from '../../../utils/teacherTime.js'

export const EXAM_KIND_LABELS = Object.freeze({ quiz: '测验', midterm: '期中', final: '期末', other: '其他' })
export const EXAM_KIND_OPTIONS = Object.freeze([
  { value: 'quiz', label: '测验', description: '随堂测验，计入平时成绩' },
  { value: 'midterm', label: '期中', description: '期中考试' },
  { value: 'final', label: '期末', description: '期末考试' },
  { value: 'other', label: '其他', description: '自定义类型，需选择总评分类' },
])
export const TIMING_MODE_OPTIONS = Object.freeze([
  { value: 'unified', label: '统一收卷', description: '到统一收卷时间全部收卷' },
  { value: 'per_student', label: '入场计时', description: '入场后获得完整答题时长' },
])

export function examKindLabel(kind) {
  return EXAM_KIND_LABELS[kind] || '测验'
}

export function timingShortLabel(mode) {
  return mode === 'per_student' ? '入场计时' : '统一收卷'
}

export function endFieldLabel(mode) {
  return mode === 'per_student' ? '最晚入场时间' : '统一收卷时间'
}

function toNumber(value) {
  if (value === null || value === undefined || value === '') return null
  if (typeof value === 'boolean') return value ? 1 : 0
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function firstNumber(...values) {
  for (const value of values) {
    const number = toNumber(value)
    if (number !== null) return number
  }
  return null
}

export function formatMetric(value, { suffix = '' } = {}) {
  const number = toNumber(value)
  if (number === null) return '—'
  const rounded = Number.isInteger(number) ? String(number) : String(Number(number.toFixed(1)))
  return `${rounded}${suffix}`
}

export function formatScore(value) {
  const number = toNumber(value)
  if (number === null) return '—'
  return Number.isInteger(number) ? String(number) : String(Number(number.toFixed(2)))
}

/** Server snapshot: 应考/未入场(含 scheduled+ready)/作答中/累计已交拆分/缺考/名单外. */
export function normalizeExamCounts(source = {}) {
  const status = source.status_counts || {}
  const breakdown = source.submitted_breakdown || {}
  const expected = firstNumber(source.eligible_count, source.expected_count, status.expected_count, 0) ?? 0
  const outOfRoster = firstNumber(source.out_of_roster_count, 0) ?? 0
  const totalPeople = firstNumber(source.total_people_count, expected + outOfRoster, expected) ?? expected

  const scheduled = firstNumber(source.scheduled_count, status.scheduled, null)
  const ready = firstNumber(source.ready_count, status.ready, null)
  let notEntered = firstNumber(source.not_entered_count, null)
  if (notEntered === null && (scheduled !== null || ready !== null)) {
    notEntered = (scheduled ?? 0) + (ready ?? 0)
  }
  const inProgress = firstNumber(source.in_progress_count, status.in_progress, null)
  const submittedPending = firstNumber(breakdown.submitted, status.submitted, null)
  const grading = firstNumber(breakdown.grading, status.grading, null)
  const reviewRequired = firstNumber(breakdown.review_required, status.review_required, null)
  const graded = firstNumber(breakdown.graded, status.graded, null)
  const breakdownParts = [submittedPending, grading, reviewRequired, graded]
  const breakdownSum = breakdownParts.every(value => value !== null)
    ? breakdownParts.reduce((sum, value) => sum + value, 0)
    : null
  // Legacy participant_count / submitted_count both meant cumulative submitted events.
  const submittedTotal = firstNumber(
    source.submitted_total, source.submitted_count, source.participant_count, breakdownSum, null,
  )
  const missed = firstNumber(source.missed_count, status.missed, null)
  return {
    expected,
    totalPeople,
    outOfRoster,
    scheduled,
    ready,
    notEntered,
    inProgress,
    submittedTotal,
    submittedPending,
    grading,
    reviewRequired,
    graded,
    missed,
    breakdownSum,
  }
}

export function hasNewCountSnapshot(source = {}) {
  return ['not_entered_count', 'submitted_total', 'eligible_count', 'groups', 'submitted_breakdown']
    .some(key => source[key] !== undefined)
    || Boolean(source.status_counts)
}

const STAT_REASON_CODES = Object.freeze({
  no_graded_attempts: '尚无已评分答卷',
  missing_raw_scores: '已评分答卷缺少原始得分',
  missing_score_baseline: '缺少评分满分基线',
})

function buildReasonText(code, { graded, missingBaseline }) {
  if (code === 'no_graded_attempts') {
    return '尚无已评分答卷，暂不可统计百分制均分与及格率。'
  }
  if (code === 'missing_raw_scores') {
    return '已评分答卷缺少原始得分，暂不可统计百分制均分与及格率。'
  }
  if (code === 'missing_score_baseline') {
    const count = missingBaseline > 0 ? missingBaseline : graded
    return `已评分 ${count} 份，缺少评分满分基线，暂不可统计百分制均分与及格率；原始分仍会保留。`
  }
  return ''
}

/** Normalize E06/G05 grade summary: nullable rates, calculable/reason and explicit no-sample states. */
export function normalizeGradeSummary(summary = {}) {
  const counts = normalizeExamCounts(summary)
  const gradedRaw = firstNumber(summary.graded_count, counts.graded, 0) ?? 0
  let classified = firstNumber(summary.classified_count, summary.valid_count, null)
  const legacyAverage = firstNumber(summary.average_percentage, null)
  const legacyPassRate = firstNumber(summary.pass_rate, null)
  if (classified === null) {
    // Legacy payload has no calculable flag: a non-null percentage paired with a non-null
    // pass rate means an old sample existed; otherwise there is no trustworthy denominator.
    classified = legacyAverage !== null && legacyPassRate !== null
      ? Math.max(1, gradedRaw)
      : 0
  }
  const explicitCalculable = typeof summary.calculable === 'boolean' ? summary.calculable : null
  const calculable = explicitCalculable !== null
    ? explicitCalculable && classified > 0
    : classified > 0 && legacyAverage !== null && legacyPassRate !== null
  const missingBaseline = firstNumber(
    summary.missing_baseline_count, summary.unclassified_count, Math.max(0, gradedRaw - classified),
  ) ?? Math.max(0, gradedRaw - classified)
  const averagePercentage = calculable ? firstNumber(summary.average_percentage, null) : null
  const passRate = calculable ? firstNumber(summary.pass_rate, null) : null
  const excellentRate = calculable ? firstNumber(summary.excellent_rate, null) : null
  const averageScore = firstNumber(summary.average_score, null)
  const averageScoreCalculable = typeof summary.average_score_calculable === 'boolean'
    ? summary.average_score_calculable
    : averageScore !== null
  const passCount = firstNumber(summary.pass_count, 0) ?? 0
  const excellentCount = firstNumber(summary.excellent_count, null)
  const rawReasons = Array.isArray(summary.reasons)
    ? summary.reasons.filter(Boolean)
    : (summary.reason ? [summary.reason] : [])
  const knownCodes = rawReasons.filter(code => STAT_REASON_CODES[code])
  const humanMessages = rawReasons.filter(code => !STAT_REASON_CODES[code])
  let reasonText = ''
  if (!calculable) {
    if (knownCodes.length) {
      reasonText = [...new Set(knownCodes)]
        .map(code => buildReasonText(code, { graded: gradedRaw, missingBaseline }))
        .join(' ')
    } else if (humanMessages.length) {
      reasonText = humanMessages.join(' ')
    } else if (gradedRaw <= 0) {
      reasonText = buildReasonText('no_graded_attempts', { graded: gradedRaw, missingBaseline })
    } else {
      reasonText = buildReasonText('missing_score_baseline', { graded: gradedRaw, missingBaseline })
    }
  }
  const warnings = Array.isArray(summary.warnings) ? summary.warnings : []
  let warningText = ''
  if (calculable && missingBaseline > 0) {
    warningText = `另有 ${missingBaseline} 份答卷缺少评分满分基线，未计入统计。`
  } else if (warnings.includes('partial_missing_score_baseline') && missingBaseline > 0) {
    warningText = `另有 ${missingBaseline} 份答卷缺少评分满分基线，未计入统计。`
  }
  return {
    counts,
    gradedRaw,
    gradedCount: counts.graded ?? gradedRaw,
    classifiedCount: classified,
    validCount: classified,
    missingBaseline,
    calculable,
    averagePercentage,
    passRate,
    excellentRate,
    averageScore: averageScoreCalculable ? averageScore : null,
    averageScoreCalculable,
    highestScore: firstNumber(summary.highest_score, null),
    passCount,
    excellentCount,
    failCount: Math.max(0, classified - passCount),
    reasonText,
    warningText,
  }
}

export function distributionHasSamples(distribution = []) {
  return (distribution || []).some(item => (toNumber(item?.count) ?? 0) > 0)
}

export const GRADE_STATUS_LABELS = Object.freeze({
  scheduled: '尚未开放',
  ready: '可入场',
  in_progress: '作答中',
  submitted: '已交卷待评分',
  grading: '评分中',
  graded: '已评分',
  review_required: '待复核',
  missed: '缺考',
  absent: '缺考',
  started: '作答中',
})

/** List cell label: unentered folds scheduled+ready into one visible group with a sub-hint. */
export function gradeStatusLabel(status) {
  if (status === 'scheduled' || status === 'ready') return '未入场'
  return GRADE_STATUS_LABELS[status] || status || '—'
}

export function gradeStatusHint(status) {
  if (status === 'scheduled') return '尚未开放'
  if (status === 'ready') return '可入场'
  if (status === 'submitted') return '刚交卷待评分'
  return ''
}

export function gradeStatusTone(status) {
  if (status === 'graded') return 'is-green'
  if (status === 'in_progress' || status === 'ready') return 'is-info'
  if (status === 'review_required' || status === 'submitted' || status === 'grading') return 'is-warn'
  if (status === 'missed' || status === 'absent') return 'is-danger'
  return ''
}

export function gradeStatusDisplay(status, { outOfRoster = false } = {}) {
  if (status === 'started') status = 'in_progress'
  return {
    label: gradeStatusLabel(status),
    hint: gradeStatusHint(status),
    tone: gradeStatusTone(status),
    outside: Boolean(outOfRoster),
  }
}

export const GRADE_FILTER_OPTIONS = Object.freeze([
  { value: 'all', label: '全部状态' },
  { value: 'not_entered', label: '未入场（含未开放/可入场）' },
  { value: 'scheduled', label: '未入场 · 尚未开放' },
  { value: 'ready', label: '未入场 · 可入场' },
  { value: 'in_progress', label: '作答中' },
  { value: 'submitted_total', label: '累计已交卷' },
  { value: 'submitted', label: '已交卷待评分' },
  { value: 'grading', label: '评分中' },
  { value: 'graded', label: '已评分' },
  { value: 'review_required', label: '待复核' },
  { value: 'missed', label: '缺考' },
  { value: 'out_of_roster', label: '名单外历史答卷' },
])

export function normalizeGradeStatusFilter(status) {
  if (!status || status === 'all') return 'all'
  if (status === 'unentered') return 'not_entered'
  if (status === 'entered') return 'entered'
  return String(status)
}

/** Derived lifecycle phase for an exam row, based on the server clock when present. */
export function examDisplayPhase(exam = {}, { now = null } = {}) {
  const status = String(exam.status || 'draft').toLowerCase()
  if (status === 'draft') return 'draft'
  if (['archived', 'ended'].includes(status)) return 'ended'
  const serverNow = exam.server_now || exam.as_of
  const anchor = serverNow ? parseApiDateTime(serverNow).getTime() : (now ?? Date.now())
  const start = exam.start_at ? parseApiDateTime(exam.start_at).getTime() : null
  const end = exam.end_at ? parseApiDateTime(exam.end_at).getTime() : null
  if (Number.isFinite(start) && start > anchor) return 'upcoming'
  if (Number.isFinite(end) && end <= anchor) return 'ended'
  return 'active'
}

export const EXAM_PHASE_LABELS = Object.freeze({
  draft: '草稿', upcoming: '未开始', active: '进行中', ended: '已结束',
})

export function examPhaseLabel(phase) {
  return EXAM_PHASE_LABELS[phase] || phase || '—'
}

const pad2 = value => String(value).padStart(2, '0')

export function teachingTimeZoneOffsetLabel(timeZone = DEFAULT_TEACHING_TIMEZONE, referenceDate = new Date()) {
  try {
    const parts = new Intl.DateTimeFormat('en-US', {
      timeZone,
      timeZoneName: 'shortOffset',
    }).formatToParts(referenceDate)
    const tzName = parts.find(part => part.type === 'timeZoneName')?.value || ''
    if (tzName === 'GMT' || tzName === 'UTC') return 'UTC+0'
    const normalized = tzName.replace(/^GMT/, 'UTC')
    if (/^UTC[+-]\d{1,2}(?::\d{2})?$/.test(normalized)) return normalized
  } catch { /* fallback below */ }
  return timeZone === 'Asia/Shanghai' ? 'UTC+8' : timeZone
}

/** Full teaching-timezone date/time with explicit year and optional UTC offset label. */
export function formatExamDateTime(value, { seconds = false, timeZone = DEFAULT_TEACHING_TIMEZONE, showZone = true } = {}) {
  if (!value) return '—'
  const parsed = parseApiDateTime(value)
  if (Number.isNaN(parsed.getTime())) return '—'
  const text = formatTeachingDateTime(value, { timeZone, seconds })
  if (!text) return '—'
  if (!showZone) return text
  return `${text} ${teachingTimeZoneOffsetLabel(timeZone, parsed)}`
}

/** Teaching-timezone compact label such as "今天 20:29" / "12月18日 09:00". */
export function formatExamCompact(value, { now = null, timeZone } = {}) {
  if (!value) return '—'
  const parts = zonedParts(parseApiDateTime(value), timeZone)
  if (!parts) return '—'
  const nowParts = now ? zonedParts(parseApiDateTime(now), timeZone) : null
  const clock = `${pad2(parts.hour)}:${pad2(parts.minute)}`
  if (nowParts && nowParts.year === parts.year && nowParts.month === parts.month && nowParts.day === parts.day) {
    return `今天 ${clock}`
  }
  return `${parts.month}月${parts.day}日 ${clock}`
}

export function formatExamTime(value, { seconds = false, timeZone } = {}) {
  if (!value) return '—'
  const parts = zonedParts(parseApiDateTime(value), timeZone)
  if (!parts) return '—'
  return `${pad2(parts.hour)}:${pad2(parts.minute)}${seconds ? `:${pad2(parts.second)}` : ''}`
}

export function formatExamFull(value) {
  if (!value) return '—'
  return formatTeachingDateTime(value)
}

export function reviewBlockedReason({ exam = {}, counts = {}, now = null } = {}) {
  if (exam.review_released_at) return ''
  if (exam.status && exam.status !== 'published') return '试卷尚未发布，暂不能发布讲评。'
  if (!exam.end_at) return '尚未设置统一收卷 / 最晚入场时间，暂不能发布讲评。'
  const anchor = now ?? (exam.server_now || exam.as_of ? parseApiDateTime(exam.server_now || exam.as_of).getTime() : Date.now())
  const end = parseApiDateTime(exam.end_at).getTime()
  if (Number.isFinite(end) && anchor < end) return '最晚入场时间尚未结束，暂不能发布讲评。'
  const active = firstNumber(counts.inProgress, 0) ?? 0
  if (active > 0) return `仍有 ${active} 名学生正在作答，暂不能发布讲评。`
  return ''
}

export function reviewPolicySummary(exam = {}) {
  const score = exam.show_score_after_grading ? '评分后公开' : '暂不公开'
  let review = '暂不公开'
  if (exam.show_answers_after_review) review = '公开题目与标准答案'
  else if (exam.show_questions_after_review) review = '仅公开题目'
  return { score, review }
}

export function minutesBetween(startIso, endIso) {
  if (!startIso || !endIso) return null
  const start = parseApiDateTime(startIso).getTime()
  const end = parseApiDateTime(endIso).getTime()
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null
  return Math.max(1, Math.round((end - start) / 60000))
}

/** Client-side preview of the E02 short-window rule, mirroring exam_timing_service semantics. */
export function analyzeExamTiming({ timingMode = 'unified', durationMinutes, startAt = null, endAt = null } = {}) {
  const duration = Number(durationMinutes)
  const hasDuration = Number.isFinite(duration) && duration > 0
  const startMs = startAt ? parseApiDateTime(startAt).getTime() : NaN
  const endMs = endAt ? parseApiDateTime(endAt).getTime() : NaN
  const hasStart = Number.isFinite(startMs)
  const hasEnd = Number.isFinite(endMs)
  if (hasStart && hasEnd && endMs <= startMs) {
    return { valid: false, error: endFieldLabel(timingMode) + '必须晚于开始时间。' }
  }
  if (!hasDuration) return { valid: false, error: '最长答题时长必须大于 0 分钟。' }
  const windowMinutes = hasStart && hasEnd ? Math.max(1, Math.round((endMs - startMs) / 60000)) : null
  if (timingMode !== 'unified' || windowMinutes === null) {
    return { valid: true, windowMinutes, shortWindow: false, availableMinutes: duration, lostMinutes: 0, example: null }
  }
  const available = Math.min(duration, windowMinutes)
  const lost = Math.max(0, duration - windowMinutes)
  const shortWindow = windowMinutes < duration
  // Mirror backend example: enter 10 minutes after the window opens (or at start for tiny windows).
  const entryOffset = Math.min(10, Math.max(0, windowMinutes - 1))
  const entry = new Date(startMs + entryOffset * 60000)
  const remaining = Math.max(1, Math.min(duration, windowMinutes - entryOffset))
  return {
    valid: true,
    windowMinutes,
    shortWindow,
    availableMinutes: available,
    lostMinutes: lost,
    example: shortWindow ? {
      entryMs: entry.getTime(),
      entryOffset,
      remainingMinutes: remaining,
      expiresAt: new Date(endMs).toISOString(),
      nominalDuration: duration,
    } : null,
  }
}
