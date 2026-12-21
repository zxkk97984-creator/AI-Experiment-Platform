import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

const mocks = vi.hoisted(() => ({
  authAPI: { login: vi.fn(), logout: vi.fn(), refresh: vi.fn(), me: vi.fn() },
  academicsAPI: { listTerms: vi.fn() },
  offeringsAPI: { list: vi.fn() },
}))

vi.mock('../../api/auth.js', () => ({ authAPI: mocks.authAPI }))
vi.mock('../../api/academics.js', () => ({ academicsAPI: mocks.academicsAPI }))
vi.mock('../../api/offerings.js', () => ({ offeringsAPI: mocks.offeringsAPI }))

import { useAuthStore } from '../auth.js'
import { resetTeacherContext, useTeacherContext } from '../teacherContext.js'

function offering(id, termId = 2) {
  return { id, academic_term_id: termId, course_id: id + 10, teacher_id: 7, status: 'active' }
}

describe('session identity boundaries', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    sessionStorage.clear()
    setActivePinia(createPinia())
    resetTeacherContext()
    mocks.authAPI.logout.mockResolvedValue({})
  })

  it('clearSession clears a loaded teacher context even when no layout owns it', async () => {
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a' })
    mocks.academicsAPI.listTerms.mockResolvedValue({ data: { items: [{ id: 2, status: 'active' }], total: 1 } })
    mocks.offeringsAPI.list.mockResolvedValue({ data: { items: [offering(21)], total: 1 } })
    const context = useTeacherContext()
    await context.load()
    expect(context.state.ready).toBe(true)

    auth.clearSession()

    expect(context.state.ready).toBe(false)
    expect(context.state.terms).toEqual([])
    expect(context.state.offerings).toEqual([])
    expect(context.state.termId).toBeNull()
    expect(context.state.offeringId).toBeNull()
    expect([...Object.keys(sessionStorage)].filter(key => key.includes('teacher.context'))).toEqual([])
  })

  it('login as another teacher drops A selections and fetches only B data', async () => {
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a' })
    mocks.academicsAPI.listTerms.mockResolvedValue({ data: { items: [{ id: 2, status: 'active' }], total: 1 } })
    mocks.offeringsAPI.list.mockResolvedValue({ data: { items: [offering(21)], total: 1 } })
    const context = useTeacherContext()
    await context.load()
    expect(context.state.offeringId).toBe(21)

    mocks.authAPI.login.mockResolvedValue({
      data: { access_token: 'token-b', user: { id: 12, role: 'teacher', username: 'teacher_b' } },
    })
    await auth.login('teacher_b', 'secret')

    expect(context.state.ready).toBe(false)
    expect(context.state.offerings).toEqual([])
    expect(context.state.offeringId).toBeNull()

    mocks.academicsAPI.listTerms.mockResolvedValue({ data: { items: [{ id: 3, status: 'active' }], total: 1 } })
    mocks.offeringsAPI.list.mockResolvedValue({ data: { items: [offering(31, 3)], total: 1 } })
    await context.load()
    expect(context.state.termId).toBe(3)
    expect(context.state.offeringId).toBe(31)
    expect(context.state.offerings.map(item => item.id)).toEqual([31])
  })

  it('ignores the legacy unowned cache and stores choices under the authenticated owner', async () => {
    sessionStorage.setItem('dai.teacher.context.v1', JSON.stringify({ termId: 99, offeringId: 98 }))
    const auth = useAuthStore()
    auth.setAccessToken('token-b')
    auth.setUser({ id: 12, role: 'teacher', username: 'teacher_b' })
    mocks.academicsAPI.listTerms.mockResolvedValue({ data: { items: [{ id: 3, status: 'active' }], total: 1 } })
    mocks.offeringsAPI.list.mockResolvedValue({ data: { items: [offering(31, 3)], total: 1 } })
    const context = useTeacherContext()

    await context.load()

    expect(context.state.termId).toBe(3)
    expect(context.state.offeringId).toBe(31)
    expect(sessionStorage.getItem('dai.teacher.context.v1')).toBeNull()
    const persisted = JSON.parse(sessionStorage.getItem('dai.teacher.context.v2:12:teacher'))
    expect(persisted).toMatchObject({ termId: 3, offeringId: 31, ownerUserId: 12, ownerRole: 'teacher' })
  })

  it('drops late success and failure from the previous teacher after login switches identity', async () => {
    let resolveTerms
    let rejectOfferings
    mocks.academicsAPI.listTerms.mockImplementation(() => new Promise(resolve => { resolveTerms = resolve }))
    mocks.offeringsAPI.list.mockImplementation(() => new Promise((_, reject) => { rejectOfferings = reject }))
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a' })
    const context = useTeacherContext()
    const slowLoad = context.load()

    mocks.authAPI.login.mockResolvedValue({
      data: { access_token: 'token-b', user: { id: 12, role: 'teacher', username: 'teacher_b' } },
    })
    await auth.login('teacher_b', 'secret')
    resolveTerms({ data: { items: [{ id: 2, status: 'active' }], total: 1 } })
    rejectOfferings(new Error('late failure from A'))
    await slowLoad

    expect(context.state.ready).toBe(false)
    expect(context.state.failed).toBe(false)
    expect(context.state.loading).toBe(false)
    expect(context.state.terms).toEqual([])
    expect(context.state.offerings).toEqual([])
  })

  it('keeps the same owner selection when only profile fields or tokens refresh', async () => {
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a' })
    mocks.academicsAPI.listTerms.mockResolvedValue({ data: { items: [{ id: 2, status: 'active' }], total: 1 } })
    mocks.offeringsAPI.list.mockResolvedValue({ data: { items: [offering(21)], total: 1 } })
    const context = useTeacherContext()
    await context.load()
    const generation = auth.sessionGeneration

    auth.setAccessToken('refreshed-token')
    auth.setUser({ id: 11, role: 'teacher', username: 'teacher_a', real_name: '更新后的姓名' })

    expect(context.state.ready).toBe(true)
    expect(context.state.offeringId).toBe(21)
    expect(auth.sessionGeneration).toBe(generation)
  })

  it('resets scopes when the same account changes role', async () => {
    const auth = useAuthStore()
    auth.setAccessToken('token-a')
    auth.setUser({ id: 11, role: 'teacher', username: 'shared' })
    mocks.academicsAPI.listTerms.mockResolvedValue({ data: { items: [{ id: 2, status: 'active' }], total: 1 } })
    mocks.offeringsAPI.list.mockResolvedValue({ data: { items: [offering(21)], total: 1 } })
    const context = useTeacherContext()
    await context.load()

    auth.setUser({ id: 11, role: 'student', username: 'shared' })

    expect(context.state.ready).toBe(false)
    expect(context.state.offerings).toEqual([])
  })
})
