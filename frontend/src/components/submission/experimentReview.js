// Pure helpers for the ordinary experiment grading workbench (F03/F04).
// No rounding of historical scores, 0 is a real score, and every request carries
// the opening review_revision + an idempotent operation_id when available.
import client from '../../api/client.js'
import { experimentsAPI } from '../../api/experiments.js'

export const REVIEW_DRAFT_VERSION = 1
const REVIEW_DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000

export function newOperationId() {
  const cryptoObj = globalThis.crypto
  if (cryptoObj?.randomUUID) {
    try { return cryptoObj.randomUUID() } catch { /* fall through */ }
  }
  const rand = () => Math.floor((1 + Math.random()) * 0x10000).toString(16).slice(1)
  return `${rand()}${rand()}-${rand()}-4${rand().slice(1)}-a${rand().slice(1)}-${rand()}${rand()}${rand()}`
}

export function parseApiError(error) {
  const response = error?.response
  const status = response?.status ?? error?.status ?? null
  const data = response?.data ?? error?.data ?? null
  let detail = data?.detail ?? error?.detail ?? null
  // Some legacy layers serialise the error payload as JSON text.
  if (typeof detail === 'string') {
    const text = detail.trim()
    if ((text.startsWith('{') && text.endsWith('}')) || (text.startsWith('[') && text.endsWith(']'))) {
      try { detail = JSON.parse(text) } catch { /* keep the string */ }
    }
  }
  const asObject = detail && typeof detail === 'object' && !Array.isArray(detail) ? detail : {}
  const fields = asObject.fields || asObject.context || data?.fields || data?.details?.fields || data?.details || error?.details || {}
  const code = asObject.code || data?.code || data?.error_code || (typeof error?.code === 'string' && !error.code.startsWith('ERR_') ? error.code : null)
  const message = (typeof detail === 'string' ? detail : null) || asObject.message || data?.message || error?.message || ''
  return { status, code: code || '', message, fields: fields && typeof fields === 'object' ? fields : {}, detail: asObject, data }
}

export function parseReviewConflict(error) {
  const parsed = parseApiError(error)
  const { fields, detail, data } = parsed
  const current = fields.current && typeof fields.current === 'object'
    ? fields.current
    : detail.current && typeof detail.current === 'object'
      ? detail.current
      : data?.current && typeof data.current === 'object' ? data.current : null
  const currentRevision = Number.isInteger(fields.current_revision)
    ? fields.current_revision
    : Number.isInteger(current?.review_revision) ? current.review_revision : null
  const permissionLost = fields.current_visible === false || fields.permission_lost === true ||
    fields.can_view_current === false || fields.reason === 'FORBIDDEN' || parsed.code === 'FORBIDDEN'
  return { ...parsed, current, currentRevision, permissionLost }
}

export function reviewSnapshot(submission) {
  const s = submission || {}
  return {
    id: s.id,
    score: s.score ?? null,
    feedback: s.feedback ?? '',
    reviewerName: s.reviewed_by_name || s.reviewed_by || s.reviewer_name || '',
    reviewedAt: s.reviewed_at || '',
    revision: Number.isInteger(s.review_revision) ? s.review_revision : null,
    studentName: s.student_name || s.student_username || '',
    entryName: s.entry_name || '',
    attemptNumber: s.attempt_number ?? s.attempt_no ?? null,
  }
}

export function displayExactScore(value) {
  if (value == null || value === '') return '未评分'
  return String(value)
}

export function isHalfStep(value) {
  if (!Number.isFinite(value)) return false
  return Math.abs(value * 2 - Math.round(value * 2)) < 1e-9
}

