import { beforeEach, expect, it, vi } from 'vitest'

vi.mock('../client.js', () => ({ default: { post: vi.fn() } }))
import client from '../client.js'
import { labsAPI } from '../labs.js'

const payload = { submission_ids: [8], reason: '更新评分标准' }
const url = '/offerings/14/experiments/lesson/9/assessment/regrade'
beforeEach(() => vi.clearAllMocks())

it('只在班级重评的查询串中携带教师核对的目标 ID，不改变请求体', async () => {
  await labsAPI.regradeBatch('lesson', 9, payload, 14, 92)
  expect(client.post.mock.calls).toEqual([[url, payload, { params: { expected_assessment_id: 92 } }]])
})

it('旧班级接口及无班级入口不发送目标参数', async () => {
  await labsAPI.regradeBatch('lesson', 9, payload, 14)
  await labsAPI.regradeBatch('lesson', 9, payload)
  expect(client.post.mock.calls).toEqual([[url, payload], ['/labs/entries/lesson/9/assessment/regrade', payload]])
})
