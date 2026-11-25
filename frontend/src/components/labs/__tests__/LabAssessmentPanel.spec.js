import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
vi.mock('../../../api/labs.js', () => ({ labsAPI: { getAssessment: vi.fn(), saveAssessment: vi.fn(), baseline: vi.fn(), publish: vi.fn(), getRun: vi.fn(), generateRubric: vi.fn() } }))
import { labsAPI } from '../../../api/labs.js'
import LabAssessmentPanel from '../LabAssessmentPanel.vue'
import { defaultConfig, rubricErrors } from '../labHelpers.js'
let wrapper
let saveTemplate
const button = text => wrapper.findAll('button').find(b => b.text() === text)
const stageCells = [
  { id: 'c1', type: 'markdown', source: '# 数据读取', order: 0, student_editable: false },
  { id: 'c2', type: 'code', source: 'df = pd.read_csv(0)', order: 1, student_editable: true },
  { id: 'c3', type: 'code', source: 'n_rows = len(df)', order: 2, student_editable: true },
]
function progressionFixture(overrides = {}) {
  const stage = { id: 'stage-1', title: '数据读取与探索', cell_ids: ['c1', 'c2', 'c3'], required: true, check_ids: ['check-1'], report_cell_ids: [], timeout_seconds: null }
  return {
    schema_version: 1,
    mode: 'linear',
    stages: [stage],
    checks: [{
      id: 'check-1', stage_id: 'stage-1', cell_id: 'c3', kind: 'numeric_range', required: true,
      variable: 'n_rows', minimum: 150, maximum: 150, message_pass: '行数正确', message_fail: '请读取完整 Iris 数据',
      student_hint: '', tolerance: 0.000001, shape: [], expected_output: '', stdout_mode: 'exact',
      table_columns: [], minimum_rows: null, maximum_rows: null, expected_dtypes: {}, array_kind: 'values',
      expected_length: null, expected_unique: null, plot_kind: 'image', expected_annotations: [], script: '',
    }],
    feedback: { enabled: false, criteria: [] },
    bonus_criteria: [],
    runtime: { timeout_seconds: 7200, idle_reclaim_seconds: 900, device: 'cpu', environment_version_id: null },
    reference: { status: 'pending', cell_map: [], candidates: [] },
    ...overrides,
  }
}
async function setup({ confirmed = true, validated = false, config: configOverrides = {}, cells = [] } = {}) {
  const config = { ...defaultConfig(), requirements: '用函数实现归一化并解释结果', confirmed, ...configOverrides }
  const assessment = { id: 4, version: 1, config, status: 'draft', validated }
  labsAPI.getAssessment.mockResolvedValue({ data: { draft: assessment, published: null } })
  labsAPI.saveAssessment.mockImplementation(async (_kind, _id, next) => ({ data: { ...assessment, config: next } }))
  saveTemplate = vi.fn().mockResolvedValue(true)
  wrapper = mount(LabAssessmentPanel, { props: { kind: 'module', entryId: 3, saveTemplate, cells }, global: { stubs: { EnvironmentProfilePicker: true } } })
  await flushPromises()
}
describe('实验备课发布门禁', () => {
  beforeEach(() => { vi.resetAllMocks(); setActivePinia(createPinia()) })
  afterEach(() => wrapper?.unmount())
  it('requires explicit teacher confirmation before reference evaluation', async () => {
    await setup({ confirmed: false })
    expect(button('保存并参考试跑').element.disabled).toBe(true)
    expect(button('发布实验评测').element.disabled).toBe(true)
  })
  it('saves notebook and assessment before enqueuing a baseline', async () => {
    await setup()
    labsAPI.baseline.mockResolvedValue({ data: { id: 19, kind: 'baseline', status: 'queued' } })
    await button('保存并参考试跑').trigger('click')
    await flushPromises()
    expect(saveTemplate).toHaveBeenCalledOnce()
    expect(labsAPI.saveAssessment).toHaveBeenCalledWith('module', 3, expect.objectContaining({ confirmed: true }))
    expect(saveTemplate.mock.invocationCallOrder[0]).toBeLessThan(labsAPI.saveAssessment.mock.invocationCallOrder[0])
    expect(labsAPI.saveAssessment.mock.invocationCallOrder[0]).toBeLessThan(labsAPI.baseline.mock.invocationCallOrder[0])
    expect(labsAPI.publish).not.toHaveBeenCalled()
  })
  it('does not enqueue the reference run when notebook save has failed', async () => {
    await setup()
    saveTemplate.mockResolvedValue(false)
    await button('保存并参考试跑').trigger('click')
    await flushPromises()
    expect(labsAPI.baseline).not.toHaveBeenCalled()
    expect(labsAPI.saveAssessment).not.toHaveBeenCalled()
  })
  it('invalidates publication eligibility when teacher edits a validated rubric', async () => {
    await setup({ validated: true })
    expect(button('发布实验评测').element.disabled).toBe(false)
    await wrapper.find('textarea').setValue('新的算法要求')
    expect(button('发布实验评测').element.disabled).toBe(true)
  })
  it('keeps an altered notebook ineligible even after the ordinary toolbar saves it', async () => {
    await setup({ validated: true })
    await wrapper.setProps({ templateSignature: 'new-notebook-content', templateDirty: false })
    expect(button('发布实验评测').element.disabled).toBe(true)
  })
  it('never exposes a blank replacement form after failing to load an existing draft', async () => {
    labsAPI.getAssessment.mockRejectedValue(new Error('网络断开'))
    wrapper = mount(LabAssessmentPanel, { props: { kind: 'module', entryId: 3, saveTemplate: vi.fn() }, global: { stubs: { EnvironmentProfilePicker: true } } })
    await flushPromises()
    expect(wrapper.find('form').exists()).toBe(false)
    expect(wrapper.get('[role="alert"]').text()).toContain('网络断开')
  })
  it('requires all AI levels to span zero through the criterion maximum', () => {
    const config = defaultConfig()
    config.criteria[0].levels[0].points = 1
    expect(rubricErrors(config)).toContain('实现与训练方法的等级须包含零分与满分')
  })
  it('renders the staged-learning and notebook-data entries for notebook experiments', async () => {
    await setup()
    expect(wrapper.text()).toContain('5. 分关学习与逐关检查')
    expect(wrapper.text()).toContain('Notebook 教学数据')
    expect(wrapper.text()).toContain('启用分关学习')
  })

  it('saves an invalid stage mapping as a draft but blocks reference runs and publication', async () => {
    const broken = progressionFixture({ stages: [{ ...progressionFixture().stages[0], cell_ids: ['c1', 'gone-cell'] }] })
    await setup({ validated: true, config: { progression: broken }, cells: stageCells })
    await flushPromises()
    expect(wrapper.text()).toContain('映射失效')
    expect(wrapper.text()).toContain('分关配置有')
    expect(button('发布实验评测').element.disabled).toBe(true)
    expect(button('保存并参考试跑').element.disabled).toBe(true)
    // 失效映射仍允许保存草稿
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(labsAPI.saveAssessment).toHaveBeenCalled()
  })

  it('saves the progression contract through the existing assessment PUT', async () => {
    const progression = progressionFixture()
    await setup({ config: { progression }, cells: stageCells })
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(labsAPI.saveAssessment).toHaveBeenCalledWith('module', 3, expect.objectContaining({
      progression: expect.objectContaining({
        schema_version: 1,
        mode: 'linear',
        stages: [expect.objectContaining({ id: 'stage-1', cell_ids: ['c1', 'c2', 'c3'], required: true })],
        checks: [expect.objectContaining({ id: 'check-1', kind: 'numeric_range', cell_id: 'c3' })],
      }),
    }))
  })

  it('publishes only when the staged configuration has no blocking issues', async () => {
    const progression = progressionFixture()
    await setup({ validated: true, config: { progression }, cells: stageCells })
    await flushPromises()
    expect(wrapper.text()).not.toContain('分关配置有')
    expect(button('发布实验评测').element.disabled).toBe(false)
  })

  it('uses class assessment routes and keeps shared content controls unavailable', async () => {
    const config = { ...defaultConfig(), confirmed: true }
    labsAPI.getAssessment.mockResolvedValue({ data: { draft: { id: 5, version: 1, config, status: 'draft', validated: false }, published: null } })
    wrapper = mount(LabAssessmentPanel, { props: { kind: 'module', entryId: 3, offeringId: 11, saveTemplate: vi.fn().mockResolvedValue(true) }, global: { stubs: { EnvironmentProfilePicker: true } } })
    await flushPromises()
    expect(labsAPI.getAssessment).toHaveBeenCalledWith('module', 3, 11)
    expect(button('AI 生成量表').element.disabled).toBe(true)
    expect(button('使用内置教学模板')).toBeUndefined()
    expect(wrapper.find('select').element.disabled).toBe(true)
  })
})
