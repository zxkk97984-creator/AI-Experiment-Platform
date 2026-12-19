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
