// 新接口的终态标志优先于旧判题状态：自动测试与 AI 评分可能分两次落库。
// 仅无标志的旧响应沿用各页面原有约定（详情页没有题目的 grading_mode）。
export function isSubmissionComplete(result, gradingMode) {
  if (!result) return false
  if (typeof result.processing_terminal === 'boolean') return result.processing_terminal
  if (['wrong_answer', 'runtime_error', 'time_limit_exceeded', 'system_error', 'review_required'].includes(result.status)) return true
  if (result.status === 'accepted') return gradingMode !== 'active'
  return result.status === 'graded' && (Boolean(result.grading_breakdown) || (gradingMode != null && gradingMode !== 'active'))
}

export function resultStatus(result) {
  if (!result) return ''
  if (result.processing_terminal === false) return result.status === 'queued' ? 'queued' : 'running'
  if (result.grading_status === 'system_error' || result.status === 'system_error') return 'system_error'
  if (result.processing_terminal && result.score_finalized === false) return 'review_required'
  if (result.grading_source === 'manual') return 'manual'
  return result.status
}

export function hasPublishedScore(result) {
  return result != null && result.processing_terminal !== false && result.score_finalized !== false
    && !['review_required', 'system_error'].includes(resultStatus(result))
}

// 人工定分后系统仍保留原 AI 明细用于复核；其中的“最终得分”已不是学生的最终分。
export function showGradingBreakdown(result) {
  return hasPublishedScore(result) && result.grading_source !== 'manual' && Boolean(result.grading_breakdown)
}

// A manual final source may still retain the immutable AI evidence as history.
export function hasHistoricalAIGradingBreakdown(result) {
  return Boolean(
    result && result.grading_source === 'manual' && result.grading_breakdown
    && (result.teacher_review_action || result.original_ai_score != null),
  )
}

export function gradingSourceLabel(result) {
  if (!result) return ''
  if (result.grading_source === 'manual') {
    if (result.teacher_review_action === 'confirmed') return '教师已复核，分数未变'
    if (result.teacher_review_action === 'adjusted') return '教师已调整评分'
    return '教师已人工评定'
  }
  if (result.grading_source === 'ai') return 'AI 评分完成'
  if (result.grading_source === 'auto') return '自动判题完成'
  return ''
}

export function reviewScoreText(value) {
  if (value == null || value === '') return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value)
  return String(Math.round(number * 10000) / 10000)
}

export function reviewHistoryText(entry) {
  if (!entry) return ''
  const after = reviewScoreText(entry.score_after)
  const text = entry.action === 'adjusted'
    ? `教师调整：${reviewScoreText(entry.score_before)} → ${after} 分`
    : entry.action === 'confirmed'
      ? `教师核对无误：${after} 分（未改分）`
      : `教师人工评定：${after} 分`
  // 教师调整/确认的审计理由是内部信息；只有直接人工评分说明沿用既有
  // manual_review 学生可见反馈。后端不下发审计 reason，前端再做一层兜底。
  return entry.action === 'manual' && entry.reason ? `${text}；说明：${entry.reason}` : text
}
