// Pure presentation helpers for the assignment submission detail (F05).
// Source, runtime and diagnostics come ONLY from structured fields returned by
// the judge backend; student stdout/stderr are never parsed to derive a score.
import { aggregateNormalizedGroups, normalizeTestGroup, validTestCounts } from '../../utils/testGroupNormalize.js'

const STATUS_LABELS = {
  pending: '等待中', queued: '排队中', running: '判题中', completed: '已完成',
  system_error: '系统错误', accepted: '通过', review_required: '需复核',
  graded: '已评分', succeeded: '已完成', succeeded_with_warnings: '已完成（有警告）',
  wrong_answer: '答案错误', runtime_error: '运行错误', time_limit_exceeded: '超时',
}

const DIAGNOSTIC_STAGE = {
  IMPORT_NOT_ALLOWED: '代码导入检查',
  IMPORT_NOT_INSTALLED: '环境依赖检查',
  ENVIRONMENT_DRIFT: '运行环境准备',
  ENVIRONMENT_IMAGE_MISSING: '运行环境准备',
  MISSING_GRADING_BASELINE: '评分规则核对',
  MISSING_SCORE_BASELINE: '评分规则核对',
  RUBRIC_REQUIRED: '评分规则核对',
  MANUAL_REVIEW_REQUIRED: '人工复核判断',
  DATA_VERSION_MODE_MISMATCH: '数据评分规则校验',
  SYNTAX_ERROR: '语法 / 编译检查',
}

const DIAGNOSTIC_SUGGESTION = {
  IMPORT_NOT_ALLOWED: '学生代码使用了题目不允许的导入，请结合规则人工复核分数，勿直接判为系统错误。',
  IMPORT_NOT_INSTALLED: '当前绑定环境未安装题目需要的依赖，请核对实验环境版本后再判题。',
  ENVIRONMENT_DRIFT: '环境镜像与声明的依赖不一致，请管理员核对环境版本。',
  ENVIRONMENT_IMAGE_MISSING: '绑定环境版本缺少可用镜像，请检查环境配置后再重试。',
  MISSING_GRADING_BASELINE: '评分规则基线缺失，请到题目编辑页核对正式判题规则。',
  MISSING_SCORE_BASELINE: '缺少可用的评分基线，请核对评分规则后再判题。',
  RUBRIC_REQUIRED: '该题尚未启用可用的评分规则，请先完成规则核对与启用。',
  MANUAL_REVIEW_REQUIRED: '自动判题无法确定成绩，请查看结构化依据后进行人工评分。',
  DATA_VERSION_MODE_MISMATCH: '数据评分版本与当前模式不一致，请核对评分规则版本。',
}

export function statusLabel(status) {
  return STATUS_LABELS[status] || status || '—'
}

function manualRecord(detail) {
  return detail?.manual_review || detail?.result_details?.manual_review || null
}

/**
 * Final score provenance. Explicit backend source wins; with an old response
 * that lacks it we never claim AI just because grading_status is graded.
 */
export function gradingSourceInfo(detail) {
  const d = detail || {}
  const manual = manualRecord(d)
  const rawSource = String(d.grading_source || d.score_source || d.final_score_source || '').toLowerCase()
  const status = String(d.grading_status || d.status || '').toLowerCase()
  const backendLabel = d.grading_source_label || d.grade_source_label || ''
  const completedLike = ['completed', 'graded', 'accepted', 'succeeded'].includes(status)

  if (rawSource === 'manual' || manual) {
    const reviewHeader = d.teacher_review_action === 'confirmed'
      ? '教师已复核，分数未变'
      : d.teacher_review_action === 'adjusted' ? '教师已调整评分' : '教师已评定'
    const original = d.original_ai_score != null ? `原始 AI 参考 ${d.original_ai_score} 分；` : ''
    return {
      key: 'manual', headerLabel: reviewHeader, sourceLabel: backendLabel || '教师覆盖',
      tone: 'is-green',
      description: `${original}最终分以教师人工复核结果为准，自动判题与 AI 结果仅作依据保留。`,
    }
  }
  if (rawSource === 'ai' || rawSource === 'ai_active' || rawSource === 'active' || d.ai_applied === true || d.ai_effective === true) {
    return {
      key: 'ai', headerLabel: 'AI 评分完成', sourceLabel: backendLabel || 'AI 正式评分',
      tone: 'is-green', description: '正式启用的 AI 评分已参与最终成绩；影子评分不影响正式分。',
    }
  }
  if (['auto', 'judge', 'automatic', 'legacy', 'code', 'test'].includes(rawSource)) {
    return {
      key: 'auto', headerLabel: completedLike ? '自动判题完成' : statusLabel(d.grading_status || d.status),
      sourceLabel: backendLabel || '自动判题', tone: completedLike ? 'is-green' : 'is-info',
      description: '由自动判题的结构化结果计分，未调用正式 AI，也不读取学生打印文本作为分数。',
    }
  }
  if (rawSource === 'pending') {
    const needsReview = Boolean(d.ai_needs_review || d.needs_teacher_review || status === 'review_required')
    return {
      key: 'pending', headerLabel: needsReview ? '待教师复核' : statusLabel(d.grading_status || d.status),
      sourceLabel: backendLabel || '待处理', tone: 'is-warn',
      description: '尚未产生最终成绩或被人工覆盖的结果。',
    }
  }
  if (d.ai_needs_review && completedLike) {
    return {
      key: 'pending', headerLabel: 'AI 评分待复核', sourceLabel: backendLabel || '待复核',
      tone: 'is-warn', description: 'AI 建议仍需教师复核，尚不能当作正式评分来源。',
    }
  }
  if (completedLike) {
    return {
      key: 'unknown', headerLabel: '评分完成', sourceLabel: backendLabel || '来源未记录',
      tone: 'is-info', description: '当前响应未提供可信的评分来源字段，不把它一律称为 AI 评分。',
    }
  }
  return {
    key: 'pending', headerLabel: statusLabel(d.grading_status || d.status), sourceLabel: backendLabel || '待处理',
    tone: status === 'system_error' ? 'is-danger' : 'is-info', description: '判题尚未完成或没有产生最终成绩。',
  }
}

