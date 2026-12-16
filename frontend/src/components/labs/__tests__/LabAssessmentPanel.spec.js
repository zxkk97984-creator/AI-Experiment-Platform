import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
vi.mock('../../../api/labs.js', () => ({ labsAPI: { wizard: vi.fn(), saveWizard: vi.fn(), getAssessment: vi.fn(), saveAssessment: vi.fn(), baseline: vi.fn(), publish: vi.fn(), getRun: vi.fn(), generateRubric: vi.fn(), regradeBatch: vi.fn(), getRegradeBatch: vi.fn() } }))
vi.mock('../../../api/experiments.js', () => ({ experimentsAPI: { listSubmissions: vi.fn() } }))
import { experimentsAPI } from '../../../api/experiments.js'
import { labsAPI } from '../../../api/labs.js'
import LabAssessmentPanel from '../LabAssessmentPanel.vue'
import { defaultConfig, rubricErrors } from '../labHelpers.js'
import { normalizeProgression } from '../labProgressionHelpers.js'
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
  it('keeps validated wizard drafts eligible after JSON key reordering but not a change of checks', async () => {
    const config = { ...defaultConfig(), confirmed: true, progression: normalizeProgression(progressionFixture()) }
    const restored = JSON.parse(JSON.stringify(config, (_, value) =>
      value && typeof value === 'object' && !Array.isArray(value)
        ? Object.fromEntries(Object.entries(value).reverse()) : value))
    labsAPI.getAssessment.mockResolvedValue({ data: { draft: { config, status: 'draft', validated: true } } })
    const state = { mode: 'auto', base: 0, step: 4, config: restored }
    labsAPI.wizard.mockResolvedValue({ data: { revision: 1, current: null, state } })
    labsAPI.saveWizard.mockResolvedValue({ data: { revision: 2 } })
    wrapper = mount(LabAssessmentPanel, {
      props: { kind: 'lesson', entryId: 7, wizard: true, saveTemplate: vi.fn(), cells: stageCells },
      global: { stubs: { EnvironmentProfilePicker: true } },
    })
    await flushPromises()
    expect(button('发布实验评测').element.disabled).toBe(false)
    wrapper.findComponent({ name: 'StageProgressionEditor' }).vm.$emit('update:progression',
      progressionFixture({ checks: [{ ...progressionFixture().checks[0], minimum: 149 }] }))
    await flushPromises()
    expect(button('发布实验评测').element.disabled).toBe(true)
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

  const classVersion = {
    id: 7, version: 2, status: 'published', validated: true,
    config: { ...defaultConfig(), requirements: '解释归一化', confirmed: true },
  }

  async function openClass(binding, stubs = {}) {
    labsAPI.getAssessment.mockResolvedValue({ data: { draft: null, published: classVersion, ...binding } })
    wrapper = mount(LabAssessmentPanel, {
      props: { kind: 'module', entryId: 3, offeringId: 11, saveTemplate: vi.fn().mockResolvedValue(true) },
      global: { stubs: { EnvironmentProfilePicker: true, ...stubs } },
    })
    await flushPromises()
  }

  it('本班已生效的版本不能再次发布，也不能开启无目标重评', async () => {
    await openClass({ assessment_id: 7, pending_assessment_id: null })
    expect(wrapper.text()).toContain('本班已生效')
    expect(wrapper.text()).not.toContain('标准重评历史提交')
    expect(button('发布实验评测').element.disabled).toBe(true)
    expect(wrapper.text()).not.toContain('可发布本版标准')
  })

  it('待重评与已生效分开显示，重评完成只更新绑定，不覆盖未保存输入', async () => {
    await openClass({ assessment_id: 5, pending_assessment_id: 7 })
    expect(wrapper.text()).toContain('待重评后生效')
    const regrade = wrapper.getComponent({ name: 'LabRegradeBatch' })
    expect(regrade.props('version')).toBe(2)
    await wrapper.get('textarea').setValue('保留这次备课草稿')
    labsAPI.getAssessment.mockResolvedValueOnce({ data: { published: classVersion, assessment_id: 7, pending_assessment_id: null } })
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { total: 1, items: [
      { id: 13, record_id: 2, entry_type: 'module', entry_id: 3, offering_id: 11, lab_enabled: true },
    ] } })
    labsAPI.regradeBatch.mockResolvedValueOnce({ data: { id: 9, status: 'running' } })
    labsAPI.getRegradeBatch.mockResolvedValueOnce({ data: { id: 9, status: 'succeeded', total: 1, completed: 1 } })
    await button('加载本班全部提交').trigger('click')
    await flushPromises()
    await regrade.get('textarea').setValue('更正测试标签')
    await regrade.findAll('button').find(b => b.text().startsWith('重评已选')).trigger('click')
    await flushPromises()
    expect(labsAPI.regradeBatch).toHaveBeenCalledOnce()
    expect(labsAPI.regradeBatch.mock.calls[0].slice(0, 4)).toEqual(['module', 3, { submission_ids: [13], reason: '更正测试标签' }, 11])
    expect(wrapper.text()).toContain('本班已生效')
    expect(wrapper.text()).not.toContain('标准重评历史提交')
    expect(wrapper.get('textarea').element.value).toBe('保留这次备课草稿')
  })

  it('将本班已核对的目标评测 ID 交给重评组件，刷新后不自动切换到他人刚发布的版本', async () => {
    await openClass({ assessment_id: 5, pending_assessment_id: 7 }, { LabRegradeBatch: {
      props: ['expectedAssessmentId', 'refreshBinding'],
      template: '<button class="refresh-target" @click="refreshBinding">核对目标 {{ expectedAssessmentId }}</button>',
    } })
    expect(wrapper.get('.refresh-target').text()).toBe('核对目标 7')
    await wrapper.get('textarea').setValue('不能丢失的备课修改')
    labsAPI.getAssessment.mockResolvedValueOnce({ data: { published: { ...classVersion, id: 8, version: 3 }, assessment_id: 5, pending_assessment_id: 8 } })
    await wrapper.get('.refresh-target').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('版本不一致')
    expect(wrapper.find('.refresh-target').exists()).toBe(false)
    expect(wrapper.get('textarea').element.value).toBe('不能丢失的备课修改')
    expect(labsAPI.regradeBatch).not.toHaveBeenCalled()
  })

  it('旧接口未返回绑定字段时仍能重评，不把缺失字段误判为已生效', async () => {
    await openClass({})
    expect(wrapper.text()).toContain('标准重评历史提交')
    expect(wrapper.text()).not.toContain('本班已生效')
  })

  it('新版本发布后核对班级绑定；回读失败只重查，不重复发布', async () => {
    await openClass({ draft: { ...classVersion, status: 'draft' }, published: null, assessment_id: 5, pending_assessment_id: null })
    labsAPI.publish.mockResolvedValueOnce({ data: classVersion })
    labsAPI.getAssessment.mockRejectedValueOnce(new Error('offline'))
    await button('发布实验评测').trigger('click')
    await flushPromises()
    expect(labsAPI.publish).toHaveBeenCalledWith('module', 3, 11)
    expect(wrapper.text()).toContain('本班生效状态未确认')
    expect(wrapper.text()).not.toContain('标准重评历史提交')
    labsAPI.getAssessment.mockResolvedValueOnce({ data: { published: classVersion, assessment_id: 5, pending_assessment_id: 7 } })
    await button('刷新生效状态').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('待重评后生效')
    expect(wrapper.text()).toContain('标准重评历史提交')
    expect(labsAPI.publish).toHaveBeenCalledTimes(1)
  })

  it('显示版本与待重评目标不一致时，禁止对错误版本操作', async () => {
    await openClass({ assessment_id: 5, pending_assessment_id: 12 })
    expect(wrapper.text()).toContain('版本不一致')
    expect(wrapper.text()).not.toContain('标准重评历史提交')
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
