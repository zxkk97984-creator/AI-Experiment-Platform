import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { useExperimentStore } from '../../../stores/experiment.js'

const toast = vi.hoisted(() => vi.fn())

vi.mock('../../../stores/app.js', () => ({
  useAppStore: () => ({ showToast: toast }),
}))

vi.mock('../../../api/experiments.js', () => ({
  experimentsAPI: {
    ensureForLesson: vi.fn(),
    ensureForModule: vi.fn(),
    getRecordDetail: vi.fn(),
    saveCells: vi.fn(),
    executeCell: vi.fn(),
    getExecution: vi.fn(),
    getActiveExecution: vi.fn(),
    cancelExecution: vi.fn(),
    interrupt: vi.fn(),
    restart: vi.fn(),
  },
}))

vi.mock('../../../api/labs.js', () => ({
  labsAPI: { checkCell: vi.fn(), getRun: vi.fn() },
}))

import { experimentsAPI } from '../../../api/experiments.js'

async function openStore() {
  experimentsAPI.ensureForModule.mockResolvedValue({ data: { id: 101, record_revision: 1 } })
  experimentsAPI.getRecordDetail.mockResolvedValue({
    data: {
      id: 101,
      record_revision: 1,
      entry_name: '执行状态用例',
      cells: [{ id: 'c1', type: 'code', source: 'print(1)', order: 0, student_editable: true }],
    },
  })
  experimentsAPI.getActiveExecution.mockResolvedValue({ data: { execution: null } })
  const store = useExperimentStore()
  await store.openModule(7)
  return store
}

