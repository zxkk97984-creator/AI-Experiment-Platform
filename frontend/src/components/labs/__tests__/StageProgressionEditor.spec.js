import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
vi.mock('../../../api/labProgression.js', () => ({
  labProgressionAPI: {
    importReferenceNotebook: vi.fn(),
    generateStageChecks: vi.fn(),
  },
}))
import { labProgressionAPI } from '../../../api/labProgression.js'
import StageProgressionEditor from '../StageProgressionEditor.vue'
import { defaultProgression, defaultStage, defaultStageCheck } from '../labProgressionHelpers.js'

const cells = [
  { id: 'c1', type: 'markdown', source: '# 数据读取', order: 0, student_editable: false },
  { id: 'c2', type: 'code', source: 'df = pd.read_csv("/course/iris.csv")', order: 1, student_editable: true },
  { id: 'c3', type: 'code', source: 'n_rows = len(df)', order: 2, student_editable: true },
  { id: 'c4', type: 'markdown', source: '## 分析', order: 3, student_editable: true },
  { id: 'c5', type: 'code', source: 'print("done")', order: 4, student_editable: true },
]

function stageOne() {
  const stage = defaultStage({ id: 'stage-1', title: '数据读取与探索', cell_ids: ['c1', 'c2', 'c3'] })
  const check = defaultStageCheck('numeric_range', {
    id: 'check-1', stage_id: 'stage-1', cell_id: 'c3', variable: 'n_rows', minimum: 150, maximum: 150,
    message_pass: '行数正确', message_fail: '请读取完整 Iris 数据',
  })
  stage.check_ids = ['check-1']
  const progression = defaultProgression()
  progression.stages = [stage]
  progression.checks = [check]
  return progression
}

const wrappers = []
async function setup(options = {}) {
  const model = { value: options.progression === undefined ? stageOne() : options.progression }
  const saveConfig = options.saveConfig || vi.fn().mockResolvedValue(true)
  let wrapper
  wrapper = mount(StageProgressionEditor, {
    props: {
      progression: model.value,
      cells: options.cells || cells,
      kind: 'module',
      entryId: 3,
      baselineStages: options.baselineStages || [],
      saveConfig,
      'onUpdate:progression': (value) => { model.value = value; wrapper.setProps({ progression: value }) },
    },
  })
  wrappers.push(wrapper)
  await flushPromises()
  return { wrapper, model, saveConfig }
}
const button = (wrapper, text) => wrapper.findAll('button').find((item) => item.text().includes(text))

