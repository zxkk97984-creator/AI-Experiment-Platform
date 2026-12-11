/**
 * 分关学习（staged learning）纯函数工具：教师端配置默认值 / 映射校验 / 学生状态机
 * 标签 / 数据集读取示例与旧相对路径建议。
 *
 * 契约见 docs/notebook-staged-learning-spec.md §3、§4.1、§4.3、§4.5、§6.1、§8.2；
 * 后端字段以 backend/app/schemas/lab_progression.py 为准。
 */
import { errorMessage } from './labHelpers.js'

// ── 关卡状态（§3.2 学习进度）────────────────────────────────
export const STAGE_STATE_LABELS = {
  locked: '未解锁',
  available: '可开始',
  not_passed: '未通过',
  program_passed: '程序通过',
  teacher_confirmed: '教师确认',
  needs_reverify: '待重新验证',
}
export const stageStateLabel = (state) => STAGE_STATE_LABELS[state] || '未解锁'

/** 状态到视觉色调：locked/available/failed/passed/confirmed/stale */
export function stageStateTone(state) {
  if (state === 'program_passed' || state === 'teacher_confirmed') return 'passed'
  if (state === 'needs_reverify') return 'stale'
  if (state === 'not_passed') return 'failed'
  if (state === 'available') return 'available'
  return 'locked'
}

// ── 执行 / 恢复状态（§3.2 执行状态）─────────────────────────
export const TASK_STATE_LABELS = {
  queued: '排队中',
  pending: '等待处理',
  running: '运行中',
  recovering: '恢复中',
  checking: '检查中',
  cancel_requested: '取消中',
  canceling: '取消中',
  succeeded: '已结束',
  failed: '失败',
  cancelled: '已取消',
  timed_out: '已超时',
}
export const taskStateLabel = (state) => TASK_STATE_LABELS[state] || '处理中'
export const ACTIVE_TASK_STATES = ['queued', 'pending', 'running', 'recovering', 'checking', 'cancel_requested', 'canceling']
export const isTaskActive = (state) => ACTIVE_TASK_STATES.includes(state)

// ── 检查类型（§4.3）────────────────────────────────────────
export const CHECK_KIND_LABELS = {
  numeric_range: '数值范围',
  numeric_close: '数值近似',
  shape: '形状',
  stdout: '输出检查',
  table: '表格结构',
  array: '数组/标签检查',
  plot: '图表基础检查',
  python: '私有 Python 检查',
}
export const CHECK_KINDS = Object.keys(CHECK_KIND_LABELS)
// 与 backend/app/schemas/lab_progression.py 的 array_kind / plot_kind 字面量保持一致。
export const ARRAY_KIND_LABELS = {
  values: '数值数组',
  labels: '标签数组',
}
export const PLOT_KIND_LABELS = {
  image: '图像输出',
  any: '任意图表',
}

// ── 错误码文案（§6.4）─────────────────────────────────────
export const PROGRESSION_ERROR_MESSAGES = {
  STAGE_LOCKED: '请先完成上一关，本关尚未解锁',
  NOTEBOOK_OPERATION_ACTIVE: '有执行、检查或恢复任务正在进行，请稍候',
  RECORD_REVISION_CONFLICT: '作答已在其他页面更新，请刷新页面后重试',
  REVISION_CONFLICT: '记录已被其他操作修改，请刷新页面后重试',
  PROGRESSION_REVISION_CONFLICT: '关卡进度已在其他页面更新，请刷新页面后重试',
  STAGE_EVIDENCE_STALE: '运行证据已过期，请重新运行本关',
  KERNEL_RECOVERY_REQUIRED: '运行环境需要恢复，请先点击“一键恢复前置状态”',
  REQUIRED_STAGES_INCOMPLETE: '必做关尚未全部通过，暂时不能提交',
  STAGE_CONFIGURATION_INVALID: '关卡映射或检查规则存在需要修复的问题',
  STAGE_EVIDENCE_LIMIT: '观察数据超过支持范围，请调整检查规则或观察对象',
  RUNTIME_UNAVAILABLE: '运行环境暂不可用，请稍后重试或联系教师',
}

/** 优先使用后端错误包络中的中文 message，其次按错误码给出可操作提示。 */
export function progressionErrorMessage(error, fallback = '操作失败，请重试') {
  const detail = error?.response?.data?.detail
  const code = typeof detail === 'object' && detail ? detail.code : null
  if (detail && typeof detail === 'object' && detail.message) return detail.message
  if (code && PROGRESSION_ERROR_MESSAGES[code]) return PROGRESSION_ERROR_MESSAGES[code]
  return errorMessage(error, fallback)
}

