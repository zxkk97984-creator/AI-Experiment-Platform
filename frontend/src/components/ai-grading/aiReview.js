// Pure presentation helpers for F06–F09 AI review & appeals.
// Display rounds to two decimals only; the exact server value is preserved and
// shown in an expandable element. Preview arithmetic is decimal-safe to 6 dp.
import { normalizeTestGroup } from '../../utils/testGroupNormalize.js'

export const AI_STATUS_LABELS = {
  pending: '等待中', queued: '排队中', running: '评分中', completed: '已完成',
  review_required: '需复核', system_error: '系统错误',
}
export const AI_MODE_LABELS = { active: '正式评分', shadow: '影子评分', legacy: '传统评分' }

export function statusText(status) {
  return AI_STATUS_LABELS[status] || status || '—'
}
export function modeText(mode) {
  return AI_MODE_LABELS[mode] || mode || '—'
}

export function toFiniteScore(value) {
  if (value == null || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

/** Two-decimal display used by AI review tables/cards. */
export function formatTwo(value) {
  const number = toFiniteScore(value)
  return number == null ? '—' : number.toFixed(2)
}

/** Exact server value, never rounded. */
export function exactText(value) {
  if (value == null || value === '') return '—'
  return String(value)
}

export function hasHiddenPrecision(value) {
  const number = toFiniteScore(value)
  if (number == null) return false
  return Math.abs(number * 100 - Math.round(number * 100)) > 1e-8
}

export function decimalSum(...values) {
  let total = 0
  for (const value of values) total += toFiniteScore(value) ?? 0
  return Math.round((total + Number.EPSILON) * 1e6) / 1e6
}

/**
 * Derive raw score (原始分) consistently between list and detail views.
 * - Uses explicit raw_total (including 0) whenever available.
 * - Falls back to exact F+A+R+Q sum when all four dimension scores exist and grading is not in-flight.
 * - Returns null only when genuinely ungraded / missing scores (rendered as "—").
 */
export function resolveRawScore(record) {
  if (!record || typeof record !== 'object') return null
  const explicit = toFiniteScore(record.raw_total)
  if (explicit != null) return explicit
  if (['pending', 'queued', 'running'].includes(record.status)) return null
  const parts = [
    toFiniteScore(record.functional_score),
    toFiniteScore(record.algorithm_score),
    toFiniteScore(record.robustness_score),
    toFiniteScore(record.quality_score),
  ]
  if (parts.every((value) => value != null)) return decimalSum(...parts)
  return null
}

function aiItems(dimension) {
  return Array.isArray(dimension?.items) ? dimension.items : []
}
function groupItems(groups, letter) {
  return (Array.isArray(groups) ? groups : []).filter((group) => String(group?.dimension || '').toUpperCase() === letter)
}

/** F/A/R/Q rows with both the letter and the functional Chinese name. */
export function reviewDimensions(detail) {
  const d = detail || {}
  const groups = d.deterministic_details?.groups || []
  const ai = d.ai_result || {}
  const build = (key, letter, name, fullName, max, score, dimensionKey, groupLetter) => {
    const numeric = toFiniteScore(score)
    let items
    let explanation
    let locations = []
    if (groupLetter) {
      const matched = groupItems(groups, groupLetter)
      items = matched.map((group) => {
        const ng = normalizeTestGroup(group)
        const evidence = ng.hasCounts
          ? `通过 ${ng.passed ?? 0} · 失败 ${ng.failed ?? 0} · 错误 ${ng.errors ?? 0}`
          : '暂无测试明细'
        const hasFailure = ng.hasCounts && ((ng.failed || 0) + (ng.errors || 0)) > 0
        return {
          criterion: ng.name || `${fullName}测试组`,
          score: ng.score,
          max: ng.maxScore,
          evidence,
          lines: [],
          level: !ng.hasCounts ? '' : hasFailure ? 'partial' : 'complete',
        }
      })
      if (matched.length) {
        explanation = matched.map((group) => group.name || group.id).filter(Boolean).join('、') || `${matched.length} 个测试组`
        locations = ['测试组']
      } else {
        explanation = numeric == null ? '尚未评分' : '无分组明细'
      }
    } else {
      const dimension = ai[dimensionKey] || {}
      items = aiItems(dimension).map((item) => ({
        criterion: item.criterion || item.criterion_id || '评分项',
        score: item.score, max: item.max_score,
        evidence: item.evidence || '',
        lines: Array.isArray(item.code_lines) ? item.code_lines.filter((n) => Number.isInteger(n) && n > 0) : [],
        level: item.level || '',
      }))
      const lineSet = new Set()
      items.forEach((item) => item.lines.forEach((line) => lineSet.add(line)))
      locations = [...lineSet].sort((a, b) => a - b).map((line) => `第 ${line} 行`)
      if (items.length) explanation = items.map((item) => item.criterion).filter(Boolean).slice(0, 2).join('；')
      else explanation = numeric == null ? '尚未评分' : '无评分项明细'
    }
    return {
      key, letter, name, fullName, max, score: numeric,
      display: formatTwo(score), exact: exactText(score), hiddenPrecision: hasHiddenPrecision(score),
      explanation, locations, items,
    }
  }
  return [
    build('functional', 'F', '功能', '功能正确性', 60, d.functional_score, null, 'F'),
    build('algorithm', 'A', '算法', '算法关键步骤', 20, d.algorithm_score, 'algorithm', null),
    build('robustness', 'R', '稳健性', '稳健性与性能', 10, d.robustness_score, null, 'R'),
    build('quality', 'Q', '质量', '代码质量', 10, d.quality_score, 'code_quality', null),
  ]
}

export function collectedEvidenceLines(detail) {
  const seen = new Set()
  const ai = detail?.ai_result || {}
  for (const dimension of [ai.algorithm, ai.code_quality]) {
    for (const item of aiItems(dimension)) {
      for (const line of item.code_lines || []) {
        if (Number.isInteger(line) && line > 0) seen.add(line)
      }
    }
  }
  return [...seen].sort((a, b) => a - b)
}

export function reviewReason(detail) {
  return detail?.review_reason || detail?.review_required_reason || detail?.needs_review_reason || '服务端未提供具体原因；请结合下方分项与代码证据核对。'
}

export function reviewImpact(detail) {
  const d = detail || {}
  if (d.mode === 'shadow') return '影子评分：本次复核只更新 AI 评分记录，不影响正式成绩。'
  if (d.assignment_manual_score_100 != null) {
    return `当前正式成绩以作业提交中的人工评分（${exactText(d.assignment_manual_score_100)}）为准；本次复核仅更新 AI 记录。`
  }
  if (d.mode === 'legacy') return '传统评分记录：本次复核会记录新的结果修订，并保留原始结果与全部历史。'
  return '将更新当前 AI 评分与最终成绩，并形成新的结果修订；已发布的课程总评快照仍保留原版本。'
}

export function feedbackSummaryText(detail) {
  const feedback = detail?.ai_result?.student_feedback || {}
  const sections = [
    ['做得较好的部分', feedback.strengths],
    ['需要改进', feedback.issues],
    ['后续建议', feedback.suggestions],
  ]
  return sections.map(([title, items]) => `${title}：${Array.isArray(items) && items.length ? items.join('；') : '无补充'}`).join('\n')
}

export function resultRevision(detail) {
  const value = detail?.result_revision
  return Number.isInteger(value) && value >= 0 ? value : null
}

/** Preview total from changed F/R/A/Q or direct final score; never used as authority. */
export function previewAdjustedTotal(detail, { f, r, a, q, useFinal = false, final = null } = {}) {
  const d = detail || {}
  if (useFinal) {
    const value = toFiniteScore(final)
    return value == null ? null : Math.round(value * 1e6) / 1e6
  }
  const originalF = toFiniteScore(d.functional_score)
  const originalR = toFiniteScore(d.robustness_score)
  const originalA = toFiniteScore(d.algorithm_score)
  const originalQ = toFiniteScore(d.quality_score)
  const inputF = toFiniteScore(f)
  const inputR = toFiniteScore(r)
  const inputA = toFiniteScore(a)
  const inputQ = toFiniteScore(q)
  const effectiveF = inputF == null ? (originalF ?? 0) : inputF
  const effectiveR = inputR == null ? (originalR ?? 0) : inputR
  const effectiveA = inputA == null ? (originalA ?? 0) : inputA
  const effectiveQ = inputQ == null ? (originalQ ?? 0) : inputQ
  let total = decimalSum(effectiveF, effectiveR, effectiveA, effectiveQ)
  const cap = toFiniteScore(d.score_cap)
  if (cap != null) total = Math.min(total, cap)
  return total
}

export function openAppeal(detail) {
  const d = detail || {}
  if (d.has_open_appeal === true || d.appeal_pending === true || d.appeal_active === true || d.appeal_blocking === true) return true
  const candidates = [d.appeal_status, d.active_appeal?.status, d.open_appeal?.status, d.appeal?.status]
  if (candidates.some((status) => ['pending', 'regrading', 'open', 'processing'].includes(String(status || '').toLowerCase()))) return true
  const list = Array.isArray(d.appeals) ? d.appeals : Array.isArray(d.active_appeals) ? d.active_appeals : []
  return list.some((appeal) => ['pending', 'regrading', 'open', 'processing'].includes(String(appeal?.status || '').toLowerCase()))
}

export function appealStatusLabel(status) {
  const map = {
    pending: '待处理', regrading: '重评中', adjusted: '已改分', upheld: '维持当前成绩',
    rejected: '未受理', withdrawn: '已撤回',
  }
  return map[status] || status || '—'
}

export function aiResultState(detail) {
  const d = detail || {}
  const manual = d.assignment_manual_score_100
  if (manual != null) return { label: '人工评分已生效', tone: 'success' }
  if (['pending', 'queued', 'running'].includes(d.status)) return { label: 'AI 正在评分', tone: 'progress' }
  if (d.status === 'review_required' || (d.mode === 'active' && d.status === 'completed' && d.needs_teacher_review)) return { label: '等待教师复核', tone: 'warning' }
  if (d.status === 'system_error') return { label: '评分失败', tone: 'danger' }
  if (d.status === 'completed') {
    if (Array.isArray(d.overrides) && d.overrides.length > 0) return { label: '教师已调整并生效', tone: 'success' }
    if (d.mode === 'shadow') return { label: '影子评分，不影响正式成绩', tone: 'neutral' }
    if (d.mode === 'active') return { label: 'AI 评分已生效', tone: 'success' }
    return { label: 'AI 评分已完成', tone: 'success' }
  }
  return { label: statusText(d.status), tone: 'neutral' }
}

const overrideFieldLabels = [
  ['functional_score', '功能'], ['algorithm_score', '算法'], ['robustness_score', '稳健性'],
  ['quality_score', '质量'], ['final_score_100', '最终成绩'],
]

export function overrideDiff(override) {
  const original = override?.original_snapshot || {}
  const replacement = override?.replacement_snapshot || {}
  const diff = []
  for (const [key, label] of overrideFieldLabels) {
    if (original[key] !== replacement[key] && (original[key] != null || replacement[key] != null)) {
      diff.push(`${label} ${exactText(original[key])} → ${exactText(replacement[key])}`)
    }
  }
  return diff
}

/** Combine score overrides and "核对无误" confirmation events for history. */
export function reviewHistoryRows(detail) {
  const d = detail || {}
  const rows = []
  for (const override of d.overrides || []) {
    rows.push({
      key: `override-${override.id ?? rows.length}`,
      kind: 'override',
      title: '调整评分',
      diff: overrideDiff(override),
      reason: override.reason || '',
      createdAt: override.created_at || '',
      reviewer: override.reviewer_name || override.actor_name || '',
    })
  }
  for (const confirmation of d.confirmations || []) {
    rows.push({
      key: `confirm-${confirmation.id ?? rows.length}`,
      kind: 'confirmation',
      title: '核对无误（未改分）',
      diff: [],
      reason: confirmation.reason || '',
      createdAt: confirmation.created_at || confirmation.reviewed_at || '',
      reviewer: confirmation.reviewer_name || confirmation.actor_name || '',
    })
  }
  return rows.sort((a, b) => String(b.createdAt || '').localeCompare(String(a.createdAt || '')))
}
