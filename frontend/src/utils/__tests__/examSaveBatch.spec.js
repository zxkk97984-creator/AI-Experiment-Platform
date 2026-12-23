import { describe, expect, it } from 'vitest'
import { jsonByteSize, selectExamSaveBatch } from '../examSaveBatch.js'

describe('考试批量保存分块', () => {
  it('按字节与条数拆分长代码答案，并在下一批继续发送', () => {
    const pending = {}
    for (let id = 1; id <= 9; id += 1) pending[id] = 'a'.repeat(60000) + id
    const all = selectExamSaveBatch({ entryIds: Object.keys(pending), pending, makePayload: (id, value) => ({ question_id: Number(id), code_answer: value }) })
    expect(all.entries.length).toBeGreaterThan(0)
    expect(all.entries.length).toBeLessThan(9)
    expect(all.entries.every(item => jsonByteSize(item.payload) <= 512 * 1024)).toBe(true)
    const sent = all.entries.map(item => item.id)
    const rest = selectExamSaveBatch({ entryIds: Object.keys(pending).filter(id => !sent.includes(id)), pending, makePayload: (id, value) => ({ question_id: Number(id), code_answer: value }) })
    expect(sent.length + rest.entries.length).toBe(9)
    expect(rest.entries.every(item => !sent.includes(item.id))).toBe(true)
  })

  it('事件与答案共享字节预算且各自不超过条数上限', () => {
    const events = Array.from({ length: 130 }, (_, i) => ({ kind: 'blur', client_ts: String(i) }))
    const batch = selectExamSaveBatch({ entryIds: [], pending: {}, events, makePayload: () => ({}) })
    expect(batch.entries).toEqual([])
    expect(batch.events.length).toBe(100)
  })
})
