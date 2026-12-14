import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
vi.mock('../../../api/labs.js', () => ({ labsAPI: { regradeBatch: vi.fn(), getRegradeBatch: vi.fn() } }))
vi.mock('../../../api/experiments.js', () => ({ experimentsAPI: { listSubmissions: vi.fn() } }))
import { labsAPI } from '../../../api/labs.js'
import { experimentsAPI } from '../../../api/experiments.js'
import { useAuthStore } from '../../../stores/auth.js'
import LabRegradeBatch from '../LabRegradeBatch.vue'
describe('历史重评范围', () => {
  beforeEach(() => { vi.resetAllMocks(); setActivePinia(createPinia()); useAuthStore().user = { role: 'admin' } })
  it('selects all attempts for a student and filters collisions between lesson/module ids', async () => {
    experimentsAPI.listSubmissions.mockResolvedValue({ data: { total: 3, items: [
      { id: 11, record_id: 1, entry_type: 'module', entry_id: 3, student_name: '学生甲' },
      { id: 12, record_id: 1, entry_type: 'module', entry_id: 3, student_name: '学生甲' },
      { id: 13, record_id: 2, entry_type: 'lesson', entry_id: 3, student_name: '其他实验学生' },
    ] } })
    labsAPI.regradeBatch.mockResolvedValue({ data: { id: 9, status: 'running' } })
    labsAPI.getRegradeBatch.mockResolvedValue({ data: { id: 9, status: 'needs_review', total: 2, completed: 1 } })
    const wrapper = mount(LabRegradeBatch, { props: { kind: 'module', entryId: 3, version: 2 } })
    await wrapper.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(1)
    expect(wrapper.text()).toContain('全部 2 次提交')
    await wrapper.find('input[type="checkbox"]').setValue(true)
    await wrapper.find('textarea').setValue('纠正测试集标签')
    await wrapper.findAll('button').at(-1).trigger('click')
    await flushPromises()
    expect(labsAPI.regradeBatch).toHaveBeenCalledWith('module', 3, { submission_ids: [11, 12], reason: '纠正测试集标签' })
    expect(labsAPI.getRegradeBatch).toHaveBeenCalledWith(9)
    expect(wrapper.text()).toContain('需要教师处理，原成绩保留')
    wrapper.unmount()
  })
})

