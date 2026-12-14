import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { labsAPI } from '../../../api/labs.js'
import { labProgressionAPI } from '../../../api/labProgression.js'
import LabAssessmentPanel from '../LabAssessmentPanel.vue'
import { clone, defaultConfig } from '../labHelpers.js'
import { defaultProgression, defaultStage, defaultStageCheck } from '../labProgressionHelpers.js'

vi.mock('../../../api/labs.js', () => ({
  labsAPI: { getAssessment: vi.fn(), saveAssessment: vi.fn(), wizard: vi.fn(), saveWizard: vi.fn() },
}))
vi.mock('../../../api/labProgression.js', () => ({
  labProgressionAPI: { importReferenceNotebook: vi.fn(), generateStageChecks: vi.fn() },
}))

const cells = [{ id: 'c1', type: 'code', source: '# 示例', order: 0, student_editable: true }]
const imported = [{ ...cells[0], source: 'result = 2' }]
const reference = {
  status: 'matched', cell_map: [{ stage_id: 's1', reference_cell_ids: ['c1'] }], candidates: [],
}
const button = (w, label) => w.findAll('button').find(b => b.text() === label)
let wrapper, wizard, draft
async function open() {
  wrapper = mount(LabAssessmentPanel, {
    props: { wizard: true, kind: 'module', entryId: 1, cells, saveTemplate: vi.fn().mockResolvedValue(true) },
    global: { stubs: { EnvironmentProfilePicker: true } },
  })
  await flushPromises()
  return wrapper
}
async function upload(w) {
  const input = w.get('.stage-reference-import input[type=file]')
  Object.defineProperty(input.element, 'files', { value: [new File(['{}'], 'reference.ipynb')] })
  await input.trigger('change')
  await flushPromises()
}
function importReference() {
  draft = clone(draft)
  draft.config.reference_cells = clone(imported)
  draft.config.progression.reference = clone(reference)
  return { data: { saved: true, cell_count: 1, matched_cell_count: 1, reference: clone(reference) } }
}

describe('分关参考 Notebook 与实验向导同步', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    const progression = defaultProgression({
      reference: null,
      stages: [defaultStage({ id: 's1', title: '数据检查', cell_ids: ['c1'], check_ids: ['k1'] })],
      checks: [defaultStageCheck('numeric_range', { id: 'k1', stage_id: 's1', cell_id: 'c1' })],
    })
    const config = { ...defaultConfig(), requirements: '保留教学要求', progression, confirmed: true }
    wizard = { revision: 1, current: 1, state: { step: 3, base: 1, mode: 'auto', config } }
    draft = { id: 8, config: clone(config), status: 'draft' }
    labsAPI.getAssessment.mockImplementation(async () => ({ data: { draft: clone(draft) } }))
    labsAPI.wizard.mockImplementation(async () => ({ data: clone(wizard) }))
    labsAPI.saveWizard.mockImplementation(async (kind, id, payload) => {
      wizard = { ...wizard, revision: payload.revision + 1, state: clone(payload.state) }
      return { data: { revision: wizard.revision } }
    })
    labsAPI.saveAssessment.mockImplementation(async (kind, id, payload) => {
      draft = { ...draft, config: clone(payload) }
      return { data: clone(draft) }
    })
    labProgressionAPI.importReferenceNotebook.mockImplementation(importReference)
    labProgressionAPI.generateStageChecks.mockResolvedValue({ data: { checks: [] } })
  })
  afterEach(() => wrapper?.unmount())

  it('上传后将服务端参考代码和映射一起带入向导，下一次保存不能清空参考解答', async () => {
    const w = await open()
    await upload(w)
    expect(labProgressionAPI.importReferenceNotebook).toHaveBeenCalledOnce()
    expect(w.get('.stage-reference-import').text()).toContain('参考配对完整')
    expect(wizard.state.config.reference_cells).toEqual(imported)
    expect(wizard.state.config.progression.reference).toEqual(reference)
    expect(wizard.state.config.requirements).toBe('保留教学要求')
    await button(w, '根据关卡生成检查规则').trigger('click')
    await flushPromises()
    expect(labsAPI.saveAssessment).toHaveBeenCalledTimes(2)
    expect(draft.config.reference_cells).toEqual(imported)
  })

  it('回读失败阻止旧草稿覆盖已落库内容，重试只读清单，不重复上传', async () => {
    const w = await open()
    labsAPI.getAssessment.mockRejectedValueOnce(new Error('回读断线'))
    await upload(w)
    expect(w.text()).toContain('回读断线')
    expect(w.get('fieldset.lab-form').element.disabled).toBe(true)
    await button(w, '重新读取参考实现').trigger('click')
    await flushPromises()
    expect(w.get('fieldset.lab-form').element.disabled).toBe(false)
    expect(wizard.state.config.reference_cells).toEqual(imported)
    expect(labProgressionAPI.importReferenceNotebook).toHaveBeenCalledOnce()
    expect(labsAPI.saveAssessment).toHaveBeenCalledOnce()
  })

  it('参考请求期间不能切换步骤、保存旧表单或关闭向导', async () => {
    const w = await open()
    let finish
    labProgressionAPI.importReferenceNotebook.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    await upload(w)
    expect(w.get('fieldset.lab-form').element.disabled).toBe(true)
    expect(button(w, '保存草稿').element.disabled).toBe(true)
    expect(button(w, '上一步').element.disabled).toBe(true)
    expect(await w.vm.close()).toBe(false)
    finish(importReference())
    await flushPromises()
    expect(await w.vm.close()).toBe(true)
  })

  it('没有导入参考映射时也能刷新状态及完整移除关卡和检查', async () => {
    const w = await open()
    await button(w, '刷新配对状态').trigger('click')
    await button(w, '删除关卡').trigger('click')
    expect(w.find('.stage-card').exists()).toBe(false)
    await button(w, '保存草稿').trigger('click')
    await flushPromises()
    expect(wizard.state.config.progression.stages).toEqual([])
    expect(wizard.state.config.progression.checks).toEqual([])
  })

  it('回读时若已有不同评测草稿，阻止把其他版本的实现放进当前向导', async () => {
    const w = await open()
    labProgressionAPI.importReferenceNotebook.mockImplementationOnce(() => {
      const result = importReference()
      draft.id = 19
      return result
    })
    await upload(w)
    expect(w.text()).toContain('评测草稿已变化')
    expect(w.get('fieldset.lab-form').element.disabled).toBe(true)
    expect(wizard.state.config.reference_cells).toHaveLength(0)
    expect(await w.vm.close()).toBe(false)
  })

  it('未设置参考映射时合并两关不残留第二关', async () => {
    const progress = wizard.state.config.progression
    progress.stages.push(defaultStage({ id: 's2', title: '复查', cell_ids: ['c2'], check_ids: [] }))
    const w = await open()
    await w.setProps({ cells: [...cells, { ...cells[0], id: 'c2', order: 1 }] })
    await button(w, '与下一关合并').trigger('click')
    expect(w.findAll('.stage-card')).toHaveLength(1)
    await button(w, '保存草稿').trigger('click')
    await flushPromises()
    expect(wizard.state.config.progression.stages[0].cell_ids).toEqual(['c1', 'c2'])
  })
})