// ── 标识与默认配置 ─────────────────────────────────────────
let fallbackCounter = 0
export function newProgressionId(prefix = 'stage') {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `${prefix}-${crypto.randomUUID().slice(0, 8)}`
  }
  fallbackCounter += 1
  return `${prefix}-${Date.now().toString(36)}${fallbackCounter}`
}

export function defaultStage(overrides = {}) {
  return {
    id: newProgressionId('stage'),
    title: '',
    cell_ids: [],
    required: true,
    check_ids: [],
    report_cell_ids: [],
    timeout_seconds: null,
    ...overrides,
  }
}

export function defaultStageCheck(kind = 'stdout', overrides = {}) {
  const base = {
    id: newProgressionId('check'),
    stage_id: '',
    cell_id: '',
    kind,
    variable: '',
    required: true,
    student_hint: '',
    message_pass: '',
    message_fail: '',
  }
  const byKind = {
    numeric_range: { variable: 'result', minimum: 0, maximum: 1 },
    numeric_close: { variable: 'result', expected_value: 0, tolerance: 0.000001 },
    shape: { variable: 'result', shape: [1] },
    stdout: { expected_output: '', stdout_mode: 'exact' },
    table: { variable: 'df', table_columns: [], minimum_rows: 1, maximum_rows: null, expected_dtypes: {} },
    array: { variable: 'prediction', array_kind: 'values', expected_length: null, expected_unique: null },
    plot: { plot_kind: 'image', expected_annotations: [] },
    python: { script: '' },
  }
  return { ...base, ...(byKind[kind] || {}), ...overrides, kind }
}

export function defaultProgression(overrides = {}) {
  return {
    schema_version: 1,
    mode: 'linear',
    stages: [],
    checks: [],
    feedback: { enabled: false, criteria: [] },
    bonus_criteria: [],
    runtime: {
      timeout_seconds: 7200,
      idle_reclaim_seconds: 900,
      device: 'cpu',
      environment_version_id: null,
    },
    reference: { status: 'pending', cell_map: [], candidates: [] },
    ...overrides,
  }
}

/**
 * 将单条检查规则规范化为 schema 白名单字段（extra="forbid"，不允许多传）。
 * 供读入草稿、AI 生成草稿合并、保存前清洗共用。
 */
export function normalizeStageCheck(check = {}) {
  return {
    id: check.id || newProgressionId('check'),
    stage_id: check.stage_id || '',
    cell_id: check.cell_id || '',
    kind: check.kind || 'stdout',
    required: check.required !== false,
    variable: check.variable || '',
    minimum: check.minimum ?? null,
    maximum: check.maximum ?? null,
    expected_value: check.expected_value ?? null,
    tolerance: check.tolerance ?? 0.000001,
    shape: Array.isArray(check.shape) ? [...check.shape] : [],
    expected_output: check.expected_output || '',
    stdout_mode: check.stdout_mode || 'exact',
    table_columns: Array.isArray(check.table_columns) ? [...check.table_columns] : [],
    minimum_rows: check.minimum_rows ?? null,
    maximum_rows: check.maximum_rows ?? null,
    expected_dtypes: check.expected_dtypes && typeof check.expected_dtypes === 'object' && !Array.isArray(check.expected_dtypes) ? { ...check.expected_dtypes } : {},
    array_kind: check.array_kind || 'values',
    expected_length: check.expected_length ?? null,
    expected_unique: check.expected_unique ?? null,
    plot_kind: check.plot_kind || 'image',
    expected_annotations: Array.isArray(check.expected_annotations) ? [...check.expected_annotations] : [],
    script: check.script || '',
    message_pass: check.message_pass || '检查通过',
    message_fail: check.message_fail || '尚未满足本关要求',
    student_hint: check.student_hint || '',
  }
}

