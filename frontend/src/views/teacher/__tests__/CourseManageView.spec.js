/** 课程管理页 CourseManageView 组件测试：列表加载、真实分页控件、筛选复位、创建课程 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { enableAutoUnmount, mount, flushPromises } from '@vue/test-utils'

enableAutoUnmount(afterEach)

const showToastMock = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
  createRouter: vi.fn(() => ({
    beforeEach: vi.fn(),
    afterEach: vi.fn(),
    beforeResolve: vi.fn(),
    push: pushMock,
    replace: vi.fn(),
    currentRoute: { value: { path: '/teacher/courses' } },
  })),
  createWebHistory: vi.fn(() => ({})),
}))

vi.mock('../../../api/courses', () => ({
  coursesAPI: { list: vi.fn(), create: vi.fn(), update: vi.fn() },
}))

vi.mock('../../../api/academics', () => ({
  academicsAPI: { listTerms: vi.fn() },
}))

vi.mock('../../../stores/app', () => ({
  useAppStore: () => ({ showToast: showToastMock }),
}))

import { coursesAPI } from '../../../api/courses.js'
import { academicsAPI } from '../../../api/academics.js'

function makeCourses(count) {
  return Array.from({ length: count }, (_, index) => ({
    id: index + 1,
    title: `课程 ${index + 1}`,
    description: `简介 ${index + 1}`,
    status: 'published',
    academic_term: { id: 1, name: '2026 秋' },
    teaching_classes: [{ id: 1, name: '软件 2601 班' }],
    chapter_count: 3,
    lesson_count: 8,
    student_count: 30,
    updated_at: `2026-08-0${(index % 9) + 1}T08:00:00Z`,
  }))
}

async function mountPage() {
  const mod = await import('../CourseManageView.vue')
  return mount(mod.default, {
    global: {
      stubs: {
        AppLayout: { template: '<div><slot /></div>' },
        CourseCreateModal: {
          emits: ['created'],
          template: '<div data-testid="course-create-modal"><button type="button" @click="$emit(\'created\', { id: 13 })">创建完成</button></div>',
        },
      },
    },
  })
}

describe('课程管理页 CourseManageView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    academicsAPI.listTerms.mockResolvedValue({ data: { items: [] } })
    coursesAPI.list.mockResolvedValue({ data: { items: [], total: 0, summary: {} } })
  })

  it('12 门课程分两页展示：第 1 页 10 行，点「第 2 页」后 2 行', async () => {
    coursesAPI.list.mockImplementation(({ page }) => Promise.resolve({
      data: {
        items: page === 2 ? makeCourses(2).map((course, index) => ({ ...course, id: index + 11 })) : makeCourses(10),
        total: 12,
        summary: { total: 12, published: 12, draft: 0, archived: 0 },
      },
    }))
    const wrapper = await mountPage()
    await flushPromises()

    expect(wrapper.findAll('tbody tr')).toHaveLength(10)
    expect(wrapper.find('footer.pagination-bar').text()).toContain('共 12 条')

    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
  })

  it('切换筛选条件后回到第 1 页', async () => {
    coursesAPI.list.mockImplementation(({ page }) => Promise.resolve({
      data: { items: page === 2 ? makeCourses(2) : makeCourses(10), total: 12, summary: { total: 12, published: 12 } },
    }))
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)

    await wrapper.get('[aria-label="排序"]').setValue('title')
    expect(wrapper.findAll('tbody tr')).toHaveLength(10)
    const pageOne = wrapper.find('[aria-label="第 1 页"]')
    expect(pageOne.exists()).toBe(true)
    expect(pageOne.attributes('aria-current')).toBe('page')
  })

  it('筛选后无结果时展示空态', async () => {
    coursesAPI.list.mockImplementation(({ status_filter: status }) => Promise.resolve({
      data: { items: status === 'archived' ? [] : makeCourses(2), total: status === 'archived' ? 0 : 2, summary: {} },
    }))
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('[aria-label="状态筛选"]').setValue('archived')
    await flushPromises()
    expect(wrapper.text()).toContain('暂无符合条件的课程')
  })

  it('班级列去掉重复学期，完整名单放在 title 供悬停查看', async () => {
    const term = '2026-2027 学年第一学期（秋季）'
    coursesAPI.list.mockResolvedValue({
      data: {
        items: [{
          ...makeCourses(1)[0],
          academic_term: { id: 27, name: term },
          course_offerings: [
            { id: 1, class_name: `${term} 24621601班` },
            { id: 2, class_name: `${term} 24621602班` },
          ],
        }],
        total: 1,
        summary: {},
      },
    })
    const wrapper = await mountPage()
    await flushPromises()

    const cell = wrapper.get('tbody tr td.offering-cell')
    expect(cell.text()).toBe('24621601班、24621602班')
    expect(cell.attributes('title')).toBe('24621601班、24621602班')
  })

  it('课程搜索框复用标准输入样式并显示清空态', async () => {
    const wrapper = await mountPage()
    await flushPromises()

    const searchbox = wrapper.get('label.searchbox')
    expect(searchbox.get('input').classes()).toContain('input')

    await searchbox.get('input').setValue('Python')
    expect(searchbox.classes()).toContain('has-value')
    expect(searchbox.get('button.clear').exists()).toBe(true)
  })

  it('点击创建课程后打开创建弹窗', async () => {
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('button.btn-primary').trigger('click')
    expect(wrapper.find('[data-testid="course-create-modal"]').exists()).toBe(true)
  })

  it('课程创建成功后进入课程设置页', async () => {
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('button.btn-primary').trigger('click')
    await wrapper.get('[data-testid="course-create-modal"] button').trigger('click')

    expect(pushMock).toHaveBeenCalledWith('/teacher/courses/13/manage')
  })

  it.each(['resolve', 'reject'])('较早的筛选响应（%s）不能覆盖后来的列表、统计或打开目标', async mode => {
    let resolve, reject
    coursesAPI.list.mockReturnValueOnce(new Promise((ok, fail) => { resolve = ok; reject = fail }))
    const wrapper = await mountPage()
    await flushPromises()
    const row = { ...makeCourses(1)[0], id: 88, title: '同名课', code: 'B-0088' }
    coursesAPI.list.mockResolvedValueOnce({ data: { items: [row], total: 1, summary: { total: 35 } } })
    await wrapper.get('[aria-label="状态筛选"]').setValue('published')
    await flushPromises()
    if (mode === 'resolve') resolve({ data: { items: makeCourses(2), total: 2, summary: { total: 2 } } })
    else reject(new Error('旧请求失败'))
    await flushPromises()
    expect(wrapper.get('.m-value').text()).toBe('35')
    expect(showToastMock).not.toHaveBeenCalled()
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.get('tbody tr').text()).toContain('B-0088')
    await wrapper.get('.course-link').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/teacher/courses/88/manage')
  })

  it('搜索防抖期间不允许操作旧行，立即更改筛选也不重复请求', async () => {
    coursesAPI.list.mockResolvedValue({ data: { items: makeCourses(1), total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    vi.useFakeTimers()
    try {
      await wrapper.get('input[type="search"]').setValue('B-0088')
      expect(wrapper.find('.course-link').exists()).toBe(false)
      await wrapper.get('[aria-label="排序"]').setValue('title')
      await vi.advanceTimersByTimeAsync(300)
      expect(coursesAPI.list).toHaveBeenCalledTimes(2)
      expect(coursesAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'B-0088', sort_by: 'title' }))
      await wrapper.get('input[type="search"]').setValue('A')
      wrapper.unmount()
      await vi.advanceTimersByTimeAsync(300)
      expect(coursesAPI.list).toHaveBeenCalledTimes(2)
    } finally { vi.useRealTimers() }
  })

  it('在末页发布最后一门草稿后回到有效页，双击不会重复发布', async () => {
    const draft = {
      ...makeCourses(1)[0], id: 11, status: 'draft', cover: '/cover.png', start_time: '2026-12-01',
      academic_term_id: 1, course_offerings: [{ status: 'active' }], visibility: 'class', default_score: 0,
    }
    let done
    coursesAPI.update.mockReturnValueOnce(new Promise(resolve => { done = resolve }))
    let total = 11
    coursesAPI.list.mockImplementation(async ({ page }) => ({
      data: { items: page === 1 ? makeCourses(10) : total > 10 ? [draft] : [], total },
    }))
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('[aria-label="状态筛选"]').setValue('draft')
    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    const publish = wrapper.get('.course-actions .btn-secondary')
    await publish.trigger('click')
    await publish.trigger('click')
    expect(coursesAPI.update).toHaveBeenCalledTimes(1)
    expect(coursesAPI.update).toHaveBeenCalledWith(11, { status: 'published' })
    total = 10
    done()
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(10)
    expect(coursesAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, status_filter: 'draft' }))
  })
})