export function runtimeInfo(detail) {
  const d = detail || {}
  const language = String(d.language || d.code_language || 'python').toLowerCase()
  const baseLanguage = language === 'python' ? 'Python' : language.toUpperCase()
  const version = d.python_version ?? d.runtime_version ?? d.environment_version ?? d.environment?.python_version ?? d.bound_environment?.python_version ?? null
  const versionText = version == null ? '' : String(version).trim()
  const explicitRuntime = String(d.runtime_label || '').trim()
  const runtimeLabel = explicitRuntime || (versionText ? `${baseLanguage} ${versionText}` : baseLanguage)
  const environmentName = String(d.environment_name || d.environment?.name || d.bound_environment?.name || '').trim()
  const versionNumber = d.environment_version_number ?? d.environment?.version_number ?? d.bound_environment?.version_number ?? null
  const environmentLabel = [environmentName, versionNumber != null ? `v${versionNumber}` : ''].filter(Boolean).join(' ') || '未记录'
  return {
    language, baseLanguage, version: versionText, runtimeLabel, environmentLabel,
    hasVersion: Boolean(versionText || explicitRuntime), environmentName, versionNumber,
  }
}

function summaryNumbers(d) {
  const snapshot = validTestCounts(d.tests_passed, d.tests_total)
  if (snapshot) return snapshot
  const { passed, total } = aggregateNormalizedGroups(d.result_details?.groups ?? d.groups)
  return { passed, total }
}

