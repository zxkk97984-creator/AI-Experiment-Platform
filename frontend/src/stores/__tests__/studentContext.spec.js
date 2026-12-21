import { beforeEach, describe, expect, it, vi } from 'vitest'

const dashboardAPI = vi.hoisted(() => ({ student: vi.fn() }))
const academicsAPI = vi.hoisted(() => ({ listTerms: vi.fn() }))
const announcementsAPI = vi.hoisted(() => ({ markRead: vi.fn() }))

vi.mock('../../api/dashboard.js', () => ({ dashboardAPI }))
vi.mock('../../api/academics.js', () => ({ academicsAPI }))
vi.mock('../../api/announcements.js', () => ({ announcementsAPI }))

import { resetStudentContext, useStudentContext } from '../studentContext.js'

function deferred() {
  let resolve
  let reject
  const promise = new Promise((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('studentContext.loadScope', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    resetStudentContext()
  })

  it('切换范围时清空旧 error 与旧 dashboard，失败时不残留上一门课数据', async () => {
    const ctx = useStudentContext()
    ctx.setOwner(7)

    dashboardAPI.student.mockResolvedValueOnce({ data: { scope: 'course-1', announcements: [{ id: 1 }] } })
    await ctx.loadScope(1, 10)
    expect(ctx.state.dashboard).toEqual({ scope: 'course-1', announcements: [{ id: 1 }] })
    expect(ctx.state.error).toBe('')

    const failing = deferred()
    dashboardAPI.student.mockReturnValueOnce(failing.promise)
    const pending = ctx.loadScope(2, 20)
    expect(ctx.state.dashboard).toBeNull()
    expect(ctx.state.scopeLoading).toBe(true)

    failing.reject({ response: { data: { detail: { message: '课程无权限' } } } })
    await pending
    expect(ctx.state.dashboard).toBeNull()
    expect(ctx.state.error).toBe('课程无权限')
    expect(ctx.state.scopeLoading).toBe(false)

    dashboardAPI.student.mockResolvedValueOnce({ data: { scope: 'course-3' } })
    await ctx.loadScope(3, 30)
    expect(ctx.state.error).toBe('')
    expect(ctx.state.dashboard).toEqual({ scope: 'course-3' })
  })

  it('丢弃过期 scope 响应，避免旧课程覆盖新课程', async () => {
    const ctx = useStudentContext()
    ctx.setOwner(7)

    const slow = deferred()
    const fast = deferred()
    dashboardAPI.student.mockReturnValueOnce(slow.promise).mockReturnValueOnce(fast.promise)

    const p1 = ctx.loadScope(1, 10)
    const p2 = ctx.loadScope(2, 20)

    fast.resolve({ data: { scope: 'course-2' } })
    await p2
    expect(ctx.state.dashboard).toEqual({ scope: 'course-2' })

    slow.resolve({ data: { scope: 'course-1' } })
    await p1
    expect(ctx.state.dashboard).toEqual({ scope: 'course-2' })
    expect(ctx.state.error).toBe('')
  })
})

