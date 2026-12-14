import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
const toast = vi.hoisted(() => vi.fn())
vi.mock('../../stores/app.js', () => ({ useAppStore: () => ({ showToast: toast }) }))
vi.mock('../../api/labProgression.js', () => ({
  labProgressionAPI: {
    getProgression: vi.fn(),
    listAttempts: vi.fn(),
    retryStageCheck: vi.fn(),
    createRecovery: vi.fn(),
    cancelRecovery: vi.fn(),
  },
}))
vi.mock('../../api/experiments.js', () => ({
  experimentsAPI: {
    cancelExecution: vi.fn(),
    ensureForLesson: vi.fn(),
    ensureForModule: vi.fn(),
    getRecordDetail: vi.fn(),
    saveCells: vi.fn(),
    executeCell: vi.fn(),
    getExecution: vi.fn(),
    getActiveExecution: vi.fn(),
    interrupt: vi.fn(),
    restart: vi.fn(),
  },
}))
vi.mock('../../api/labs.js', () => ({ labsAPI: { checkCell: vi.fn(), getRun: vi.fn() } }))
import { labProgressionAPI } from '../../api/labProgression.js'
import { experimentsAPI } from '../../api/experiments.js'
import { useExperimentStore } from '../experiment.js'
import { useProgressionStore } from '../progression.js'

function payload(overrides = {}) {
  return {
    enabled: true,
    record_revision: 3,
    progression_revision: 7,
    can_edit: true,
    can_execute: true,
    can_submit: false,
    kernel_state: 'ready',
    active_task: null,
    stages: [
      {
        id: 'stage-1', title: '数据读取与探索', required: true, cell_ids: ['c1', 'c2'], report_cell_ids: [],
        state: 'available', attempt_count: 0, check_trigger_cell_id: 'c2',
        checks: [{ id: 'check-1', status: 'pending', message_pass: '数据集读取正确' }],
      },
      {
        id: 'stage-2', title: 'PCA 降维', required: true, cell_ids: ['c3'], report_cell_ids: [],
        state: 'locked', attempt_count: 0, checks: [],
      },
    ],
    datasets: [],
    ...overrides,
  }
}

function setupStores({ flush = true } = {}) {
  const experiment = useExperimentStore()
  experiment.recordId = 101
  experiment.recordRevision = 3
  experiment.dirty = false
  experiment.cells = [
    { id: 'c1', type: 'code', source: 'a = 1', order: 0, student_editable: true },
    { id: 'c2', type: 'code', source: 'b = 2', order: 1, student_editable: true },
    { id: 'c3', type: 'code', source: 'c = 3', order: 2, student_editable: true },
  ]
  vi.spyOn(experiment, 'flushSave').mockResolvedValue(flush)
  vi.spyOn(experiment, 'executeCell').mockResolvedValue({ status: 'succeeded' })
  return { experiment, progression: useProgressionStore() }
}

