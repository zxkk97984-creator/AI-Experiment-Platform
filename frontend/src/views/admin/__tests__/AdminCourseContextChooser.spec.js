import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const routeState = vi.hoisted(() => ({ path: '/admin/materials', query: {}, meta: { resourceTab: 'materials' } }))
const routerState = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(() => Promise.resolve()) }))
vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, useRoute: () => routeState, useRouter: () => routerState }
})

const gradebookMock = vi.hoisted(() => ({ offerings: vi.fn() }))
vi.mock('../../../api/gradebook.js', () => ({ gradebookAPI: gradebookMock }))

import AdminCourseContextChooser from '../AdminCourseContextChooser.vue'

const offerings = [
  { id: 11, course_id: 2, course_title: '机器学习导论', class_name: '大数据1班', term_name: '2026 秋季', status: 'active', read_only: false },
  { id: 12, course_id: 2, course_title: '机器学习导论', class_name: '智能2班', term_name: '2026 秋季', status: 'archived', read_only: true },
  { id: 21, course_id: 3, course_title: 'Python 与 AI', class_name: '实验班', term_name: '2026 秋季', status: 'active', read_only: false },
]

function mountChooser() {
  return mount(AdminCourseContextChooser, {
    global: {
      stubs: {
        AppLayout: { template: '<main><slot /></main>' },
        AppIcon: true,
      },
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  routeState.path = '/admin/materials'
  routeState.query = {}
  routeState.meta = { resourceTab: 'materials' }
  gradebookMock.offerings.mockResolvedValue({ data: { items: offerings } })
})

describe('管理员课程资料 / 成绩簿上下文选择', () => {
  it('无上下文时展示明确的课程与教学班选择页，不静默跳回普通课程列表', async () => {
    const wrapper = mountChooser()
    await flushPromises()
    expect(gradebookMock.offerings).toHaveBeenCalledTimes(1)
    expect(wrapper.get('h1').text()).toBe('选择课程资料的教学班')
    expect(wrapper.text()).toContain('先选择课程，再进入对应教学班的资料管理')
    expect(wrapper.text()).toContain('同一课程的教学班共享资料')
    expect(wrapper.text()).toContain('机器学习导论')
    expect(wrapper.text()).toContain('Python 与 AI')
    expect(wrapper.findAll('.context-choice')).toHaveLength(3)
    expect(wrapper.get('.context-choice[data-offering-id="12"]').text()).toContain('只读')
    expect(wrapper.text()).toContain('大数据1班')
    expect(wrapper.text()).toContain('智能2班')
    expect(routerState.push).not.toHaveBeenCalled()
    expect(routerState.replace).not.toHaveBeenCalled()
  })

  it('用户选择教学班后才进入对应课程的资料目标页签', async () => {
    const wrapper = mountChooser()
    await flushPromises()
    await wrapper.get('.context-choice[data-offering-id="21"]').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({
      path: '/admin/courses/3/manage',
      query: { tab: 'materials', offering_id: '21' },
    })
  })

  it('成绩簿入口进入同一选择流程，但目标页签是成绩管理', async () => {
    routeState.path = '/admin/gradebook'
    routeState.meta = { resourceTab: 'grades' }
    const wrapper = mountChooser()
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('选择课程成绩簿的教学班')
    expect(wrapper.text()).toContain('进入对应教学班的成绩管理')
    await wrapper.get('.context-choice[data-offering-id="11"]').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({
      path: '/admin/courses/2/manage',
      query: { tab: 'grades', offering_id: '11' },
    })
  })

  it('携带合法上下文的旧书签直达目标页签，非法组合明确回到课程列表并提示', async () => {
    routeState.query = { course_id: '2', offering_id: '11' }
    const first = mountChooser()
    await flushPromises()
    expect(routerState.replace).toHaveBeenLastCalledWith({
      path: '/admin/courses/2/manage',
      query: { tab: 'materials', offering_id: '11' },
    })
    expect(first.find('.context-chooser').exists()).toBe(false)

    routeState.query = { course_id: '99', offering_id: '11' }
    mountChooser()
    await flushPromises()
    expect(routerState.replace).toHaveBeenLastCalledWith({
      path: '/admin/courses',
      query: { notice: 'invalid-course-context' },
    })
  })

  it('选择列表加载失败有重试，暂无教学班时提供去授课安排的下一步', async () => {
    gradebookMock.offerings.mockRejectedValueOnce(new Error('network'))
    const failed = mountChooser()
    await flushPromises()
    expect(failed.text()).toContain('暂时无法读取课程与教学班')
    await failed.get('.retry-context-options').trigger('click')
    await flushPromises()
    expect(failed.findAll('.context-choice')).toHaveLength(3)
    failed.unmount()

    gradebookMock.offerings.mockResolvedValue({ data: { items: [] } })
    const empty = mountChooser()
    await flushPromises()
    expect(empty.text()).toContain('还没有可选择的授课教学班')
    await empty.get('.go-offerings').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith('/admin/offerings')
  })
})