export function validateScoreInput(raw, original) {
  const text = String(raw ?? '').trim()
  const originalNumber = original == null || original === '' ? null : Number(original)
  const hasOriginal = originalNumber != null && Number.isFinite(originalNumber)
  if (text === '') {
    if (!hasOriginal) return { ok: true, value: null, changed: false, empty: true, error: '' }
    return {
      ok: false, value: null, changed: false, empty: true, error:
        '分数不能留空。如需改动请填写 0–100 之间的分数；只改评语时请保留原分数，不会重算或取整。',
    }
  }
  const value = Number(text)
  if (!Number.isFinite(value)) return { ok: false, value: null, changed: false, error: '请填写 0–100 之间的有效分数。' }
  if (value < 0 || value > 100) return { ok: false, value, changed: value !== originalNumber, error: '评分必须在 0–100 之间。' }
  if (hasOriginal && value === originalNumber) return { ok: true, value, changed: false, error: '' }
  if (!isHalfStep(value)) {
    const lower = Math.floor(value * 2) / 2
    const upper = Math.ceil(value * 2) / 2
    return {
      ok: false, value, changed: true,
      error: `新评分须按 0.5 分步长填写，相邻可选值为 ${lower} / ${upper}。系统不会自动取整。`,
    }
  }
  return { ok: true, value, changed: true, error: '' }
}

export function buildExperimentDraftKey({ teacherId, submissionId, source }) {
  return `dai.teacher.experimentReviewDraft.v1:${teacherId ?? 'anon'}:${submissionId}:${source || 'unified'}`
}

function canStore() {
  try { return typeof localStorage !== 'undefined' && localStorage.getItem != null } catch { return false }
}

export function readExperimentDraft({ key, teacherId, submissionId, source }) {
  if (!canStore() || !key) return null
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return null
    const draft = JSON.parse(raw)
    if (draft?.version !== REVIEW_DRAFT_VERSION || !draft.savedAt) return null
    const age = Date.now() - new Date(draft.savedAt).getTime()
    if (!Number.isFinite(age) || age < 0 || age > REVIEW_DRAFT_TTL_MS) {
      localStorage.removeItem(key)
      return null
    }
    if (draft.teacherId != null && String(draft.teacherId) !== String(teacherId ?? 'anon')) return null
    if (draft.submissionId != null && String(draft.submissionId) !== String(submissionId)) return null
    if (draft.source != null && String(draft.source) !== String(source || 'unified')) return null
    return draft
  } catch {
    return null
  }
}

export function writeExperimentDraft(key, value) {
  if (!canStore() || !key) return false
  try {
    localStorage.setItem(key, JSON.stringify(value))
    return true
  } catch {
    return false
  }
}

export function removeExperimentDraft(key) {
  if (!canStore() || !key) return
  try { localStorage.removeItem(key) } catch { /* storage optional */ }
}

export const REVIEW_HISTORY_ACTION_LABELS = {
  first_score: '首次给分',
  score_changed: '改分',
  feedback_only: '仅改评语',
}

export function normalizeReviewHistory(payload) {
  const list = Array.isArray(payload) ? payload : Array.isArray(payload?.items) ? payload.items : []
  return list.map((item) => ({
    id: item.id,
    revision: item.revision ?? item.review_revision ?? null,
    action: item.action || item.kind || '',
    actionLabel: REVIEW_HISTORY_ACTION_LABELS[item.action || item.kind] || '评分记录',
    scoreBefore: item.score_before ?? null,
    scoreAfter: item.score_after ?? null,
    feedbackBefore: item.feedback_before ?? '',
    feedbackAfter: item.feedback_after ?? '',
    reason: item.reason || '',
    actorName: item.actor_name || item.reviewed_by_name || item.actor_role || '教师',
    createdAt: item.created_at || item.reviewed_at || '',
  }))
}

// The API file is owned by another workstream; use its method once added,
// otherwise call the documented endpoint through the existing axios client.
export function fetchExperimentReviewHistory(submissionId) {
  if (typeof experimentsAPI.getReviewHistory === 'function') {
    return experimentsAPI.getReviewHistory(submissionId)
  }
  return client.get(`/experiments/submissions/${submissionId}/review-history`)
}
