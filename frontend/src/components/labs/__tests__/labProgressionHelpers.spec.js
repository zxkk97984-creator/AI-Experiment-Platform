import { describe, expect, it } from 'vitest'
import {
  applyDatasetPathFix,
  checkRuleIssues,
  checkSummary,
  datasetCoursePath,
  datasetReadExample,
  defaultProgression,
  defaultStage,
  defaultStageCheck,
  findDatasetPathSuggestions,
  formatBytes,
  normalizeProgression,
  previewStudentStages,
  progressionErrorMessage,
  progressionPublishErrors,
  stageForCell,
  stageStateLabel,
  validateProgression,
} from '../labProgressionHelpers.js'

const cells = [
  { id: 'c1', type: 'markdown', source: '# 数据读取', order: 0, student_editable: false },
  { id: 'c2', type: 'code', source: 'import pandas as pd\ndf = pd.read_csv("./iris.csv")', order: 1, student_editable: true },
  { id: 'c3', type: 'code', source: 'n_rows = len(df)', order: 2, student_editable: true },
  { id: 'c4', type: 'markdown', source: '分析', order: 3, student_editable: true },
  { id: 'c5', type: 'code', source: 'print("ok")', order: 4, student_editable: true },
]

function validProgression() {
  const progression = defaultProgression()
  progression.stages = [
    { id: 'stage-1', title: '数据读取与探索', cell_ids: ['c1', 'c2', 'c3'], required: true, check_ids: ['check-1', 'check-2'], report_cell_ids: [], timeout_seconds: null },
    { id: 'stage-2', title: '输出验证', cell_ids: ['c4', 'c5'], required: true, check_ids: ['check-3'], report_cell_ids: ['c4'], timeout_seconds: null },
  ]
  progression.checks = [
    { ...defaultStageCheck('numeric_range', { stage_id: 'stage-1', cell_id: 'c3', variable: 'n_rows', minimum: 150, maximum: 150, message_fail: '请读取完整数据' }) },
    { ...defaultStageCheck('shape', { stage_id: 'stage-1', cell_id: 'c2', variable: 'df', shape: [150, 5], message_fail: '形状不正确' }) },
    { ...defaultStageCheck('stdout', { stage_id: 'stage-2', cell_id: 'c5', expected_output: 'ok', message_fail: '缺少输出' }) },
  ]
  progression.stages[0].check_ids = [progression.checks[0].id, progression.checks[1].id]
  progression.stages[1].check_ids = [progression.checks[2].id]
  return progression
}

describe('progression 默认值与规范化', () => {
  it('creates a linear schema v1 progression with runtime defaults and reference placeholder', () => {
    const progression = defaultProgression()
    expect(progression.schema_version).toBe(1)
    expect(progression.mode).toBe('linear')
    expect(progression.runtime).toEqual({ timeout_seconds: 7200, idle_reclaim_seconds: 900, device: 'cpu', environment_version_id: null })
    expect(progression.reference).toEqual({ status: 'pending', cell_map: [], candidates: [] })
  })

  it('normalizes a partial backend draft without losing checks or reference candidates', () => {
    const progression = normalizeProgression({
      stages: [{ id: 'stage-1', title: '第一关', cell_ids: ['c2'] }],
      checks: [{ id: 'check-1', stage_id: 'stage-1', cell_id: 'c2', kind: 'numeric_range', variable: 'n_rows', minimum: 150, maximum: 150, message_fail: '行数不正确' }],
      reference: { status: 'needs_review', cell_map: [{ stage_id: 'stage-1', reference_cell_ids: ['ref-1'] }], candidates: [{ stage_id: 'stage-1', cell_id: 'ref-2', title: '候选', similarity: 0.9 }] },
    })
    expect(progression.stages[0].required).toBe(true)
    expect(progression.stages[0].report_cell_ids).toEqual([])
    expect(progression.checks[0].required).toBe(true)
    expect(progression.reference.status).toBe('needs_review')
    expect(progression.reference.cell_map[0].reference_cell_ids).toEqual(['ref-1'])
  })

  it('returns null for a legacy assessment without progression', () => {
    expect(normalizeProgression(null)).toBeNull()
    expect(normalizeProgression(undefined)).toBeNull()
  })

  it('creates default checks for all supported kinds with student-visible failure prompt fields', () => {
    for (const kind of ['numeric_range', 'numeric_close', 'shape', 'stdout', 'table', 'array', 'plot', 'python']) {
      const check = defaultStageCheck(kind, { stage_id: 'stage-1', cell_id: 'c2' })
      expect(check.kind).toBe(kind)
      expect(check.required).toBe(true)
      expect(check).toHaveProperty('student_hint')
      expect(check).toHaveProperty('message_fail')
    }
    expect(defaultStageCheck('shape').shape).toEqual([1])
    expect(defaultStageCheck('table').table_columns).toEqual([])
    expect(defaultStageCheck('array').array_kind).toBe('values')
    expect(defaultStageCheck('array').expected_length).toBeNull()
    expect(defaultStageCheck('table').expected_dtypes).toEqual({})
  })
})

