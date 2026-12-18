import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('../../../../api/client.js', () => ({ default: { post: mocks.post } }))

import { normalizePreflight, preflightFromError, requestGradebookPreflight } from '../preflight.js'

describe('成绩簿破坏性配置预检适配器（task-8 后端契约）', () => {
  beforeEach(() => {
    vi.resetAllMocks()
  })

  it('归一服务端预检响应：受影响未发布分项/录入、总数、历史边界与令牌', () => {
    const impact = {
      destructive: true, requires_confirmation: true,
      affected_columns: [{ key: 'lab', column_key: 'lab', title: '实验报告', category_key: 'regular', source_kind: 'manual', source_id: null, action: 'delete', entry_count: 2 }],
      affected_entries: [{ student_id: 9, student_no: '0009', student_name: '陈同学', column_key: 'lab', column_title: '实验报告', category_key: 'regular', state: 'scored', score: '93.00', reason: '已补充实验说明', action: 'delete', unpublished: true }],
      affected_entries_total: 501, affected_entries_truncated: true, affected_student_count: 1,
      history_boundary: { message: '官方 v3 保持冻结，仅清理草稿未发布录入。', draft_revision: 2, published_revision: 3, preserved: true, frozen: true },
    }
    const normalized = normalizePreflight({
      offering_id: 10, expected_revision: 2, ...impact,
      confirmation_token: 'signed-token', confirmation_expires_at: '2026-12-18T00:00:00Z', impact,
    })
    expect(normalized).toMatchObject({
      destructive: true, requiresConfirmation: true, confirmation: 'signed-token', expiresAt: '2026-12-18T00:00:00Z',
      affectedEntriesTotal: 501, affectedStudentCount: 1,
    })
    expect(normalized.affectedColumns).toEqual([{ key: 'lab', title: '实验报告', categoryKey: 'regular', categoryTitle: '', sourceKind: 'manual', sourceId: null, action: 'delete', entryCount: 2 }])
    expect(normalized.affectedEntries[0]).toMatchObject({
      studentId: 9, studentNo: '0009', studentName: '陈同学', columnTitle: '实验报告', state: 'scored', score: '93.00', reason: '已补充实验说明', action: 'delete', unpublished: true,
    })
    expect(normalized.historyBoundary.message).toContain('官方 v3 保持冻结')
  })

  it('首次建册/非破坏性响应没有令牌且无需确认', () => {
    const normalized = normalizePreflight({
      offering_id: 10, destructive: false, requires_confirmation: false, confirmation_token: null,
      affected_columns: [], affected_entries: [], affected_entries_total: 0, affected_student_count: 0,
      history_boundary: { message: '当前尚无已发布历史快照；本次只影响草稿。', preserved: true, frozen: true },
    })
    expect(normalized.requiresConfirmation).toBe(false)
    expect(normalized.confirmation).toBe('')
    expect(normalized.affectedColumns).toEqual([])
    expect(normalized.historyBoundary.message).toContain('本次只影响草稿')
  })

  it('解析 409 GRADEBOOK_CONFIG_CONFIRM 的新令牌与服务端影响范围', () => {
    const error = { response: { status: 409, data: { detail: {
      code: 'GRADEBOOK_CONFIG_CONFIRM',
      message: '请核对影响后携带确认令牌重试。',
      fields: {
        confirmation: ['new-token'], confirmation_expires_at: '2026-12-18T00:15:00Z',
        impact: {
          offering_id: 10, expected_revision: 2, destructive: true, requires_confirmation: true,
          affected_columns: [{ key: 'lab', column_key: 'lab', title: '实验报告', category_key: 'regular', action: 'delete', entry_count: 0 }],
          affected_entries: [], affected_entries_total: 0, affected_entries_truncated: false, affected_student_count: 0,
          history_boundary: { message: '官方 v3 保持冻结' },
        },
        history_boundary: { message: '官方 v3 保持冻结' },
      },
    } } } }
    const parsed = preflightFromError(error)
    expect(parsed).not.toBeNull()
    expect(parsed.confirmation).toBe('new-token')
    expect(parsed.expiresAt).toBe('2026-12-18T00:15:00Z')
    expect(parsed.requiresConfirmation).toBe(true)
    expect(parsed.affectedColumns[0]).toMatchObject({ key: 'lab', title: '实验报告', action: 'delete', entryCount: 0 })
    expect(parsed.historyBoundary.message).toBe('官方 v3 保持冻结')
    expect(preflightFromError({ response: { data: { detail: { code: 'GRADEBOOK_REVISION_CONFLICT', message: '冲突', fields: {} } } } })).toBeNull()
    expect(preflightFromError(new Error('network'))).toBeNull()
  })

  it('预检请求命中实际后端路径；旧后端 404/405/501 返回 null 以退回前端确认', async () => {
    mocks.post.mockResolvedValueOnce({ data: { destructive: true, requires_confirmation: true, confirmation_token: 'tok', affected_columns: [], affected_entries: [], affected_entries_total: 0 } })
    const configResult = await requestGradebookPreflight('config', 10, { expected_revision: 2, categories: [] })
    expect(mocks.post).toHaveBeenCalledWith('/gradebooks/offerings/10/config/preflight', { expected_revision: 2, categories: [] })
    expect(configResult.confirmation).toBe('tok')

    mocks.post.mockResolvedValueOnce({ data: { requires_confirmation: true, confirmation_token: 'restore-tok', affected_columns: [], affected_entries: [], affected_entries_total: 0 } })
    const restoreResult = await requestGradebookPreflight('restore', 10, { expected_revision: 2, reason: '改用课程模板' })
    expect(mocks.post).toHaveBeenLastCalledWith('/gradebooks/offerings/10/config/restore-default/preflight', { expected_revision: 2, reason: '改用课程模板' })
    expect(restoreResult.confirmation).toBe('restore-tok')

    for (const status of [404, 405, 501]) {
      mocks.post.mockRejectedValueOnce({ response: { status } })
      await expect(requestGradebookPreflight('config', 10, { expected_revision: 2, categories: [] })).resolves.toBeNull()
    }
    mocks.post.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'GRADEBOOK_REVISION_CONFLICT', message: '成绩簿已被其他操作修改' } } } })
    await expect(requestGradebookPreflight('config', 10, { expected_revision: 1, categories: [] })).rejects.toMatchObject({ response: { status: 409 } })
  })
})