describe('学生端分关学习状态机', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    setActivePinia(createPinia())
    vi.useFakeTimers()
  })
  afterEach(() => {
    try { useProgressionStore().destroy() } catch { /* no active pinia */ }
    vi.useRealTimers()
  })

  it('loads public stages, permissions and the current unfinished stage', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    expect(labProgressionAPI.getProgression).toHaveBeenCalledWith(101)
    expect(progression.enabled).toBe(true)
    expect(progression.stages).toHaveLength(2)
    expect(progression.currentStage.id).toBe('stage-1')
    expect(progression.passedRequiredCount).toBe(0)
    expect(progression.canEdit).toBe(true)
    expect(progression.canExecute).toBe(true)
    expect(progression.canSubmit).toBe(false)
    expect(progression.notebookReadonly).toBe(false)
    expect(progression.isCellLocked('c1')).toBe(false)
    expect(progression.isCellLocked('c3')).toBe(true)
    expect(progression.executeBlocked('c3')).toBe(true)
    expect(experiment.recordRevision).toBe(3)
  })

  it('stays in the legacy notebook flow when progression is unavailable', async () => {
    labProgressionAPI.getProgression.mockRejectedValue({ response: { status: 404 } })
    const { progression } = setupStores()
    await progression.open(101)
    expect(progression.enabled).toBe(false)
    expect(progression.stages).toEqual([])
    expect(progression.notebookReadonly).toBe(false)
    expect(progression.error).toBe('')
  })

  it('disables staged UI when the server reports enabled=false', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: { enabled: false, stages: [] } })
    const { progression } = setupStores()
    await progression.open(101)
    expect(progression.enabled).toBe(false)
  })

  it('locks the whole notebook while editing is forbidden or an operation is active', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({
      data: payload({
        can_edit: false,
        active_task: { kind: 'stage_check', id: 21, status: 'running', stage_id: 'stage-1', progress: { index: 1, total: 2 } },
      }),
    })
    const { progression } = setupStores()
    await progression.open(101)
    expect(progression.notebookReadonly).toBe(true)
    expect(progression.readOnlyReason()).toContain('只读')
    expect(progression.isCellLocked('c1')).toBe(true)
    expect(progression.hasActiveTask).toBe(true)
    expect(progression.canCancelActive()).toBe(true)
    expect(progression.canRunStage(progression.stageById('stage-1'))).toBe(false)
  })

  it('runs the current stage cells in order and waits for the server-side check', async () => {
    labProgressionAPI.getProgression
      .mockResolvedValueOnce({ data: payload() })
      .mockResolvedValue({
        data: payload({
          stages: [
            { ...payload().stages[0], state: 'program_passed', attempt_count: 1, checks: [{ id: 'check-1', status: 'passed', message_pass: '读取正确' }] },
            { ...payload().stages[1], state: 'available' },
          ],
        }),
      })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    const running = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    expect(experiment.flushSave).toHaveBeenCalled()
    expect(experiment.executeCell.mock.calls.map((call) => call[0])).toEqual(['c1', 'c2'])
    await vi.advanceTimersByTimeAsync(3000)
    await running
    expect(progression.stageById('stage-1').state).toBe('program_passed')
    expect(progression.passedRequiredCount).toBe(1)
    expect(toast).toHaveBeenCalledWith(expect.stringContaining('检查通过'), 'success')
    expect(progression.runningStageId).toBeNull()
  })

  it('stops at the failing cell and never pretends the stage passed', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    experiment.executeCell.mockResolvedValueOnce({ status: 'succeeded' }).mockResolvedValueOnce({ status: 'failed', error_message: 'NameError: name df is not defined' })
    const running = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(3000)
    const result = await running
    expect(result).toBe(false)
    expect(experiment.executeCell).toHaveBeenCalledTimes(2)
    expect(progression.error).toContain('NameError')
    expect(progression.stageById('stage-1').state).toBe('available')
  })

  it('does not run a locked stage', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    const result = await progression.runStage('stage-2')
    expect(result).toBe(false)
    expect(experiment.executeCell).not.toHaveBeenCalled()
  })

  it('runs unlocked stages in order for “run all” and stops after a failure', async () => {
    let call = 0
    labProgressionAPI.getProgression.mockImplementation(async () => {
      call += 1
      if (call === 1) return { data: payload() }
      if (call === 2) {
        return {
          data: payload({
            stages: [
              { ...payload().stages[0], state: 'program_passed', attempt_count: 1 },
              { ...payload().stages[1], state: 'available' },
            ],
          }),
        }
      }
      return {
        data: payload({
          stages: [
            { ...payload().stages[0], state: 'program_passed', attempt_count: 1 },
            { ...payload().stages[1], state: 'not_passed', attempt_count: 1, checks: [{ id: 'check-2', status: 'failed', message_fail: '特征矩阵形状不正确' }] },
          ],
        }),
      }
    })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    const running = progression.runAll()
    await vi.advanceTimersByTimeAsync(0)
    await vi.advanceTimersByTimeAsync(12000)
    await running
    expect(experiment.executeCell.mock.calls.map((item) => item[0])).toEqual(['c1', 'c2', 'c3'])
    expect(progression.runningAll).toBe(false)
    expect(progression.stageById('stage-2').state).toBe('not_passed')
    expect(progression.error).toContain('特征矩阵形状不正确')
  })

  it('retries a failed check with record/progression revisions and an idempotency key', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({
      data: payload({
        stages: [
          { ...payload().stages[0], state: 'not_passed', attempt_count: 1, checks: [{ id: 'check-1', status: 'failed', message_fail: '行数不正确' }] },
          payload().stages[1],
        ],
      }),
    })
    labProgressionAPI.retryStageCheck.mockResolvedValue({ data: { task_id: 5 } })
    const { progression } = setupStores()
    await progression.open(101)
    const retrying = progression.retryCheck('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    const [, , sent] = labProgressionAPI.retryStageCheck.mock.calls[0]
    expect(labProgressionAPI.retryStageCheck.mock.calls[0][0]).toBe(101)
    expect(labProgressionAPI.retryStageCheck.mock.calls[0][1]).toBe('stage-1')
    expect(sent).toMatchObject({ expected_record_revision: 3, expected_progression_revision: 7 })
    expect(sent.client_request_id).toMatch(/^[0-9a-f-]{36}$/)
    await vi.advanceTimersByTimeAsync(40000)
    await retrying
  })

  it('keeps the retry idempotency key after an uncertain network failure', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({
      data: payload({
        stages: [
          { ...payload().stages[0], state: 'not_passed', attempt_count: 1 },
          payload().stages[1],
        ],
      }),
    })
    labProgressionAPI.retryStageCheck.mockRejectedValueOnce(new Error('network down')).mockResolvedValue({ data: { task_id: 6 } })
    const { progression } = setupStores()
    await progression.open(101)
    const first = progression.retryCheck('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    await first
    const firstKey = labProgressionAPI.retryStageCheck.mock.calls[0][2].client_request_id
    const second = progression.retryCheck('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    const secondKey = labProgressionAPI.retryStageCheck.mock.calls[1][2].client_request_id
    expect(secondKey).toBe(firstKey)
    await vi.advanceTimersByTimeAsync(40000)
    await second
  })

  it('creates a recovery batch and resumes once the kernel is ready', async () => {
    let calls = 0
    labProgressionAPI.getProgression.mockImplementation(async () => {
      calls += 1
      if (calls === 1) return { data: payload({ kernel_state: 'needs_recovery', recovery: { id: 5, cell_ids: ['c1', 'c2'], status: 'queued' } }) }
      if (calls === 2) {
        return { data: payload({ kernel_state: 'needs_recovery', active_task: { kind: 'recovery', id: 5, status: 'recovering', stage_id: 'stage-1', progress: { index: 1, total: 2 } } }) }
      }
      return { data: payload({ kernel_state: 'ready' }) }
    })
    labProgressionAPI.createRecovery.mockResolvedValue({ data: { id: 5, status: 'queued', cell_ids: ['c1', 'c2'] } })
    const { progression } = setupStores()
    await progression.open(101)
    expect(progression.recoveryRequired).toBe(true)
    expect(progression.recoveryCellIds).toEqual(['c1', 'c2'])
    const recovering = progression.recover()
    await vi.advanceTimersByTimeAsync(0)
    expect(labProgressionAPI.createRecovery).toHaveBeenCalledWith(101, expect.objectContaining({
      expected_record_revision: 3, expected_progression_revision: 7, target_stage_id: 'stage-1', client_request_id: expect.any(String),
    }))
    await vi.advanceTimersByTimeAsync(6000)
    const result = await recovering
    expect(result).toBe(true)
    expect(progression.kernelState).toBe('ready')
    expect(progression.recoveryRequired).toBe(false)
  })

  it('cancels an active execution through the experiment execution API', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({
      data: payload({
        active_task: { kind: 'execution', id: 31, status: 'running', stage_id: 'stage-1', cell_id: 'c2' },
      }),
    })
    experimentsAPI.cancelExecution.mockResolvedValue({ data: { id: 31, status: 'cancelled' } })
    const { experiment, progression } = setupStores()
    experiment.activeExecutionId = null
    await progression.open(101)
    await progression.cancelActive()
    expect(experimentsAPI.cancelExecution).toHaveBeenCalledWith(101, 31)
    expect(progression.note || progression.error).toBeTruthy()
  })

  it('cancels a recovery batch by id', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({
      data: payload({
        kernel_state: 'needs_recovery',
        active_task: { kind: 'recovery', id: 51, status: 'recovering', stage_id: 'stage-1' },
      }),
    })
    labProgressionAPI.cancelRecovery.mockResolvedValue({ data: { id: 51, status: 'cancelled' } })
    const { progression } = setupStores()
    await progression.open(101)
    await progression.cancelActive()
    expect(labProgressionAPI.cancelRecovery).toHaveBeenCalledWith(101, 51)
  })

  it('cancels a local check wait without inventing a server result', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { progression } = setupStores()
    await progression.open(101)
    const running = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    progression.cancelWaiting()
    await vi.advanceTimersByTimeAsync(3000)
    const result = await running
    expect(result).toBe(false)
    expect(progression.note).toContain('已停止等待')
    expect(progression.stageById('stage-1').state).toBe('available')
  })

  it.each(['retryCheck', 'recover', 'runStage'])('%s 在保存后遇到换实验，不把旧操作发给新记录', async action => {
    const stage = { ...payload().stages[0], state: 'not_passed' }
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload({ stages: [stage], kernel_state: 'needs_recovery' }) })
    const { experiment, progression } = setupStores()
    let saved
    experiment.flushSave.mockImplementationOnce(() => new Promise(resolve => { saved = resolve }))
    labProgressionAPI.retryStageCheck.mockRejectedValue(new Error('不应发出旧请求'))
    labProgressionAPI.createRecovery.mockRejectedValue(new Error('不应发出旧请求'))

    await progression.open(101)
    const old = progression[action]('stage-1')
    expect(experiment.flushSave).toHaveBeenCalledOnce()
    progression.destroy()
    experiment.recordId = 102
    await progression.open(102)
    saved(true)
    expect(await old).toBe(false)
    expect(labProgressionAPI.retryStageCheck).not.toHaveBeenCalled()
    expect(labProgressionAPI.createRecovery).not.toHaveBeenCalled()
    expect(experiment.executeCell).not.toHaveBeenCalled()
    expect(progression.note).toBe('')
    expect(progression.error).toBe('')
    expect(labProgressionAPI.getProgression).toHaveBeenCalledTimes(2)
  })

  it.each([['retryCheck', 'retryStageCheck'], ['recover', 'createRecovery']])('%s 请求中阻止双击；重新进入同一实验时忽略旧失败', async (action, method) => {
    const stage = { ...payload().stages[0], state: 'not_passed' }
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload({ stages: [stage], kernel_state: 'needs_recovery' }) })
    const { progression } = setupStores()
    let rejectOld
    labProgressionAPI[method].mockImplementationOnce(() => new Promise((_, reject) => { rejectOld = reject }))
    await progression.open(101)
    const old = progression[action]('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    expect(progression.busy).toBe(true)
    expect(await progression[action]('stage-1')).toBe(false)
    expect(labProgressionAPI[method]).toHaveBeenCalledOnce()

    progression.destroy()
    await progression.open(101)
    toast.mockClear()
    rejectOld(new Error('旧操作失败'))
    expect(await old).toBe(false)
    expect(progression.busy).toBe(false)
    expect(progression.error).toBe('')
    expect(toast).not.toHaveBeenCalled()
  })

  it.each([['retryCheck', 'retryStageCheck'], ['recover', 'createRecovery']])('%s 保存推进版本后断线，重试沿用实际发送的版本和请求号', async (action, method) => {
    const stage = { ...payload().stages[0], state: 'not_passed' }
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload({ stages: [stage], kernel_state: 'needs_recovery' }) })
    labProgressionAPI[method].mockRejectedValue(new Error('network'))
    const { experiment, progression } = setupStores()
    await progression.open(101)
    experiment.flushSave.mockImplementationOnce(async () => {
      experiment.syncServerRevisions({ record_revision: 4 })
      return true
    })
    await progression[action]('stage-1')
    await progression[action]('stage-1')
    const sent = labProgressionAPI[method].mock.calls.map(args => args.at(-1))
    expect(sent[0]).toMatchObject({ expected_record_revision: 4, client_request_id: expect.any(String) })
    expect(sent[1]).toEqual(sent[0])
  })

  it('上次执行的迟到结果不能解除本次执行锁或显示取消提示', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { experiment, progression } = setupStores()
    let finishOld, finishNew
    experiment.executeCell
      .mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
      .mockImplementationOnce(() => new Promise(resolve => { finishNew = resolve }))
    await progression.open(101)
    const old = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    progression.destroy()
    await progression.open(101)
    const current = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    finishOld({ status: 'succeeded' })
    expect(await old).toBe(false)
    expect(progression.busy).toBe(true)
    expect(progression.note).toBe('')
    finishNew({ status: 'failed' })
    await current
    expect(progression.busy).toBe(false)
  })

  it.each(['success', 'not found'])('刷新先后返回颠倒：抛弃较早请求的 %s 响应', async outcome => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { progression } = setupStores()
    await progression.open(101)
    let finish
    labProgressionAPI.getProgression
      .mockImplementationOnce(() => new Promise((resolve, reject) => {
        finish = () => outcome === 'success' ? resolve({ data: payload() }) : reject({ response: { status: 404 } })
      }))
      .mockResolvedValueOnce({ data: payload({ can_submit: true, progression_revision: 8 }) })
    const old = progression.refresh()
    await progression.refresh()
    finish()
    await old
    expect(progression.enabled).toBe(true)
    expect(progression.canSubmit).toBe(true)
    expect(progression.refreshing).toBe(false)
  })

  it('loads and caches per-stage attempt history', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    labProgressionAPI.listAttempts.mockResolvedValue({ data: { items: [{ id: 1, attempt_number: 1, status: 'failed', checks: [] }], total: 1 } })
    const { progression } = setupStores()
    await progression.open(101)
    const items = await progression.loadAttempts('stage-1')
    expect(labProgressionAPI.listAttempts).toHaveBeenCalledWith(101, 'stage-1', { page: 1, page_size: 20 })
    expect(items).toHaveLength(1)
    expect(progression.attemptsByStage['stage-1'].items).toHaveLength(1)
  })

  it.each(['resolve', 'reject'])('切换实验后同名关卡不接受上一份尝试记录的 %s', async mode => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { progression } = setupStores()
    await progression.open(101)
    let resolve, reject
    labProgressionAPI.listAttempts.mockReturnValueOnce(new Promise((ok, fail) => { resolve = ok; reject = fail }))
    const stale = progression.loadAttempts('stage-1')
    await progression.open(102)
    labProgressionAPI.listAttempts.mockResolvedValueOnce({ data: { items: [{ id: 202 }], total: 1 } })
    await progression.loadAttempts('stage-1')
    if (mode === 'resolve') resolve({ data: { items: [{ id: 101 }], total: 1 } })
    else reject(new Error('上个实验已关闭'))
    await stale
    expect(progression.attemptsByStage['stage-1'].items).toEqual([{ id: 202 }])
    expect(toast).not.toHaveBeenCalled()
  })

  it('清除或退出后，不让迟到的尝试历史重新出现', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { progression } = setupStores()
    await progression.open(101)
    for (const close of [() => progression.clearAttempts('stage-1'), () => progression.destroy()]) {
      let resolve
      labProgressionAPI.listAttempts.mockReturnValueOnce(new Promise(ok => { resolve = ok }))
      const stale = progression.loadAttempts('stage-1')
      close()
      resolve({ data: { items: [{ id: 1 }], total: 1 } })
      await stale
      expect(progression.attemptsByStage).toEqual({})
    }
  })

  it('passes the configured stage timeout to the execution poll deadline', async () => {
    const stageWithTimeout = { ...payload().stages[0], timeout_seconds: 7200 }
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload({ stages: [stageWithTimeout, payload().stages[1]] }) })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    const running = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    expect(experiment.executeCell.mock.calls[0][2]).toEqual({ timeoutSeconds: 7200 })
    // 无活动检查任务时等待 15s 宽限后落定。
    await vi.advanceTimersByTimeAsync(20000)
    await running
  })

  it('does not let a stale progression read overwrite newer execution revisions', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    expect(progression.recordRevision).toBe(3)
    expect(progression.progressionRevision).toBe(7)

    // 模拟 execute 响应同步了新版本。
    experiment.syncServerRevisions({ record_revision: 5, progression_revision: 9 })
    expect(progression.recordRevision).toBe(5)
    expect(progression.progressionRevision).toBe(9)

    // 迟到的进度轮询仍返回旧版本：不得覆盖服务器已更新的值。
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    await progression.load()
    expect(experiment.recordRevision).toBe(5)
    expect(experiment.progressionRevision).toBe(9)
    expect(progression.recordRevision).toBe(5)
    expect(progression.progressionRevision).toBe(9)
  })

  it('sends execute-synchronized revisions when retrying a stage check', async () => {
    const failedStage = { ...payload().stages[0], state: 'not_passed', attempt_count: 1 }
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload({ stages: [failedStage, payload().stages[1]] }) })
    labProgressionAPI.retryStageCheck.mockResolvedValue({ data: { task_id: 7 } })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    experiment.syncServerRevisions({ record_revision: 5, progression_revision: 9 })

    const retrying = progression.retryCheck('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    const sent = labProgressionAPI.retryStageCheck.mock.calls[0][2]
    expect(sent.expected_record_revision).toBe(5)
    expect(sent.expected_progression_revision).toBe(9)
    await vi.advanceTimersByTimeAsync(40000)
    await retrying
  })

  it('keeps polling a long-running stage check without a fixed deadline', async () => {
    let calls = 0
    labProgressionAPI.getProgression.mockImplementation(async () => {
      calls += 1
      if (calls === 1) return { data: payload() }
      if (calls <= 20) {
        return { data: payload({ active_task: { kind: 'stage_check', id: 21, status: 'running', stage_id: 'stage-1', progress: { index: 1, total: 1 } } }) }
      }
      return {
        data: payload({
          stages: [
            { ...payload().stages[0], state: 'program_passed', attempt_count: 1 },
            { ...payload().stages[1], state: 'available' },
          ],
        }),
      }
    })
    const { progression } = setupStores()
    await progression.open(101)
    const running = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    // 旧实现 180s 截止；这里 10 分钟检查仍在运行，应持续轮询直到落定。
    await vi.advanceTimersByTimeAsync(10 * 60 * 1000)
    await running
    expect(calls).toBeGreaterThan(20)
    expect(progression.stageById('stage-1').state).toBe('program_passed')
    expect(progression.checkingStageId).toBeNull()
  })

  it('keeps polling a recovery batch without a fixed deadline', async () => {
    let calls = 0
    labProgressionAPI.getProgression.mockImplementation(async () => {
      calls += 1
      if (calls === 1) return { data: payload({ kernel_state: 'needs_recovery', recovery: { id: 5, status: 'running', total_cell_ids: 3 } }) }
      if (calls <= 20) {
        return { data: payload({ kernel_state: 'needs_recovery', active_task: { kind: 'recovery', id: 5, status: 'running', stage_id: 'stage-1', progress: { index: 2, total: 3 } } }) }
      }
      return { data: payload({ kernel_state: 'ready' }) }
    })
    labProgressionAPI.createRecovery.mockResolvedValue({ data: { id: 5, status: 'queued', total_cell_ids: 3 } })
    const { progression } = setupStores()
    await progression.open(101)
    const recovering = progression.recover()
    await vi.advanceTimersByTimeAsync(0)
    // 旧实现 30 分钟截止；这里 10 分钟后仍持续轮询并在 ready 后结束。
    await vi.advanceTimersByTimeAsync(10 * 60 * 1000)
    const result = await recovering
    expect(result).toBe(true)
    expect(calls).toBeGreaterThan(20)
    expect(progression.kernelState).toBe('ready')
  })

  it('keeps a paused long execution resumable instead of marking the stage failed', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({ data: payload() })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    experiment.executeCell.mockResolvedValue({ status: 'paused', paused: true, execution_id: 41, cell_id: 'c1' })
    const running = progression.runStage('stage-1')
    await vi.advanceTimersByTimeAsync(0)
    const result = await running
    expect(result).toBe(false)
    expect(experiment.executeCell).toHaveBeenCalledTimes(1)
    expect(progression.note).toContain('继续等待')
    expect(progression.note).toContain('刷新')
    expect(progression.error).toBe('')
    expect(progression.stageById('stage-1').state).toBe('available')
  })

  it('does not start a new run while another operation is active', async () => {
    labProgressionAPI.getProgression.mockResolvedValue({
      data: payload({ active_task: { kind: 'execution', id: 44, status: 'queued', stage_id: 'stage-1' } }),
    })
    const { experiment, progression } = setupStores()
    await progression.open(101)
    const result = await progression.runStage('stage-1')
    expect(result).toBe(false)
    expect(experiment.executeCell).not.toHaveBeenCalled()
  })
})
