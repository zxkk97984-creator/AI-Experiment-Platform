import { beforeEach, describe, expect, it, vi } from 'vitest'

const clientMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
vi.mock('../../../api/client.js', () => ({ default: clientMock }))

import { assignmentWorkflowApi, resetWorkflowApiCache, isNotFound } from '../assignmentWorkflowApi.js'

beforeEach(() => {
  vi.clearAllMocks()
  resetWorkflowApiCache()
})

describe('作业发布 / 名单接口适配（be-assignment 已落地契约）', () => {
  it('发布预检走 GET /assignments/{id}/publish/preflight 并带计分去向参数', async () => {
    clientMock.get.mockResolvedValue({ data: { ready: true, revision: 'r'.repeat(64), digest: 'd'.repeat(64) } })
    const res = await assignmentWorkflowApi.publishPreflight(7, { gradebook_enabled: true, gradebook_category_key: 'regular' })
    expect(clientMock.get).toHaveBeenCalledWith('/assignments/7/publish/preflight', {
      params: { gradebook_enabled: true, gradebook_category_key: 'regular' },
    })
    expect(res.data.ready).toBe(true)
    expect(res.endpoint.url(7)).toBe('/assignments/7/publish/preflight')
  })

  it('发布确认走 POST /publish/confirm，仅 404 时回退旧 /publish', async () => {
    const payload = { gradebook_binding: { enabled: true, category_key: 'regular' }, expected_revision: 'r'.repeat(64), expected_digest: 'd'.repeat(64) }
    clientMock.post.mockResolvedValueOnce({ data: { status: 'published', already_published: false } })
    await assignmentWorkflowApi.confirmPublish(7, payload)
    expect(clientMock.post).toHaveBeenCalledWith('/assignments/7/publish/confirm', payload)

    clientMock.post.mockReset()
    clientMock.post.mockRejectedValueOnce({ response: { status: 404 } }).mockResolvedValueOnce({ data: { status: 'published' } })
    await assignmentWorkflowApi.confirmPublish(7, payload)
    expect(clientMock.post).toHaveBeenNthCalledWith(1, '/assignments/7/publish/confirm', payload)
    expect(clientMock.post).toHaveBeenNthCalledWith(2, '/assignments/7/publish', payload)
  })

  it('发布确认遇到 409 业务冲突不静默回退旧接口', async () => {
    clientMock.post.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'ASSIGNMENT_PUBLISH_STALE' } } } })
    await expect(assignmentWorkflowApi.confirmPublish(7, { expected_revision: 'old' })).rejects.toMatchObject({ response: { status: 409 } })
    expect(clientMock.post).toHaveBeenCalledTimes(1)
  })

  it('名单下钻把前端 anomaly 分组映射为后端 abnormal 枚举；404 时回退候选路径', async () => {
    clientMock.get.mockResolvedValueOnce({ data: { items: [], total: 0 } })
    const res = await assignmentWorkflowApi.roster(7, { group: 'anomaly', q: '周', page: 2, page_size: 10 })
    expect(clientMock.get).toHaveBeenCalledWith('/assignments/7/progress/students', {
      params: { group: 'abnormal', q: '周', page: 2, page_size: 10 },
    })
    expect(res.endpoint).toBe('/assignments/7/progress/students')

    clientMock.get.mockReset()
    clientMock.get.mockRejectedValueOnce({ response: { status: 404 } }).mockResolvedValueOnce({ data: { items: [], total: 0 } })
    const fallback = await assignmentWorkflowApi.roster(7, { group: 'not_started' })
    expect(clientMock.get).toHaveBeenNthCalledWith(1, '/assignments/7/progress/students', { params: { group: 'not_started' } })
    expect(fallback.endpoint).toBe('/assignments/7/progress/roster')
  })

  it('导出优先请求服务端 CSV Blob；所有候选 404 时抛出可被视图识别的失败', async () => {
    const blob = new Blob(['姓名,学号'], { type: 'text/csv' })
    clientMock.get.mockResolvedValueOnce({ data: blob, headers: {} })
    const res = await assignmentWorkflowApi.exportRoster(7, { group: 'partial', q: '周' })
    expect(clientMock.get).toHaveBeenCalledWith('/assignments/7/progress/students/export', {
      params: { group: 'partial', q: '周', format: 'csv' }, responseType: 'blob',
    })
    expect(res.data).toBe(blob)

    clientMock.get.mockReset()
    clientMock.get.mockRejectedValue({ response: { status: 404 } })
    await expect(assignmentWorkflowApi.exportRoster(7, {})).rejects.toMatchObject({ response: { status: 404 } })
  })

  it('所有预检候选均不存在时返回 null（交由视图回退本地完整性检查）', async () => {
    clientMock.get.mockRejectedValue({ response: { status: 404 } })
    clientMock.post.mockRejectedValue({ response: { status: 404 } })
    await expect(assignmentWorkflowApi.publishPreflight(7, {})).resolves.toBeNull()
    expect(clientMock.get.mock.calls.length + clientMock.post.mock.calls.length).toBe(4)
  })

  it('isNotFound 仅识别 404/405/501', () => {
    expect(isNotFound({ response: { status: 404 } })).toBe(true)
    expect(isNotFound({ response: { status: 405 } })).toBe(true)
    expect(isNotFound({ response: { status: 409 } })).toBe(false)
    expect(isNotFound(new Error('network'))).toBe(false)
    expect(isNotFound(null)).toBe(false)
  })
})
