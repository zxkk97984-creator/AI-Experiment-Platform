import { beforeEach, describe, expect, it, vi } from 'vitest'
import { computed, reactive } from 'vue'

const authState = vi.hoisted(() => ({ role: 'teacher', isAdmin: false }))
const teacherCtx = vi.hoisted(() => ({
  calls: 0,
  load: vi.fn(() => Promise.resolve()),
  setOffering: vi.fn(),
  offering: null,
  readonly: false,
}))

vi.mock('../../../stores/auth.js', () => ({
  useAuthStore: () => authState,
}))
vi.mock('../../../stores/teacherContext.js', () => ({
  useTeacherContext: () => {
    teacherCtx.calls += 1
    return {
      state: reactive({ offerings: [{ id: 11, course_title: '课程A' }] }),
      currentOffering: computed(() => teacherCtx.offering),
      currentTerm: computed(() => ({ id: 2, name: '2026春' })),
      visibleOfferings: computed(() => [{ id: 11, course_title: '课程A' }]),
      isReadonly: computed(() => teacherCtx.readonly),
      load: teacherCtx.load,
      setOffering: teacherCtx.setOffering,
    }
  },
}))

import { useSubmissionContext } from '../useSubmissionContext.js'

describe('useSubmissionContext', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    authState.role = 'teacher'
    authState.isAdmin = false
    teacherCtx.calls = 0
    teacherCtx.offering = { id: 11, course_title: '课程A' }
    teacherCtx.readonly = true
  })

  it('教师会话正常委托 teacherContext', async () => {
    const ctx = useSubmissionContext()
    expect(teacherCtx.calls).toBe(1)
    expect(ctx.currentOffering.value).toEqual({ id: 11, course_title: '课程A' })
    expect(ctx.currentTerm.value).toEqual({ id: 2, name: '2026春' })
    expect(ctx.visibleOfferings.value).toHaveLength(1)
    expect(ctx.isReadonly.value).toBe(true)
    await ctx.load(true)
    ctx.setOffering(11)
    expect(teacherCtx.load).toHaveBeenCalledWith(true)
    expect(teacherCtx.setOffering).toHaveBeenCalledWith(11)
  })

  it('管理员会话不实例化也不调用 teacherContext，不泄露 readonly/offering', async () => {
    authState.role = 'admin'
    authState.isAdmin = true
    const ctx = useSubmissionContext()
    expect(teacherCtx.calls).toBe(0)
    expect(ctx.currentOffering.value).toBeNull()
    expect(ctx.currentTerm.value).toBeNull()
    expect(ctx.visibleOfferings.value).toEqual([])
    expect(ctx.isReadonly.value).toBe(false)
    await ctx.load(true)
    ctx.setOffering(11)
    expect(teacherCtx.load).not.toHaveBeenCalled()
    expect(teacherCtx.setOffering).not.toHaveBeenCalled()
  })
})
