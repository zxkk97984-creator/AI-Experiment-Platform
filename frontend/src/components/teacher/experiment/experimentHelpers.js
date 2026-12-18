import { DEFAULT_TEACHING_TIMEZONE, dateKeyInZone, parseStoredTime, zonedParts } from '../../../utils/teacherTime.js'
import { defaultConfig, rubricErrors } from '../../labs/labHelpers.js'
import { normalizeProgression, previewStudentStages, stageStateLabel, validateProgression } from '../../labs/labProgressionHelpers.js'

const pad = (value) => String(value).padStart(2, '0')

/** Real content update time: "今天 20:46" / "12 月 14 日 15:10". Never derives from browsing. */
export function formatRecentUpdate(value, now = new Date(), timeZone = DEFAULT_TEACHING_TIMEZONE) {
  if (!value) return '—'
  const date = typeof value === 'string' ? parseStoredTime(value) : value
  if (!(date instanceof Date) || Number.isNaN(date.getTime())) return '—'
  const parts = zonedParts(date, timeZone)
  const nowDate = now instanceof Date ? now : new Date(now)
  const nowParts = zonedParts(nowDate, timeZone)
  if (!parts || !nowParts) return '—'
  const clock = `${pad(parts.hour)}:${pad(parts.minute)}`
  const dayKey = dateKeyInZone(date, timeZone)
  if (dayKey === dateKeyInZone(nowDate, timeZone)) return `今天 ${clock}`
  if (dayKey === dateKeyInZone(new Date(nowDate.getTime() - 86400000), timeZone)) return `昨天 ${clock}`
  if (parts.year === nowParts.year) return `${parts.month} 月 ${parts.day} 日 ${clock}`
  return `${parts.year} 年 ${parts.month} 月 ${parts.day} 日 ${clock}`
}

export function formatClock(value, timeZone = DEFAULT_TEACHING_TIMEZONE) {
  if (!value) return ''
  const date = value instanceof Date ? value : parseStoredTime(value)
  if (!date || Number.isNaN(date.getTime())) return ''
  const parts = zonedParts(date, timeZone)
  return parts ? `${pad(parts.hour)}:${pad(parts.minute)}` : ''
}

export function formatFullClock(value, timeZone = DEFAULT_TEACHING_TIMEZONE) {
  if (!value) return '—'
  const date = value instanceof Date ? value : parseStoredTime(value)
  if (!date || Number.isNaN(date.getTime())) return '—'
  const parts = zonedParts(date, timeZone)
  if (!parts) return '—'
  return `${parts.year}-${pad(parts.month)}-${pad(parts.day)} ${pad(parts.hour)}:${pad(parts.minute)}`
}

export function moduleStatusOf(module) {
  const status = String(module?.status || 'draft').toLowerCase()
  return status === 'archived' ? 'offline' : status
}

export function moduleStatusLabel(status) {
  return ({ draft: '草稿', published: '已发布', offline: '已下架' })[status] || '草稿'
}

/** Latest real content update from the read model, with legacy-field fallbacks only. */
export function moduleUpdatedAt(module) {
  return module?.last_content_updated_at || module?.updated_at || module?.latest_version_published_at || ''
}

/** Content version badge: uses real draft_revision / current_version.version_number when available. */
export function moduleVersionInfo(module, template = null) {
  const status = moduleStatusOf(module)
  const draftRevision = template?.draft_revision ?? module?.draft_revision ?? module?.current_draft_revision ?? null
  const versionNumber = template?.current_version?.version_number ?? template?.current_version_number ?? module?.current_version?.version_number ?? module?.current_version_number ?? module?.version_number ?? null
  if (!module?.template_id && !template) return { text: '未初始化模板', tone: 'muted' }
  if (status === 'published') {
    return { text: versionNumber != null ? `已发布 v${versionNumber}` : '已发布', tone: 'published' }
  }
  if (status === 'offline') {
    return { text: draftRevision != null ? `已下架 · 草稿 r${draftRevision}` : '已下架', tone: 'offline' }
  }
  return { text: draftRevision != null ? `草稿 r${draftRevision}` : '草稿', tone: 'draft' }
}

