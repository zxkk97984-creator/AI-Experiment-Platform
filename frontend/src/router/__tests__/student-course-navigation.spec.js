import { beforeEach, describe, expect, it, vi } from 'vitest'
import { legacyCourseRedirect } from '../studentCourseNavigation.js'
import router from '../index.js'

const api = vi.hoisted(() => ({ offerings: vi.fn() }))
vi.mock('../../api/gradebook.js', () => ({ gradebookAPI: api }))
describe('学生旧入口兼容', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.offerings.mockResolvedValue({ data: { items: [{ id: 42, course_id: 7 }, { id: 43, course_id: 8 }] } })
  })
  it('教学班与学习记录列表退出学生独立页面', () => {
    for (const name of ['StudentHistory', 'StudentOfferingsView']) {
      expect(router.getRoutes().find(item => item.name === name).redirect).toBe('/student/courses')
    }
  })
  it.each(['materials', 'grades'])('无上下文的旧 %s 链接返回课程列表', async tab => {
    expect(await legacyCourseRedirect(tab)({ query: {} })).toBe('/student/courses')
    expect(api.offerings).not.toHaveBeenCalled()
  })
  it('保留明确的课程与栏目', async () => {
    expect(await legacyCourseRedirect('materials')({ query: { course_id: '7' } }))
      .toEqual({ path: '/student/courses/7', query: { tab: 'materials' } })
  })
  it('只有班级参数时通过真实课程 ID 定位课程', async () => {
    expect(await legacyCourseRedirect('grades')({ query: { offering_id: '42' } }))
      .toEqual({ path: '/student/courses/7', query: { tab: 'grades', offering_id: '42' } })
  })
  it.each([{ course_id: '8', offering_id: '42' }, { offering_id: '99' }, { course_id: ['7', '8'] }, { course_id: '../7' }])('无效上下文不随意选课 %o', async query => {
    expect(await legacyCourseRedirect('grades')({ query }))
      .toEqual({ path: '/student/courses', query: { notice: 'invalid-course-context' } })
  })
  it.each(['teacher', 'admin'])('%s 旧成绩入口进入课程管理并保留班级', async role => {
    expect(await legacyCourseRedirect('grades', role)({ query: {} })).toBe(`/${role}/courses`)
    expect(await legacyCourseRedirect('grades', role)({ query: { offering_id: '42' } }))
      .toEqual({ path: `/${role}/courses/7/manage`, query: { tab: 'grades', offering_id: '42' } })
    expect(await legacyCourseRedirect('grades', role)({ query: { course_id: '8', offering_id: '42' } }))
      .toEqual({ path: `/${role}/courses`, query: { notice: 'invalid-course-context' } })
  })
  it.each(['teacher', 'admin'])('%s 旧课程资料入口进入对应课程的资料页签', async role => {
    const routeName = role === 'admin' ? 'AdminCourseMaterialsView' : 'TeacherCourseMaterialsView'
    const legacyRoute = router.getRoutes().find(item => item.name === routeName)
    expect(await legacyRoute.beforeEnter({ query: { course_id: '7' } }))
      .toEqual({ path: `/${role}/courses/7/manage`, query: { tab: 'materials' } })
    expect(await legacyRoute.beforeEnter({ query: { offering_id: '42' } }))
      .toEqual({ path: `/${role}/courses/7/manage`, query: { tab: 'materials', offering_id: '42' } })
    // 管理员保留入口并渲染课程/教学班选择页；教师无上下文的旧入口仍回课程列表。
    expect(await legacyRoute.beforeEnter({ query: {} })).toBe(
      role === 'admin' ? true : `/${role}/courses`,
    )
  })
})