describe('关卡映射校验（§4.1）', () => {
  it('accepts a complete progression with required checks and report cells', () => {
    expect(validateProgression(validProgression(), cells)).toEqual([])
    expect(progressionPublishErrors(validProgression(), cells)).toEqual([])
  })

  it('reports deleted cell ids as invalid mapping while still allowing draft save', () => {
    const progression = validProgression()
    progression.stages[0].cell_ids = ['c1', 'missing-cell']
    const issues = validateProgression(progression, cells)
    expect(issues.some((issue) => issue.code === 'STAGE_CELL_MISSING')).toBe(true)
    expect(issues.find((issue) => issue.code === 'STAGE_CELL_MISSING').message).toContain('映射失效')
    expect(progressionPublishErrors(progression, cells).length).toBeGreaterThan(0)
  })

  it('detects non-contiguous stages, duplicated cells and stages without executable code', () => {
    const progression = validProgression()
    progression.stages[0].cell_ids = ['c2', 'c5']
    progression.stages[1].cell_ids = ['c4']
    const codes = validateProgression(progression, cells).map((issue) => issue.code)
    expect(codes).toContain('STAGE_NOT_CONTIGUOUS')
    expect(codes).toContain('STAGE_NO_CODE')
  })

  it('requires each required stage to own at least one required program check', () => {
    const progression = validProgression()
    progression.stages[1].check_ids = []
    progression.checks = progression.checks.filter((check) => check.stage_id !== 'stage-2')
    const errors = progressionPublishErrors(progression, cells)
    expect(errors.some((issue) => issue.code === 'REQUIRED_STAGE_NO_CHECK')).toBe(true)
  })

  it('rejects checks pointing at cells outside the stage or at missing cells', () => {
    const progression = validProgression()
    progression.checks[0].cell_id = 'c5'
    progression.checks[1].cell_id = 'gone'
    const codes = validateProgression(progression, cells).map((issue) => issue.code)
    expect(codes).toContain('CHECK_CELL_OUTSIDE_STAGE')
    expect(codes).toContain('CHECK_CELL_MISSING')
  })

  it('validates all eight check kinds', () => {
    const cases = [
      ['numeric_range', { variable: '', minimum: 2, maximum: 1 }, ['CHECK_VARIABLE_MISSING', 'CHECK_RANGE_ORDER']],
      ['numeric_close', { variable: 'x', expected_value: null, tolerance: -1 }, ['CHECK_EXPECTED_MISSING', 'CHECK_TOLERANCE_INVALID']],
      ['shape', { variable: 'x', shape: [2, -1] }, ['CHECK_SHAPE_INVALID']],
      ['stdout', { expected_output: '' }, ['CHECK_OUTPUT_MISSING']],
      ['table', { table_columns: [], minimum_rows: 3, maximum_rows: 1 }, ['CHECK_COLUMNS_MISSING', 'CHECK_MAX_ROWS_INVALID']],
      ['array', { array_kind: 'unknown', expected_length: null, expected_unique: null }, ['CHECK_ARRAY_KIND_INVALID', 'CHECK_ARRAY_EXPECTATION_MISSING']],
      ['plot', { plot_kind: 'unknown', expected_annotations: 'x' }, ['CHECK_PLOT_KIND_INVALID', 'CHECK_PLOT_ANNOTATION_INVALID']],
      ['python', { script: '   ' }, ['CHECK_SCRIPT_MISSING']],
    ]
    for (const [kind, overrides, expectedCodes] of cases) {
      const check = defaultStageCheck(kind, { stage_id: 'stage-1', cell_id: 'c2', message_fail: '失败提示', ...overrides })
      const codes = checkRuleIssues(check).map((issue) => issue.code)
      for (const code of expectedCodes) expect(codes, `${kind}:${code}`).toContain(code)
    }
  })

  it('validates table dtype keys against the declared column set', () => {
    const tableCheck = defaultStageCheck('table', {
      stage_id: 'stage-1', cell_id: 'c2', variable: 'df', message_fail: '表格结构不正确',
      table_columns: ['sepal_length', 'species'], expected_dtypes: { petal_width: 'float64' },
    })
    expect(checkRuleIssues(tableCheck).map((issue) => issue.code)).toContain('CHECK_DTYPES_UNKNOWN_COLUMN')
    tableCheck.expected_dtypes = { sepal_length: '' }
    expect(checkRuleIssues(tableCheck).map((issue) => issue.code)).toContain('CHECK_DTYPES_EMPTY')
    tableCheck.expected_dtypes = { sepal_length: 'float64', species: 'object' }
    expect(checkRuleIssues(tableCheck).map((issue) => issue.code)).not.toContain('CHECK_DTYPES_UNKNOWN_COLUMN')
  })

  it('validates the allowed array and plot kinds and dot-path variables', () => {
    const arrayCheck = defaultStageCheck('array', { stage_id: 'stage-1', cell_id: 'c2', variable: 'labels_', message_fail: '标签不正确', expected_length: 150, expected_unique: 3 })
    expect(checkRuleIssues(arrayCheck)).toEqual([])
    arrayCheck.array_kind = 'centroids'
    expect(checkRuleIssues(arrayCheck).map((issue) => issue.code)).toContain('CHECK_ARRAY_KIND_INVALID')
    const plotCheck = defaultStageCheck('plot', { stage_id: 'stage-1', cell_id: 'c2', message_fail: '缺少图表', plot_kind: 'bar' })
    expect(checkRuleIssues(plotCheck).map((issue) => issue.code)).toContain('CHECK_PLOT_KIND_INVALID')
    plotCheck.plot_kind = 'image'
    expect(checkRuleIssues(plotCheck)).toEqual([])
    const numeric = defaultStageCheck('numeric_range', { stage_id: 'stage-1', cell_id: 'c2', variable: 'clf.n_iter_', minimum: 1, maximum: 10, message_fail: '迭代次数不正确' })
    expect(checkRuleIssues(numeric)).toEqual([])
  })

  it('flags report cells that are not markdown or not student-editable inside the stage', () => {
    const progression = validProgression()
    progression.stages[0].report_cell_ids = ['c1']
    progression.stages[1].report_cell_ids = ['c5']
    const issues = validateProgression(progression, cells)
    const codes = issues.map((issue) => issue.code)
    expect(codes).toContain('REPORT_CELL_NOT_EDITABLE')
    expect(codes).toContain('REPORT_CELL_NOT_MARKDOWN')
  })

  it('flags visible code cells that are not assigned to any stage', () => {
    const progression = validProgression()
    progression.stages[0].cell_ids = ['c1', 'c2']
    progression.checks = progression.checks.filter((check) => check.cell_id !== 'c3')
    progression.stages[0].check_ids = progression.stages[0].check_ids.filter((id) => id !== 'check-1')
    progression.stages[1].cell_ids = ['c4']
    progression.stages[1].report_cell_ids = ['c4']
    progression.stages[1].check_ids = progression.stages[1].check_ids.filter((id) => id !== progression.stages[1].check_ids[0])
    progression.checks = progression.checks.filter((check) => check.stage_id !== 'stage-2')
    const issues = validateProgression(progression, cells)
    expect(issues.some((issue) => issue.code === 'UNMAPPED_CODE_CELL')).toBe(true)
    expect(issues.filter((issue) => issue.code === 'UNMAPPED_CODE_CELL').map((issue) => issue.message).join(' ')).toContain('c5')
  })

  it('warns when required stages are ordered after optional stages', () => {
    const progression = validProgression()
    progression.stages[0].required = false
    const issues = validateProgression(progression, cells)
    expect(issues.some((issue) => issue.code === 'REQUIRED_AFTER_OPTIONAL')).toBe(true)
  })

  it('warns about unconfirmed reference pairing but does not block publication on its own', () => {
    const progression = validProgression()
    progression.reference = { status: 'needs_review', cell_map: [], candidates: [] }
    const issues = validateProgression(progression, cells)
    expect(issues.find((issue) => issue.code === 'REFERENCE_NEEDS_REVIEW').level).toBe('warning')
    expect(progressionPublishErrors(progression, cells)).toEqual([])
  })
})

