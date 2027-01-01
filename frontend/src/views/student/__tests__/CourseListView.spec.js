// 我的课程（参考图 02）：标题 + 状态标签页 + 搜索 + 横向课程行 + 服务端进度（TASK-018）
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '../../../stores/auth.js'

const routerState = vi.hoisted(() => ({ push: vi.fn(), query: {} }))

vi.mock('vue-router', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    useRouter: () => ({ push: routerState.push }),
    useRoute: () => ({ path: '/student/courses', query: routerState.query }),
  }
})

const gradebookMock = vi.hoisted(() => ({ offerings: vi.fn() }))
const academicsMock = vi.hoisted(() => ({ listTerms: vi.fn() }))
const dashboardMock = vi.hoisted(() => ({ student: vi.fn() }))
vi.mock('../../../api/gradebook.js', () => ({ gradebookAPI: gradebookMock }))
vi.mock('../../../api/academics.js', () => ({ academicsAPI: academicsMock }))
vi.mock('../../../api/dashboard.js', () => ({ dashboardAPI: dashboardMock }))
const coursesMock = vi.hoisted(() => ({ list: vi.fn(), getChapters: vi.fn() }))
const progressMock = vi.hoisted(() => ({ getCourse: vi.fn() }))

vi.mock('../../../api/courses.js', () => ({ coursesAPI: coursesMock }))
vi.mock('../../../api/progress.js', () => ({ progressAPI: progressMock }))

import CourseListView from '../CourseListView.vue'

const coursesData = () => ({
  items: [
    { id: 1, title: 'Python 编程基础', description: '从零开始的 Python 入门课', status: 'published', teacher_id: 4, is_enrolled: true, can_enroll: false,
      course_offerings: [{ id: 11, class_name: 'Python A班', term_name: '2026 秋季', teacher_name: '张老师', status: 'active' }] },
    { id: 2, title: '机器学习导论', description: '监督学习与模型评估', status: 'published', teacher_id: 5, is_enrolled: false, can_enroll: false },
  ],
  total: 2,
})

const chaptersFor = (id) => ({
  items: [{ id: id * 10, lessons: [{ id: id * 100 + 1, title: `课程${id}第一课` }, { id: id * 100 + 2, title: `课程${id}第二课` }] }],
})

// 默认按课程 id 返回各自的章节，避免不同课程共用同一份章节数据
function mockChaptersPerCourse() {
  coursesMock.getChapters.mockImplementation((courseId) =>
    Promise.resolve({ data: chaptersFor(courseId) }),
  )
}

/** 默认服务端进度：课程 1 完成 1/2（50%），下一步第二课；未指定时 0 */
function mockProgress(percentFor1 = 50) {
  progressMock.getCourse.mockImplementation((courseId) =>
    Promise.resolve({
      data: {
        course_id: courseId,
        total: 2,
        completed: percentFor1 === 100 ? 2 : percentFor1 === 50 ? 1 : 0,
        percent: percentFor1,
        next_lesson_id: percentFor1 === 100 ? null : courseId * 100 + 1 + (percentFor1 === 50 ? 1 : 0),
        items: [],
      },
    }),
  )
}

