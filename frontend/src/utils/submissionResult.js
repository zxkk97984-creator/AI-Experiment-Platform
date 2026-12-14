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
