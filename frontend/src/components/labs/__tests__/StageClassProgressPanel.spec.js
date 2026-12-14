import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { labProgressionAPI as api } from '../../../api/labProgression.js'
import StageClassProgressPanel from '../StageClassProgressPanel.vue'

vi.mock('../../../api/labProgression.js', () => ({
  labProgressionAPI: {
    getClassProgressionSummary: vi.fn(), getProgression: vi.fn(), listAttempts: vi.fn(), decideStage: vi.fn(),
  },
}))

const stage = { id: 's1', title: '数据检查' }
const progress = (state, rev) => ({ data: {
  enabled: true, record_revision: rev + 2, progression_revision: rev, stages: [{ ...stage, state }],
} })
const history = (number, page = 1) => ({ data: {
  items: [{ id: number, attempt_number: number, status: 'failed' }], page, page_size: 1, total: 2,
} })
const conflict = { response: { status: 409, data: { detail: { message: '进度版本冲突' } } } }
const button = (wrapper, text) => wrapper.findAll('button').find(b => b.text() === text)
async function open(props = { recordId: 20 }) {
  const w = mount(StageClassProgressPanel, { props, global: { stubs: { teleport: true } } })
  await flushPromises()
  if (props.offeringId) {
    await button(w, '测试学生').trigger('click')
    await flushPromises()
  }
  return w
}
async function confirm(w) {
  await button(w, '确认通过').trigger('click')
  await w.get('textarea').setValue('本地复核意见')
  await w.get('form').trigger('submit')
}

describe('教师关卡决定及尝试记录', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.getProgression.mockResolvedValue(progress('available', 7))
    api.getClassProgressionSummary.mockResolvedValue({ data: {
      enabled: true, stages: [stage], students: [{ student_id: 2, record_id: 20, real_name: '测试学生' }],
    } })
  })

  it('版本冲突后保留原因供复制，但须查看新状态并重新选择动作，不能为旧决定换上新版本号', async () => {
    api.getProgression.mockResolvedValueOnce(progress('available', 7)).mockResolvedValue(progress('teacher_confirmed', 8))
    api.listAttempts.mockResolvedValueOnce(history(2)).mockResolvedValue(history(3))
    api.decideStage.mockRejectedValueOnce(conflict).mockResolvedValue({})
    const w = await open({ offeringId: 1, kind: 'lesson', entryId: 2 })
    await button(w, '查看尝试历史').trigger('click')
    await flushPromises()
    await confirm(w)
    await flushPromises()
    expect(w.get('form').text()).toContain('进度版本冲突')
    expect(w.get('textarea').element.value).toBe('本地复核意见')
    expect(w.get('textarea').element.readOnly).toBe(true)
    expect(w.find('button[type=submit]').exists()).toBe(false)
    await w.get('form').trigger('submit')
    expect(api.decideStage).toHaveBeenCalledTimes(1)
    expect(api.getClassProgressionSummary).toHaveBeenCalledTimes(2)
    expect(w.text()).toContain('#3')
    await button(w, '关闭').trigger('click')
    await button(w, '撤销确认').trigger('click')
    expect(w.get('textarea').element.value).toBe('')
    await w.get('textarea').setValue('重新核实后撤销')
    await w.get('form').trigger('submit')
    const [first, second] = api.decideStage.mock.calls
    expect(second[2]).toMatchObject({ action: 'revoke', expected_record_revision: 10, expected_progression_revision: 8 })
    expect(second[2].client_request_id).not.toBe(first[2].client_request_id)
  })

  it('冲突后进度加载失败时移除旧操作，刷新成功后才允许重新决定', async () => {
    api.getProgression.mockResolvedValueOnce(progress('available', 7)).mockRejectedValueOnce(new Error('进度读取失败'))
    api.decideStage.mockRejectedValueOnce(conflict)
    const w = await open()
    await confirm(w)
    await flushPromises()
    expect(w.text()).toContain('进度读取失败')
    expect(w.find('.teacher-stage-list').exists()).toBe(false)
    expect(w.get('textarea').element.value).toBe('本地复核意见')
    await button(w, '关闭').trigger('click')
    await button(w, '刷新').trigger('click')
    await flushPromises()
    expect(button(w, '确认通过').element.disabled).toBe(false)
  })

  it('未确认成功的网络错误允许原样重试，决定编号及版本不变', async () => {
    api.decideStage.mockRejectedValueOnce(new Error('断线')).mockResolvedValue({})
    const w = await open()
    await confirm(w)
    await flushPromises()
    expect(w.get('textarea').element.readOnly).toBe(false)
    await w.get('form').trigger('submit')
    await flushPromises()
    const [first, second] = api.decideStage.mock.calls
    expect(first[2].client_request_id).toBeTruthy()
    expect(second).toEqual(first)
    expect(w.find('form').exists()).toBe(false)
  })

  it('第二页中断重试仍读取第二页', async () => {
    api.listAttempts.mockResolvedValueOnce(history(2)).mockRejectedValueOnce(new Error('断线')).mockResolvedValue(history(1, 2))
    const w = await open()
    await button(w, '查看尝试历史').trigger('click')
    await flushPromises()
    await button(w, '下一页').trigger('click')
    await flushPromises()
    await button(w, '重试').trigger('click')
    await flushPromises()
    expect(api.listAttempts.mock.calls.map(call => call[2].page)).toEqual([1, 2, 2])
    expect(w.text()).toContain('#1')
  })

  it('确认时旧历史请求尚未完成，迟到结果不得覆盖确认后的历史', async () => {
    let complete
    api.listAttempts.mockReturnValueOnce(new Promise(resolve => { complete = resolve })).mockResolvedValue(history(3))
    api.decideStage.mockResolvedValue({})
    const w = await open()
    await button(w, '查看尝试历史').trigger('click')
    await confirm(w)
    await flushPromises()
    complete(history(2))
    await flushPromises()
    expect(w.text()).toContain('#3')
    expect(w.text()).not.toContain('#2')
  })
})
