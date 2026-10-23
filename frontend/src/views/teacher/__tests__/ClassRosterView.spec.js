import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const toast = vi.hoisted(() => vi.fn())
const api = vi.hoisted(() => ({ list: vi.fn(), students: vi.fn() }))
vi.mock('../../../api/offerings.js', () => ({ offeringsAPI: api }))
vi.mock('../../../stores/app.js', () => ({ useAppStore: () => ({ showToast: toast }) }))

import ClassRosterView from '../ClassRosterView.vue'

const offerings = [
  { id: 11, course_title: 'Python 程序设计', class_name: 'Python A班', code: 'PY-A', term_name: '2026 秋季', student_count: 2, status: 'active' },
  { id: 12, course_title: '数据库原理', class_name: '数据库 B班', code: 'DB-B', term_name: '2026 秋季', student_count: 1, status: 'active' },
]
const students = [
  { id: 1, real_name: '甲同学', student_no: '20240001', status: 'active' },
  { id: 2, real_name: '乙同学', student_no: '20240002', status: 'active' },
]

function mountPage() {
  return mount(ClassRosterView, { global: { stubs: { AppLayout: { template: '<div><slot /></div>' }, AppIcon: true } } })
}

describe('教师课程教学班名单', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    api.list.mockResolvedValue({ data: { items: offerings } })
    api.students.mockImplementation(id => Promise.resolve({ data: { items: Number(id) === 11 ? students : [students[0]] } }))
  })

  it('只读取教师自己的课程教学班与独立授课名单', async () => {
    const wrapper = mountPage(); await flushPromises()
    expect(api.list).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    expect(api.students).toHaveBeenCalledWith(11)
    expect(wrapper.text()).toContain('Python 程序设计 · Python A班')
    expect(wrapper.text()).toContain('2026 秋季 · PY-A · 2 人')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    await wrapper.findAll('.class-row')[1].trigger('click'); await flushPromises()
    expect(api.students).toHaveBeenLastCalledWith(12)
    expect(wrapper.text()).toContain('数据库原理 · 数据库 B班')
  })

  it('搜索在当前授课名单内完成，不请求其他班级或旧教学班', async () => {
    const wrapper = mountPage(); await flushPromises()
    await wrapper.get('input[placeholder="搜索姓名、学号或账号"]').setValue('20240002')
    await wrapper.get('input[placeholder="搜索姓名、学号或账号"]').trigger('keyup.enter')
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.text()).toContain('乙同学')
    expect(api.students).toHaveBeenCalledTimes(1)
  })
})