describe('studentContext term isolation', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    resetStudentContext()
  })

  it('loads the restored term explicitly and never keeps another term as overview fallback', async () => {
    sessionStorage.setItem('dai.student.context.v1:7', JSON.stringify({
      termId: 2, courseId: 12, offeringId: 21,
    }))
    academicsAPI.listTerms.mockResolvedValue({
      data: { items: [{ id: 1, name: '当前学期', status: 'active' }, { id: 2, name: '已关闭学期', status: 'closed' }], total: 2 },
    })
    dashboardAPI.student.mockImplementation((params) => Promise.resolve({
      data: {
        requestedTerm: params?.academic_term_id,
        summary: { course_count: params?.academic_term_id === 2 ? 1 : 0 },
        courses: params?.academic_term_id === 2 ? [{
          id: 12, title: '历史课程', route: '/student/courses/12',
          course_offerings: [{ id: 21, course_id: 12, code: 'HIST', class_name: '历史班', teacher_name: '张老师', academic_term_id: 2, term_status: 'closed', read_only: true }],
        }] : [],
        announcements: [], priority_items: [], recent_feedback: [],
      },
    }))
    const ctx = useStudentContext()
    ctx.setOwner(7)

    await ctx.load()

    expect(dashboardAPI.student).toHaveBeenNthCalledWith(1, { academic_term_id: 2 })
    expect(ctx.state.termId).toBe(2)
    expect(ctx.state.courseId).toBe(12)
    expect(ctx.state.offeringId).toBe(21)
    expect(ctx.state.allDashboard.requestedTerm).toBe(2)
    expect(ctx.state.dashboard.requestedTerm).toBe(2)
  })

  it('setTerm immediately removes old content and refetches with the new term', async () => {
    academicsAPI.listTerms.mockResolvedValue({
      data: { items: [{ id: 1, name: '秋季', status: 'active' }, { id: 2, name: '春季', status: 'closed' }], total: 2 },
    })
    const first = deferred()
    const second = deferred()
    dashboardAPI.student
      .mockReturnValueOnce(first.promise)
      .mockReturnValueOnce(second.promise)
    const ctx = useStudentContext()
    ctx.setOwner(7)
    const initial = ctx.load()
    await vi.waitFor(() => expect(academicsAPI.listTerms).toHaveBeenCalledTimes(1))
    first.resolve({
      data: {
        requestedTerm: 1,
        courses: [{
          id: 11, title: '秋季课程', route: '/student/courses/11',
          course_offerings: [{ id: 31, course_id: 11, code: 'FALL', class_name: '秋季班', teacher_name: '张老师', academic_term_id: 1, term_status: 'active', read_only: false }],
        }],
        announcements: [{ id: 1, title: '秋季公告' }], priority_items: [{ id: 99, title: '秋季待办' }],
        recent_feedback: [{ id: 88, title: '秋季反馈' }],
      },
    })
    await initial
    expect(ctx.state.allDashboard.requestedTerm).toBe(1)
    expect(ctx.state.allDashboard.courses[0].title).toBe('秋季课程')

    const reload = ctx.setTerm(2)
    // Synchronous handoff: no old course, feedback or announcements remain.
    expect(ctx.state.termId).toBe(2)
    expect(ctx.state.courseId).toBeNull()
    expect(ctx.state.offeringId).toBeNull()
    expect(ctx.state.ready).toBe(false)
    expect(ctx.state.allDashboard).toBeNull()
    expect(ctx.state.dashboard).toBeNull()
    await vi.waitFor(() => expect(dashboardAPI.student).toHaveBeenCalledTimes(2))
    expect(dashboardAPI.student).toHaveBeenNthCalledWith(2, { academic_term_id: 2 })
    second.resolve({ data: { requestedTerm: 2, courses: [], announcements: [], priority_items: [], recent_feedback: [] } })
    await reload
    expect(ctx.state.ready).toBe(true)
    expect(ctx.state.allDashboard.requestedTerm).toBe(2)
  })

  it('drops a slow previous-term response and keeps scoped queries tied to the selected term', async () => {
    academicsAPI.listTerms.mockResolvedValue({
      data: { items: [{ id: 1, name: '秋季', status: 'active' }, { id: 2, name: '春季', status: 'closed' }], total: 2 },
    })
    const slow = deferred()
    dashboardAPI.student.mockReturnValueOnce(slow.promise)
    const ctx = useStudentContext()
    ctx.setOwner(7)
    const loading = ctx.load()
    await vi.waitFor(() => expect(dashboardAPI.student).toHaveBeenCalledTimes(1))
    dashboardAPI.student.mockResolvedValueOnce({ data: { requestedTerm: 2, courses: [] } })
    const switched = ctx.setTerm(2)
    await vi.waitFor(() => expect(dashboardAPI.student).toHaveBeenCalledTimes(2))
    expect(dashboardAPI.student).toHaveBeenNthCalledWith(2, { academic_term_id: 2 })
    await switched
    slow.resolve({ data: { requestedTerm: 1, courses: [{ id: 99, title: '旧学期绝不能回填' }] } })
    await loading
    expect(ctx.state.allDashboard.requestedTerm).toBe(2)
    expect(ctx.state.allDashboard.courses).toEqual([])

    dashboardAPI.student.mockResolvedValueOnce({ data: { requestedTerm: 2, scope: 'closed-history' } })
    await ctx.loadScope(55, 66)
    expect(dashboardAPI.student).toHaveBeenLastCalledWith({
      academic_term_id: 2, course_id: 55, offering_id: 66,
    })
    expect(ctx.state.dashboard.requestedTerm).toBe(2)
  })
})
