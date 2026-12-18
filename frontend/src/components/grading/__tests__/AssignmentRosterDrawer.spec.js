import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const workflow = vi.hoisted(() => ({ roster: vi.fn(), exportRoster: vi.fn() }))
const showToast = vi.hoisted(() => vi.fn())
vi.mock('../assignmentWorkflowApi.js', () => ({
  assignmentWorkflowApi: workflow,
  isNotFound: (error) => error?.response?.status === 404 || error?.response?.status === 405,
}))
vi.mock('../../../api/assignments.js', () => ({ assignmentsAPI: { getQuestions: vi.fn() } }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: { students: vi.fn() } }))
vi.mock('../../../api/judge.js', () => ({ judgeAPI: { list: vi.fn() } }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast }) }))

import { assignmentsAPI } from '../../../api/assignments.js'
import { offeringsAPI } from '../../../api/offerings.js'
import { judgeAPI } from '../../../api/judge.js'
import AssignmentRosterDrawer from '../AssignmentRosterDrawer.vue'

const assignment = {
  id: 7, title: '向量标准化', status: 'published', offering_id: 5, due_at: '2026-12-22T07:59:00Z',
  audience_mode: 'all_enrolled', audience_class_ids: [], whitelist_student_ids: [], excluded_student_ids: [],
}
const wrappers = []
function mountDrawer(props = {}) {
  const wrapper = mount(AssignmentRosterDrawer, {
    attachTo: document.body,
    props: { modelValue: true, assignment, initialGroup: 'completed', ...props },
    global: { stubs: { Teleport: true } },
  })
  wrappers.push(wrapper)
  return wrapper
}
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  document.body.innerHTML = ''
})
beforeEach(() => {
  vi.clearAllMocks()
  workflow.roster.mockRejectedValue({ response: { status: 404 } })
  offeringsAPI.students.mockResolvedValue({ data: { items: [
    { id: 1, real_name: '甲同学', student_no: '20260001', status: 'active' },
    { id: 2, real_name: '乙同学', student_no: '20260002', status: 'active' },
    { id: 3, real_name: '退课同学', student_no: '20260003', status: 'removed' },
  ] } })
  assignmentsAPI.getQuestions.mockResolvedValue({ data: { items: [
    { id: 11, title: '去重' }, { id: 12, title: '两数之和' },
  ] } })
  judgeAPI.list.mockResolvedValue({ data: { total: 3, items: [
    { id: 1, student_id: 1, question_id: 11, status: 'finished', created_at: '2026-12-20T01:00:00Z' },
    { id: 2, student_id: 1, question_id: 12, status: 'finished', created_at: '2026-12-20T02:00:00Z' },
    { id: 3, student_id: 2, question_id: 11, status: 'finished', grading_status: 'system_error', created_at: '2026-12-20T03:00:00Z' },
  ] } })
})

describe('AssignmentRosterDrawer 旧结构兼容回退（后端名单接口 404 时）', () => {
  it('用授课班学生 + 题目 + 既有提交记录拼装整班分母与分组，并保留缺题/最后提交/异常标记', async () => {
    const wrapper = mountDrawer({ initialGroup: 'completed' })
    await flushPromises()
    expect(workflow.roster).toHaveBeenCalledWith(7, { page: 1, page_size: 10, group: 'completed' })
    expect(offeringsAPI.students).toHaveBeenCalledWith(5)
    expect(assignmentsAPI.getQuestions).toHaveBeenCalledWith(7)
    expect(judgeAPI.list).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    const text = wrapper.text()
    expect(text).toContain('整班分母 2 人')
    expect(text).toContain('全部 2')
    expect(text).toContain('已交齐 1')
    expect(text).toContain('部分提交 1')
    expect(text).toContain('判题异常 1')
    expect(text).toContain('甲同学')
    expect(text).toContain('2/2')
    expect(text).not.toContain('退课同学')
    // 切到异常分组：乙同学属于部分提交，同时带判题异常交叉标记
    await wrapper.get('.roster-tab[data-group="anomaly"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('乙同学')
    expect(wrapper.text()).toContain('1/2')
    expect(wrapper.text()).toContain('缺：两数之和')
    expect(wrapper.text()).toContain('判题异常')
    expect(wrapper.text()).not.toContain('甲同学')
    // 切到已完成分组
    await wrapper.get('.roster-tab[data-group="completed"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('甲同学')
    expect(wrapper.text()).toContain('最后提交：2026-12-20 10:00')
  })

  it('本地模式下导出当前分组全部名单（不受当前页大小限制）并真实下载', async () => {
    const originals = { create: URL.createObjectURL, revoke: URL.revokeObjectURL, click: HTMLAnchorElement.prototype.click }
    URL.createObjectURL = vi.fn(() => 'blob:legacy-roster')
    URL.revokeObjectURL = vi.fn()
    let clicked = null
    HTMLAnchorElement.prototype.click = function click() { clicked = { href: this.href, download: this.download } }
    try {
      const wrapper = mountDrawer({ initialGroup: 'partial' })
      await flushPromises()
      expect(wrapper.text()).toContain('乙同学')
      await wrapper.findAll('.ta-drawer-foot button').find((b) => b.text().includes('导出当前名单')).trigger('click')
      await flushPromises()
      expect(URL.createObjectURL).toHaveBeenCalled()
      expect(URL.createObjectURL.mock.calls[0][0]).toBeInstanceOf(Blob)
      expect(clicked).toMatchObject({ href: 'blob:legacy-roster' })
      expect(clicked.download).toContain('部分提交名单.csv')
      expect(wrapper.text()).toContain('已导出当前名单')
    } finally {
      URL.createObjectURL = originals.create
      URL.revokeObjectURL = originals.revoke
      HTMLAnchorElement.prototype.click = originals.click
    }
  })
})