/** 读入后端草稿后补齐缺省结构，保证教师端 UI 不因缺字段崩溃。 */
export function normalizeProgression(value) {
  if (!value || typeof value !== 'object') return null
  const stages = Array.isArray(value.stages) ? value.stages : []
  const checks = Array.isArray(value.checks) ? value.checks : []
  return {
    schema_version: value.schema_version ?? 1,
    mode: value.mode || 'linear',
    stages: stages.map((stage) => ({
      id: stage.id || newProgressionId('stage'),
      title: stage.title || '',
      cell_ids: Array.isArray(stage.cell_ids) ? [...stage.cell_ids] : [],
      required: stage.required !== false,
      check_ids: Array.isArray(stage.check_ids) ? [...stage.check_ids] : [],
      report_cell_ids: Array.isArray(stage.report_cell_ids) ? [...stage.report_cell_ids] : [],
      timeout_seconds: stage.timeout_seconds ?? null,
    })),
    checks: checks.map((check) => normalizeStageCheck(check)),
    feedback: {
      enabled: Boolean(value.feedback?.enabled),
      criteria: Array.isArray(value.feedback?.criteria) ? value.feedback.criteria : [],
    },
    bonus_criteria: Array.isArray(value.bonus_criteria) ? value.bonus_criteria : [],
    runtime: {
      timeout_seconds: value.runtime?.timeout_seconds ?? 7200,
      idle_reclaim_seconds: value.runtime?.idle_reclaim_seconds ?? 900,
      device: value.runtime?.device || 'cpu',
      environment_version_id: value.runtime?.environment_version_id ?? null,
    },
    reference: value.reference
      ? {
          status: value.reference.status || 'pending',
          cell_map: Array.isArray(value.reference.cell_map)
            ? value.reference.cell_map.map((entry) => ({
                stage_id: entry.stage_id,
                reference_cell_ids: [...new Set(entry.reference_cell_ids || [])],
              }))
            : [],
          // candidates 的 schema 只有 cell_id/title/similarity；stage 归属是教师端 UI 状态，不落库。
          candidates: Array.isArray(value.reference.candidates)
            ? value.reference.candidates.map((candidate) => ({
                cell_id: candidate.cell_id,
                title: candidate.title || '',
                similarity: Number(candidate.similarity) || 0,
              }))
            : [],
        }
      : null,
  }
}

// ── 关卡目录 / 映射校验（§4.1：改单元格后重新校验映射）─────────
export function orderedCells(cells = []) {
  return [...cells].sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
}

/** 关卡视图：补齐单元格明细、检查触发块（最后一个可执行代码格）等派生信息。 */
export function stageViews(progression, cells = []) {
  const byId = new Map(cells.map((cell) => [cell.id, cell]))
  const checksByStage = new Map()
  for (const check of progression?.checks || []) {
    if (!checksByStage.has(check.stage_id)) checksByStage.set(check.stage_id, [])
    checksByStage.get(check.stage_id).push(check)
  }
  return (progression?.stages || []).map((stage, index) => {
    const stageCells = (stage.cell_ids || []).map((id) => byId.get(id)).filter(Boolean)
    const codeCells = stageCells.filter((cell) => cell.type === 'code' && !cell.source_hidden)
    return {
      ...stage,
      index,
      cells: stageCells,
      code_cells: codeCells,
      report_cells: stageCells.filter((cell) => cell.type === 'markdown'),
      check_trigger_cell_id: codeCells.at(-1)?.id || null,
      checks: checksByStage.get(stage.id) || [],
    }
  })
}

function isNumber(value) {
  return typeof value === 'number' && Number.isFinite(value)
}

