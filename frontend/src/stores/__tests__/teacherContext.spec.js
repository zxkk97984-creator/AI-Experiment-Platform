import { beforeEach, describe, expect, it, vi } from 'vitest'

const academicsAPI = vi.hoisted(() => ({ listTerms: vi.fn() }))
const offeringsAPI = vi.hoisted(() => ({ list: vi.fn() }))

vi.mock('../../api/academics.js', () => ({ academicsAPI }))
vi.mock('../../api/offerings.js', () => ({ offeringsAPI }))

import { resetTeacherContext, useTeacherContext } from '../teacherContext.js'

function offering(id, termId) {
  return { id, academic_term_id: termId, course_id: id + 10, teacher_id: 7, status: 'active' }
}

describe('teacherContext real API pagination', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    resetTeacherContext()
    academicsAPI.listTerms.mockResolvedValue({
      data: { items: [{ id: 2, status: 'active' }, { id: 1, status: 'closed' }], total: 2 },
    })
  })

  it('follows the linked term and respects the API read_only and can_write flags', async () => {
    const items = [{ ...offering(1, 2), read_only: true }, { ...offering(2, 2), can_write: false }, offering(3, 1)]
    offeringsAPI.list.mockResolvedValue({ data: { items, total: items.length } })
    const context = useTeacherContext()
    await context.load()
    for (const id of [1, 2, 3]) {
      context.setOffering(id)
      expect(context.isReadonly.value).toBe(true)
    }
    expect(context.state.termId).toBe(1)
  })

  it('uses the backend maximum page_size and loads every offering page', async () => {
    const all = Array.from({ length: 120 }, (_, index) => offering(index + 1, index < 105 ? 2 : 1))
    offeringsAPI.list.mockImplementation(({ page, page_size }) => Promise.resolve({
      data: { items: all.slice((page - 1) * page_size, page * page_size), page, page_size, total: all.length },
    }))
    const context = useTeacherContext()
    await context.load()

    expect(academicsAPI.listTerms).toHaveBeenCalledTimes(1)
    expect(academicsAPI.listTerms).toHaveBeenCalledWith({ page: 1, page_size: 100 })
    expect(offeringsAPI.list.mock.calls).toEqual([
      [{ page: 1, page_size: 100 }],
      [{ page: 2, page_size: 100 }],
    ])
    expect(context.state.failed).toBe(false)
    expect(context.state.ready).toBe(true)
    expect(context.state.offerings).toHaveLength(120)
    expect(context.state.termId).toBe(2)
    expect(context.state.offeringId).toBe(1)
    expect(context.visibleOfferings.value).toHaveLength(105)
  })

  it('marks the context failed and clears loading when a later page fails', async () => {
    const all = Array.from({ length: 120 }, (_, index) => offering(index + 1, 2))
    offeringsAPI.list
      .mockResolvedValueOnce({ data: { items: all.slice(0, 100), page: 1, page_size: 100, total: 120 } })
      .mockRejectedValueOnce(new Error('network down'))
    const context = useTeacherContext()
    await context.load()

    expect(context.state.failed).toBe(true)
    expect(context.state.ready).toBe(false)
    expect(context.state.loading).toBe(false)
    // Retrying a failed load is possible and replaces the old list.
    offeringsAPI.list.mockResolvedValue({ data: { items: all, page: 1, page_size: 100, total: 120 } })
    await context.load()
    expect(context.state.failed).toBe(false)
    expect(context.state.ready).toBe(true)
    expect(context.state.offerings).toHaveLength(120)
  })
})
