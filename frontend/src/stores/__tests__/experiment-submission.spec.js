import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { experimentsAPI } from '../../api/experiments.js'
import { useExperimentStore } from '../experiment.js'

vi.mock('../../api/experiments.js', () => ({
  experimentsAPI: {
    ensureForModule: vi.fn(),
    getRecordDetail: vi.fn(),
    getActiveExecution: vi.fn(),
    saveCells: vi.fn(),
    submitRecord: vi.fn(),
    listSubmissions: vi.fn(),
  },
}))

function deferred() {
  let resolve, reject
  const promise = new Promise((onSuccess, onError) => {
    resolve = onSuccess
    reject = onError
  })
  return { promise, resolve, reject }
}

const accepted = { data: { id: 91, attempt_number: 2 } }
const conflict = code => ({ response: { status: 409, data: { detail: { code } } } })

describe('student notebook submission', () => {
  let store

  async function open(recordId, revision) {
    experimentsAPI.ensureForModule.mockResolvedValueOnce({ data: { id: recordId, record_revision: revision } })
    experimentsAPI.getRecordDetail.mockResolvedValueOnce({ data: {
      record_revision: revision,
      cells: [{ id: 'code', type: 'code', source: 'x = 0', student_editable: true }],
    } })
    await store.openModule(recordId)
  }

  beforeEach(async () => {
    vi.resetAllMocks()
    vi.useFakeTimers()
    setActivePinia(createPinia())
    experimentsAPI.getActiveExecution.mockResolvedValue({ data: null })
    store = useExperimentStore()
    await open(17, 4)
  })

  afterEach(() => {
    store.destroy()
    vi.useRealTimers()
  })

  it('waits for edits made mid-save, submits the final revision once, and ignores a double click', async () => {
    const pending = deferred()
    experimentsAPI.saveCells.mockReturnValueOnce(pending.promise).mockResolvedValueOnce({ data: { record_revision: 6 } })
    experimentsAPI.submitRecord.mockResolvedValueOnce(accepted)

    store.updateCellSource('code', 'x = 1')
    const first = store.submitExperiment({ optional_stage_ids: ['bonus'] })
    store.updateCellSource('code', 'x = 2')
    expect(await store.submitExperiment()).toBe(false)
    expect(experimentsAPI.submitRecord).not.toHaveBeenCalled()
    pending.resolve({ data: { record_revision: 5 } })

    expect(await first).toBe(true)
    expect(experimentsAPI.saveCells.mock.calls).toEqual([
      [17, { code: 'x = 1' }, 4],
      [17, { code: 'x = 2' }, 5],
    ])
    expect(experimentsAPI.submitRecord).toHaveBeenCalledTimes(1)
    expect(experimentsAPI.submitRecord).toHaveBeenCalledWith(17, expect.any(String), {
      expected_record_revision: 6,
      optional_stage_ids: ['bonus'],
    })
    expect(store.recordRevision).toBe(7)
    expect(store.submitAttemptCount).toBe(2)
    expect(store.submissions).toEqual([accepted.data])
  })

  it('does not submit stale code after a save error and retries the unsaved edit', async () => {
    experimentsAPI.saveCells.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ data: { record_revision: 5 } })
    experimentsAPI.submitRecord.mockResolvedValueOnce(accepted)
    store.updateCellSource('code', 'x = 3')

    expect(await store.submitExperiment()).toBe(false)
    expect(experimentsAPI.submitRecord).not.toHaveBeenCalled()
    expect(store.dirty).toBe(true)
    expect(store.submitting).toBe(false)
    expect(await store.submitExperiment()).toBe(true)
    expect(experimentsAPI.saveCells).toHaveBeenLastCalledWith(17, { code: 'x = 3' }, 4)
    expect(experimentsAPI.submitRecord).toHaveBeenCalledWith(17, expect.any(String), { expected_record_revision: 5 })
  })

  it('reuses the same request ID after a lost response without duplicating the recovered history row', async () => {
    experimentsAPI.submitRecord.mockRejectedValueOnce(new Error('timeout')).mockResolvedValueOnce(accepted)
    experimentsAPI.listSubmissions.mockResolvedValueOnce({ data: { items: [{ ...accepted.data, score: null }] } })

    expect(await store.submitExperiment()).toBe(false)
    const requestId = experimentsAPI.submitRecord.mock.calls[0][1]
    expect(requestId).toBeTruthy()
    expect(store.recordRevision).toBe(4)
    expect(store.submitAttemptCount).toBe(0)
    await store.loadSubmissions()
    expect(await store.submitExperiment()).toBe(true)
    expect(experimentsAPI.submitRecord.mock.calls[1][1]).toBe(requestId)
    expect(store.currentClientRequestId).toBeNull()
    expect(store.submissions).toEqual([accepted.data])
  })

  it.each(['artifact', 'optional stages', 'saved code'])('changes the retry ID for a different %s', async change => {
    experimentsAPI.submitRecord.mockRejectedValueOnce(new Error('timeout')).mockResolvedValueOnce(accepted)
    const options = change === 'artifact' ? { artifact_id: 7 } : { optional_stage_ids: ['bonus'] }
    expect(await store.submitExperiment(options)).toBe(false)
    if (change === 'artifact') options.artifact_id = 8
    if (change === 'optional stages') options.optional_stage_ids = []
    if (change === 'saved code') {
      store.updateCellSource('code', 'x = 4')
      experimentsAPI.saveCells.mockResolvedValueOnce({ data: { record_revision: 5 } })
    }

    expect(await store.submitExperiment(options)).toBe(true)
    const [original, retry] = experimentsAPI.submitRecord.mock.calls
    expect(retry[1]).toBeTruthy()
    expect(retry[1]).not.toBe(original[1])
    expect(retry[2]).toEqual({ ...options, expected_record_revision: change === 'saved code' ? 5 : 4 })
  })

  it.each(['RECORD_REVISION_CONFLICT', 'PROGRESSION_REVISION_CONFLICT'])('blocks further submissions on %s until reload', async code => {
    experimentsAPI.submitRecord.mockRejectedValueOnce(conflict(code)).mockResolvedValueOnce(accepted)
    expect(await store.submitExperiment()).toBe(false)
    expect(store.conflict).toBe(true)
    expect(store.error.code).toBe(code)
    expect(await store.submitExperiment()).toBe(false)
    expect(experimentsAPI.submitRecord).toHaveBeenCalledTimes(1)

    await open(17, 5)
    expect(await store.submitExperiment()).toBe(true)
    expect(experimentsAPI.submitRecord).toHaveBeenLastCalledWith(17, expect.any(String), { expected_record_revision: 5 })
  })

  it.each(['success', 'conflict'])('ignores late %s and history from the previous notebook while submitting another', async result => {
    const old = deferred()
    const history = deferred()
    const current = deferred()
    experimentsAPI.submitRecord.mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise)
    experimentsAPI.listSubmissions.mockReturnValueOnce(history.promise)
    const oldSubmit = store.submitExperiment()
    const oldHistory = store.loadSubmissions()

    await open(18, 1)
    const newSubmit = store.submitExperiment()
    const requestId = store.currentClientRequestId
    if (result === 'success') old.resolve(accepted)
    else old.reject(conflict('RECORD_REVISION_CONFLICT'))
    history.resolve({ data: { items: [accepted.data] } })
    await oldHistory
    expect(await oldSubmit).toBe(false)
    expect(store.submitting).toBe(true)
    expect(store.currentClientRequestId).toBe(requestId)
    expect(store.conflict).toBe(false)
    expect(store.recordRevision).toBe(1)
    expect(store.submissions).toEqual([])
    expect(store.submitAttemptCount).toBe(0)
    expect(store.lastSubmitTime).toBeNull()

    current.resolve({ data: { id: 92, attempt_number: 1 } })
    expect(await newSubmit).toBe(true)
    expect(store.submissions.map(row => row.id)).toEqual([92])
  })
})