/** 单条检查规则自身的字段校验。 */
export function checkRuleIssues(check) {
  const issues = []
  const add = (code, message) => issues.push({ level: 'error', code, message })
  if (!check?.id) add('CHECK_ID_MISSING', '检查规则缺少稳定 ID')
  if (!check?.stage_id) add('CHECK_STAGE_MISSING', '检查规则未关联关卡')
  if (!check?.cell_id) add('CHECK_CELL_MISSING', '请选择检查对应的代码单元格')
  if (!CHECK_KINDS.includes(check?.kind)) add('CHECK_KIND_INVALID', '检查类型无效')
  if (!check?.message_fail?.trim()) add('CHECK_FAIL_MESSAGE_MISSING', '请填写学生可见的失败提示')
  if (check?.variable && !/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,7}$/.test(check.variable)) {
    add('CHECK_VARIABLE_INVALID', '观察变量须为标识符或点分属性路径（如 clf.n_iter_），最多 8 段')
  }
  switch (check?.kind) {
    case 'numeric_range':
      if (!check.variable) add('CHECK_VARIABLE_MISSING', '数值范围检查须指定变量名称')
      if (!isNumber(check.minimum) || !isNumber(check.maximum)) add('CHECK_RANGE_INVALID', '数值范围检查须填写有效的最小值与最大值')
      else if (check.minimum > check.maximum) add('CHECK_RANGE_ORDER', '数值范围的最小值不能大于最大值')
      break
    case 'numeric_close':
      if (!check.variable) add('CHECK_VARIABLE_MISSING', '数值近似检查须指定变量名称')
      if (!isNumber(check.expected_value)) add('CHECK_EXPECTED_MISSING', '数值近似检查须填写期望值')
      if (!isNumber(check.tolerance) || check.tolerance < 0) add('CHECK_TOLERANCE_INVALID', '数值近似检查的容差须为非负数')
      break
    case 'shape':
      if (!check.variable) add('CHECK_VARIABLE_MISSING', '形状检查须指定变量名称')
      if (!Array.isArray(check.shape) || !check.shape.length || check.shape.some((dim) => !Number.isInteger(dim) || dim < 0)) {
        add('CHECK_SHAPE_INVALID', '形状维度须为非负整数')
      }
      break
    case 'stdout':
      if (!String(check.expected_output ?? '').length) add('CHECK_OUTPUT_MISSING', '输出检查须填写期望输出')
      if (check.stdout_mode === 'contains' && !String(check.expected_output ?? '').trim()) add('CHECK_OUTPUT_EMPTY_CONTAINS', '包含匹配须填写非空文本')
      break
    case 'table':
      if (!check.variable) add('CHECK_VARIABLE_MISSING', '表格结构检查须指定可变对象名称')
      if (!Array.isArray(check.table_columns) || !check.table_columns.length) add('CHECK_COLUMNS_MISSING', '表格结构检查须填写期望列集合')
      if (check.minimum_rows != null && (!Number.isInteger(check.minimum_rows) || check.minimum_rows < 0)) add('CHECK_MIN_ROWS_INVALID', '表格最少行数须为非负整数')
      if (check.maximum_rows != null && (!Number.isInteger(check.maximum_rows) || check.maximum_rows < (check.minimum_rows ?? 0))) {
        add('CHECK_MAX_ROWS_INVALID', '表格最多行数须不小于最少行数')
      }
      if (check.expected_dtypes != null) {
        if (typeof check.expected_dtypes !== 'object' || Array.isArray(check.expected_dtypes)) {
          add('CHECK_DTYPES_INVALID', '期望数据类型须为“列名 → 类型”的映射')
        } else {
          const columns = new Set(check.table_columns || [])
          const unknown = Object.keys(check.expected_dtypes).filter((column) => !columns.has(column))
          if (unknown.length) add('CHECK_DTYPES_UNKNOWN_COLUMN', `期望数据类型包含不在列集合中的列：${unknown.join('、')}`)
          if (Object.values(check.expected_dtypes).some((dtype) => !String(dtype || '').trim())) add('CHECK_DTYPES_EMPTY', '期望数据类型不能为空，请填写“列名:类型”')
        }
      }
      break
    case 'array':
      if (!check.variable) add('CHECK_VARIABLE_MISSING', '数组/标签检查须指定观察变量名称')
      if (!ARRAY_KIND_LABELS[check.array_kind]) add('CHECK_ARRAY_KIND_INVALID', '请选择数组/标签检查对象')
      if (check.expected_length == null && check.expected_unique == null) add('CHECK_ARRAY_EXPECTATION_MISSING', '数组检查至少填写期望长度或期望唯一值数量')
      if (check.expected_length != null && (!Number.isInteger(check.expected_length) || check.expected_length < 0)) add('CHECK_ARRAY_LENGTH_INVALID', '期望长度须为非负整数')
      if (check.expected_unique != null && (!Number.isInteger(check.expected_unique) || check.expected_unique < 1)) add('CHECK_ARRAY_UNIQUE_INVALID', '期望唯一值数量须为正整数')
      break
    case 'plot':
      if (!PLOT_KIND_LABELS[check.plot_kind]) add('CHECK_PLOT_KIND_INVALID', '请选择图表检查类型')
      if (check.expected_annotations != null && !Array.isArray(check.expected_annotations)) add('CHECK_PLOT_ANNOTATION_INVALID', '图表标注须为文本列表')
      break
    case 'python':
      if (!String(check.script ?? '').trim()) add('CHECK_SCRIPT_MISSING', '请上传或填写自定义 Python 检查脚本')
      break
    default:
      break
  }
  return issues
}

const issueKey = (issue) => [issue.level, issue.code, issue.stage_id || '', issue.check_id || '', issue.message].join('|')

export function totalBonusScore(criteria = []) {
  return criteria.reduce((total, item) => total + (Number(item.max_score) || 0), 0)
}

/**
 * 校验整份分关配置：映射完整性、连续区间、必做关规则、检查字段、报告格。
 * 错误会阻止发布（规格 §4.1：失效草稿可保存，发布时列出需修复位置）。
 */
