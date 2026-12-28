import { createLatestRequestGuard } from '../utils/latestRequest.js'
import { randomUuid } from '../utils/randomUuid.js'
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { labProgressionAPI } from '../api/labProgression.js'
import { experimentsAPI } from '../api/experiments.js'
import { useExperimentStore } from './experiment.js'
import { useAppStore } from './app.js'
import { isTaskActive, progressionErrorMessage, stageForCell } from '../components/labs/labProgressionHelpers.js'

// 活动任务轮询不设固定次数上限（规格 §5.3 / A15/A19/D13）：只要服务端仍报告
// 执行、检查或恢复任务在途，就持续轮询；仅当“没有活动任务且状态无变化”时按
// 宽限期结束等待，学生可随时刷新接续。
const POLL_INTERVAL_MS = 2500
const CHECK_SETTLE_GRACE_MS = 15000
const POLL_FAILURE_LIMIT = 30
export const PASSED_STAGE_STATES = ['program_passed', 'teacher_confirmed']
const RUNNABLE_STAGE_STATES = ['available', 'not_passed', 'program_passed', 'teacher_confirmed', 'needs_reverify']

/**
 * 学生端分关学习状态机：公开关卡/进度/权限、活动任务轮询、运行当前关/全部、
 * 重试检查、前置状态恢复、取消等待与刷新接续。
 *
 * 规格：§3（状态与失效）、§5.5（恢复）、§5.6（锁定与取消）、§6.3（进度接口）。
 * 非分关实验调用 `open()` 后 `enabled` 保持 false，行为与旧流程一致。
 */
