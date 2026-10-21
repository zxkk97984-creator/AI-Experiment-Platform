import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import StudentCourseGrades from '../StudentCourseGrades.vue'

const api = vi.hoisted(() => ({ offerings: vi.fn(), read: vi.fn(), snapshots: vi.fn(), snapshot: vi.fn(), export: vi.fn() }))
const navigation = vi.hoisted(() => ({ push: vi.fn(), route: { path: '/student/courses/7', query: { tab: 'grades' } } }))
vi.mock('../../../api/gradebook.js', () => ({ gradebookAPI: api }))
vi.mock('vue-router', () => ({ useRoute: () => navigation.route, useRouter: () => navigation }))
const offering = { id: 42, course_id: 7, course_title: '同名课程', class_name: '一班', term_name: '秋季', read_only: false }
const grade = (score) => ({ id: score, revision: 2, created_at: '2026-10-16T00:00:00Z', payload: {
  config: [{ key: 'regular', title: '平时成绩', weight: '40', columns: [{ key: 'a', title: '作业一', weight: '100' }] }],
  rows: [{ student_id: 1, calculated_score: score, final_score: score, cells: { a: { score, state: 'scored' } } }],
} })
const deferred = () => { let resolve; const promise = new Promise(done => { resolve = done }); return { promise, resolve } }
async function render(props = {}) {
  const wrapper = mount(StudentCourseGrades, { props: { courseId: '7', ...props } })
  await flushPromises(); return wrapper
}

describe('课程内正式成绩', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.offerings.mockResolvedValue({ data: { items: [offering] } })
    api.read.mockResolvedValue({ data: { snapshot: grade(88) } })
    api.snapshots.mockResolvedValue({ data: { items: [] } })
  })
  it('单班自动显示正式总评、分项、占比与版本', async () => {
    const wrapper = await render()
    expect(api.read).toHaveBeenCalledWith('42')
    expect(wrapper.text()).toContain('88')
    expect(wrapper.text()).toContain('平时成绩')
    expect(wrapper.text()).toContain('40%')
    expect(wrapper.text()).toContain('作业一')
    expect(wrapper.text()).toContain('版本 2')
    expect(wrapper.find('select').exists()).toBe(false)
  })
  it('按课程 ID 隔离同名课程，拒绝其他课程班级', async () => {
    api.offerings.mockResolvedValue({ data: { items: [offering, { ...offering, id: 43, course_id: 8 }] } })
    const wrapper = await render({ offeringId: '43' })
    expect(wrapper.get('[role="alert"]').text()).toContain('不属于当前课程')
    expect(api.read).not.toHaveBeenCalled()
  })
  it('多个班级要求选择，并把选择写入当前课程 URL', async () => {
    api.offerings.mockResolvedValue({ data: { items: [offering, { ...offering, id: 43, class_name: '二班' }] } })
    const wrapper = await render()
    expect(api.read).not.toHaveBeenCalled()
    await wrapper.get('select').setValue('43')
    expect(navigation.push).toHaveBeenCalledWith({ path: '/student/courses/7', query: { tab: 'grades', offering_id: '43' } })
    await wrapper.setProps({ offeringId: '43' }); await flushPromises()
    expect(api.read).toHaveBeenCalledWith('43')
  })
  it('未发布时不把最近反馈当正式总评', async () => {
    api.read.mockResolvedValue({ data: { snapshot: null } })
    const wrapper = await render()
    expect(wrapper.text()).toContain('教师尚未发布本班成绩')
    expect(wrapper.find('.grade-summary').exists()).toBe(false)
  })
  it('往期班级保持只读，并显示已发布快照', async () => {
    api.offerings.mockResolvedValue({ data: { items: [{ ...offering, read_only: true }] } })
    const wrapper = await render()
    expect(wrapper.text()).toContain('往期课程成绩，仅供查看')
    expect(wrapper.text()).toContain('88')
    expect(wrapper.text()).not.toContain('发布新成绩')
  })
  it.each([403, 500])('成绩读取错误可重试 (%s)', async status => {
    api.read.mockRejectedValueOnce({ response: { status } })
    const wrapper = await render()
    expect(wrapper.find('[role="alert"]').exists()).toBe(true)
    await wrapper.get('[role="alert"] button').trigger('click'); await flushPromises()
    expect(wrapper.text()).toContain('88')
  })
  it('切换课程后，旧班级的迟到成绩不覆盖新课程', async () => {
    const older = deferred()
    api.read.mockReturnValueOnce(older.promise)
    const wrapper = await render()
    api.offerings.mockResolvedValue({ data: { items: [{ ...offering, id: 43, course_id: 8 }] } })
    api.read.mockResolvedValue({ data: { snapshot: grade(99) } })
    await wrapper.setProps({ courseId: '8' }); await flushPromises()
    older.resolve({ data: { snapshot: grade(11) } }); await flushPromises()
    expect(wrapper.text()).toContain('99')
    expect(wrapper.text()).not.toContain('11')
  })
  it('班级切换期间不接受旧版本的迟到响应', async () => {
    const older = deferred()
    api.snapshots.mockResolvedValue({ data: { items: [{ id: 1, revision: 1 }] } })
    api.snapshot.mockReturnValue(older.promise)
    const wrapper = await render()
    await wrapper.get('li button').trigger('click')
    api.offerings.mockResolvedValue({ data: { items: [{ ...offering, id: 43, course_id: 8 }] } })
    await wrapper.setProps({ courseId: '8' }); await flushPromises()
    older.resolve({ data: grade(11) }); await flushPromises()
    expect(wrapper.text()).toContain('88')
    expect(wrapper.text()).not.toContain('11')
  })
  it('历史班级名已包含学期时不重复拼接', async () => {
    api.offerings.mockResolvedValue({ data: { items: [{ ...offering, class_name: '2026 秋季 · 一班', term_name: '2026 秋季' }] } })
    const wrapper = await render()
    expect(wrapper.text()).toContain('2026 秋季 · 一班')
    expect(wrapper.text()).not.toContain('2026 秋季 · 一班 · 2026 秋季')
  })

})