export function validateProgression(progression, cells = []) {
  if (!progression) return []
  const issues = []
  const add = (level, code, message, extra = {}) => issues.push({ level, code, message, ...extra })
  const cellById = new Map(cells.map((cell) => [cell.id, cell]))
  const position = new Map(orderedCells(cells).map((cell, index) => [cell.id, index]))
  const globalChecks = new Map((progression.checks || []).map((check) => [check.id, check]))
  const assigned = new Map()
  const stageIds = new Set()
  const stages = progression.stages || []
  const checks = progression.checks || []
  const validCheckIds = new Set()

  if (!stages.length) add('error', 'NO_STAGES', '启用分关学习时至少需要创建一个必做关')
  if (stages.length > 30) add('error', 'TOO_MANY_STAGES', '每份实验最多 30 个关卡')
  if (checks.length > 200) add('error', 'TOO_MANY_CHECKS', '每份实验最多 200 个过程检查')

  let optionalSeen = false
  stages.forEach((stage, index) => {
    const label = stage.title?.trim() ? `「${stage.title.trim()}」` : `第 ${index + 1} 关`
    const extra = { stage_id: stage.id || null }
    if (!stage.id) add('error', 'STAGE_ID_MISSING', `第 ${index + 1} 关缺少稳定 ID`, extra)
    else if (stageIds.has(stage.id)) add('error', 'STAGE_ID_DUPLICATED', `关卡 ID ${stage.id} 重复`, extra)
    stageIds.add(stage.id)
    if (!stage.title?.trim()) add('error', 'STAGE_TITLE_EMPTY', `第 ${index + 1} 关尚未填写名称`, extra)
    if (stage.required === false) optionalSeen = true
    else if (optionalSeen) add('warning', 'REQUIRED_AFTER_OPTIONAL', `${label}是必做关，但排在选做关之后；必做关须排列在前`, extra)

    const ids = stage.cell_ids || []
    if (!ids.length) add('error', 'STAGE_EMPTY', `${label}尚未圈选任何单元格`, extra)
    const stageCells = []
    const stagePositions = []
    for (const cellId of ids) {
      const cell = cellById.get(cellId)
      if (!cell) {
        add('error', 'STAGE_CELL_MISSING', `${label}引用的单元格 ${cellId} 已不存在（映射失效，请重新圈选）`, extra)
        continue
      }
      if (assigned.has(cellId)) {
        add('error', 'CELL_DUPLICATED', `单元格 ${cellId} 同时属于${label}和「${assigned.get(cellId)}」，每个单元格只能属于一个关卡`, extra)
      }
      assigned.set(cellId, stage.title?.trim() || stage.id)
      stageCells.push(cell)
      stagePositions.push(position.get(cellId) ?? -1)
    }
    const contiguous = stagePositions.every((pos, positionIndex) => positionIndex === 0 || pos === stagePositions[positionIndex - 1] + 1)
    if (stageCells.length && !contiguous) {
      add('error', 'STAGE_NOT_CONTIGUOUS', `${label}的内容不连续，关卡须由连续的单元格区间组成`, extra)
    }
    const codeCells = stageCells.filter((cell) => cell.type === 'code' && !cell.source_hidden)
    if (stageCells.length && !codeCells.length) {
      add('error', 'STAGE_NO_CODE', `${label}至少需要一个可执行代码格`, extra)
    }

    const stageChecks = checks.filter((check) => check.stage_id === stage.id)
    for (const checkId of stage.check_ids || []) {
      if (!globalChecks.has(checkId)) add('error', 'CHECK_ID_MISSING', `${label}引用的检查 ${checkId} 不存在（映射失效）`, { ...extra, check_id: checkId })
    }
    for (const check of stageChecks) {
      validCheckIds.add(check.id)
      if (!(stage.check_ids || []).includes(check.id)) {
        add('warning', 'CHECK_NOT_LINKED', `${label}的检查「${check.id}」未登记到关卡的检查列表`, { ...extra, check_id: check.id })
      }
      const cell = cellById.get(check.cell_id)
      if (!cell) add('error', 'CHECK_CELL_MISSING', `${label}的检查关联的单元格 ${check.cell_id} 已不存在（映射失效）`, { ...extra, check_id: check.id })
      else if (!ids.includes(check.cell_id)) add('error', 'CHECK_CELL_OUTSIDE_STAGE', `${label}的检查关联到关卡之外的单元格 ${check.cell_id}`, { ...extra, check_id: check.id })
      else if (cell.type !== 'code' || cell.source_hidden) add('error', 'CHECK_CELL_NOT_CODE', `${label}的检查只能关联可见代码格`, { ...extra, check_id: check.id })
      for (const issue of checkRuleIssues(check)) add(issue.level, issue.code, issue.message, { ...extra, check_id: check.id })
    }
    if (stage.required !== false && stageChecks.length === 0) {
      add('error', 'REQUIRED_STAGE_NO_CHECK', `${label}是必做关，至少需要一项必过程序检查`, extra)
    } else if (stage.required !== false && !stageChecks.some((check) => check.required !== false)) {
      add('error', 'REQUIRED_STAGE_NO_REQUIRED_CHECK', `${label}是必做关，但没有任何“必过”检查`, extra)
    }

    for (const reportId of stage.report_cell_ids || []) {
      const cell = cellById.get(reportId)
      if (!cell) add('error', 'REPORT_CELL_MISSING', `${label}的报告格 ${reportId} 已不存在（映射失效）`, extra)
      else if (!ids.includes(reportId)) add('error', 'REPORT_CELL_OUTSIDE_STAGE', `${label}的报告格不在本关区间内`, extra)
      else if (cell.type !== 'markdown') add('error', 'REPORT_CELL_NOT_MARKDOWN', `${label}的报告格必须是本关内的 Markdown 单元格`, extra)
      else if (cell.student_editable !== true) add('warning', 'REPORT_CELL_NOT_EDITABLE', `${label}的报告格尚未设为“学生填写”`, extra)
    }
  })

  // 发布校验（后端 _validate_progression_mapping）：每个可见代码格必须归属关卡。
  for (const cell of orderedCells(cells)) {
    if (cell.type !== 'code' || cell.source_hidden) continue
    if (!assigned.has(cell.id)) add('error', 'UNMAPPED_CODE_CELL', `可见代码格 ${cell.id} 未归属任何关卡，发布前请补入关卡映射`, { cell_id: cell.id })
  }

  for (const check of checks) {
    if (!check.stage_id || !stageIds.has(check.stage_id)) {
      add('warning', 'CHECK_ORPHAN', `检查规则 ${check.id} 未关联到有效关卡`, { check_id: check.id })
    } else if (!validCheckIds.has(check.id)) {
      add('warning', 'CHECK_ORPHAN', `检查规则 ${check.id} 不在关卡检查列表中`, { check_id: check.id, stage_id: check.stage_id })
    }
  }

  if (progression.reference) {
    const mappedStageIds = []
    for (const entry of progression.reference.cell_map || []) {
      if (!stageIds.has(entry.stage_id)) add('error', 'REFERENCE_STAGE_UNKNOWN', `参考配对引用了不存在的关卡 ${entry.stage_id}`)
      if (mappedStageIds.includes(entry.stage_id)) add('error', 'REFERENCE_STAGE_DUPLICATED', `参考配对的关卡 ${entry.stage_id} 重复`)
      mappedStageIds.push(entry.stage_id)
      const ids = entry.reference_cell_ids || []
      if (new Set(ids).size !== ids.length) add('error', 'REFERENCE_CELL_DUPLICATED', `关卡 ${entry.stage_id} 的参考单元格不可重复`)
    }
    const candidateIds = (progression.reference.candidates || []).map((candidate) => candidate.cell_id)
    if (new Set(candidateIds).size !== candidateIds.length) add('error', 'REFERENCE_CANDIDATE_DUPLICATED', '参考配对候选的 cell_id 不可重复')
  }
  if (progression.reference?.status === 'needs_review') {
    add('warning', 'REFERENCE_NEEDS_REVIEW', '参考解答配对尚未确认，发布前请完成逐关配对')
  }
  const mappedStages = new Set((progression.reference?.cell_map || []).map((entry) => entry.stage_id))
  if (progression.reference?.status === 'matched' && stages.some((stage) => !mappedStages.has(stage.id))) {
    add('warning', 'REFERENCE_STAGE_UNMATCHED', '部分关卡缺少参考解答配对，发布前请确认')
  }

  const optionalIds = new Set(stages.filter(stage => stage.required === false).map(stage => stage.id))
  const bonus = progression.bonus_criteria || []
  const feedback = progression.feedback?.criteria || []
  for (const item of bonus) {
    if (!optionalIds.has(item.stage_id)) add('error', 'BONUS_STAGE_INVALID', '加分项必须绑定选做关。', { stage_id: item.stage_id })
    if (!Number.isFinite(item.max_score) || item.max_score <= 0 || item.max_score > 100) add('error', 'BONUS_SCORE_INVALID', '加分项分值必须大于 0 且不超过 100。')
    if (item.levels?.length && Math.max(...item.levels.map(level => level.points)) !== item.max_score) add('error', 'BONUS_LEVEL_SCORE', '已有加分等级时，最高分必须与最高等级分一致。')
  }
  if (totalBonusScore(bonus) > 100 + 1e-9) add('error', 'BONUS_TOTAL_LIMIT', '选做加分总额不得超过 100 分。')
  if (bonus.some(item => !item.name?.trim() || !item.description?.trim())) add('error', 'BONUS_FIELDS_REQUIRED', '请填写所有加分项的名称和说明。')
  if (feedback.some(item => !item.name?.trim() || !item.description?.trim())) add('error', 'FEEDBACK_FIELDS_REQUIRED', '请填写所有反馈维度的名称和说明。')

  return issues.filter((issue, index, list) => list.findIndex((other) => issueKey(other) === issueKey(issue)) === index)
}

