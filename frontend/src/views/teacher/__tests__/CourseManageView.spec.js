/** 课程管理页 CourseManageView（A01）：列表、页签同步 URL、筛选/排序、创建、发布/归档确认 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { enableAutoUnmount, mount, flushPromises } from '@vue/test-utils'

enableAutoUnmount(afterEach)

const showToastMock = vi.hoisted(() => vi.fn())
const pushMock = vi.hoisted(() => vi.fn())
const replaceMock = vi.hoisted(() => vi.fn())
const routeState = vi.hoisted(() => ({ path: '/teacher/courses', query: {} }))

vi.mock('vue-router', () => ({
  useRoute: () => routeState,
  useRouter: () => ({ push: pushMock, replace: replaceMock }),
  createRouter: vi.fn(() => ({
    beforeEach: vi.fn(),
    afterEach: vi.fn(),
    beforeResolve: vi.fn(),
    push: pushMock,
    replace: replaceMock,
    currentRoute: { value: { path: '/teacher/courses' } },
  })),
  createWebHistory: vi.fn(() => ({})),
}))

vi.mock('../../../api/courses', () => ({
  coursesAPI: { list: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn() },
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
    code: `COURSE-${index + 1}`,
    description: `简介 ${index + 1}`,
    status: 'published',
    teacher_name: '张明远',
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
        Teleport: { template: '<div><slot /></div>' },
        CourseCreateModal: {
          name: 'CourseCreateModal',
          emits: ['created', 'close'],
          template: '<div data-testid="course-create-modal"><button type="button" @click="$emit(\'created\', { id: 13 })">创建完成</button></div>',
        },
      },
    },
  })
}

function footerButton(wrapper, text) {
  const button = wrapper.findAll('.ta-dialog-foot button').find(item => item.text() === text)
  expect(button, `对话框底部应有「${text}」`).toBeDefined()
  return button
}

describe('课程管理页 CourseManageView', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    routeState.path = '/teacher/courses'
    routeState.query = {}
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
    expect(wrapper.get('footer.pagination-bar').text()).toContain('共 12 门课程')

    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/courses', query: { page: '2' } })
  })

  it('切换筛选条件后回到第 1 页并同步 URL', async () => {
    coursesAPI.list.mockImplementation(({ page }) => Promise.resolve({
      data: { items: page === 2 ? makeCourses(2) : makeCourses(10), total: 12, summary: { total: 12, published: 12 } },
    }))
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)

    await wrapper.get('[aria-label="排序"]').setValue('title')
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(10)
    const pageOne = wrapper.find('[aria-label="第 1 页"]')
    expect(pageOne.exists()).toBe(true)
    expect(pageOne.attributes('aria-current')).toBe('page')
    expect(replaceMock).toHaveBeenLastCalledWith({ path: '/teacher/courses', query: { sort: 'title' } })
  })

  it('筛选后无结果时展示空态并可清除筛选', async () => {
    coursesAPI.list.mockImplementation(({ status_filter: status }) => Promise.resolve({
      data: { items: status === 'archived' ? [] : makeCourses(2), total: status === 'archived' ? 0 : 2, summary: {} },
    }))
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('[data-status="archived"]').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('暂无符合条件的课程')
    expect(wrapper.text()).toContain('清除筛选')
    await wrapper.get('.course-clear').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(2)
  })

  it('状态页签全部课程/已发布/草稿/已归档可同步 URL，并从 URL 恢复筛选与分页', async () => {
    routeState.query = { status: 'published', term: '3', sort: 'title', page: '2', q: 'Python', keep: '1' }
    coursesAPI.list.mockResolvedValue({ data: { items: makeCourses(2), total: 12 } })
    const wrapper = await mountPage()
    await flushPromises()

    expect(coursesAPI.list).toHaveBeenCalledWith({
      page: 2, page_size: 10, q: 'Python', status_filter: 'published', academic_term_id: 3, sort_by: 'title',
    })
    expect(wrapper.findAll('.course-tab').map(tab => tab.text())).toEqual(['全部课程', '已发布', '草稿', '已归档'])
    expect(wrapper.get('.course-tab.is-active').text()).toBe('已发布')
    expect(wrapper.get('[data-status="published"]').attributes('aria-selected')).toBe('true')

    await wrapper.get('[data-status="draft"]').trigger('click')
    await flushPromises()
    expect(coursesAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({
      page: 1, q: 'Python', status_filter: 'draft', academic_term_id: 3, sort_by: 'title',
    }))
    const url = replaceMock.mock.calls.at(-1)[0]
    expect(url.path).toBe('/teacher/courses')
    expect(url.query).toEqual({ keep: '1', status: 'draft', term: '3', sort: 'title', q: 'Python' })
  })

  it('管理员路由下的分页与操作跳转保留 /admin 前缀', async () => {
    routeState.path = '/admin/courses'
    coursesAPI.list.mockResolvedValue({ data: { items: makeCourses(1), total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('.course-link').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/admin/courses/1/manage')
    await wrapper.get('[aria-label="更多操作"]').trigger('click')
    await wrapper.findAll('.ta-menu [role="menuitem"]').find(item => item.text().includes('课程设置')).trigger('click')
    expect(pushMock).toHaveBeenLastCalledWith('/admin/courses/1/manage?tab=settings')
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

  it('表格展示课程/编号、负责人、授课班级、章节与课时、状态、操作六列；同名课程以编号区分', async () => {
    coursesAPI.list.mockResolvedValue({
      data: {
        items: [
          { ...makeCourses(1)[0], id: 1, title: 'Python 与 AI 实验全流程', code: 'PY-AI-01', teacher_name: '张明远', status: 'published', chapter_count: 6, lesson_count: 24 },
          { ...makeCourses(1)[1], id: 2, title: 'Python 与 AI 实验全流程', code: 'DEMO-PARALLEL', teacher_name: undefined, owner_name: '陈思远', status: 'draft', course_offerings: [], chapter_count: 0, lesson_count: 0 },
          { ...makeCourses(1)[2], id: 3, title: '未提供负责人的课程', teacher_name: undefined, owner_name: undefined, status: 'archived', course_offerings: [] },
        ],
        total: 3,
      },
    })
    const wrapper = await mountPage()
    await flushPromises()

    expect(wrapper.findAll('thead th').map(th => th.text())).toEqual(['课程 / 编号', '负责人', '授课班级', '章节与课时', '状态', '操作'])
    const rows = wrapper.findAll('tbody tr')
    expect(rows[0].text()).toContain('Python 与 AI 实验全流程')
    expect(rows[0].text()).toContain('PY-AI-01')
    expect(rows[0].text()).toContain('张明远')
    expect(rows[0].text()).toContain('6 章')
    expect(rows[0].text()).toContain('24 课时')
    expect(rows[0].text()).toContain('已发布')
    expect(rows[0].get('.row-primary').text()).toBe('管理')
    expect(rows[1].text()).toContain('DEMO-PARALLEL')
    expect(rows[1].text()).toContain('陈思远')
    expect(rows[1].text()).toContain('未安排')
    expect(rows[1].text()).toContain('草稿')
    expect(rows[1].get('.row-primary').text()).toBe('继续编辑')
    expect(rows[2].text()).toContain('未提供')
    expect(rows[2].text()).toContain('已归档')
    // 旧指标卡墙已移除；草稿行提供发布入口。
    expect(wrapper.find('.metric-strip').exists()).toBe(false)
    expect(rows[1].find('.row-publish').exists()).toBe(true)
    expect(rows[0].find('.row-publish').exists()).toBe(false)
  })

  it('课程搜索框复用标准输入样式并显示清空态', async () => {
    const wrapper = await mountPage()
    await flushPromises()

    const searchbox = wrapper.get('label.course-search')
    expect(searchbox.get('input').attributes('type')).toBe('search')

    await searchbox.get('input').setValue('Python')
    expect(searchbox.classes()).toContain('has-value')
    expect(searchbox.get('button.clear').exists()).toBe(true)
  })

  it('点击创建课程后打开创建弹窗', async () => {
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('.course-head .ta-btn-primary').trigger('click')
    expect(wrapper.find('[data-testid="course-create-modal"]').exists()).toBe(true)
  })

  it('课程创建成功后进入课程设置页；创建弹窗的去向也会正确跳转或仅刷新列表', async () => {
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('.course-head .ta-btn-primary').trigger('click')
    await wrapper.get('[data-testid="course-create-modal"] button').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/teacher/courses/13/manage')

    coursesAPI.list.mockClear()
    await wrapper.get('.course-head .ta-btn-primary').trigger('click')
    wrapper.findComponent({ name: 'CourseCreateModal' }).vm.$emit('created', { id: 21 }, 'offering')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/offerings?course_id=21')
    await wrapper.get('.course-head .ta-btn-primary').trigger('click')
    wrapper.findComponent({ name: 'CourseCreateModal' }).vm.$emit('created', { id: 22, course_offerings: [{ id: 9 }] }, 'existing')
    expect(pushMock).toHaveBeenLastCalledWith('/teacher/courses/22/manage?offering_id=9')
    await wrapper.get('.course-head .ta-btn-primary').trigger('click')
    wrapper.findComponent({ name: 'CourseCreateModal' }).vm.$emit('created', { id: 23 }, 'dismiss')
    await flushPromises()
    expect(pushMock).toHaveBeenCalledTimes(3)
    expect(coursesAPI.list).toHaveBeenCalledTimes(1)
  })

  it('较早的成功响应不能覆盖后来的列表或打开目标', async () => {
    let resolve
    coursesAPI.list.mockReturnValueOnce(new Promise(ok => { resolve = ok }))
    const wrapper = await mountPage()
    await flushPromises()
    const row = { ...makeCourses(1)[0], id: 88, title: '同名课', code: 'B-0088' }
    coursesAPI.list.mockResolvedValueOnce({ data: { items: [row], total: 1 } })
    await wrapper.get('[data-status="published"]').trigger('click')
    await flushPromises()
    resolve({ data: { items: makeCourses(2), total: 2 } })
    await flushPromises()
    expect(showToastMock).not.toHaveBeenCalled()
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
    expect(wrapper.get('tbody tr').text()).toContain('B-0088')
    await wrapper.get('.course-link').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/teacher/courses/88/manage')
  })

  it('较早的失败响应不会弹出错误 toast 或清空当前结果', async () => {
    let rejectOld
    coursesAPI.list.mockReturnValueOnce(new Promise((_, reject) => { rejectOld = reject }))
    const wrapper = await mountPage()
    await flushPromises()
    coursesAPI.list.mockResolvedValueOnce({ data: { items: makeCourses(1), total: 1 } })
    await wrapper.get('[data-status="published"]').trigger('click')
    await flushPromises()
    rejectOld(new Error('旧请求失败'))
    await flushPromises()
    expect(showToastMock).not.toHaveBeenCalled()
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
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

  it('中文输入法组词期间不发起查询，组合结束后再防抖查询', async () => {
    coursesAPI.list.mockResolvedValue({ data: { items: makeCourses(1), total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    vi.useFakeTimers()
    try {
      const input = wrapper.get('input[type="search"]')
      await input.trigger('compositionstart')
      input.element.value = '人工智能'
      await input.trigger('input')
      await vi.advanceTimersByTimeAsync(300)
      expect(coursesAPI.list).toHaveBeenCalledTimes(1)
      await input.trigger('compositionend')
      await vi.advanceTimersByTimeAsync(300)
      expect(coursesAPI.list).toHaveBeenCalledTimes(2)
      expect(coursesAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ q: '人工智能' }))
    } finally { vi.useRealTimers() }
  })

  it('加载失败显示可重试错误态，重试成功后展示列表', async () => {
    coursesAPI.list.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ data: { items: makeCourses(1), total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('课程暂时无法加载')
    await wrapper.get('.course-error .ta-btn').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(1)
  })

  it('草稿发布前预检缺失项并保留原 coursePublishMissingMessage，不发送请求', async () => {
    const draft = {
      ...makeCourses(1)[0], id: 5, status: 'draft', title: '缺封面的课程', cover: null,
      start_time: '2026-09-01T08:00:00', visibility: 'class', default_score: 100, academic_term_id: 1,
      description: '课程简介', course_offerings: [],
    }
    coursesAPI.list.mockResolvedValue({ data: { items: [draft], total: 1 } })
    const wrapper = await mountPage()
    await flushPromises()
    await wrapper.get('.row-publish').trigger('click')
    await flushPromises()
    expect(showToastMock).toHaveBeenCalledWith('发布前请完善：管理员授课安排、课程封面', 'error')
    expect(coursesAPI.update).not.toHaveBeenCalled()
    expect(wrapper.find('.ta-dialog').exists()).toBe(false)
  })

  it('在末页发布最后一门草稿：需确认，双击不会重复发布，并回到有效页', async () => {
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
    await wrapper.get('[data-status="draft"]').trigger('click')
    await flushPromises()
    await wrapper.get('[aria-label="第 2 页"]').trigger('click')
    await flushPromises()
    await wrapper.get('.row-publish').trigger('click')
    expect(wrapper.get('.ta-dialog').text()).toContain('发布课程')
    expect(wrapper.get('.ta-dialog').text()).toContain('确认发布')
    const confirm = footerButton(wrapper, '确认发布')
    await confirm.trigger('click')
    await confirm.trigger('click')
    expect(coursesAPI.update).toHaveBeenCalledTimes(1)
    expect(coursesAPI.update).toHaveBeenCalledWith(11, { status: 'published' })
    expect(wrapper.findAll('.ta-dialog-foot button').some(button => button.text().includes('处理中'))).toBe(true)
    total = 10
    done({ data: { ...draft, status: 'published' } })
    await flushPromises()
    expect(wrapper.findAll('tbody tr')).toHaveLength(10)
    expect(coursesAPI.list).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, status_filter: 'draft' }))
    expect(showToastMock).toHaveBeenCalledWith('已发布', 'success')
  })

  it('归档与删除为危险操作，必须确认；取消不会发送请求', async () => {
    const published = makeCourses(1)[0]
    coursesAPI.list.mockResolvedValue({ data: { items: [published], total: 1 } })
    coursesAPI.update.mockResolvedValue({ data: { ...published, status: 'archived' } })
    coursesAPI.delete.mockResolvedValue({})
    const wrapper = await mountPage()
    await flushPromises()

    await wrapper.get('[aria-label="更多操作"]').trigger('click')
    await wrapper.findAll('.ta-menu [role="menuitem"]').find(item => item.text().includes('归档课程')).trigger('click')
    expect(wrapper.get('.ta-dialog').text()).toContain('归档课程')
    await footerButton(wrapper, '取消').trigger('click')
    expect(coursesAPI.update).not.toHaveBeenCalled()

    await wrapper.get('[aria-label="更多操作"]').trigger('click')
    await wrapper.findAll('.ta-menu [role="menuitem"]').find(item => item.text().includes('归档课程')).trigger('click')
    await footerButton(wrapper, '归档课程').trigger('click')
    await flushPromises()
    expect(coursesAPI.update).toHaveBeenCalledWith(1, { status: 'archived' })
    expect(showToastMock).toHaveBeenCalledWith('课程已归档', 'success')

    await wrapper.get('[aria-label="更多操作"]').trigger('click')
    await wrapper.findAll('.ta-menu [role="menuitem"]').find(item => item.text().includes('删除课程')).trigger('click')
    const deleteMessage = wrapper.get('.ta-dialog').text()
    expect(deleteMessage).toContain('归档')
    expect(deleteMessage).toContain('已归档')
    expect(deleteMessage).toContain('恢复为草稿')
    expect(deleteMessage).not.toContain('无法恢复')
    await footerButton(wrapper, '确认删除').trigger('click')
    await flushPromises()
    expect(coursesAPI.delete).toHaveBeenCalledWith(1)
  })
})