describe('学生状态机预览', () => {
  const stages = [
    { id: 's1', title: '一', required: true },
    { id: 's2', title: '二', required: true },
    { id: 's3', title: '选做', required: false },
  ]

  it('locks downstream stages and opens the first unfinished required stage', () => {
    const preview = previewStudentStages(stages, { passedStageIds: ['s1'] })
    expect(preview.map((stage) => stage.preview_state)).toEqual(['program_passed', 'available', 'locked'])
  })

  it('keeps optional stages locked until every required stage passes', () => {
    const preview = previewStudentStages(stages, { passedStageIds: ['s1', 's2'] })
    expect(preview[2].preview_state).toBe('available')
  })

  it('renders teacher confirmation, re-verification and explicit failure states', () => {
    const preview = previewStudentStages(stages, {
      passedStageIds: ['s1'], confirmedStageIds: ['s2'], reverifyStageIds: [], activeStageId: 's3', activeState: 'not_passed',
    })
    expect(preview[0].preview_state).toBe('program_passed')
    expect(preview[1].preview_state).toBe('teacher_confirmed')
    expect(preview[2].preview_state).toBe('not_passed')
    const stale = previewStudentStages(stages, { passedStageIds: [], reverifyStageIds: ['s1'] })
    expect(stale[0].preview_state).toBe('needs_reverify')
  })

  it('exposes readable labels and stage lookup for cells', () => {
    expect(stageStateLabel('program_passed')).toBe('程序通过')
    const progression = { stages: [{ id: 'stage-1', cell_ids: ['c2'] }] }
    expect(stageForCell(progression, 'c2').id).toBe('stage-1')
    expect(stageForCell(progression, 'c5')).toBeNull()
  })
})