/** 发布门禁：只取会阻止发布的问题（错误级）。 */
export function progressionPublishErrors(progression, cells = []) {
  return validateProgression(progression, cells).filter((issue) => issue.level === 'error')
}

/** 兼容旧组件的命名：返回问题消息数组。 */
export function progressionIssueMessages(progression, cells = []) {
  return validateProgression(progression, cells).map((issue) => issue.message)
}

// ── 教师端学生状态预览（§4.1 预览学生状态）───────────────────
/**
 * 按教师选择的模拟条件渲染学生视角关卡状态。
 * `passedStageIds` 模拟已程序通过；`confirmedStageIds` 模拟教师确认；`reverifyStageIds` 模拟待重新验证。
 */
export function previewStudentStages(stages = [], options = {}) {
  const passed = new Set(options.passedStageIds || [])
  const confirmed = new Set(options.confirmedStageIds || [])
  const reverify = new Set(options.reverifyStageIds || [])
  const activeStageId = options.activeStageId || null
  const activeState = options.activeState || 'available'
  const requiredStages = stages.filter((stage) => stage.required !== false)
  const allRequiredPassed = requiredStages.every((stage) => passed.has(stage.id) || confirmed.has(stage.id))
  const firstOpenRequired = requiredStages.find((stage) => !passed.has(stage.id) && !confirmed.has(stage.id) && !reverify.has(stage.id))
  return stages.map((stage, index) => {
    let state
    if (confirmed.has(stage.id)) state = 'teacher_confirmed'
    else if (reverify.has(stage.id)) state = 'needs_reverify'
    else if (passed.has(stage.id)) state = 'program_passed'
    else if (stage.required === false) state = allRequiredPassed ? 'available' : 'locked'
    else if (firstOpenRequired && stage.id === firstOpenRequired.id) state = 'available'
    else state = 'locked'
    if (activeStageId && stage.id === activeStageId) state = activeState
    return { ...stage, index, preview_state: state, state }
  })
}