describe('experiment store async cell execution', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    vi.useFakeTimers()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('posts with an idempotency key and polls until the terminal state', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 5, status: 'queued', cell_id: 'c1', timeout_seconds: 120 },
    })
    experimentsAPI.getExecution
      .mockResolvedValueOnce({ data: { status: 'running', cell_id: 'c1' } })
      .mockResolvedValueOnce({
        data: {
          status: 'succeeded', cell_id: 'c1', execution_time_ms: 12, execution_count: 1,
          outputs: [{ msg_type: 'stream', content: { text: 'ok' } }],
        },
      })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)

    expect(experimentsAPI.executeCell).toHaveBeenCalledTimes(1)
    const requestId = experimentsAPI.executeCell.mock.calls[0][3]
    expect(requestId).toBeTruthy()
    expect(store.executingCellId).toBe('c1')
    expect(store.cells[0].isRunning).toBe(true)

    await vi.advanceTimersByTimeAsync(2000)
    await running

    expect(experimentsAPI.getExecution).toHaveBeenCalledTimes(2)
    expect(store.cells[0].outputs.outputs[0].content.text).toBe('ok')
    expect(store.cells[0].outputs.execution_count).toBe(1)
    expect(store.cells[0].isRunning).toBe(false)
    expect(store.executingCellId).toBeNull()
    expect(store.executionNotices.c1).toBeUndefined()
  })

  it('keeps the idempotency key across a network failure so a retry cannot duplicate work', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockRejectedValueOnce(new Error('network down'))

    await store.executeCell('c1', false)
    expect(experimentsAPI.executeCell).toHaveBeenCalledTimes(1)
    const firstKey = experimentsAPI.executeCell.mock.calls[0][3]

    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 6, status: 'queued', cell_id: 'c1', timeout_seconds: 120 },
    })
    experimentsAPI.getExecution.mockResolvedValueOnce({
      data: { status: 'cancelled', cell_id: 'c1', timeout_seconds: 120 },
    })
    const retry = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    await retry

    expect(experimentsAPI.executeCell.mock.calls[1][3]).toBe(firstKey)
  })

  it('reports a timeout as an interrupted run with variables preserved', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 9, status: 'queued', cell_id: 'c1', timeout_seconds: 120 },
    })
    experimentsAPI.getExecution.mockResolvedValueOnce({
      data: {
        status: 'timeout', cell_id: 'c1', timeout_seconds: 120, state_lost: false,
        outputs: [{ msg_type: 'stream', content: { text: '1/100' } }], execution_time_ms: 120000,
      },
    })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    await running

    expect(store.executionNotices.c1.level).toBe('warning')
    expect(store.executionNotices.c1.message).toContain('已中断本次执行')
    expect(store.executionNotices.c1.message).toContain('内存变量已保留')
    expect(store.kernelStateLost).toBe(false)
    expect(store.cells[0].outputs.outputs[0].content.text).toBe('1/100')
  })

  it('flags a rebuilt kernel as state lost and asks the student to rerun from scratch', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 11, status: 'queued', cell_id: 'c1', timeout_seconds: 120 },
    })
    experimentsAPI.getExecution.mockResolvedValueOnce({
      data: {
        status: 'failed', cell_id: 'c1', state_lost: true, error_code: 'KERNEL_UNRESPONSIVE',
        error_message: '内核无响应，已重建：内存中的变量、导入与模型状态已丢失，请从头重新运行全部单元格',
        outputs: [],
      },
    })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    await running

    expect(store.kernelStateLost).toBe(true)
    expect(store.executionNotices.c1.level).toBe('error')
    expect(store.executionNotices.c1.message).toContain('请从头重新运行全部单元格')
    expect(store.cells[0].outputs).toBeNull()
  })

  it('resumes polling for an execution that was still running when the page was reloaded', async () => {
    const store = await openStore()
    experimentsAPI.getActiveExecution.mockResolvedValue({
      data: { execution: { id: 21, cell_id: 'c1', status: 'running', timeout_seconds: 120 } },
    })
    experimentsAPI.getExecution.mockResolvedValueOnce({
      data: {
        status: 'succeeded', cell_id: 'c1', execution_count: 3, execution_time_ms: 50,
        outputs: [{ msg_type: 'stream', content: { text: 'resumed' } }],
      },
    })

    const resumed = store.resumeActiveExecution()
    await vi.advanceTimersByTimeAsync(0)
    await resumed

    expect(experimentsAPI.getActiveExecution).toHaveBeenCalledWith(101)
    expect(store.cells[0].outputs.outputs[0].content.text).toBe('resumed')
    expect(store.executingCellId).toBeNull()
  })

  it('cancels the active execution instead of the kernel when one is running', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 31, status: 'queued', cell_id: 'c1', timeout_seconds: 120 },
    })
    experimentsAPI.getExecution
      .mockResolvedValueOnce({ data: { status: 'running', cell_id: 'c1' } })
      .mockResolvedValueOnce({ data: { status: 'cancelled', cell_id: 'c1' } })
    experimentsAPI.cancelExecution.mockResolvedValue({ data: { id: 31, status: 'cancelled' } })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    await store.cancelExecution()

    expect(experimentsAPI.cancelExecution).toHaveBeenCalledWith(101, 31)
    expect(experimentsAPI.interrupt).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(2000)
    await running
    expect(store.executionNotices.c1.message).toBe('已中断本次执行')
  })

  it('falls back to the kernel interrupt when no execution is tracked', async () => {
    const store = await openStore()
    experimentsAPI.interrupt.mockResolvedValue({ data: { status: 'interrupted' } })

    await store.cancelExecution()

    expect(experimentsAPI.interrupt).toHaveBeenCalledWith(101)
  })

  it('synchronizes record/progression revisions returned by a staged execution acceptance', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: {
        execution_id: 61, status: 'queued', cell_id: 'c1', timeout_seconds: 120,
        record_revision: 5, progression_revision: 9,
      },
    })
    experimentsAPI.getExecution.mockResolvedValue({
      data: {
        status: 'succeeded', cell_id: 'c1', execution_count: 1, execution_time_ms: 10,
        outputs: [{ msg_type: 'stream', content: { text: 'ok' } }],
      },
    })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    await running

    expect(store.recordRevision).toBe(5)
    expect(store.progressionRevision).toBe(9)
    // 下一次保存必须使用 execute 响应同步后的新版本，而不是旧的 record_revision=1。
    experimentsAPI.saveCells.mockResolvedValue({ data: { record_revision: 6, progression_revision: 10 } })
    store.updateCellSource('c1', 'print(2)')
    await expect(store.flushSave()).resolves.toBe(true)
    expect(experimentsAPI.saveCells).toHaveBeenCalledWith(101, { c1: 'print(2)' }, 5)
    expect(store.recordRevision).toBe(6)
    expect(store.progressionRevision).toBe(10)
  })

  it('turns a RECORD_REVISION_CONFLICT from the execute endpoint into a unified refresh prompt', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockRejectedValue({
      response: {
        status: 409,
        data: { detail: { code: 'RECORD_REVISION_CONFLICT', message: '作答已在其他页面更新，请刷新页面后重试' } },
      },
    })

    await store.executeCell('c1', false)

    expect(store.conflict).toBe(true)
    expect(store.error).toEqual({ code: 'RECORD_REVISION_CONFLICT', message: '作答已在其他页面更新，请刷新页面后重试' })
    expect(toast).toHaveBeenCalledWith('作答已在其他页面更新，请刷新页面后重试', 'error')
    expect(toast).not.toHaveBeenCalledWith('Kernel 正忙，请等待', 'warning')
  })

  it('keeps polling a long execution until the server-reported timeout deadline', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 41, status: 'queued', cell_id: 'c1', timeout_seconds: 3600 },
    })
    experimentsAPI.getExecution.mockResolvedValue({
      data: { status: 'running', cell_id: 'c1', timeout_seconds: 3600 },
    })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    const initialCalls = experimentsAPI.getExecution.mock.calls.length
    // 原实现的 1920s 固定上限已移除：30 分钟后仍在轮询。
    await vi.advanceTimersByTimeAsync(31 * 60 * 1000)
    expect(store.executionPollingPaused).toBeNull()
    expect(store.executingCellId).toBe('c1')
    expect(experimentsAPI.getExecution.mock.calls.length).toBeGreaterThan(initialCalls)

    // 服务端 timeout 3600s + 120s 宽限 → 3720s 截止；超过后暂停自动轮询。
    await vi.advanceTimersByTimeAsync(1900 * 1000)
    const result = await running
    expect(result).toMatchObject({ status: 'paused', paused: true })
    expect(store.executionPollingPaused).toMatchObject({ executionId: 41, cellId: 'c1', timeoutSeconds: 3600 })
    expect(store.executingCellId).toBe('c1')
    expect(store.activeExecutionId).toBe(41)
    expect(store.executionNotices.c1.level).toBe('warning')
    expect(store.executionNotices.c1.message).toContain('继续等待')
    expect(store.executionNotices.c1.message).toContain('刷新')
  })

  it('uses the caller timeout hint when it is longer than the server cell timeout', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 42, status: 'queued', cell_id: 'c1', timeout_seconds: 120 },
    })
    experimentsAPI.getExecution.mockResolvedValue({
      data: { status: 'running', cell_id: 'c1', timeout_seconds: 120 },
    })
    const running = store.executeCell('c1', false, { timeoutSeconds: 7200 })
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(30 * 60 * 1000)
    expect(store.executionPollingPaused).toBeNull()
    expect(store.executingCellId).toBe('c1')
    // 7200s + 120s 宽限后暂停（第 1800s 的提前量 + 6000s 已越过截止）。
    await vi.advanceTimersByTimeAsync(6000 * 1000)
    await running
    expect(store.executionPollingPaused).not.toBeNull()
    expect(store.executionPollingPaused.timeoutSeconds).toBe(7200)
  })

  it('backs off execution polling intervals from 1s to 3s to 5s', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 43, status: 'queued', cell_id: 'c1', timeout_seconds: 3600 },
    })
    experimentsAPI.getExecution.mockResolvedValue({
      data: { status: 'running', cell_id: 'c1', timeout_seconds: 3600 },
    })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    expect(experimentsAPI.getExecution).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(999)
    expect(experimentsAPI.getExecution).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(experimentsAPI.getExecution).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(2999)
    expect(experimentsAPI.getExecution).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(experimentsAPI.getExecution).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(5000)
    expect(experimentsAPI.getExecution).toHaveBeenCalledTimes(4)
    // 推进到服务端 timeout 3600s + 120s 宽限之后，轮询暂停且 promise 落定。
    await vi.advanceTimersByTimeAsync(3800 * 1000)
    await running
    expect(store.executionPollingPaused).not.toBeNull()
  })

  it('lets the student continue polling manually after the deadline pause', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 45, status: 'queued', cell_id: 'c1', timeout_seconds: 60 },
    })
    experimentsAPI.getExecution.mockResolvedValue({
      data: { status: 'running', cell_id: 'c1', timeout_seconds: 60 },
    })

    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    // timeout 60s + 120s 宽限 = 180s 截止，但客户端默认最低 120s。
    await vi.advanceTimersByTimeAsync(190 * 1000)
    const paused = await running
    expect(paused.status).toBe('paused')
    expect(store.executionPollingPaused).not.toBeNull()
    expect(store.cells[0].isRunning).toBe(true)

    experimentsAPI.getExecution.mockResolvedValue({
      data: {
        status: 'succeeded', cell_id: 'c1', execution_count: 2, execution_time_ms: 4050,
        outputs: [{ msg_type: 'stream', content: { text: 'long task done' } }],
      },
    })
    expect(store.resumeExecutionPolling()).toBe(true)
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(0)

    expect(store.executionPollingPaused).toBeNull()
    expect(store.executingCellId).toBeNull()
    expect(store.cells[0].isRunning).toBe(false)
    expect(store.cells[0].outputs.outputs[0].content.text).toBe('long task done')
  })

  it('resumes polling to observe the terminal state when a paused execution is cancelled', async () => {
    const store = await openStore()
    experimentsAPI.executeCell.mockResolvedValue({
      data: { execution_id: 47, status: 'queued', cell_id: 'c1', timeout_seconds: 60 },
    })
    experimentsAPI.getExecution.mockResolvedValue({
      data: { status: 'running', cell_id: 'c1', timeout_seconds: 60 },
    })
    const running = store.executeCell('c1', false)
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(190 * 1000)
    await running
    expect(store.executionPollingPaused).not.toBeNull()

    experimentsAPI.cancelExecution.mockResolvedValue({ data: { id: 47, status: 'cancelled' } })
    experimentsAPI.getExecution.mockResolvedValue({ data: { status: 'cancelled', cell_id: 'c1', timeout_seconds: 60 } })
    await store.cancelExecution()
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(0)

    expect(experimentsAPI.cancelExecution).toHaveBeenCalledWith(101, 47)
    expect(store.executionPollingPaused).toBeNull()
    expect(store.executionNotices.c1.message).toBe('已中断本次执行')
    expect(store.executingCellId).toBeNull()
  })

  it('resumes a long execution after a page refresh without a fixed polling cap', async () => {
    const store = await openStore()
    experimentsAPI.getActiveExecution.mockResolvedValue({
      data: { execution: { id: 51, cell_id: 'c1', status: 'running', timeout_seconds: 7200 } },
    })
    experimentsAPI.getExecution.mockResolvedValue({
      data: { status: 'running', cell_id: 'c1', timeout_seconds: 7200 },
    })

    const resumed = store.resumeActiveExecution()
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(31 * 60 * 1000)
    expect(store.executionPollingPaused).toBeNull()
    expect(store.executingCellId).toBe('c1')

    experimentsAPI.getExecution.mockResolvedValue({
      data: {
        status: 'succeeded', cell_id: 'c1', execution_count: 4, execution_time_ms: 3000000,
        outputs: [{ msg_type: 'stream', content: { text: 'resumed long task' } }],
      },
    })
    await vi.advanceTimersByTimeAsync(5000)
    await resumed
    expect(store.executionPollingPaused).toBeNull()
    expect(store.cells[0].outputs.outputs[0].content.text).toBe('resumed long task')
    expect(store.executingCellId).toBeNull()
  })
})