export const useProgressionStore = defineStore('progression', () => {
  const experiment = useExperimentStore()
  const app = useAppStore()

  const recordId = ref(null)
  const enabled = ref(false)
  const loading = ref(false)
  const refreshing = ref(false)
  const error = ref('')
  const note = ref('')
  const data = ref(null)
  const attemptsByStage = ref({})
  const runningStageId = ref(null)
  const runningAll = ref(false)
  const checkingStageId = ref(null)
  const recovering = ref(false)
  const cancelRequested = ref(false)
  const waitToken = ref(0)
  const pendingRequests = new Map()
  let pollTimer = null
  let waitTimer = null
  let waitResolver = null
  let disposed = false
  // 同一个 recordId 退出再打开也是新会话。旧操作的 finally 不能解开新会话的运行锁。
  let session = 0
  const reads = createLatestRequestGuard()

  // ── 派生状态 ────────────────────────────────────────────
  const stages = computed(() => data.value?.stages || [])
  const activeTask = computed(() => data.value?.active_task || null)
  const activeTaskStatus = computed(() => activeTask.value?.status || '')
  const hasActiveTask = computed(() => Boolean(activeTask.value && isTaskActive(activeTaskStatus.value)))
  const executionTask = computed(() => (activeTask.value?.kind === 'execution' ? activeTask.value : null))
  const checkTask = computed(() => (activeTask.value?.kind === 'stage_check' ? activeTask.value : null))
  const recoveryTask = computed(() => (activeTask.value?.kind === 'recovery' ? activeTask.value : null))
  const kernelState = computed(() => data.value?.kernel_state || 'not_created')
  const recoveryRequired = computed(() => kernelState.value === 'needs_recovery')
  const canEdit = computed(() => !experiment.recordReadOnly && (data.value?.can_edit == null ? true : Boolean(data.value.can_edit)))
  const canExecute = computed(() => !experiment.recordReadOnly && (data.value?.can_execute == null ? true : Boolean(data.value.can_execute)))
  const canSubmit = computed(() => !experiment.recordReadOnly && Boolean(data.value?.can_submit))
  // D15/§5.6：执行、排队、恢复、检查期间整份作答只读；AI 反馈生成中允许编辑。
  const notebookReadonly = computed(() => Boolean(enabled.value && (!canEdit.value || hasActiveTask.value)))
  const busy = computed(() => Boolean(runningStageId.value || runningAll.value || checkingStageId.value || recovering.value || hasActiveTask.value))
  const requiredStages = computed(() => stages.value.filter((stage) => stage.required !== false))
  const passedRequiredCount = computed(() => requiredStages.value.filter((stage) => PASSED_STAGE_STATES.includes(stage.state)).length)
  const allRequiredPassed = computed(() => requiredStages.value.every((stage) => PASSED_STAGE_STATES.includes(stage.state)))
  const currentStage = computed(() => {
    const next = requiredStages.value.find((stage) => !PASSED_STAGE_STATES.includes(stage.state))
    if (next) return next
    if (!allRequiredPassed.value) return next || null
    return stages.value.find((stage) => stage.required === false && !PASSED_STAGE_STATES.includes(stage.state)) || null
  })
  const datasets = computed(() => data.value?.datasets || [])
  // execute/save 响应会带来比上一次 progression 读取更新的版本；取最大值避免旧轮询覆盖。
  const recordRevision = computed(() => Math.max(
    Number(data.value?.record_revision) || 0,
    Number(experiment.recordRevision) || 0,
  ))
  const progressionRevision = computed(() => Math.max(
    Number(data.value?.progression_revision) || 0,
    Number(experiment.progressionRevision) || 0,
  ))
  const runnableStages = computed(() => {
    if (!enabled.value || !canExecute.value) return []
    return stages.value.filter((stage) => RUNNABLE_STAGE_STATES.includes(stage.state) && !PASSED_STAGE_STATES.includes(stage.state))
  })
  const currentStageChecks = computed(() => (currentStage.value ? stageChecks(currentStage.value.id) : []))
  const kernelUnavailable = computed(() => kernelState.value === 'unavailable')
  const recoveryCellIds = computed(() => data.value?.recovery?.cell_ids || activeTask.value?.progress?.cell_ids || [])
  const recoveryTotalCells = computed(() => data.value?.recovery?.total_cell_ids ?? activeTask.value?.progress?.total ?? 0)

  function stageById(stageId) {
    return stages.value.find((stage) => stage.id === stageId) || null
  }
  function stageChecks(stageId) {
    const stage = stageById(stageId)
    if (Array.isArray(stage?.checks) && stage.checks.length) return stage.checks
    return (data.value?.checks || []).filter((check) => check.stage_id === stageId)
  }
  function stageChecksById(stageId) {
    return stageChecks(stageId)
  }
  function cellStage(cellId) {
    return stageForCell(data.value || {}, cellId)
  }
  function stageState(stageId) {
    return stageById(stageId)?.state || null
  }
  function isCellLocked(cellId) {
    if (!enabled.value) return false
    if (notebookReadonly.value) return true
    const stage = cellStage(cellId)
    if (!stage) return true // 可见代码格/可填写 Markdown 必须归属关卡（规格 §3.1），关外内容按锁定处理。
    return stage.state === 'locked'
  }
  function executeBlocked(cellId) {
    if (!enabled.value) return false
    if (!canExecute.value || notebookReadonly.value) return true
    const stage = cellStage(cellId)
    if (!stage) return true
    return stage.state === 'locked'
  }
  function canRunStage(stage) {
    if (!stage || !enabled.value || !canExecute.value || busy.value) return false
    return RUNNABLE_STAGE_STATES.includes(stage.state)
  }
  function canRetryCheck(stage) {
    if (!stage || !enabled.value || !canExecute.value || busy.value) return false
    return ['not_passed', 'needs_reverify'].includes(stage.state)
  }
  function canRecover() {
    return enabled.value && recoveryRequired.value && !busy.value && !notebookReadonly.value
  }
  function canCancelActive() {
    return enabled.value && hasActiveTask.value
  }
  function isStagePassed(stageOrId) {
    const stage = typeof stageOrId === 'string' ? stageById(stageOrId) : stageOrId
    return Boolean(stage && PASSED_STAGE_STATES.includes(stage.state))
  }
  function readOnlyReason() {
    if (!enabled.value) return ''
    if (experiment.recordReadOnly) return '当前实验已过开放时间或所属教学班已归档，现处于只读查看模式。'
    if (!canEdit.value) return '当前作答为只读：教师或提交状态限制编辑。'
    if (hasActiveTask.value) {
      const label = { execution: '代码执行', stage_check: '程序检查', recovery: '前置状态恢复' }[activeTask.value.kind] || '操作'
      return `${label}进行中，整份作答暂时只读；可随时取消。`
    }
    return ''
  }

  // ── 加载与轮询 ──────────────────────────────────────────
  function apply(payload) {
    data.value = payload || null
    // 只增不减地同步服务端版本：execute 响应刚带来的新版本不会被迟到的进度读取覆盖。
    experiment.syncServerRevisions(payload)
    const hasStages = Array.isArray(payload?.stages) && payload.stages.length > 0
    enabled.value = hasStages && payload?.enabled !== false
    if (!enabled.value) {
      stopPoll()
      return
    }
    schedulePoll()
  }
  async function load({ silent = false } = {}) {
    const requestRecordId = recordId.value
    if (!requestRecordId) return null
    const read = reads.begin()
    if (!silent && !data.value) loading.value = true
    if (silent) refreshing.value = true
    try {
      const response = await labProgressionAPI.getProgression(requestRecordId)
      if (!reads.isLatest(read)) return null
      apply(response.data)
      return data.value
    } catch (cause) {
      if (!reads.isLatest(read)) return null
      const status = cause?.response?.status
      const code = cause?.response?.data?.detail?.code
      if (status === 404 || code === 'NOT_FOUND') {
        // 非分关实验：保持原整份 Notebook 流程，不展示分关 UI。
        enabled.value = false
        data.value = null
        stopPoll()
        return null
      }
      if (!silent) error.value = progressionErrorMessage(cause, '分关学习状态加载失败，请刷新重试')
      return null
    } finally {
      if (reads.isLatest(read)) {
        loading.value = false
        refreshing.value = false
      }
    }
  }
  function schedulePoll() {
    clearTimeout(pollTimer)
    pollTimer = null
    if (disposed || !enabled.value) return
    const feedbackPending = stages.value.some(({ feedback }) =>
      !feedback?.stale && ['queued', 'running'].includes(feedback?.status),
    )
    if (!hasActiveTask.value && !feedbackPending) return
    pollTimer = setTimeout(async () => {
      pollTimer = null
      await load({ silent: true })
    }, POLL_INTERVAL_MS)
  }
  function stopPoll() {
    clearTimeout(pollTimer)
    pollTimer = null
  }
  async function open(id) {
    destroy()
    disposed = false
    recordId.value = id
    cancelRequested.value = false
    await load()
  }
  async function refresh() {
    error.value = ''
    return load({ silent: Boolean(data.value) })
  }

  // ── 可取消等待（检查/恢复轮询）─────────────────────────
  function sleep(ms) {
    return new Promise((resolve) => {
      waitResolver = resolve
      waitTimer = setTimeout(() => {
        waitTimer = null
        waitResolver = null
        resolve()
      }, ms)
    })
  }
  function wakeWait() {
    waitToken.value += 1
    if (waitTimer) clearTimeout(waitTimer)
    waitTimer = null
    const resolve = waitResolver
    waitResolver = null
    resolve?.()
  }
  function isCancelRequested(token) {
    return cancelRequested.value || token !== waitToken.value || disposed
  }
  function requestIdFor(key) {
    if (!pendingRequests.has(key)) pendingRequests.set(key, randomUuid())
    return pendingRequests.get(key)
  }
  function releaseRequest(key) {
    pendingRequests.delete(key)
  }
  // ── 运行 ────────────────────────────────────────────────
  function executableCells(stage) {
    return (stage.cell_ids || [])
      .map((cellId) => experiment.cells.find((cell) => cell.id === cellId))
      .filter((cell) => cell && cell.type === 'code' && !cell.source_hidden)
  }
  async function ensureSaved() {
    const saved = await experiment.flushSave()
    if (saved === false || experiment.dirty || experiment.conflict) throw new Error('请先保存作答并解决版本冲突，再开始运行')
  }
  function snapshotStage(stage) {
    return { state: stage.state, attemptCount: stage.attempt_count ?? 0 }
  }
  async function executeStageCells(stage, token) {
    const cells = executableCells(stage)
    if (!cells.length) throw new Error('本关没有可执行代码格，请联系教师检查关卡映射')
    for (const cell of cells) {
      if (isCancelRequested(token)) return { cancelled: true }
      // 分关关卡可配置执行超时；runtime 若在进度响应中提供则作为兜底提示。
      const timeoutHint = stage.timeout_seconds ?? data.value?.runtime?.timeout_seconds ?? null
      const terminal = await experiment.executeCell(cell.id, false, timeoutHint ? { timeoutSeconds: timeoutHint } : undefined)
      if (isCancelRequested(token)) return { cancelled: true }
      if (terminal?.status === 'paused') {
        // 长任务超过前端自动轮询截止：执行仍在服务端进行，不能标记失败或继续下一格。
        return { cancelled: false, failed: false, paused: true }
      }
      if (!terminal || terminal.status !== 'succeeded') {
        return { cancelled: terminal?.status === 'cancelled', failed: true, terminal }
      }
    }
    return { failed: false }
  }
  /**
   * 等待关卡检查落定：只要服务端仍报告活动任务（检查/执行/恢复）就持续轮询，
   * 不设固定时长上限；仅当没有活动任务且状态未变化时按 15s 宽限结束，
   * 返回当前快照供学生刷新/手动继续查看。网络失败累计 30 次后给出可重试提示。
   */
  async function waitForStageSettled(stageId, previous, { token = waitToken.value } = {}) {
    const started = Date.now()
    let sawCheck = false
    let failures = 0
    while (!isCancelRequested(token)) {
      await sleep(POLL_INTERVAL_MS)
      if (isCancelRequested(token)) break
      const loaded = await load({ silent: true })
      if (isCancelRequested(token)) return null
      if (loaded == null) {
        failures += 1
        if (failures >= POLL_FAILURE_LIMIT) {
          note.value = '检查状态加载失败，请点击“刷新状态”继续查看本次检查结果。'
          break
        }
        continue
      }
      failures = 0
      const stage = stageById(stageId)
      if (!stage) return null
      const task = activeTask.value
      if (task && isTaskActive(task.status)) {
        sawCheck = sawCheck || task.kind === 'stage_check'
        continue
      }
      const attemptChanged = (stage.attempt_count ?? 0) > (previous.attemptCount ?? 0)
      if (attemptChanged || stage.state !== previous.state || sawCheck) return stage
      // 服务端在“最后一格执行成功”事件后才创建检查任务：留出短暂宽限期。
      if (Date.now() - started >= CHECK_SETTLE_GRACE_MS) return stage
    }
    return stageById(stageId)
  }
  async function runStageInternal(stage, token) {
    const owner = session
    runningStageId.value = stage.id
    error.value = ''
    note.value = ''
    try {
      await ensureSaved()
      if (isCancelRequested(token)) return false
      const previous = snapshotStage(stage)
      const execution = await executeStageCells(stage, token)
      if (owner !== session) return false
      if (execution.cancelled) {
        note.value = '已取消本次运行'
        await refreshQuiet()
        return false
      }
      if (execution.paused) {
        note.value = '本关代码仍在运行，已暂停自动刷新；可点击“继续等待”或刷新页面接续，执行完成后会自动发起检查。'
        app.showToast(note.value, 'info')
        return false
      }
      if (execution.failed) {
        const terminal = execution.terminal
        error.value = terminal?.error_message || '代码执行失败，本关检查未发起；请修正后重新运行'
        app.showToast(error.value, 'error')
        await refreshQuiet()
        return false
      }
      checkingStageId.value = stage.id
      app.showToast('本关代码已运行成功，正在等待程序检查…', 'info')
      const settled = await waitForStageSettled(stage.id, previous, { token })
      if (isCancelRequested(token)) return false
      if (settled && isStagePassed(settled)) {
        app.showToast(settled.state === 'teacher_confirmed' ? '本关已由教师确认通过' : '本关检查通过，已解锁后续内容', 'success')
        return true
      }
      const failed = (settled?.checks || []).find((check) => check.status === 'failed')
      error.value = failed?.message_fail || failed?.message || '本关检查尚未通过，请根据提示修正后重试'
      app.showToast(error.value, 'error')
      return false
    } finally {
      if (owner === session) {
        runningStageId.value = null
        checkingStageId.value = null
      }
    }
  }
  async function refreshQuiet() {
    await load({ silent: true })
  }
  const STATE_CHANGING_ERRORS = ['KERNEL_RECOVERY_REQUIRED', 'STAGE_EVIDENCE_STALE', 'NOTEBOOK_OPERATION_ACTIVE', 'RECORD_REVISION_CONFLICT']
  async function refreshAfterActionableError(cause) {
    const code = cause?.response?.data?.detail?.code
    if (STATE_CHANGING_ERRORS.includes(code)) await refreshQuiet()
  }
  async function runStage(stageId) {
    const stage = stageById(stageId)
    if (!stage) return false
    if (experiment.executingCellId) {
      app.showToast('已有单元格正在执行，请等待完成或中断后再运行关卡', 'warning')
      return false
    }
    if (!canRunStage(stage)) {
      if (stage.state === 'locked') app.showToast('请先完成上一关，本关尚未解锁', 'warning')
      else if (hasActiveTask.value) app.showToast('有执行、检查或恢复任务正在进行，请稍候', 'warning')
      return false
    }
    const owner = session
    cancelRequested.value = false
    const token = ++waitToken.value
    try {
      return await runStageInternal(stage, token)
    } catch (cause) {
      if (owner !== session) return false
      error.value = progressionErrorMessage(cause, '运行关卡失败，请稍后重试')
      app.showToast(error.value, 'error')
      await refreshAfterActionableError(cause)
      return false
    } finally {
      if (owner === session) await refreshQuiet()
    }
  }
  async function runAll() {
    if (!enabled.value || busy.value) return false
    if (experiment.executingCellId) {
      app.showToast('已有单元格正在执行，请等待完成或中断后再运行全部关卡', 'warning')
      return false
    }
    if (!canExecute.value) { app.showToast('当前不允许执行，请检查关卡状态', 'warning'); return false }
    if (!runnableStages.value.length) { app.showToast('没有可运行的关卡，请先完成前面必做关或查看检查结果', 'warning'); return false }
    runningAll.value = true
    const owner = session
    cancelRequested.value = false
    const token = ++waitToken.value
    let completed = 0
    const attempted = new Set()
    try {
      // 每到关卡边界等待程序检查；通过后服务端解锁下一关，继续推进直到没有可运行关卡或失败。
      while (!isCancelRequested(token)) {
        const next = stages.value.find((stage) => RUNNABLE_STAGE_STATES.includes(stage.state) && !PASSED_STAGE_STATES.includes(stage.state) && !attempted.has(stage.id))
        if (!next) break
        attempted.add(next.id)
        const ok = await runStageInternal(next, token)
        if (isCancelRequested(token)) break
        if (!ok) break
        const settled = stageById(next.id)
        if (!isStagePassed(settled)) break
        completed += 1
      }
      if (owner !== session) return false
      if (completed) app.showToast(`已按关卡顺序完成 ${completed} 个关卡`, 'success')
      return completed > 0
    } catch (cause) {
      if (owner !== session) return false
      error.value = progressionErrorMessage(cause, '批量运行失败，请稍后重试')
      app.showToast(error.value, 'error')
      await refreshAfterActionableError(cause)
      return false
    } finally {
      if (owner === session) {
        runningAll.value = false
        await refreshQuiet()
      }
    }
  }

  // ── 重试检查 / 教师确认展示 ─────────────────────────────
  async function retryCheck(stageId) {
    const stage = stageById(stageId)
    if (!stage || !canRetryCheck(stage)) return false
    const owner = session
    cancelRequested.value = false
    const token = ++waitToken.value
    checkingStageId.value = stageId
    let key
    error.value = ''
    note.value = ''
    try {
      await ensureSaved()
      if (isCancelRequested(token)) return false
      // flushSave 可能推进版本；按真正发送的版本保留断线重试请求号。
      key = `check-${recordId.value}-${stageId}-${recordRevision.value}`
      const payload = {
        expected_record_revision: experiment.recordRevision,
        expected_progression_revision: progressionRevision.value ?? 0,
        client_request_id: requestIdFor(key),
      }
      await labProgressionAPI.retryStageCheck(recordId.value, stageId, payload)
      if (isCancelRequested(token)) return false
      releaseRequest(key)
      app.showToast('已使用当前有效证据重试检查', 'success')
      const previous = snapshotStage(stage)
      const settled = await waitForStageSettled(stageId, previous, { token })
      if (isCancelRequested(token)) return false
      if (settled && isStagePassed(settled)) app.showToast('检查通过，已更新关卡进度', 'success')
      else if (settled) {
        const failed = (settled.checks || []).find((check) => check.status === 'failed')
        error.value = failed?.message_fail || failed?.message || '检查尚未通过，请根据提示修正后重试'
      }
      await refreshQuiet()
      return Boolean(settled && isStagePassed(settled))
    } catch (cause) {
      // 网络失败保留 client_request_id，重试不会创建重复检查。
      if (isCancelRequested(token)) return false
      if (key && cause?.response) releaseRequest(key)
      error.value = progressionErrorMessage(cause, '重试检查失败，请稍后重试')
      app.showToast(error.value, 'error')
      await refreshAfterActionableError(cause)
      return false
    } finally {
      if (owner === session) checkingStageId.value = null
    }
  }

  // ── 前置状态恢复（§5.5）────────────────────────────────
  /**
   * 恢复批次轮询：活动恢复任务存在时持续轮询，不设固定时长上限；
   * 终态失败/取消或环境不可用时结束；学生可随时取消或刷新接续。
   */
  async function waitForRecovery(token) {
    const started = Date.now()
    let failures = 0
    while (!isCancelRequested(token)) {
      await sleep(POLL_INTERVAL_MS)
      if (isCancelRequested(token)) return false
      const loaded = await load({ silent: true })
      if (isCancelRequested(token)) return false
      if (loaded == null) {
        failures += 1
        if (failures >= POLL_FAILURE_LIMIT) {
          error.value = '恢复状态加载失败，请点击“刷新状态”继续查看本次恢复结果。'
          return false
        }
        continue
      }
      failures = 0
      if (hasActiveTask.value) continue
      const recovery = data.value?.recovery
      const terminalRecovery = recovery && ['failed', 'cancelled'].includes(recovery.status)
      if (terminalRecovery) {
        error.value = recovery.error_message || '前置状态恢复失败，请查看提示后重试'
        return false
      }
      if (!recoveryRequired.value) return true
      if (kernelState.value === 'unavailable') {
        error.value = '运行环境不可用，暂时无法恢复前置状态'
        return false
      }
      // 刚创建时可能尚未出现活动任务，继续等待；若超过宽限期仍无进展则结束等待。
      if (Date.now() - started > CHECK_SETTLE_GRACE_MS) {
        error.value = recovery?.status === 'succeeded'
          ? '前置状态已恢复，但运行环境尚未就绪，请刷新状态继续查看'
          : '恢复任务尚未开始，请点击“刷新状态”继续查看'
        return false
      }
    }
    return false
  }
  async function recover() {
    if (!enabled.value || !recordId.value || experiment.recordReadOnly) return false
    if (busy.value) { app.showToast('有任务正在进行，请稍候', 'warning'); return false }
    const owner = session
    cancelRequested.value = false
    const token = ++waitToken.value
    recovering.value = true
    let key
    error.value = ''
    note.value = ''
    try {
      await ensureSaved()
      if (isCancelRequested(token)) return false
      // flushSave 可能推进版本；按真正发送的版本保留断线重试请求号。
      key = `recovery-${recordId.value}-${recordRevision.value}`
      const payload = {
        expected_record_revision: experiment.recordRevision,
        expected_progression_revision: progressionRevision.value ?? 0,
        client_request_id: requestIdFor(key),
      }
      // 后端 RecoveryCreateRequest：恢复目标字段为 target_stage_id。
      if (currentStage.value?.id) payload.target_stage_id = currentStage.value.id
      await labProgressionAPI.createRecovery(recordId.value, payload)
      if (isCancelRequested(token)) return false
      releaseRequest(key)
      app.showToast('已创建前置状态恢复任务，将按顺序逐格重跑并在错误处停止', 'success')
      const result = await waitForRecovery(token)
      if (isCancelRequested(token)) return false
      if (!result) {
        error.value = error.value || '恢复未完成或运行环境不可用，请查看状态后重试'
        app.showToast(error.value, 'error')
        return false
      }
      await refreshQuiet()
      if (isCancelRequested(token)) return false
      note.value = '前置运行状态已恢复，可以继续完成本关。'
      return true
    } catch (cause) {
      if (isCancelRequested(token)) return false
      if (key && cause?.response) releaseRequest(key)
      error.value = progressionErrorMessage(cause, '创建恢复任务失败')
      app.showToast(error.value, 'error')
      await refreshAfterActionableError(cause)
      return false
    } finally {
      if (owner === session) recovering.value = false
    }
  }

  // ── 取消 ────────────────────────────────────────────────
  async function cancelActive() {
    if (!enabled.value || !recordId.value) return false
    const owner = session
    cancelRequested.value = true
    wakeWait()
    stopPoll()
    const task = activeTask.value
    try {
      if (task?.kind === 'recovery' && task.id != null) {
        await labProgressionAPI.cancelRecovery(recordId.value, task.id)
        if (owner !== session) return false
        note.value = '已请求取消恢复任务；确认停止后即可继续编辑。'
        app.showToast(note.value, 'success')
      } else if (task?.kind === 'execution') {
        if (experiment.activeExecutionId != null) await experiment.cancelExecution()
        else if (task.id != null) {
          await experimentsAPI.cancelExecution(recordId.value, task.id)
          if (owner !== session) return false
          note.value = '已请求取消执行；确认停止后即可继续编辑，取消不撤销代码已经产生的修改。'
          app.showToast(note.value, 'success')
        }
      } else if (task?.kind === 'stage_check') {
        // 程序检查无法从浏览器中断：停止等待并保留只读锁，服务端完成后刷新即可。
        note.value = '已停止等待检查结果；检查仍在服务端进行，结束后刷新页面即可看到结果。'
        app.showToast(note.value, 'info')
        return true
      }
      if (owner !== session) return false
      await refreshQuiet()
      return true
    } catch (cause) {
      if (owner !== session) return false
      error.value = progressionErrorMessage(cause, '取消失败，请稍后重试')
      app.showToast(error.value, 'error')
      return false
    }
  }
  function cancelWaiting() {
    cancelRequested.value = true
    wakeWait()
    note.value = '已停止等待检查结果，可稍后刷新查看。'
  }

  // ── 尝试历史 ────────────────────────────────────────────
  async function loadAttempts(stageId, page = 1) {
    const record = recordId.value
    if (!enabled.value || !record) return []
    const current = attemptsByStage.value[stageId]
    if (current?.loading) return current.items
    const pageSize = 20
    attemptsByStage.value[stageId] = { loading: true, items: [], total: 0, page, pageCount: 1, error: '' }
    // 同一关卡编号可跨实验复用，清除、重新打开或换记录后，原请求对象不再有效。
    const pending = attemptsByStage.value[stageId]
    const isCurrent = () => recordId.value === record && attemptsByStage.value[stageId] === pending
    try {
      const { data } = await labProgressionAPI.listAttempts(record, stageId, { page, page_size: pageSize })
      if (!isCurrent()) return []
      const items = data?.items || []
      const total = data?.total ?? items.length
      pending.items = items
      pending.total = total
      pending.pageCount = Math.max(1, Math.ceil(total / (data?.page_size || pageSize)))
      return items
    } catch (cause) {
      if (isCurrent()) pending.error = progressionErrorMessage(cause, '尝试历史加载失败')
      return []
    } finally {
      if (isCurrent()) pending.loading = false
    }
  }
  function clearAttempts(stageId) {
    const next = { ...attemptsByStage.value }
    if (stageId) delete next[stageId]
    else attemptsByStage.value = {}
    if (stageId) attemptsByStage.value = next
  }

  function destroy() {
    disposed = true
    session += 1
    reads.invalidate()
    stopPoll()
    wakeWait()
    loading.value = false
    refreshing.value = false
    recovering.value = false
    recordId.value = null
    enabled.value = false
    data.value = null
    error.value = ''
    note.value = ''
    attemptsByStage.value = {}
    runningStageId.value = null
    runningAll.value = false
    checkingStageId.value = null
    pendingRequests.clear()
  }

  return {
    recordId, enabled, loading, refreshing, error, note, data, attemptsByStage,
    runningStageId, runningAll, checkingStageId,
    stages, activeTask, hasActiveTask, executionTask, checkTask, recoveryTask,
    kernelState, recoveryRequired, recoveryCellIds, recoveryTotalCells, kernelUnavailable,
    canEdit, canExecute, canSubmit, notebookReadonly, busy, readOnlyReason,
    requiredStages, passedRequiredCount, allRequiredPassed, currentStage, datasets,
    recordRevision, progressionRevision, runnableStages, currentStageChecks,
    stageById, stageChecks, stageChecksById, cellStage, stageState, isCellLocked, executeBlocked,
    canRunStage, canRetryCheck, canRecover, canCancelActive, isStagePassed,
    open, load, refresh, runStage, runAll, retryCheck, recover, cancelActive, cancelWaiting,
    loadAttempts, clearAttempts, destroy,
  }
})