// ── 检查规则摘要（教师目录 / 学生反馈）─────────────────────
export function checkSummary(check) {
  const kind = CHECK_KIND_LABELS[check?.kind] || '检查'
  const parts = []
  if (check?.variable) parts.push(check.variable)
  if (check?.kind === 'numeric_range') parts.push(`∈ [${check.minimum ?? '?'}, ${check.maximum ?? '?'}]`)
  if (check?.kind === 'numeric_close') parts.push(`≈ ${check.expected_value ?? '?'} ± ${check.tolerance ?? '?'}`)
  if (check?.kind === 'shape') parts.push(`shape = (${(check.shape || []).join(', ')})`)
  if (check?.kind === 'stdout') parts.push(check.stdout_mode === 'contains' ? '输出包含指定文本' : '输出完整一致')
  if (check?.kind === 'table') parts.push(`列 ${(check.table_columns || []).join(', ') || '?'} · ${check.minimum_rows ?? 0}+ 行`)
  if (check?.kind === 'array') parts.push(`${ARRAY_KIND_LABELS[check.array_kind] || '数组'}${check.expected_length ? ` · ${check.expected_length} 项` : ''}${check.expected_unique ? ` · ${check.expected_unique} 类` : ''}`)
  if (check?.kind === 'plot') parts.push(PLOT_KIND_LABELS[check.plot_kind] || '图表')
  if (check?.kind === 'python') parts.push('自定义 Python 脚本')
  return `${kind}：${parts.join(' · ') || '未设置参数'}${check?.required === false ? '（非必过）' : ''}`
}

// ── Notebook 原始教学数据（§4.5）────────────────────────────
const DATA_FILE_EXTENSIONS = ['csv', 'tsv', 'txt', 'json', 'npy', 'npz', 'png', 'jpg', 'jpeg', 'gif', 'webp']
const IMAGE_EXTENSIONS = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp'])
const IMAGE_TOOL_EXTENSIONS = new Set(['png', 'jpg', 'jpeg'])
export const NOTEBOOK_DATA_EXTENSIONS = [...DATA_FILE_EXTENSIONS]

export const NOTEBOOK_DATA_HINT = 'Notebook 数据通过只读 /course 路径提供；学生生成的模型与文件请写入 /work。'

export function fileExtension(path = '') {
  return String(path).split('.').pop().toLowerCase()
}

export const isImageDataFile = (path) => IMAGE_EXTENSIONS.has(fileExtension(path))