describe('教师端分关编辑（§4.1）', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
  })
  afterEach(() => {
    for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  })

  it('creates a stage from a selected contiguous cell range', async () => {
    const { wrapper, model } = await setup({ progression: defaultProgression() })
    await wrapper.get('select[aria-label="起始单元格"]').setValue(1)
    await wrapper.get('select[aria-label="结束单元格"]').setValue(2)
    await button(wrapper, '建立关卡').trigger('click')
    await flushPromises()
    expect(model.value.stages).toHaveLength(1)
    expect(model.value.stages[0].cell_ids).toEqual(['c2', 'c3'])
    expect(model.value.stages[0].required).toBe(true)
    expect(wrapper.text()).toContain('检查触发块：c3')
  })

  it('blocks overlapping ranges and explains the conflict', async () => {
    const { wrapper } = await setup()
    await wrapper.get('select[aria-label="起始单元格"]').setValue(1)
    await wrapper.get('select[aria-label="结束单元格"]').setValue(2)
    expect(button(wrapper, '建立关卡').element.disabled).toBe(true)
    expect(wrapper.text()).toContain('重叠')
  })

  it('merges adjacent stages and moves their checks', async () => {
    const progression = stageOne()
    const second = defaultStage({ id: 'stage-2', title: '输出验证', cell_ids: ['c4', 'c5'] })
    const secondCheck = defaultStageCheck('stdout', { id: 'check-2', stage_id: 'stage-2', cell_id: 'c5', expected_output: 'done', message_fail: '缺少输出' })
    second.check_ids = ['check-2']
    progression.stages.push(second)
    progression.checks.push(secondCheck)
    const { wrapper, model } = await setup({ progression })
    await button(wrapper, '与下一关合并').trigger('click')
    await flushPromises()
    expect(model.value.stages).toHaveLength(1)
    expect(model.value.stages[0].cell_ids).toEqual(['c1', 'c2', 'c3', 'c4', 'c5'])
    expect(model.value.stages[0].check_ids).toEqual(['check-1', 'check-2'])
    expect(model.value.checks.find((check) => check.id === 'check-2').stage_id).toBe('stage-1')
  })

  it('splits a stage at a position without leaving a code-less side', async () => {
    const { wrapper, model } = await setup()
    await wrapper.get('select[aria-label="拆分位置"]').setValue(2)
    await button(wrapper, '拆分').trigger('click')
    await flushPromises()
    expect(model.value.stages).toHaveLength(2)
    expect(model.value.stages[0].cell_ids).toEqual(['c1', 'c2'])
    expect(model.value.stages[1].cell_ids).toEqual(['c3'])
    expect(model.value.stages[1].required).toBe(true)
  })

  it('toggles required/optional and renders the student status preview', async () => {
    const progression = stageOne()
    const second = defaultStage({ id: 'stage-2', title: '选做：K 值选择', cell_ids: ['c4', 'c5'], required: false })
    progression.stages.push(second)
    const { wrapper, model } = await setup({ progression })
    const requiredSelect = wrapper.findAll('select[aria-label="必做或选做"]')
    await requiredSelect[1].setValue('false')
    expect(model.value.stages[1].required).toBe(false)
    await wrapper.get('select[aria-label="已通过到第几关"]').setValue(1)
    await wrapper.get('select[aria-label="当前关状态"]').setValue('not_passed')
    const previewItems = wrapper.findAll('.student-preview-item')
    expect(previewItems[0].text()).toContain('程序通过')
    expect(previewItems[1].text()).toContain('未通过')
  })

  it('reports invalid cell mapping without blocking draft editing', async () => {
    const progression = stageOne()
    progression.stages[0].cell_ids = ['c1', 'gone-cell']
    const { wrapper } = await setup({ progression })
    const issues = wrapper.emitted('issues').at(-1)[0]
    expect(issues.some((issue) => issue.code === 'STAGE_CELL_MISSING')).toBe(true)
    expect(wrapper.text()).toContain('映射失效')
    expect(wrapper.text()).toContain('发布前需修复')
  })

  it('adds and removes check rules from the stage catalog', async () => {
    const { wrapper, model } = await setup()
    await wrapper.get('select[aria-label="新增检查类型"]').setValue('table')
    await button(wrapper, '添加检查规则').trigger('click')
    await flushPromises()
    expect(model.value.checks).toHaveLength(2)
    const added = model.value.checks.at(-1)
    expect(added.kind).toBe('table')
    expect(added.stage_id).toBe('stage-1')
    expect(model.value.stages[0].check_ids).toContain(added.id)
    const lastRow = wrapper.findAll('.stage-check-row').at(-1)
    await lastRow.findAll('button').find((item) => item.text() === '删除').trigger('click')
    await flushPromises()
    expect(model.value.checks).toHaveLength(1)
    expect(model.value.stages[0].check_ids).not.toContain(added.id)
  })

  it('edits a check rule through StageCheckEditor and keeps the stage link', async () => {
    const { wrapper, model } = await setup()
    await button(wrapper, '编辑规则').trigger('click')
    await flushPromises()
    const editor = wrapper.get('.stage-check-editor')
    await editor.get('input[aria-label="变量名称"]').setValue('row_count')
    expect(model.value.checks[0].variable).toBe('row_count')
    await editor.get('select[aria-label="检查类型"]').setValue('shape')
    await flushPromises()
    expect(model.value.checks[0].kind).toBe('shape')
    expect(model.value.checks[0].stage_id).toBe('stage-1')
    expect(model.value.stages[0].check_ids).toContain('check-1')
  })

  it('converts an answer cell and configures optional scoring and AI feedback', async () => {
    const progression = stageOne()
    progression.stages.push(defaultStage({ id: 'stage-2', title: '选做', required: false, cell_ids: ['c4', 'c5', 'answer'] }))
    const { wrapper, model } = await setup({ progression, cells: [...cells, { id: 'answer', type: 'code', source: '答：', order: 5 }] })
    await button(wrapper, '转为可填写 Markdown 报告格').trigger('click')
    expect(wrapper.emitted('convert-report-cell').at(-1)).toEqual(['answer'])
    expect(model.value.stages[1].report_cell_ids).toContain('answer')
    await button(wrapper, '添加加分项').trigger('click')
    expect(model.value.bonus_criteria[0]).toMatchObject({ stage_id: 'stage-2', max_score: 1 })
    await button(wrapper, '添加反馈维度').trigger('click')
    expect(model.value.feedback.criteria).toHaveLength(1)
  })

  it('reads checker status and reports negative baseline verification', async () => {
    const { wrapper } = await setup({ baselineStages: [{ stage_id: 'stage-1', status: 'passed', negative_verified: true, checks: [{ id: 'c', status: 'passed' }] }] })
    expect(wrapper.text()).toContain('1/1 项通过')
    expect(wrapper.text()).toContain('反例验证已通过')
  })

  it('rejects an optional score total above 100 before rounding the display', async () => {
    const progression = stageOne()
    progression.stages.push(defaultStage({ id: 'stage-2', title: '选做', required: false, cell_ids: ['c4', 'c5'] }))
    progression.bonus_criteria = Array.from({ length: 3 }, (_, i) => ({
      id: `bonus-${i}`, stage_id: 'stage-2', name: `加分项 ${i + 1}`, description: '完成选做任务', max_score: 33.334,
    }))
    const { wrapper } = await setup({ progression })
    expect(wrapper.emitted('issues').at(-1)[0]).toContainEqual(expect.objectContaining({ code: 'BONUS_TOTAL_LIMIT' }))
    expect(wrapper.text()).toContain('选做加分总额不得超过 100 分')
  })

  it('toggles report cells inside the stage', async () => {
    const progression = stageOne()
    progression.stages[0].cell_ids = ['c1', 'c2', 'c3', 'c4']
    const { wrapper, model } = await setup({ progression })
    await wrapper.get('.stage-report input[type="checkbox"]').setValue(true)
    expect(model.value.stages[0].report_cell_ids).toEqual(['c4'])
  })

  it('shows per-stage baseline results when the run reports them', async () => {
    const { wrapper } = await setup({
      baselineStages: [{ stage_id: 'stage-1', status: 'succeeded', elapsed_seconds: 12, checks: [{ id: 'check-1', passed: true }] }],
    })
    expect(wrapper.text()).toContain('参考试跑')
    expect(wrapper.text()).toContain('12 秒')
    expect(wrapper.text()).toContain('1/1 项通过')
  })

  it('imports a reference notebook, shows candidates and confirms the per-stage pairing', async () => {
    labProgressionAPI.importReferenceNotebook.mockResolvedValue({
      data: {
        saved: true,
        cell_count: 3,
        matched_stage_count: 0,
        matched_cell_count: 0,
        reference: {
          status: 'needs_review',
          cell_map: [],
          candidates: [{ cell_id: 'ref-c2', title: '参考：数据读取', similarity: 0.93 }],
        },
      },
    })
    const saveConfig = vi.fn().mockResolvedValue(true)
    const { wrapper, model } = await setup({ saveConfig })
    const file = new File(['{}'], 'reference.ipynb')
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(saveConfig).toHaveBeenCalledOnce()
    expect(labProgressionAPI.importReferenceNotebook).toHaveBeenCalledWith('module', 3, file, null)
    expect(model.value.reference.status).toBe('needs_review')
    expect(model.value.reference.candidates).toEqual([{ cell_id: 'ref-c2', title: '参考：数据读取', similarity: 0.93 }])
    expect(wrapper.emitted('reload')).toBeTruthy()
    expect(wrapper.text()).toContain('待确认参考配对')
    await button(wrapper, '确认配对').trigger('click')
    expect(model.value.reference.cell_map).toEqual([{ stage_id: 'stage-1', reference_cell_ids: ['ref-c2'] }])
    expect(model.value.reference.status).toBe('matched')
  })

  it('applies auto-matched reference cell maps from the backend draft', async () => {
    labProgressionAPI.importReferenceNotebook.mockResolvedValue({
      data: {
        saved: true,
        cell_count: 2,
        matched_stage_count: 1,
        matched_cell_count: 1,
        reference: { status: 'matched', cell_map: [{ stage_id: 'stage-1', reference_cell_ids: ['ref-c2'] }], candidates: [] },
      },
    })
    const { wrapper, model } = await setup()
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [new File(['{}'], 'reference.ipynb')], configurable: true })
    await input.trigger('change')
    await flushPromises()
    expect(model.value.reference.status).toBe('matched')
    expect(model.value.reference.cell_map).toEqual([{ stage_id: 'stage-1', reference_cell_ids: ['ref-c2'] }])
  })

  it('generates draft stage checks and merges them into the catalog', async () => {
    labProgressionAPI.generateStageChecks.mockResolvedValue({
      data: { checks: [{ id: 'gen-1', stage_id: 'stage-1', cell_id: 'c2', kind: 'numeric_range', variable: 'n_rows', minimum: 150, maximum: 150, message_fail: '行数不正确' }] },
    })
    const saveConfig = vi.fn().mockResolvedValue(true)
    const { wrapper, model } = await setup({ saveConfig })
    await button(wrapper, '根据关卡生成检查规则').trigger('click')
    await flushPromises()
    expect(saveConfig).toHaveBeenCalledOnce()
    expect(labProgressionAPI.generateStageChecks).toHaveBeenCalledWith('module', 3, { stage_ids: ['stage-1'], requirements: '' }, null)
    expect(model.value.checks.map((check) => check.id)).toContain('gen-1')
    expect(model.value.stages[0].check_ids).toContain('gen-1')
    expect(wrapper.text()).toContain('已生成 1 条待确认检查规则')
  })

  it('shows rule-generation warning messages for object and legacy string responses', async () => {
    labProgressionAPI.generateStageChecks.mockResolvedValue({ data: {
      checks: [], warnings: [{ code: 'AI_DISABLED', message: '已改用静态推断' }, { code: 'NO_MATCH' }, '请核对目标代码格'],
    } })
    const { wrapper } = await setup()
    await button(wrapper, '根据关卡生成检查规则').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已改用静态推断；NO_MATCH；请核对目标代码格')
    expect(wrapper.text()).not.toContain('[object Object]')
  })

  it('enables and disables progression with explicit confirmation when stages exist', async () => {
    const disabled = await setup({ progression: null })
    await disabled.wrapper.get('.stage-enable input').setValue(true)
    await flushPromises()
    expect(disabled.model.value).not.toBeNull()
    expect(disabled.model.value.schema_version).toBe(1)

    const enabled = await setup()
    await enabled.wrapper.get('.stage-enable input').setValue(false)
    await flushPromises()
    expect(enabled.wrapper.text()).toContain('停用分关学习')
    await button(enabled.wrapper, '停用').trigger('click')
    await flushPromises()
    expect(enabled.model.value).toBeNull()
  })

  it('keeps runtime limits editable and bound to the progression config', async () => {
    const { wrapper, model } = await setup()
    const timeout = wrapper.findAll('input[type="number"]').find((input) => input.element.value === '7200')
    await timeout.setValue(3600)
    expect(model.value.runtime.timeout_seconds).toBe(3600)
  })
})