/** Evaluation mode read from the real assessment read model. */
export function evaluationInfo(assessmentData) {
  if (!assessmentData || typeof assessmentData !== 'object') {
    return { text: '—', tone: 'unknown', publishedId: null, publishedVersion: null }
  }
  const published = assessmentData.published
  const draft = assessmentData.draft
  if (published) {
    return {
      text: published.version != null ? `自动评测 v${published.version}` : '自动评测',
      tone: 'auto',
      publishedId: published.id ?? null,
      publishedVersion: published.version ?? null,
    }
  }
  if (draft && (draft.version != null || draft.config?.criteria?.length)) {
    return { text: '自动评测草稿', tone: 'auto-draft', publishedId: null, publishedVersion: null }
  }
  return { text: '人工评分', tone: 'manual', publishedId: null, publishedVersion: null }
}

/** Class arrangement + version sync state from module detail offerings + published assessment. */
export function placementInfo(detail, assessmentData) {
  const offerings = detail && Array.isArray(detail.offerings) ? detail.offerings : null
  if (!offerings) return { text: '—', hint: '', detailText: '', tone: 'unknown', count: 0 }
  const ids = [...new Set(offerings.map((item) => item.offering_id ?? item.id).filter((id) => id != null))]
  if (!ids.length) return { text: '未安排', hint: '', detailText: '尚未安排到教学班', tone: 'none', count: 0 }
  const detailText = offerings
    .map((item) => [item.course_title, item.class_name || item.offering_name, item.term_name].filter(Boolean).join(' · '))
    .filter(Boolean)
    .slice(0, 4)
    .join('；')
  const published = assessmentData?.published
  let hint
  let tone = 'neutral'
  if (published) {
    const active = offerings.filter((item) => item.assessment_id != null && item.assessment_id === published.id).length
    const other = offerings.filter((item) => item.assessment_id != null && item.assessment_id !== published.id).length
    if (active >= ids.length) { hint = '评测已生效'; tone = 'ok' } else if (other > 0) { hint = '班级版本待同步'; tone = 'warn' } else { hint = '班级未启用自动评测'; tone = 'neutral' }
  } else {
    hint = '班级未启用自动评测'
  }
  return { text: `${ids.length} 个班`, hint, detailText, tone, count: ids.length }
}