function mountView() {
  const pinia = createPinia()
  setActivePinia(pinia)
  useAuthStore().setUser({ id: 1, username: 'stu', real_name: '测试生', role: 'student' })
  return mount(CourseListView, {
    global: {
      plugins: [pinia],
      stubs: { AppLayout: { template: '<main><slot /></main>' } },
    },
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  routerState.query = {}
  gradebookMock.offerings.mockResolvedValue({ data: { items: [] } })
  academicsMock.listTerms.mockResolvedValue({ data: { items: [] } })
  dashboardMock.student.mockResolvedValue({ data: { courses: [], priority_items: [], announcements: [] } })
  coursesMock.list.mockReset()
  coursesMock.getChapters.mockReset()
  progressMock.getCourse.mockReset()
})

describe('我的课程 CourseListView（参考图 02）', () => {
  it('同一门课按教学班分别展示进度，继续学习、课程详情携带对应班级', async () => {
    const course = coursesData().items[0]
    course.course_offerings.push({ id: 12, class_name: 'Python B班' })
    coursesMock.list.mockResolvedValue({ data: { items: [course], total: 1 } })
    mockChaptersPerCourse()
    progressMock.getCourse.mockImplementation(async (_, offering) => ({
      data: offering === 11
        ? { total: 2, completed: 2, percent: 100, next_lesson_id: null }
        : { total: 2, completed: 1, percent: 50, next_lesson_id: 102 },
    }))
    const wrapper = mountView()
    await flushPromises()
    const rows = wrapper.findAll('.course-row')
    expect(rows).toHaveLength(2)
    expect(wrapper.get('.page-count').text()).toBe('1 门课程')
    expect(rows[0].text()).toContain('Python A班')
    expect(rows[0].text()).toContain('已全部完成')
    expect(rows[1].text()).toContain('Python B班')
    expect(rows[1].text()).toContain('50%')
    expect(coursesMock.getChapters).toHaveBeenCalledOnce()
    expect(progressMock.getCourse).toHaveBeenCalledWith(1, 11)
    expect(progressMock.getCourse).toHaveBeenCalledWith(1, 12)
    await rows[1].get('.continue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/1/lessons/102', query: { offering_id: '12' } })
    await rows[0].get('.detail-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/1', query: { offering_id: '11' } })
    await wrapper.findAll('.tab-btn').find(t => t.text() === '进行中').trigger('click')
    expect(wrapper.findAll('.course-row')).toHaveLength(1)
    expect(wrapper.get('.course-row').text()).toContain('Python B班')
    wrapper.unmount()
  })

  it('首课已打开但尚未完成：仅访问过的教学班进入进行中，完成率仍为零', async () => {
    const course = coursesData().items[0]
    course.last_activity_at = '2026-12-30T09:00:00Z' // Course-level metadata is shared by both offerings.
    course.course_offerings.push({ id: 12, class_name: 'Python B班' })
    coursesMock.list.mockResolvedValue({ data: { items: [course], total: 1 } })
    mockChaptersPerCourse()
    progressMock.getCourse.mockImplementation((_id, offering) => Promise.resolve({ data: {
      total: 2, completed: 0, percent: 0, next_lesson_id: 101,
      // Even unvisited published lessons use in_progress in the API projection.
      items: [{ lesson_id: 101, status: 'in_progress', last_accessed_at: offering === 12 ? '2026-12-31T09:00:00Z' : null }],
    } }))
    const wrapper = mountView()
    await flushPromises()
    const rows = wrapper.findAll('.course-row')
    const untouched = rows.find(row => row.text().includes('Python A班'))
    const started = rows.find(row => row.text().includes('Python B班'))
    expect(untouched.get('.status-text').text()).toBe('已加入')
    expect(untouched.get('.continue-btn').text()).toBe('开始学习')
    expect(started.get('.status-text').text()).toBe('进行中')
    expect(started.get('.continue-btn').text()).toBe('继续学习')
    expect(started.get('.progress-text').text()).toContain('0 / 2 课时 · 0%')
    await wrapper.findAll('.tab-btn').find(t => t.text() === '进行中').trigger('click')
    expect(wrapper.findAll('.course-row')).toHaveLength(1)
    expect(wrapper.get('.course-row').text()).toContain('Python B班')
    await wrapper.get('.continue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/1/lessons/101', query: { offering_id: '12' } })
    wrapper.unmount()
  })

  it.each(['章节未返回下一课', '章节请求失败'])('%s 时仍可通过服务端下一课 ID 继续', async scenario => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    if (scenario === '章节请求失败') coursesMock.getChapters.mockRejectedValue(new Error('offline'))
    else mockChaptersPerCourse()
    progressMock.getCourse.mockResolvedValue({ data: { total: 200, completed: 199, percent: 100, next_lesson_id: 999 } })
    const wrapper = mountView()
    await flushPromises()
    const row = wrapper.get('.course-row')
    expect(row.text()).not.toContain('已全部完成')
    expect(row.text()).toContain('199 / 200')
    await row.get('.continue-btn').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/1/lessons/999', query: { offering_id: '11' } })
    await wrapper.findAll('.tab-btn').find(t => t.text() === '已完成').trigger('click')
    expect(wrapper.find('.course-row').exists()).toBe(false)
    wrapper.unmount()
  })

  it('空课程和进度失败都不误报已完成', async () => {
    const course = coursesData().items[0]
    course.course_offerings.push({ id: 12, class_name: 'Python B班' })
    coursesMock.list.mockResolvedValue({ data: { items: [course] } })
    coursesMock.getChapters.mockResolvedValue({ data: { items: [] } })
    progressMock.getCourse.mockResolvedValueOnce({ data: { total: 0, completed: 0, percent: 0, next_lesson_id: null } })
      .mockRejectedValueOnce(new Error('offline'))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).not.toContain('已全部完成')
    expect(wrapper.text()).toContain('暂无已发布课时')
    expect(wrapper.text()).toContain('进度暂不可用')
    wrapper.unmount()
  })

  it('标题为“我的课程”并带副标题', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('.page-title').text()).toBe('我的课程')
    expect(wrapper.get('.page-sub').exists()).toBe(true)
  })

  it('提供 进行中 / 已完成 / 全部课程 三个标签页', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    const tabs = wrapper.findAll('.tab-btn').map((t) => t.text())
    expect(tabs).toContain('进行中')
    expect(tabs).toContain('已完成')
    expect(tabs).toContain('全部课程')
  })

  it('往期成绩入口按课程 ID 去重，不需要重新选课或加载章节', async () => {
    coursesMock.list.mockResolvedValue({ data: { items: [], total: 0 } })
    gradebookMock.offerings.mockResolvedValue({ data: { items: [
      { id: 41, course_id: 7, course_title: '往期机器学习', read_only: true, class_name: '一班', term_name: '秋季' },
      { id: 42, course_id: 7, course_title: '往期机器学习', read_only: true, class_name: '二班', term_name: '春季' },
    ] } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('.historical-course')).toHaveLength(1)
    expect(coursesMock.getChapters).not.toHaveBeenCalled()
    await wrapper.get('.historical-course button').trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/7', query: { tab: 'grades' } })
  })

  it('搜索按课程标题过滤', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('.search-input').setValue('Python')
    expect(wrapper.findAll('.course-row').length).toBe(1)
    expect(wrapper.text()).toContain('Python 编程基础')
    expect(wrapper.text()).not.toContain('机器学习导论')
  })

  it('每个课程行包含 identity、进度与下一步动作（进度来自服务端）', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress(50)
    const wrapper = mountView()
    await flushPromises()
    const row = wrapper.get('.course-row')
    expect(row.find('.course-identity').exists()).toBe(true)
    expect(row.find('.ui-progress').exists()).toBe(true)
    expect(row.text()).toContain('50%')
    expect(row.find('.course-row-action').exists()).toBe(true)
    // 下一步指向服务端 next_lesson_id
    expect(progressMock.getCourse).toHaveBeenCalledWith(1, 11)
  })

  it('进度请求失败提示暂不可用且课程仍然显示', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    progressMock.getCourse.mockRejectedValue(new Error('boom'))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('.course-row').length).toBe(2)
    expect(wrapper.text()).toContain('Python 编程基础')
  })

  it('课程目录只展示教学班授权课程，不再提供自行选退课', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    expect(coursesMock.getChapters).toHaveBeenCalledTimes(1)
    expect(coursesMock.getChapters).toHaveBeenCalledWith(1)
    expect(progressMock.getCourse).toHaveBeenCalledTimes(1)
    expect(progressMock.getCourse).toHaveBeenCalledWith(1, 11)
    const rows = wrapper.findAll('.course-row')
    expect(rows.length).toBe(2)
    expect(rows[1].text()).toContain('等待管理员安排教学班')
    expect(rows[1].find('.enroll-btn').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('退选')
  })

  it('课程卡显示课程教学班、学期和任课教师，而不是旧教学班数组', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('.course-row')[0].text()).toContain('2026 秋季 · Python A班 · 张老师')
  })

  it('“进行中”标签页只显示有真实进度的课程', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress(50)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.tab-btn').find((t) => t.text() === '进行中').trigger('click')
    expect(wrapper.findAll('.course-row').length).toBe(1)
    expect(wrapper.text()).toContain('Python 编程基础')
  })

  it('“已完成”标签页显示 100% 进度课程', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress(100)
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.tab-btn').find((t) => t.text() === '已完成').trigger('click')
    expect(wrapper.findAll('.course-row').length).toBe(1)
    expect(wrapper.text()).toContain('Python 编程基础')
  })

  it('已选课课程行跳转课程详情', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    await wrapper.findAll('.course-row-link')[0].trigger('click')
    expect(routerState.push).toHaveBeenCalledWith({ path: '/student/courses/1', query: { offering_id: '11' } })
  })

  it('请求失败展示错误并可重试', async () => {
    coursesMock.list
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('加载失败')
    await wrapper.get('.retry-btn').trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.course-row').length).toBe(2)
  })

  it('空课程列表展示如实空态', async () => {
    coursesMock.list.mockResolvedValue({ data: { items: [], total: 0 } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).toContain('暂无课程')
  })

  it('单个课程章节失败不导致整页错误（其余行正常）', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockProgress()
    coursesMock.getChapters
      .mockResolvedValueOnce({ data: chaptersFor(1) })
      .mockRejectedValueOnce(new Error('boom'))
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.findAll('.course-row').length).toBe(2)
    expect(wrapper.text()).not.toContain('加载失败')
  })

  it('受管封面 key 渲染为公开媒体 URL，无封面课程保留图标占位', async () => {
    coursesMock.list.mockResolvedValue({
      data: {
        items: [
          { id: 1, title: 'Python 编程基础', description: 'x', status: 'published', teacher_id: 4, is_enrolled: true, can_enroll: false, cover: 'covers/1/abc.webp' },
          { id: 2, title: '机器学习导论', description: 'y', status: 'published', teacher_id: 5, is_enrolled: false, can_enroll: true },
        ],
        total: 2,
      },
    })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()

    const imgs = wrapper.findAll('.course-identity__cover')
    expect(imgs.length).toBe(1)
    expect(imgs[0].attributes('src')).toBe('/api/v1/media/course-covers/1?v=covers%2F1%2Fabc.webp')
    expect(imgs[0].attributes('alt')).toBe('Python 编程基础课程封面')
    // 无封面课程保留语义图标占位
    expect(wrapper.findAll('.course-identity__icon').length).toBe(1)
  })

  it('等待教学班安排的异常行仍显示公开封面且不伪造可加入状态', async () => {
    coursesMock.list.mockResolvedValue({
      data: {
        items: [
          { id: 2, title: '机器学习导论', description: 'y', status: 'published', teacher_id: 5, is_enrolled: false, can_enroll: false, cover: 'covers/2/def.png' },
        ],
        total: 1,
      },
    })
    coursesMock.getChapters.mockResolvedValue({ data: { items: [] } })
    progressMock.getCourse.mockResolvedValue({ data: null })
    const wrapper = mountView()
    await flushPromises()

    const row = wrapper.get('.course-row')
    expect(row.text()).toContain('等待管理员安排教学班')
    expect(row.find('.enroll-btn').exists()).toBe(false)
    const img = row.find('.course-identity__cover')
    expect(img.exists()).toBe(true)
    expect(img.attributes('src')).toBe('/api/v1/media/course-covers/2?v=covers%2F2%2Fdef.png')
  })

  it('区分已加入、可加入、待安排教学班与不可访问，并展示 invalid-course-context 提示', async () => {
    routerState.query = { notice: 'invalid-course-context' }
    coursesMock.list.mockResolvedValue({
      data: {
        items: [
          { id: 1, title: '已加入课', status: 'published', is_enrolled: true, can_enroll: false, course_offerings: [{ id: 11, class_name: '一班' }] },
          { id: 2, title: '可加入课', status: 'published', is_enrolled: false, can_enroll: true },
          { id: 3, title: '待安排课', status: 'published', is_enrolled: false, can_enroll: false },
          { id: 4, title: '不可访问课', status: 'published', is_enrolled: false, can_enroll: false, accessible: false },
        ],
        total: 4,
      },
    })
    mockChaptersPerCourse()
    progressMock.getCourse.mockResolvedValue({ data: { total: 2, completed: 0, percent: 0, next_lesson_id: 101 } })
    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('旧链接指定的课程或班级不可访问')
    const rows = wrapper.findAll('.course-row')
    expect(rows[0].text()).toContain('已加入')
    expect(rows[1].text()).toContain('可加入')
    expect(rows[1].text()).toContain('查看并加入')
    expect(rows[2].text()).toContain('待安排教学班')
    expect(rows[3].text()).toContain('不可访问')
    expect(rows[3].get('.course-row-link').attributes('disabled')).toBeDefined()
  })

  it('中文输入法组合期间不提前过滤，compositionend 后才应用搜索', async () => {
    coursesMock.list.mockResolvedValue({ data: coursesData() })
    mockChaptersPerCourse()
    mockProgress()
    const wrapper = mountView()
    await flushPromises()
    const input = wrapper.get('.search-input')
    await input.trigger('compositionstart')
    input.element.value = 'jiqi'
    await input.trigger('input')
    expect(wrapper.findAll('.course-row')).toHaveLength(2)
    input.element.value = '机器'
    await input.trigger('compositionend')
    expect(wrapper.findAll('.course-row')).toHaveLength(1)
    expect(wrapper.text()).toContain('机器学习导论')
  })
})
