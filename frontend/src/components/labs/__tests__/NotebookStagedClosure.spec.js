import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import MarkdownCell from '../../notebook/MarkdownCell.vue'
import LabGradeResult from '../LabGradeResult.vue'
import StageCheckEditor from '../StageCheckEditor.vue'
import StageClassProgressPanel from '../StageClassProgressPanel.vue'
import { defaultStageCheck } from '../labProgressionHelpers.js'
import { labProgressionAPI } from '../../../api/labProgression.js'
import { labsAPI } from '../../../api/labs.js'

vi.mock('../../../api/labProgression.js', () => ({ labProgressionAPI: {
  getClassProgressionSummary: vi.fn(), getProgression: vi.fn(), listAttempts: vi.fn(), decideStage: vi.fn(),
} }))
vi.mock('../../../api/labs.js', () => ({ labsAPI: { uploadCheckScript: vi.fn() } }))

const wrappers = []
function render(component, props) {
  const wrapper = mount(component, { props, global: { stubs: { teleport: true } } })
  wrappers.push(wrapper)
  return wrapper
}
const button = (wrapper, text) => wrapper.findAll('button').find(el => el.text() === text)

describe('Notebook Phase 5 frontend', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
  })
  afterEach(() => { for (const wrapper of wrappers.splice(0)) wrapper.unmount() })

  it('renders referenced bitmaps and ignores an unsupported attachment type', () => {
    const data = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aXicAAAAASUVORK5CYII='
    const wrapper = render(MarkdownCell, { cell: {
      source: '![讲义](attachment:iris%20plot.png) ![旧附件](attachment:old.svg)',
      attachments: { 'iris plot.png': { 'image/png': data }, 'old.svg': { 'image/svg+xml': 'PHN2Zy8+' } },
    } })
    expect(wrapper.get('img[alt="讲义"]').attributes('src')).toBe('data:image/png;base64,' + data)
    expect(wrapper.find('img[alt="旧附件"][src]').exists()).toBe(false)
  })

  it('shows required, optional, and capped grades without replacing the final total', () => {
    const wrapper = render(LabGradeResult, { grade: { total: 100, breakdown: {
      required_score: 96, bonus_score: 8, max_bonus: 12, total_before_cap: 104, cap_applied: true,
      bonus_items: [{ criterion_id: 'bonus-1', name: '拓展分析', score: 8, max_score: 12, reason: '已展示解释' }],
    } } })
    expect(wrapper.text()).toContain('100 / 100')
    expect(wrapper.text()).toContain('必做得分')
    expect(wrapper.text()).toContain('96')
    expect(wrapper.text()).toContain('8 / 12')
    expect(wrapper.text()).toContain('104')
    expect(wrapper.text()).toContain('已展示解释')
    expect(wrapper.text()).toContain('按 100 分封顶')
  })

  it('imports Python check text through the entry-scoped upload API', async () => {
    const file = new File(['print("example")'], 'check.py')
    labsAPI.uploadCheckScript.mockResolvedValue({ data: { script: 'print("example")' } })
    const wrapper = render(StageCheckEditor, {
      modelValue: defaultStageCheck('python', { id: 'check-1', stage_id: 'stage-1' }),
      entryKind: 'lesson', entryId: 3, offeringId: 12,
    })
    const input = wrapper.get('input[type="file"]')
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await flushPromises()
    expect(labsAPI.uploadCheckScript).toHaveBeenCalledWith('lesson', 3, file, 12)
    expect(wrapper.emitted('update:modelValue').at(-1)[0].script).toBe('print("example")')
  })

  it('loads the class grid, student history, and both revision-aware teacher decisions', async () => {
    const stage = { id: 's1', title: '第一关', required: true }
    labProgressionAPI.getClassProgressionSummary.mockResolvedValue({ data: {
      enabled: true, stages: [stage], stage_stats: [{ stage_id: 's1', title: stage.title, passed_count: 0 }],
      students: [{ student_id: 4, real_name: '测试学生', record_id: 20, stages: [{ ...stage, state: 'available' }], passed_required_count: 0, required_total: 1 }],
    } })
    const progress = (state, revision) => ({ data: { enabled: true, record_revision: 3, progression_revision: revision, stages: [{ ...stage, state, checks: [] }] } })
    labProgressionAPI.getProgression.mockResolvedValueOnce(progress('available', 7)).mockResolvedValueOnce(progress('teacher_confirmed', 8)).mockResolvedValue(progress('available', 9))
    const history = items => ({ data: { page: 1, page_size: 20, total: items.length, items } })
    const confirmed = { id: 1, attempt_number: 1, status: 'passed', teacher_decision: { action: 'confirm', reason: '核对测试作答' } }
    const revoked = { id: 2, attempt_number: 2, status: 'superseded', teacher_decision: { action: 'revoke', reason: '按新测试结果撤销' } }
    labProgressionAPI.listAttempts
      .mockResolvedValueOnce(history([]))
      .mockResolvedValueOnce(history([confirmed]))
      .mockResolvedValue(history([revoked, confirmed]))
    labProgressionAPI.decideStage.mockResolvedValue({ data: {} })
    const wrapper = render(StageClassProgressPanel, { offeringId: 12, kind: 'lesson', entryId: 3 })
    await flushPromises()
    expect(labProgressionAPI.getClassProgressionSummary).toHaveBeenCalledWith(12, 'lesson', 3)
    expect(wrapper.get('table').text()).toContain('测试学生')
    await button(wrapper, '测试学生').trigger('click')
    await flushPromises()
    await button(wrapper, '查看尝试历史').trigger('click')
    await flushPromises()
    expect(labProgressionAPI.listAttempts).toHaveBeenCalledWith(20, 's1', { page: 1 })
    await button(wrapper, '确认通过').trigger('click')
    expect(wrapper.get('form button[type="submit"]').element.disabled).toBe(true)
    await wrapper.get('textarea').setValue('核对测试作答')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(labProgressionAPI.decideStage).toHaveBeenNthCalledWith(1, 20, 's1', {
      action: 'confirm', reason: '核对测试作答', expected_record_revision: 3, expected_progression_revision: 7, client_request_id: expect.any(String),
    })
    await button(wrapper, '撤销确认').trigger('click')
    await wrapper.get('textarea').setValue('按新测试结果撤销')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(labProgressionAPI.decideStage).toHaveBeenNthCalledWith(2, 20, 's1', {
      action: 'revoke', reason: '按新测试结果撤销', expected_record_revision: 3, expected_progression_revision: 8, client_request_id: expect.any(String),
    })
    expect(wrapper.text()).toContain('教师确认通过')
    expect(wrapper.text()).toContain('教师撤销确认')
    expect(wrapper.text()).toContain('按新测试结果撤销')
  })
})