/** 数据集文件在 Notebook 内的只读路径（`./iris.csv` → `/course/iris.csv`）。 */
export function datasetCoursePath(path = '') {
  const cleaned = String(path).replace(/\\/g, '/').replace(/^\.?\//, '').replace(/^course\//, '')
  return `/course/${cleaned}`
}

/**
 * 生成可复制的读取示例。返回值：{ path, code, language }。
 * 仅覆盖首期支持的数据格式（CSV/TSV/TXT/JSON/NPY/NPZ/图片）。
 */
export function datasetReadExample(file = {}) {
  const rawPath = file.path || file.name || ''
  const path = datasetCoursePath(rawPath)
  const ext = fileExtension(rawPath)
  const quoted = JSON.stringify(path)
  switch (ext) {
    case 'csv':
      return { path, language: 'python', code: `import pandas as pd\n\ndata = pd.read_csv(${quoted})` }
    case 'tsv':
      return { path, language: 'python', code: `import pandas as pd\n\ndata = pd.read_csv(${quoted}, sep="\\t")` }
    case 'txt':
      return { path, language: 'python', code: `with open(${quoted}, "r", encoding="utf-8") as file:\n    text = file.read()` }
    case 'json':
      return { path, language: 'python', code: `import json\n\nwith open(${quoted}, "r", encoding="utf-8") as file:\n    data = json.load(file)` }
    case 'npy':
      return { path, language: 'python', code: `import numpy as np\n\ndata = np.load(${quoted}, allow_pickle=False)` }
    case 'npz':
      return { path, language: 'python', code: `import numpy as np\n\nstore = np.load(${quoted}, allow_pickle=False)\nprint(store.files)` }
    case 'png':
    case 'jpg':
    case 'jpeg':
    case 'gif':
    case 'webp':
      return {
        path,
        language: 'python',
        code: `from PIL import Image\n\nimage = Image.open(${quoted})${IMAGE_TOOL_EXTENSIONS.has(ext) ? '\nimage.show()  # 或交给模型预处理' : ''}`,
      }
    default:
      return { path, language: 'python', code: `with open(${quoted}, "rb") as file:\n    content = file.read()` }
  }
}

/** 数据集清单预览摘要：`3 个文件 · 2.1 MiB`。 */
export function datasetFileSummary(dataset = {}) {
  const files = dataset.files || []
  const total = files.reduce((sum, file) => sum + (Number(file.size_bytes) || 0), 0)
  return `${files.length} 个文件${total ? ` · ${formatBytes(total)}` : ''}`
}

export function formatBytes(bytes) {
  const value = Number(bytes)
  if (!Number.isFinite(value) || value <= 0) return '0 B'
  const units = ['B', 'KiB', 'MiB', 'GiB']
  let index = 0
  let size = value
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024
    index += 1
  }
  return `${index === 0 ? size : Number(size.toFixed(1))} ${units[index]}`
}

/**
 * 扫描 Notebook 中读取旧相对路径（如 `./iris.csv`）的代码，给出 `/course/...` 修改建议。
 * 返回 [{ cell_id, from, to, quote, message, source }]，由教师确认后再应用到单元格。
 */
export function findDatasetPathSuggestions(cells = [], files = []) {
  const filesByBasename = new Map()
  for (const file of files) {
    const path = file.path || file.name || ''
    if (!path) continue
    const basename = path.split('/').pop().toLowerCase()
    if (basename) filesByBasename.set(basename, path)
  }
  if (!filesByBasename.size) return []
  const suggestions = []
  const seen = new Set()
  const extensionPattern = DATA_FILE_EXTENSIONS.join('|')
  const regex = new RegExp(`(["'])([^"'\\n]+?\\.(?:${extensionPattern}))\\1`, 'gi')
  for (const cell of cells) {
    if (!cell || cell.type !== 'code' || cell.source_hidden) continue
    const source = cell.source || ''
    let match
    while ((match = regex.exec(source))) {
      const rawPath = match[2]
      if (/^[a-z]+:\/\//i.test(rawPath) || rawPath.startsWith('/')) continue
      const normalized = rawPath.replace(/^\.\//, '')
      const target = filesByBasename.get(normalized.split('/').pop().toLowerCase())
      if (!target) continue
      const to = datasetCoursePath(target)
      const key = `${cell.id}:${rawPath}`
      if (seen.has(key)) continue
      seen.add(key)
      suggestions.push({
        cell_id: cell.id,
        from: rawPath,
        to,
        quote: match[1],
        message: `建议把 ${rawPath} 改为 ${to}`,
        source,
      })
    }
  }
  return suggestions
}

/** 应用一条路径建议；返回新源码（纯函数，不修改入参）。 */
export function applyDatasetPathFix(source, from, to) {
  return String(source ?? '').split(from).join(to)
}

/** 某个单元格属于哪个关卡（用于编辑/运行权限与目录高亮）。 */
export function stageForCell(progression, cellId) {
  return (progression?.stages || []).find((stage) => (stage.cell_ids || []).includes(cellId)) || null
}