describe('按教学班和评分版本隔离实验批量重评', () => {
  const first = { id: 10, record_id: 7, entry_type: 'module', entry_id: 3, student_name: '学生甲', lab_enabled: true }
  let wrapper
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    useAuthStore().user = { role: 'teacher' }
    experimentsAPI.listSubmissions.mockResolvedValue({ data: { items: [first], total: 1 } })
  })
  afterEach(() => { wrapper?.unmount(); vi.useRealTimers() })

  function open(offeringId = 5) {
    wrapper = mount(LabRegradeBatch, { props: { kind: 'module', entryId: 3, version: 2, offeringId } })
  }
  async function load() {
    await wrapper.get('button').trigger('click')
    await flushPromises()
  }
  async function start() {
    await wrapper.get('textarea').setValue('按更新后的评分标准重评')
    await wrapper.findAll('button').at(-1).trigger('click')
    await flushPromises()
  }

  it('教师在共享实验页只看到班级重评入口说明，不会发起必然被拒的跨班操作', () => {
    open(null)
    expect(wrapper.text()).toContain('教学班')
    expect(wrapper.text()).toContain('实验评分配置')
    expect(wrapper.find('button').exists()).toBe(false)
    expect(experimentsAPI.listSubmissions).not.toHaveBeenCalled()
  })

  it('整班重评跨页只选自动评测的正式提交，保留同一记录的全部尝试', async () => {
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { items: [first, { ...first, id: 12, lab_enabled: false }], total: 4 } })
      .mockResolvedValueOnce({ data: { items: [{ ...first, id: 13 }, { ...first, id: 14, entry_type: 'lesson' }], total: 4 } })
    labsAPI.regradeBatch.mockResolvedValue({ data: { id: 40, status: 'running', submission_ids: [10, 13] } })
    labsAPI.getRegradeBatch.mockResolvedValue({ data: { id: 40, status: 'succeeded', completed: 2, total: 2 } })
    open()
    await load()
    expect(experimentsAPI.listSubmissions).toHaveBeenLastCalledWith(expect.objectContaining({ page: 2, offering_id: 5 }))
    expect(wrapper.text()).toContain('全部 2 次提交')
    await start()
    expect(labsAPI.regradeBatch).toHaveBeenCalledWith('module', 3, { submission_ids: [10, 13], reason: '按更新后的评分标准重评' }, 5)
    expect(wrapper.text()).toContain('已全部完成并发布')
  })

  it('班级重评携带评测 ID 而非版号；目标已变时保留原因、禁止重发并引导刷新', async () => {
    const refreshBinding = vi.fn()
    labsAPI.regradeBatch.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'LAB_TARGET_CHANGED' } } } })
    open()
    await wrapper.setProps({ expectedAssessmentId: 45, refreshBinding })
    await load()
    await start()
    expect(labsAPI.regradeBatch).toHaveBeenCalledWith('module', 3, { submission_ids: [10], reason: '按更新后的评分标准重评' }, 5, 45)
    expect(wrapper.get('[role="alert"]').text()).toContain('目标评分版本已变化')
    expect(wrapper.get('textarea').element.value).toBe('按更新后的评分标准重评')
    expect(wrapper.findAll('button').at(-1).element.disabled).toBe(true)
    await wrapper.findAll('button').at(-1).trigger('click')
    expect(refreshBinding).not.toHaveBeenCalled()
    await wrapper.get('[role="alert"] button').trigger('click')
    expect(refreshBinding).toHaveBeenCalledOnce()
    expect(labsAPI.regradeBatch).toHaveBeenCalledOnce()
    expect(labsAPI.getRegradeBatch).not.toHaveBeenCalled()
    await wrapper.setProps({ expectedAssessmentId: 46 })
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  })

  it('其他 409 冲突保留服务端提示和人工重试入口', async () => {
    labsAPI.regradeBatch.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'LAB_REGRADE_RUNNING', message: '本班已有重评正在执行' } } } })
    open()
    await wrapper.setProps({ expectedAssessmentId: 45 })
    await load()
    await start()
    expect(wrapper.get('[role="alert"]').text()).toBe('本班已有重评正在执行')
    expect(wrapper.findAll('button').at(-1).element.disabled).toBe(false)
  })

  it('管理员在共享实验只保留未分班记录，旧接口未提供班级时明确提示核验', async () => {
    useAuthStore().user = { role: 'admin' }
    experimentsAPI.listSubmissions.mockResolvedValue({ data: { total: 3, items: [
      first, { ...first, id: 11, record_id: 8, offering_id: null, student_name: '未分班同学' },
      { ...first, id: 12, record_id: 9, offering_id: 15, student_name: '已分班同学' },
    ] } })
    open(null)
    await load()
    expect(wrapper.text()).toContain('未分班同学')
    expect(wrapper.text()).not.toContain('已分班同学')
    expect(wrapper.text()).toContain('未返回班级')
    await wrapper.get('input[type="checkbox"]').setValue(true)
    await wrapper.get('input[placeholder]').setValue('其他同学')
    expect(wrapper.find('textarea').exists()).toBe(false)
  })

  it('分页枚举不完整或出现重复提交时拒绝按部分名单重评', async () => {
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { items: [first], total: 2 } })
      .mockResolvedValueOnce({ data: { items: [first], total: 2 } })
    open()
    await load()
    expect(wrapper.get('[role="alert"]').text()).toContain('重新加载')
    expect(wrapper.find('textarea').exists()).toBe(false)
  })

  it('切换班级后忽略旧分页，发布新版本后清除原选择和原因', async () => {
    let finish
    experimentsAPI.listSubmissions.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    open()
    await load()
    await wrapper.setProps({ offeringId: 6 })
    finish({ data: { items: [first], total: 1 } })
    await flushPromises()
    expect(wrapper.text()).not.toContain('学生甲')
    await load()
    await wrapper.get('textarea').setValue('上一次说明')
    await wrapper.setProps({ version: 3 })
    expect(wrapper.find('textarea').exists()).toBe(false)
    await load()
    expect(wrapper.get('textarea').element.value).toBe('')
  })

  it('换版本后丢弃在途批次回执，不对已离开的班级启动轮询', async () => {
    let finish
    labsAPI.regradeBatch.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    open()
    await load()
    await start()
    await wrapper.setProps({ version: 3 })
    finish({ data: { id: 40, status: 'running' } })
    await flushPromises()
    expect(labsAPI.getRegradeBatch).not.toHaveBeenCalled()
    expect(wrapper.text()).not.toContain('重评进度')
  })

  it('进度临时不可用仍保留批次与总数，重查恢复时清除错误，进行中禁止重复发起', async () => {
    vi.useFakeTimers()
    labsAPI.regradeBatch.mockResolvedValue({ data: { id: 40, status: 'running', submission_ids: [10] } })
    labsAPI.getRegradeBatch.mockRejectedValueOnce(new Error('暂时不可用'))
      .mockResolvedValueOnce({ data: { id: 40, status: 'running', completed: 0, total: 1 } })
      .mockResolvedValueOnce({ data: { id: 40, status: 'succeeded', completed: 1, total: 1 } })
    open()
    await load()
    await start()
    expect(wrapper.get('[role="alert"]').text()).toContain('暂时不可用')
    expect(wrapper.get('[role="status"]').text()).toContain('0/1')
    expect(wrapper.get('button').element.disabled).toBe(true)
    await wrapper.get('[role="status"] button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[role="alert"]').exists()).toBe(false)
    await vi.advanceTimersByTimeAsync(5000)
    expect(wrapper.text()).toContain('已全部完成并发布')
    expect(labsAPI.regradeBatch).toHaveBeenCalledTimes(1)
  })
})