export function resultSummary(detail) {
  const d = detail || {}
  const details = d.result_details || {}
  const diagnostic = details.diagnostic && typeof details.diagnostic === 'object' ? details.diagnostic : d.diagnostic && typeof d.diagnostic === 'object' ? d.diagnostic : null
  const status = String(d.status || '').toLowerCase()
  const gradingStatus = String(d.grading_status || '').toLowerCase()
  const systemErrors = [
    ...(Array.isArray(details.system_errors) ? details.system_errors : []),
    ...(Array.isArray(details.platform_errors) ? details.platform_errors : []),
  ].filter(Boolean)
  const diagnosticCode = diagnostic?.code || ''
  let failureStage = d.failure_stage || details.failure_stage || details.failed_stage || ''
  if (!failureStage && diagnosticCode) failureStage = DIAGNOSTIC_STAGE[diagnosticCode] || '结构化诊断'
  if (!failureStage && systemErrors.length) failureStage = '判题编排/系统执行'
  if (!failureStage) {
    if (status === 'runtime_error') failureStage = '代码运行阶段'
    else if (status === 'time_limit_exceeded') failureStage = '运行时限'
    else if (status === 'wrong_answer') failureStage = '测试用例判定'
    else if (status === 'system_error' || gradingStatus === 'system_error') failureStage = '判题系统执行'
    else if (['pending', 'queued', 'running'].includes(status) || ['pending', 'queued', 'running'].includes(gradingStatus)) failureStage = '判题尚未完成'
  }
  const suggestions = []
  const addSuggestion = (text) => { if (text && !suggestions.includes(text)) suggestions.push(text) }
  const explicit = d.suggestions || details.suggestions || details.advice || d.advice
  if (Array.isArray(explicit)) explicit.forEach((item) => addSuggestion(String(item)))
  else if (typeof explicit === 'string' && explicit.trim()) addSuggestion(explicit.trim())
  if (diagnosticCode) addSuggestion(DIAGNOSTIC_SUGGESTION[diagnosticCode])
  else if (diagnostic?.message) addSuggestion(String(diagnostic.message))
  if (!explicit && status === 'runtime_error') addSuggestion('查看标准错误（stderr）与结构化结果，定位运行时异常后决定是否人工评分。')
  if (!explicit && status === 'time_limit_exceeded') addSuggestion('检查算法复杂度或是否存在死循环，再决定是否人工评分。')
  if (!explicit && status === 'wrong_answer') addSuggestion('对照未通过的测试分组检查边界条件；需要改分时填写改分原因。')
  if (!explicit && status === 'system_error') addSuggestion('判题服务执行异常，请结合系统错误稍后重试或人工复核。')
  if (!explicit && ['pending', 'queued', 'running'].includes(status)) addSuggestion('判题尚未完成，请稍后刷新页面查看结构化结果。')
  if (!suggestions.length && ['completed', 'graded', 'accepted', 'succeeded'].includes(status)) addSuggestion('自动判题已完成；如需调整最终分，请填写改分原因并保存人工评分。')
  const elapsed = d.execution_time_ms ?? details.execution_time_ms ?? d.elapsed_ms ?? null
  const rawGroups = Array.isArray(details.groups) ? details.groups : Array.isArray(d.groups) ? d.groups : []
  const groups = rawGroups.map((group) => {
    const ng = normalizeTestGroup(group)
    return {
      ...group,
      score: ng.score,
      max_score: ng.maxScore,
      counts: ng.hasCounts
        ? { passed: ng.passed, failed: ng.failed, errors: ng.errors, skipped: ng.skipped }
        : null,
    }
  })
  return {
    ...summaryNumbers(d),
    elapsedMs: elapsed == null ? null : Number(elapsed),
    failureStage: failureStage || '',
    suggestions,
    diagnostic,
    systemErrors,
    groups,
    statusLabel: statusLabel(d.grading_status || d.status),
    judgeStatusLabel: statusLabel(d.status),
  }
}

export function protocolLog(detail) {
  const d = detail || {}
  const direct = d.protocol_logs ?? d.protocol_log ?? d.protocol ?? d.judge_logs ?? d.judge_log ?? null
  const value = direct ?? d.result_details ?? null
  if (value == null || value === '') return { has: false, text: '' }
  if (typeof value === 'string') return { has: Boolean(value.trim()), text: value }
  try {
    return { has: true, text: JSON.stringify(value, null, 2) }
  } catch {
    return { has: true, text: String(value) }
  }
}

export function manualHistory(detail) {
  const d = detail || {}
  // Current responses identify the grading source: an empty projection then
  // means no effective history. Older unversioned responses may also carry
  // an empty default array, so keep their legacy snapshot fallback.
  if (Array.isArray(d.review_history) && (d.review_history.length || d.grading_source != null)) {
    return d.review_history.map((item, index) => ({
      key: item.id ?? item.revision ?? index,
      score: item.score_after ?? null,
      reason: item.reason || '',
      reviewer: [item.label || '教师复核', item.reviewer_name || item.actor_name || item.reviewed_by_name].filter(Boolean).join(' · '),
      createdAt: item.at || '',
    }))
  }
  const candidates = [
    d.result_details?.manual_review_history,
    d.manual_history,
    d.grade_history,
    d.result_history,
    d.result_details?.manual_history,
  ]
  const list = candidates.find((arr) => Array.isArray(arr) && arr.length > 0) || []
  if (list.length) {
    return list.map((item, index) => ({
      key: item.id ?? item.revision ?? index,
      score: item.score_after ?? item.score ?? item.new_score ?? null,
      reason: item.reason || item.comment || '',
      reviewer: item.reviewer_name || item.actor_name || item.reviewed_by_name || '教师',
      createdAt: item.at || item.created_at || item.reviewed_at || '',
    }))
  }
  const manual = manualRecord(d)
  if (manual && typeof manual === 'object' && (manual.score_after != null || manual.score != null || manual.reason)) {
    return [{
      key: 'current-manual',
      score: manual.score_after ?? manual.score ?? d.score ?? null,
      reason: manual.reason || '',
      reviewer: manual.reviewer_name || manual.actor_name || manual.reviewed_by_name || '教师',
      createdAt: manual.at || manual.created_at || manual.reviewed_at || d.manual_reviewed_at || '',
    }]
  }
  return []
}