describe('Notebook 数据读取示例与旧路径建议（§4.5）', () => {
  it('maps relative data paths to the read-only /course mount', () => {
    expect(datasetCoursePath('iris.csv')).toBe('/course/iris.csv')
    expect(datasetCoursePath('./iris.csv')).toBe('/course/iris.csv')
    expect(datasetCoursePath('/course/data/iris.csv')).toBe('/course/data/iris.csv')
  })

  it('builds copyable examples per data format', () => {
    expect(datasetReadExample({ path: 'iris.csv' }).code).toContain('pd.read_csv("/course/iris.csv")')
    expect(datasetReadExample({ path: 'features.npy' }).code).toContain('np.load("/course/features.npy", allow_pickle=False)')
    expect(datasetReadExample({ path: 'cat.png' }).code).toContain('Image.open("/course/cat.png")')
    expect(datasetReadExample({ path: 'meta.json' }).code).toContain('json.load')
    expect(datasetReadExample({ path: 'notes.txt' }).code).toContain('open("/course/notes.txt"')
  })

  it('suggests /course paths for legacy relative reads and applies teacher-confirmed fixes', () => {
    const files = [{ id: 1, path: 'iris.csv' }, { id: 2, path: 'data/train.csv' }]
    const suggestions = findDatasetPathSuggestions(cells, files)
    expect(suggestions).toHaveLength(1)
    expect(suggestions[0]).toMatchObject({ cell_id: 'c2', from: './iris.csv', to: '/course/iris.csv' })
    const fixed = applyDatasetPathFix(cells[1].source, suggestions[0].from, suggestions[0].to)
    expect(fixed).toContain('pd.read_csv("/course/iris.csv")')
    expect(fixed).not.toContain('./iris.csv')
  })

  it('does not suggest changes for absolute or remote paths', () => {
    const local = [{ id: 'c1', type: 'code', source: 'pd.read_csv("/course/iris.csv")\nurlopen("https://example.com/a.csv")', order: 0 }]
    expect(findDatasetPathSuggestions(local, [{ path: 'iris.csv' }, { path: 'a.csv' }])).toEqual([])
  })

  it('formats sizes and check summaries', () => {
    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(1536)).toBe('1.5 KiB')
    expect(formatBytes(2 * 1024 * 1024)).toBe('2 MiB')
    expect(checkSummary(defaultStageCheck('numeric_range', { variable: 'n_rows', minimum: 150, maximum: 150 }))).toContain('n_rows')
    expect(checkSummary(defaultStageCheck('array', { expected_length: 150, expected_unique: 3 }))).toContain('150')
  })

  it('maps backend error codes to actionable Chinese messages', () => {
    const error = { response: { data: { detail: { code: 'KERNEL_RECOVERY_REQUIRED' } } } }
    expect(progressionErrorMessage(error)).toContain('一键恢复')
    expect(progressionErrorMessage({ response: { data: { detail: { code: 'STAGE_LOCKED' } } } })).toContain('未解锁')
    expect(progressionErrorMessage({ response: { data: { detail: { code: 'PROGRESSION_REVISION_CONFLICT' } } } })).toContain('刷新')
    expect(progressionErrorMessage({ response: { data: { detail: { code: 'RECORD_REVISION_CONFLICT' } } } })).toContain('刷新')
    expect(progressionErrorMessage({ response: { data: { detail: { code: 'UNKNOWN', message: '自定义错误' } } } })).toBe('自定义错误')
  })

  it('default stages carry a stable id, required flag and empty mapping', () => {
    const stage = defaultStage()
    expect(stage.id).toMatch(/^stage-/)
    expect(stage.required).toBe(true)
    expect(stage.cell_ids).toEqual([])
    expect(stage.report_cell_ids).toEqual([])
  })
})