export function cellDisplayTitle(cell, index = 0) {
  const source = String(cell?.source || '')
  if (cell?.type === 'markdown') {
    if (cell?.student_editable === true) return '实验报告'
    const heading = source.split(/\r?\n/).map((line) => line.trim()).find((line) => line && !/^```/.test(line))
    if (heading) return heading.replace(/^#{1,6}\s*/, '').slice(0, 60) || '任务说明'
    return index === 0 ? '任务说明' : '讲解'
  }
  const comment = source.split(/\r?\n/).map((line) => line.trim()).find((line) => /^#\s+/.test(line) && !/^#!/.test(line))
  if (comment) return comment.replace(/^#\s+/, '').slice(0, 60)
  const first = source.split(/\r?\n/).map((line) => line.trim()).find(Boolean)
  if (first && first.length <= 28 && /^[a-zA-Z_][\w\s]*=/.test(first)) return first.replace(/=$/, '').replace(/=.*/, '').trim() || `代码格 ${index + 1}`
  return `代码格 ${index + 1}`
}

export function cellIndexLabel(id, cells = []) {
  const index = cells.findIndex((cell) => cell.id === id)
  return index < 0 ? '' : `第 ${index + 1} 格`
}

export function normalizeConfig(raw, environmentId = null) {
  const base = defaultConfig()
  const source = raw && typeof raw === 'object' ? raw : {}
  const merged = { ...base, ...source }
  merged.resources = { ...base.resources, ...(source.resources || {}) }
  merged.evaluation_resources = { ...base.evaluation_resources, ...(source.evaluation_resources || {}) }
  merged.criteria = Array.isArray(source.criteria)
    ? source.criteria.map((criterion) => ({
        ...criterion,
        levels: Array.isArray(criterion.levels) ? criterion.levels.map((level) => ({ ...level })) : [],
      }))
    : base.criteria.map((criterion) => ({ ...criterion, levels: criterion.levels.map((level) => ({ ...level })) }))
  merged.cell_checks = Array.isArray(source.cell_checks) ? source.cell_checks.map((rule) => ({ ...rule })) : []
  merged.reference_cells = Array.isArray(source.reference_cells) ? source.reference_cells.map((cell) => ({ ...cell })) : []
  if (!merged.environment_version_id && environmentId) merged.environment_version_id = environmentId
  if (merged.progression) merged.progression = normalizeProgression(merged.progression)
  return merged
}

/** JSON signature that ignores object key ordering (MySQL JSON may reorder keys). */
export function configSignature(value) {
  return JSON.stringify(value, (_, item) => {
    if (!item || typeof item !== 'object' || Array.isArray(item)) return item
    return Object.fromEntries(Object.keys(item).sort().map((key) => [key, item[key]]))
  })
}

const fmtScore = (value) => {
  const number = Number(value)
  if (!Number.isFinite(number)) return '0'
  return String(Math.round(number * 100) / 100)
}

/**
 * Real-time rubric validation with item indexes so the UI can locate and focus the
 * offending item while preserving every teacher input.
 */
export function validateRubric(config) {
  const errors = []
  const criteria = Array.isArray(config?.criteria) ? config.criteria : []
  const add = (index, field, message) => errors.push({ index, field, message })
  const total = criteria.reduce((sum, item) => sum + (Number(item?.max_score) || 0), 0)
  if (!criteria.length) add(-1, 'criteria', '请至少设置一项评分标准')
  if (Math.abs(total - 100) > 0.000001) {
    add(-1, 'total', `评分项满分合计必须为 100 分（当前 ${fmtScore(total)} 分，${total < 100 ? `还差 ${fmtScore(100 - total)} 分` : `超出 ${fmtScore(total - 100)} 分`}）`)
  }
  const ids = new Map()
  criteria.forEach((criterion, index) => {
    const label = criterion?.name?.trim() ? `「${criterion.name.trim()}」` : `第 ${index + 1} 项`
    const id = String(criterion?.id || '')
    if (!id) add(index, 'id', `${label}缺少稳定 ID`)
    else if (!/^[a-zA-Z0-9_-]{1,40}$/.test(id)) add(index, 'id', `${label}的 ID 只能包含字母、数字、下划线和连字符，且不超过 40 个字符`)
    else if (ids.has(id)) add(index, 'id', `${label}的 ID 与第 ${ids.get(id) + 1} 项重复`)
    else ids.set(id, index)
    if (!criterion?.name?.trim()) add(index, 'name', `第 ${index + 1} 项：请填写评分项名称`)
    if (!criterion?.description?.trim()) add(index, 'description', `${label}：请填写具体要求`)
    const max = Number(criterion?.max_score)
    if (!Number.isFinite(max) || max <= 0 || max > 100) add(index, 'max_score', `${label}：满分须大于 0 且不超过 100`)
    if (criterion?.source === 'ai') {
      const levels = Array.isArray(criterion.levels) ? criterion.levels : []
      if (levels.length < 2 || levels.length > 10) add(index, 'levels', `${label}的等级须为 2–10 个`)
      const levelIds = new Set()
      levels.forEach((level, li) => {
        if (!level?.description?.trim()) add(index, `levels.${li}.description`, `${label}的等级 ${li + 1}：请填写判据`)
        const points = Number(level?.points)
        if (!Number.isFinite(points) || points < 0 || points > max) add(index, `levels.${li}.points`, `${label}的等级 ${li + 1}：得分须在 0 到满分之间`)
        if (level?.id) {
          if (!/^[a-zA-Z0-9_-]{1,40}$/.test(level.id)) add(index, `levels.${li}.id`, `${label}的等级 ID 格式无效`)
          if (levelIds.has(level.id)) add(index, `levels.${li}.id`, `${label}的等级 ID 不可重复`)
          levelIds.add(level.id)
        }
      })
      if (levels.length) {
        const points = levels.map((level) => Number(level?.points)).filter(Number.isFinite)
        if (points.length && Math.min(...points) !== 0) add(index, 'levels', `${label}的等级须包含零分`)
        if (points.length && max > 0 && Math.max(...points) !== max) add(index, 'levels', `${label}的等级须包含满分 ${fmtScore(max)} 分`)
      }
    }
    if (criterion?.source === 'check' && !String(config?.check_script || '').trim()) {
      add(-1, 'check_script', '代码检查项需要提供检查脚本（在“确认与试跑”中填写检查脚本）')
    }
  })
  const metrics = criteria.filter((criterion) => criterion?.source === 'metric')
  if (config?.task_type !== 'notebook' && metrics.length !== 1) add(-1, 'metric', '模型实验必须有且仅有一个客观指标评分项')
  if (config?.task_type === 'notebook' && metrics.length) add(-1, 'metric', '普通 Notebook 请使用代码检查或 AI 评分项')
  if (criteria.some((criterion) => criterion?.source === 'efficiency')) {
    const full = Number(config?.efficiency_full_seconds)
    const zero = Number(config?.efficiency_zero_seconds)
    if (!(zero > full && full > 0)) add(-1, 'efficiency', '效率零分耗时须大于正数满分耗时')
  }
  const cellIds = (criteria.filter((criterion) => criterion?.source === 'cell').map((criterion) => criterion.id)).sort()
  const checkIds = (config?.cell_checks || []).map((rule) => rule.id).sort()
  if (JSON.stringify(cellIds) !== JSON.stringify(checkIds)) add(-1, 'cell_checks', '单元格评分项须与单元格检查规则逐一对应')
  for (const [index, rule] of (config?.cell_checks || []).entries()) {
    const cell = (config?.__cells || []).find((item) => item.id === rule.cell_id)
    if (!rule.cell_id) add(-1, 'cell_checks', `第 ${index + 1} 条单元格检查：请选择代码单元格`)
    else if (config?.__cells && (!cell || cell.type !== 'code' || cell.source_hidden)) add(-1, 'cell_checks', `第 ${index + 1} 条单元格检查只能绑定可见代码格`)
  }
  // Keep the legacy helper authoritative for any newer rule it learns.
  for (const message of rubricErrors({ ...config, criteria })) {
    if (!errors.some((error) => error.message === message)) add(-1, 'criteria', message)
  }
  const seen = new Set()
  const unique = errors.filter((error) => {
    const key = `${error.index}|${error.field}|${error.message}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
  return { total, difference: Math.round((total - 100) * 100) / 100, errors: unique, valid: unique.length === 0 }
}

const RESOURCE_RULES = [
  ['cpus', 'CPU 核数', { min: 0, exclusiveMin: true, max: 64, integer: false }],
  ['memory_mb', '内存', { min: 256, max: 262144, integer: true, unit: 'MiB' }],
  ['timeout_seconds', '时间上限', { min: 10, max: 86400, integer: true, unit: '秒' }],
  ['disk_mb', '空间', { min: 64, max: 102400, integer: true, unit: 'MiB' }],
]

/** Immediate advanced-resource validation, including the server environment memory floor. */
export function validateResources(config, { mode = 'auto', environments = null, envLoadError = false } = {}) {
  const errors = []
  const add = (scope, field, message) => errors.push({ scope, field, message })
  const envId = config?.environment_version_id
  const list = Array.isArray(environments) ? environments : null
  const selectedEnv = list && envId != null ? list.find((env) => Number(env.environment_version_id) === Number(envId)) : null
  if (envLoadError) add('environment', 'environment_version_id', '运行环境列表加载失败，请重试后再选择')
  else if (list && !list.length) {
    if (mode === 'auto') add('environment', 'environment_version_id', '当前没有可用的运行环境档位，请联系管理员发布环境')
  } else if (config && !envId && mode === 'auto') {
    add('environment', 'environment_version_id', '请选择运行环境')
  } else if (envId != null && list) {
    if (!selectedEnv) add('environment', 'environment_version_id', '所选运行环境已缺失或未发布，请重新选择')
    else if (selectedEnv.historical && selectedEnv.missing) add('environment', 'environment_version_id', '所选历史环境无法读取，请重新选择运行环境')
    else if (selectedEnv.availability && selectedEnv.availability !== 'available') add('environment', 'environment_version_id', `所选环境「${selectedEnv.display_name} v${selectedEnv.version_number}」不可用（${selectedEnv.availability === 'not_installed' ? '尚未安装' : selectedEnv.availability}）`)
    else if (selectedEnv.installed === false) add('environment', 'environment_version_id', `所选环境「${selectedEnv.display_name} v${selectedEnv.version_number}」不可用（尚未安装）`)
  }
  if (config?.gpu_environment_version_id != null && list) {
    const gpu = list.find((env) => Number(env.environment_version_id) === Number(config.gpu_environment_version_id))
    if (!gpu) add('environment', 'gpu_environment_version_id', '所选 GPU 环境已缺失或未发布，请重新选择或停用')
    else if ((gpu.availability && gpu.availability !== 'available') || gpu.installed === false) add('environment', 'gpu_environment_version_id', `所选 GPU 环境「${gpu.display_name} v${gpu.version_number}」不可用（尚未安装）`)
  }
  const minimumMemory = selectedEnv && Number.isFinite(Number(selectedEnv.minimum_memory_mb)) ? Number(selectedEnv.minimum_memory_mb) : null
  for (const [scope, label] of [['resources', '训练'], ['evaluation_resources', '评测']]) {
    const resources = config?.[scope]
    if (!resources || typeof resources !== 'object') { add(scope, scope, `${label}资源设置缺失`); continue }
    for (const [field, name, rule] of RESOURCE_RULES) {
      const raw = resources[field]
      const number = Number(raw)
      const prefix = `${label}${name}`
      if (raw === '' || raw == null || !Number.isFinite(number)) { add(scope, field, `${prefix}须填写有效数字`); continue }
      if (rule.integer && !Number.isInteger(number)) { add(scope, field, `${prefix}须为整数`); continue }
      if ((rule.exclusiveMin && number <= rule.min) || (!rule.exclusiveMin && number < rule.min) || number > rule.max) {
        add(scope, field, `${prefix}须在 ${rule.exclusiveMin ? `大于 ${rule.min}` : rule.min}–${rule.max}${rule.unit ? ` ${rule.unit}` : ''} 之间`)
        continue
      }
      if (field === 'memory_mb' && minimumMemory != null && number < minimumMemory) {
        add(scope, field, `${prefix} ${number} MiB 低于所选环境的最低要求 ${minimumMemory} MiB`)
      }
    }
  }
  return errors
}

function dependenciesOf(stage) {
  const raw = stage?.depends_on ?? stage?.prerequisite_stage_ids ?? stage?.prerequisites
  if (raw == null) return []
  const list = Array.isArray(raw) ? raw : (typeof raw === 'string' ? raw.split(/[,，\s]+/) : [])
  return [...new Set(list.map((value) => String(value || '').trim()).filter(Boolean))]
}

/** Dependency / reference / cycle diagnostics. Dangerous problems are surfaced before publish. */
export function analyzeStages(progression, _cells = []) {
  const extras = []
  const stages = Array.isArray(progression?.stages) ? progression.stages : []
  if (!stages.length) return extras
  const byId = new Map(stages.map((stage, index) => [stage.id || `__idx_${index}`, { stage, index }]))
  const edges = new Map()
  for (const [index, stage] of stages.entries()) {
    const label = stage.title?.trim() || `第 ${index + 1} 关`
    const deps = dependenciesOf(stage)
    if (!deps.length) continue
    const key = stage.id || `__idx_${index}`
    edges.set(key, [])
    for (const dep of deps) {
      if (dep === key) extras.push({ level: 'error', code: 'STAGE_DEPENDENCY_CYCLE', message: `关卡「${label}」依赖自身，形成循环引用`, stage_id: stage.id || null })
      else if (!byId.has(dep)) extras.push({ level: 'error', code: 'STAGE_DEPENDENCY_MISSING', message: `关卡「${label}」依赖的关卡 ${dep} 不存在`, stage_id: stage.id || null })
      else edges.get(key).push(dep)
    }
  }
  const state = new Map()
  const stack = []
  const reported = new Set()
  function visit(key) {
    if (state.get(key) === 2) return
    if (state.get(key) === 1) {
      const start = stack.indexOf(key)
      const cycle = [...stack.slice(start), key]
      const signature = [...new Set(cycle)].sort().join('|')
      if (!reported.has(signature)) {
        reported.add(signature)
        const names = cycle.map((id) => byId.get(id)?.stage?.title?.trim() || `第 ${(byId.get(id)?.index ?? 0) + 1} 关`)
        extras.push({ level: 'error', code: 'STAGE_DEPENDENCY_CYCLE', message: `关卡依赖存在循环引用：${names.join(' → ')}` })
      }
      return
    }
    state.set(key, 1)
    stack.push(key)
    for (const next of edges.get(key) || []) if (edges.has(next)) visit(next)
    stack.pop()
    state.set(key, 2)
  }
  for (const key of edges.keys()) visit(key)
  return extras
}

export function stageIssues(progression, cells = []) {
  if (!progression) return []
  const base = validateProgression(progression, cells)
  const extras = analyzeStages(progression, cells)
  const seen = new Set()
  return [...base, ...extras].filter((issue) => {
    const key = `${issue.level}|${issue.code}|${issue.message}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function stageIssueGroups(progression, cells = []) {
  const issues = stageIssues(progression, cells)
  const has = (code) => issues.some((issue) => issue.code === code || issue.code.startsWith(code))
  return {
    issues,
    errors: issues.filter((issue) => issue.level === 'error'),
    warnings: issues.filter((issue) => issue.level === 'warning'),
    missing: issues.filter((issue) => /MISSING|EMPTY|NO_STAGES|NO_CODE|OUTSIDE|UNMAPPED/.test(issue.code)).map((issue) => issue.message),
    duplicated: issues.filter((issue) => /DUPLICAT/.test(issue.code)).map((issue) => issue.message),
    cycles: issues.filter((issue) => /CYCLE/.test(issue.code)).map((issue) => issue.message),
    hasCycles: has('STAGE_DEPENDENCY_CYCLE'),
  }
}

export function stageRows(progression, cells = []) {
  const stages = progression?.stages || []
  const ordered = [...cells].sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
  const position = new Map(ordered.map((cell, index) => [cell.id, index + 1]))
  const referenceMap = new Map((progression?.reference?.cell_map || []).map((entry) => [entry.stage_id, entry.reference_cell_ids || []]))
  return stages.map((stage, index) => {
    const explicit = dependenciesOf(stage)
    const previous = index > 0 ? stages[index - 1] : null
    const dependencyText = explicit.length
      ? `依赖 ${explicit.map((id) => stages.find((item) => item.id === id)?.title?.trim() || id).join('、')}`
      : (previous ? `依赖第 ${index} 关「${previous.title?.trim() || `第 ${index} 关`}」` : '起始关卡')
    const mappedCells = (stage.cell_ids || []).map((id) => (position.has(id) ? `第 ${position.get(id)} 格` : `已失效 ${id}`))
    const mapped = referenceMap.get(stage.id) || []
    const checks = (progression?.checks || []).filter((check) => check.stage_id === stage.id)
    return {
      id: stage.id,
      index,
      number: String(index + 1).padStart(2, '0'),
      title: stage.title?.trim() || `第 ${index + 1} 关`,
      required: stage.required !== false,
      cellText: mappedCells.length ? mappedCells.join('、') : '未圈选单元格',
      dependencyText,
      referenceText: mapped.length ? `已配对 ${mapped.length} 格` : '未配对',
      referenceMapped: mapped.length > 0,
      checkText: checks.length ? `${checks.length} 项程序检查` : '未设置检查',
    }
  })
}

export function studentStagePreview(progression, passedCount = 0) {
  const stages = progression?.stages || []
  const passedStageIds = stages.slice(0, Math.max(0, Math.min(stages.length, passedCount))).map((stage) => stage.id)
  return previewStudentStages(stages, { passedStageIds }).map((stage, index) => ({
    id: stage.id,
    index,
    title: stage.title?.trim() || `第 ${index + 1} 关`,
    state: stage.state,
    label: stageStateLabel(stage.state),
  }))
}

/** Whether a template-save is required before assessment save/run. */
export function needsAssessmentSave({ assessment, configDirty, templateSignature, savedTemplateSignature, templateDirty }) {
  if (!assessment) return true
  if (assessment.status !== 'draft') return true
  if (configDirty) return true
  if (templateDirty) return true
  if (templateSignature !== savedTemplateSignature) return true
  return false
}
