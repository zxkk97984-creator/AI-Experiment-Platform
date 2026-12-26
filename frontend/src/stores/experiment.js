import { randomUuid } from '../utils/randomUuid.js'
import { ref } from 'vue'
import { defineStore } from 'pinia'
import { experimentsAPI } from '../api/experiments.js'
import { labsAPI } from '../api/labs.js'
import { useAppStore } from './app.js'

export const useExperimentStore = defineStore('experiment', () => {
  const app = useAppStore()

  const context = ref(null)
  const recordId = ref(null)
  const recordRevision = ref(0)
  // 分关实验的服务端隐式保存/失效会在执行、保存响应中返回进度版本；
  // 本地同步后，后续 save/retry/提交才不会误用旧版本（规格 §6.3 / task-11）。
  const progressionRevision = ref(0)
  const REVISION_CONFLICT_CODES = ['REVISION_CONFLICT', 'RECORD_REVISION_CONFLICT', 'PROGRESSION_REVISION_CONFLICT']
  function isRevisionConflict(code) {
    return REVISION_CONFLICT_CODES.includes(code)
  }
  function revisionConflictMessage(code, detail) {
    if (detail?.message) return detail.message
    if (code === 'PROGRESSION_REVISION_CONFLICT') return '关卡进度已在其他页面更新，请刷新页面后重试'
    if (code === 'RECORD_REVISION_CONFLICT') return '作答已在其他页面更新，请刷新页面后重试'
    return '记录已被其他操作修改，请刷新页面后重试'
  }
  /** 只增不减地同步服务端版本，避免较旧的进度轮询覆盖 execute/save 刚返回的新版本。 */
  function syncServerRevisions(payload) {
    if (!payload || typeof payload !== 'object') return
    const nextRecord = Number(payload.record_revision)
    if (Number.isInteger(nextRecord) && nextRecord > recordRevision.value) recordRevision.value = nextRecord
    const nextProgression = Number(payload.progression_revision)
    if (Number.isInteger(nextProgression) && nextProgression > progressionRevision.value) progressionRevision.value = nextProgression
  }
  const cells = ref([])
  const opensAt = ref(null)
  const deadline = ref(null)
  const deadlineSource = ref(null)
  const windowStatus = ref('open')
  const recordReadOnly = ref(false)
  const entryName = ref('')
  const entryDescription = ref('')
  // Phase 5：学生可见环境摘要（NotebookPlayer 标题下提示；不含 digest/tag）
  const environmentSummary = ref(null)
  const labEnabled = ref(false)
  // 记录详情提示是否启用了分关学习；缺失时前端回退为 labEnabled 探测 progression 接口。
  const progressionEnabled = ref(false)
  const cellCheckTargets = ref([])
  const cellCheckResults = ref({})
  const cellCheckTimers = new Map()

  const dirty = ref(false)
  const saving = ref(false)
  const saved = ref(false)
  const error = ref(null)
  const conflict = ref(false)
  const executingCellId = ref(null)

  // ── 异步执行状态 ──
  // 长任务轮询（规格 §5.3 / §5.4、A15/A19/D13）：截止时间由服务端返回的
  // execution.timeout_seconds（分关为关卡/运行配置）推导，而不是固定次数：
  //   deadline = max(客户端默认 120s, timeout_seconds + 120s 宽限)
  // 间隔 1s → 3s → 5s 退避；达到截止后暂停自动轮询并保留活动执行，
  // 学生可点击「继续等待」或刷新页面接续（resumeActiveExecution）。
  const EXEC_POLL_INTERVALS_MS = [1000, 3000, 5000]
  const EXEC_POLL_MIN_DEADLINE_MS = 120000
  const EXEC_POLL_GRACE_MS = 120000
  const executionNotices = ref({})
  const activeExecutionId = ref(null)
  const kernelStateLost = ref(false)
  const executionTimers = new Map()
  const executionResolvers = new Map()
  // 自动轮询到达截止后暂停的执行：{ executionId, cellId, execRecordId, timeoutSeconds }
  const executionPollingPaused = ref(null)
  // 网络失败时保留同一份代码的 client_request_id；代码改变后必须换新键，
  // 不能把新代码误当成旧网络重试而被服务端幂等返回旧结果。
  const pendingExecutionRequests = new Map()

  // ── 提交状态 ──
  const submitting = ref(false)
  const lastSubmitTime = ref(null)
  const submitAttemptCount = ref(0)
  const submissionTotal = ref(0)
  const submissions = ref([])
  const currentClientRequestId = ref(null)
  let currentSubmissionKey = null
  let historyRequest = 0

  const dirtySources = ref({})

  let debounceTimer = null
  let safetyInterval = null
  let pendingFlush = null
  let recordGeneration = 0
  let executionGeneration = 0

  // ── safety ──
  function _startSafety() {
    _stopSafety()
    safetyInterval = setInterval(() => {
      if (dirty.value && !conflict.value && !saving.value) {
        flushSave()
      }
    }, 30000)
  }

  function _stopSafety() {
    if (safetyInterval) { clearInterval(safetyInterval); safetyInterval = null }
  }

  // ── 加载 ──
  async function openLesson(lessonId, courseId, offeringId = null) {
    context.value = { type: 'lesson', id: lessonId, courseId, offeringId, returnPath: `/student/courses/${courseId}`, title: null }
    await _load(lessonId, null)
  }

  async function openModule(moduleId, offeringId = null) {
    context.value = { type: 'module', id: moduleId, offeringId, returnPath: '/student/experiments', title: null }
    await _load(null, moduleId)
  }

  async function _load(lessonId, moduleId) {
    const generation = ++recordGeneration
    const offering = context.value?.offeringId
    clearTimeout(debounceTimer)
    _stopSafety()
    if (pendingFlush) {
      await pendingFlush
    }
    if (generation !== recordGeneration) return

    error.value = null
    conflict.value = false
    opensAt.value = null
    deadline.value = null
    deadlineSource.value = null
    windowStatus.value = 'open'
    recordReadOnly.value = false
    progressionRevision.value = 0
    dirty.value = false
    saved.value = false
    dirtySources.value = {}
    // 重置执行相关状态，避免串页（在途任务由 resumeActiveExecution 重新接上）
    _clearExecutionState()
    pendingExecutionRequests.clear()
    executionNotices.value = {}
    kernelStateLost.value = false
    // 重置提交相关状态，避免串页
    submissions.value = []
    submitAttemptCount.value = 0
    submissionTotal.value = 0
    lastSubmitTime.value = null
    currentClientRequestId.value = null
    submitting.value = false

    try {
      const ensRes = lessonId != null
        ? await (offering ? experimentsAPI.ensureForLesson(lessonId, offering) : experimentsAPI.ensureForLesson(lessonId))
        : await (offering ? experimentsAPI.ensureForModule(moduleId, offering) : experimentsAPI.ensureForModule(moduleId))
      if (generation !== recordGeneration) return
      recordId.value = ensRes.data.id
      recordRevision.value = ensRes.data.record_revision

      const detail = await experimentsAPI.getRecordDetail(recordId.value)
      if (generation !== recordGeneration) return
      const d = detail.data
      const raw = (d.cells || []).map(c => ({
        id: c.id, type: c.type || 'code', source: c.source || '',
        order: c.order || 0,
        student_editable: c.student_editable == null ? c.type !== 'markdown' : c.student_editable === true,
        outputs: c.outputs || null, isRunning: c.is_running === true,
        ...(c.type === 'markdown' && c.attachments ? { attachments: c.attachments } : {}),
      }))
      raw.sort((a, b) => a.order - b.order)
      cells.value = raw
      opensAt.value = d.opens_at ?? null
      deadline.value = d.deadline
      deadlineSource.value = d.deadline_source
      windowStatus.value = d.window_status || 'open'
      recordReadOnly.value = d.read_only === true
      entryName.value = d.entry_name || ''
      entryDescription.value = d.entry_description || ''
      environmentSummary.value = d.environment_summary || null
      labEnabled.value = Boolean(d.lab_enabled)
      progressionEnabled.value = d.progression_enabled === true
      if (context.value) context.value.title = entryName.value
      if (d.record_revision != null) recordRevision.value = d.record_revision
      saved.value = true
      _startSafety()
      // 刷新恢复：页面重新打开时接上仍在跑的单元格（不阻塞首屏渲染）
      resumeActiveExecution()
    } catch (e) {
      if (generation !== recordGeneration) return
      const status = e.response?.status ?? null
      const detail = e.response?.data?.detail
      const code = detail?.code
      const rawMessage = typeof detail === 'string' ? detail : detail?.message
      const fields = detail?.fields && typeof detail.fields === 'object' ? detail.fields : null
      const headers = e.response?.headers || {}
      const requestId = detail?.request_id
        || fields?.request_id
        || headers['x-request-id']
        || headers['X-Request-ID']
        || null
      if (status === 404) {
        error.value = { code: code || 'NOT_FOUND', message: rawMessage || '实验资源不存在或已被删除', requestId, fields, status, retryable: false }
      } else if (status === 403) {
        error.value = { code: code || 'FORBIDDEN', message: rawMessage || '无权访问该实验', requestId, fields, status, retryable: false }
      } else if (status === 409 && code === 'EXPERIMENT_OUTSIDE_WINDOW') {
        error.value = { code, message: rawMessage || '当前不在本班实验开放时间内', requestId, fields, status, retryable: false }
      } else if (status != null && status >= 500) {
        error.value = {
          code: code || 'INTERNAL_ERROR',
          message: '实验加载失败，服务器暂时不可用，请稍后重试。',
          requestId,
          fields,
          status,
          retryable: true,
        }
      } else {
        error.value = {
          code: code || 'LOAD_FAILED',
          message: rawMessage || '加载实验失败，请检查网络后重试。',
          requestId,
          fields,
          status,
          retryable: status == null || status >= 500 || status === 429,
        }
      }
      throw error.value
    }
  }

  // ── 编辑 ──
  function updateCellSource(cellId, source) {
    if (recordReadOnly.value) return
    const cell = cells.value.find(c => c.id === cellId)
    if (!cell || !cell.student_editable) return
    cell.source = source
    for (const id of Object.keys(cellCheckResults.value)) cellCheckResults.value[id] = { state: 'stale', message: '代码已修改，请重新运行检查' }
    for (const timer of cellCheckTimers.values()) clearTimeout(timer)
    cellCheckTimers.clear()
    dirtySources.value = { ...dirtySources.value, [cellId]: source }
    dirty.value = true
    saved.value = false
    // conflict 不清除——只有 reload 才能清除
    if (!conflict.value) {
      error.value = null
      scheduleDebounce()
    }
  }

  function scheduleDebounce() {
    clearTimeout(debounceTimer)
    if (conflict.value) return
    debounceTimer = setTimeout(() => flushSave(), 1200)
  }

  // ── 串行保存 ──
  async function _drainDirtySources() {
    saving.value = true
    saved.value = false

    try {
      while (Object.keys(dirtySources.value).length > 0) {
        const sourcesToSave = { ...dirtySources.value }
        const revisionToSave = recordRevision.value

        try {
          const res = await experimentsAPI.saveCells(
            recordId.value,
            sourcesToSave,
            revisionToSave,
          )
          syncServerRevisions(res.data)
          recordRevision.value = res.data.record_revision
        } catch (e) {
          const code = e.response?.data?.detail?.code
          if (isRevisionConflict(code)) {
            conflict.value = true
            error.value = {
              code,
              message: revisionConflictMessage(code, e.response?.data?.detail),
            }
          } else {
            error.value = {
              code: code || 'SAVE_FAILED',
              message: e.response?.data?.detail?.message || '保存失败',
            }
          }
          dirty.value = true
          saved.value = false
          return false
        }

        const remaining = { ...dirtySources.value }
        for (const [cellId, source] of Object.entries(sourcesToSave)) {
          if (remaining[cellId] === source) {
            delete remaining[cellId]
          }
        }
        dirtySources.value = remaining
        dirty.value = Object.keys(remaining).length > 0
        saved.value = !dirty.value
        error.value = null
      }

      dirty.value = false
      saved.value = true
      return true
    } finally {
      saving.value = false
    }
  }

  function flushSave() {
    clearTimeout(debounceTimer)
    if (!recordId.value || (!dirty.value && !pendingFlush)) {
      return Promise.resolve(true)
    }
    if (conflict.value) {
      return Promise.resolve(false)
    }
    if (pendingFlush) {
      return pendingFlush
    }

    const trackedDrain = _drainDirtySources().finally(() => {
      if (pendingFlush === trackedDrain) {
        pendingFlush = null
      }
    })
    pendingFlush = trackedDrain
    return trackedDrain
  }

  // ── canNavigate 供路由守卫使用 ──
  async function canNavigate() {
    let savedSuccessfully = true
    if (dirty.value || saving.value || pendingFlush) {
      savedSuccessfully = await flushSave()
    }
    if (!savedSuccessfully || conflict.value) {
      return window.confirm(
        '保存失败（' + (error.value?.message || '未知错误') +
        '），确定离开吗？未保存的修改将丢失。',
      )
    }
    return true
  }

  // ── 执行 ──
  // Phase 5：import 类 API 错误（IMPORT_NOT_ALLOWED → 422 / IMPORT_NOT_INSTALLED → 500）
  // 捕获后为当前 cell 写入无裸 traceback 的合成 error output（计划 12 Notebook）
  function _writeImportDiagnosticOutput(cell, message) {
    cell.outputs = {
      outputs: [{ msg_type: 'error', content: { text: message } }],
      execution_time_ms: null,
      execution_count: (cell.outputs?.execution_count ?? 0) + 1,
    }
  }

  const TERMINAL_EXECUTION_STATUSES = ['succeeded', 'timeout', 'failed', 'cancelled']

  function _setExecutionNotice(cellId, notice) {
    const next = { ...executionNotices.value }
    if (notice) next[cellId] = notice
    else delete next[cellId]
    executionNotices.value = next
  }

  function _clearExecutionTimer(cellId) {
    const timer = executionTimers.get(cellId)
    if (timer) {
      clearTimeout(timer)
      executionTimers.delete(cellId)
    }
  }

  function _releaseExecutionWaiters(cellId) {
    const resolve = executionResolvers.get(cellId)
    if (resolve) {
      executionResolvers.delete(cellId)
      resolve(null)
    }
  }

  function _clearExecutionState() {
    executionGeneration += 1
    executionPollingPaused.value = null
    for (const cellId of [...executionTimers.keys()]) _clearExecutionTimer(cellId)
    for (const cellId of [...executionResolvers.keys()]) _releaseExecutionWaiters(cellId)
    for (const cell of cells.value) cell.isRunning = false
    executingCellId.value = null
    activeExecutionId.value = null
  }

  function _terminalNotice(data) {
    if (data.status === 'timeout') {
      return { level: 'warning', message: `单元格执行超过 ${data.timeout_seconds} 秒，已中断本次执行；内存变量已保留` }
    }
    if (data.status === 'failed') {
      if (data.state_lost) {
        return { level: 'error', message: '内核无响应，已重建：内存中的变量、导入与模型状态已丢失，请从头重新运行全部单元格' }
      }
      return { level: 'error', message: data.error_message || '执行失败' }
    }
    if (data.status === 'cancelled') return { level: 'info', message: '已中断本次执行' }
    return null
  }

  function _applyExecutionResult(cell, data) {
    const notice = _terminalNotice(data)
    if (notice) _setExecutionNotice(cell.id, notice)
    if (data.state_lost) kernelStateLost.value = true
    // failed/cancelled 可能是空输出：不要用它覆盖上一次的真实输出
    if (data.status === 'succeeded' || data.status === 'timeout') {
      cell.outputs = {
        outputs: data.outputs || [],
        execution_time_ms: data.execution_time_ms,
        execution_count: data.execution_count,
      }
    }
  }

  /** 按服务端单格超时计算轮询截止（含宽限，且不低于客户端默认值）。 */
  function executionDeadlineMs(timeoutSeconds) {
    const configured = Number(timeoutSeconds)
    const configuredMs = Number.isFinite(configured) && configured > 0
      ? configured * 1000 + EXEC_POLL_GRACE_MS
      : 0
    return Math.max(EXEC_POLL_MIN_DEADLINE_MS, configuredMs)
  }

  function executionPollIntervalMs(attempt) {
    return EXEC_POLL_INTERVALS_MS[Math.min(attempt, EXEC_POLL_INTERVALS_MS.length - 1)]
  }

  /**
   * 轮询一次执行直到终态；返回终态数据、暂停标记或 null。
   * 非终态时按退避间隔继续，达到 deadline 后返回 { status: 'paused' } 并保留
   * executingCellId/activeExecutionId，避免界面把仍在运行的任务当成失败。
   */
  function pollExecution(executionId, cellId, execRecordId, options = {}) {
    const execGen = executionGeneration
    const isStale = () => recordId.value !== execRecordId || execGen !== executionGeneration
    return new Promise((resolve) => {
      const state = {
        timeoutSeconds: Number(options.timeoutSeconds) > 0 ? Number(options.timeoutSeconds) : null,
        deadline: Number(options.deadline) > 0 ? Number(options.deadline) : Date.now() + executionDeadlineMs(options.timeoutSeconds),
      }
      const tick = async (attempts) => {
        if (isStale()) { resolve(null); return }
        const cell = cells.value.find(c => c.id === cellId)
        if (!cell) { resolve(null); return }
        try {
          const { data } = await experimentsAPI.getExecution(execRecordId, executionId)
          if (isStale()) { resolve(null); return }
          if (TERMINAL_EXECUTION_STATUSES.includes(data.status)) {
            _clearExecutionTimer(cellId)
            executionPollingPaused.value = null
            _applyExecutionResult(cell, data)
            cell.isRunning = false
            if (executingCellId.value === cellId) executingCellId.value = null
            if (activeExecutionId.value === executionId) activeExecutionId.value = null
            resolve(data)
            return
          }
          cell.isRunning = true
          executingCellId.value = cellId
          activeExecutionId.value = executionId
          const reportedTimeout = Number(data.timeout_seconds)
          if (Number.isFinite(reportedTimeout) && reportedTimeout > 0) state.timeoutSeconds = Math.max(state.timeoutSeconds || 0, reportedTimeout)
          if (Date.now() >= state.deadline) {
            _clearExecutionTimer(cellId)
            executionPollingPaused.value = {
              executionId,
              cellId,
              execRecordId,
              timeoutSeconds: state.timeoutSeconds,
            }
            _setExecutionNotice(cellId, {
              level: 'warning',
              resumable: true,
              message: '任务仍在运行，已暂停自动刷新；可刷新页面接续或点击“继续等待”',
            })
            resolve({ status: 'paused', paused: true, execution_id: executionId, cell_id: cellId })
            return
          }
          executionResolvers.set(cellId, resolve)
          _clearExecutionTimer(cellId)
          executionTimers.set(cellId, setTimeout(() => tick(attempts + 1), executionPollIntervalMs(attempts)))
        } catch {
          if (isStale()) { resolve(null); return }
          _clearExecutionTimer(cellId)
          cell.isRunning = false
          if (executingCellId.value === cellId) executingCellId.value = null
          if (activeExecutionId.value === executionId) activeExecutionId.value = null
          if (executionPollingPaused.value?.executionId === executionId) executionPollingPaused.value = null
          _setExecutionNotice(cellId, { level: 'error', message: '执行状态加载失败，请刷新页面重试' })
          resolve(null)
        }
      }
      tick(0)
    })
  }

  /** 截止暂停后手动继续轮询：重置新的截止窗口并接续原执行任务。 */
  function resumeExecutionPolling() {
    const paused = executionPollingPaused.value
    if (!paused) return false
    if (!recordId.value || recordId.value !== paused.execRecordId) {
      executionPollingPaused.value = null
      return false
    }
    const cell = cells.value.find(c => c.id === paused.cellId)
    if (!cell) {
      executionPollingPaused.value = null
      return false
    }
    executionPollingPaused.value = null
    cell.isRunning = true
    executingCellId.value = paused.cellId
    activeExecutionId.value = paused.executionId
    _setExecutionNotice(paused.cellId, { level: 'info', message: '继续等待执行结果…' })
    void pollExecution(paused.executionId, paused.cellId, paused.execRecordId, {
      timeoutSeconds: paused.timeoutSeconds,
      deadline: Date.now() + executionDeadlineMs(paused.timeoutSeconds),
    })
    return true
  }

  async function executeCell(cellId, checkFeedback = true, options = {}) {
    if (recordReadOnly.value || !recordId.value) return null
    const cell = cells.value.find(c => c.id === cellId)
    if (!cell || cell.type !== 'code') return
    if (executingCellId.value) return
    executingCellId.value = cellId
    kernelStateLost.value = false
    _setExecutionNotice(cellId, null)
    const execRecordId = recordId.value
    const execGen = executionGeneration
    let pendingRequest = pendingExecutionRequests.get(cellId)
    if (!pendingRequest || pendingRequest.code !== cell.source) {
      pendingRequest = { id: randomUuid(), code: cell.source }
      pendingExecutionRequests.set(cellId, pendingRequest)
    }
    const clientRequestId = pendingRequest.id
    try {
      const res = await experimentsAPI.executeCell(execRecordId, cellId, cell.source, clientRequestId)
      if (recordId.value !== execRecordId || execGen !== executionGeneration) return null
      // 分关实验服务端在执行前隐式保存作答：立即同步新版本，避免下一次保存被判旧版本。
      syncServerRevisions(res.data)
      pendingExecutionRequests.delete(cellId)
      activeExecutionId.value = res.data.execution_id
      // 服务端返回的是本次执行的生效超时；分关调用方可传关卡/运行配置作为上界提示。
      const hintSeconds = Number(options?.timeoutSeconds)
      const serverSeconds = Number(res.data?.timeout_seconds)
      const timeoutSeconds = Math.max(
        Number.isFinite(serverSeconds) ? serverSeconds : 0,
        Number.isFinite(hintSeconds) ? hintSeconds : 0,
      ) || null
      const data = await pollExecution(res.data.execution_id, cellId, execRecordId, { timeoutSeconds })
      if (recordId.value !== execRecordId || execGen !== executionGeneration) return null
      if (data && data.status === 'succeeded' && checkFeedback && cellCheckTargets.value.includes(cellId)) {
        await checkCell(cellId)
      }
      return data
    } catch (e) {
      if (recordId.value !== execRecordId || execGen !== executionGeneration) return null
      // 有响应说明请求已被处理（4xx/5xx），下次点击生成新的幂等键；网络失败保留原键重试
      if (e.response) pendingExecutionRequests.delete(cellId)
      const code = e.response?.data?.detail?.code
      const message = e.response?.data?.detail?.message
      if (isRevisionConflict(code)) {
        conflict.value = true
        error.value = { code, message: revisionConflictMessage(code, e.response?.data?.detail) }
        app.showToast(error.value.message, 'error')
      } else if (code === 'IMPORT_NOT_ALLOWED' || code === 'IMPORT_NOT_INSTALLED' || code === 'ENVIRONMENT_IMAGE_MISSING') {
        _writeImportDiagnosticOutput(cell, message || '导入受限，请检查代码')
      } else if (e.response?.status === 409) app.showToast('Kernel 正忙，请等待', 'warning')
      else app.showToast('执行失败', 'error')
      return null
    } finally {
      // 暂停自动轮询时仍保留执行锁与活动任务，由用户选择继续等待或刷新接续。
      if (
        recordId.value === execRecordId
        && execGen === executionGeneration
        && !executionPollingPaused.value
        && executingCellId.value === cellId
      ) {
        executingCellId.value = null
      }
    }
  }

  /** 刷新恢复：页面重新打开时接上仍在执行的单元格并继续轮询 */
  async function resumeActiveExecution() {
    if (!recordId.value) return
    const execRecordId = recordId.value
    const execGen = executionGeneration
    try {
      const { data } = await experimentsAPI.getActiveExecution(execRecordId)
      if (recordId.value !== execRecordId || execGen !== executionGeneration) return
      const execution = data?.execution
      if (!execution) return
      const cell = cells.value.find(c => c.id === execution.cell_id)
      if (!cell) return
      executingCellId.value = cell.id
      activeExecutionId.value = execution.id
      cell.isRunning = true
      await pollExecution(execution.id, cell.id, execRecordId, {
        timeoutSeconds: execution.timeout_seconds,
      })
      if (!executionPollingPaused.value && recordId.value === execRecordId && execGen === executionGeneration) executingCellId.value = null
    } catch {
      // 刷新恢复失败不阻塞页面；下次运行或再次刷新会重试
    }
  }

  async function checkCell(cellId, allCells = false) {
    if (recordReadOnly.value || !recordId.value) return
    const checkedRecord = recordId.value
    const gen = recordGeneration
    if (!(await flushSave()) || gen !== recordGeneration || recordId.value !== checkedRecord || dirty.value || conflict.value) {
      if (gen === recordGeneration && recordId.value === checkedRecord) {
        cellCheckResults.value[cellId] = { state: 'unavailable', message: '保存后才能检查，请解决保存冲突' }
      }
      return
    }
    const revision = recordRevision.value
    const targets = allCells ? cellCheckTargets.value : [cellId]
    for (const target of targets) cellCheckResults.value[target] = { state: 'checking', message: '正在从头重放并检查…' }
    try {
      const { data } = await labsAPI.checkCell(checkedRecord, cellId, { expected_record_revision: revision, client_request_id: randomUuid(), all_cells: allCells })
      pollCellCheck(data.id, cellId, checkedRecord, revision, 0, targets)
    } catch (e) {
      for (const target of targets) cellCheckResults.value[target] = { state: 'unavailable', message: e.response?.data?.detail?.message || '检查暂不可用，请稍后重新运行' }
    }
  }

  async function pollCellCheck(runId, cellId, checkedRecord, revision, attempts, targets = [cellId]) {
    if (recordId.value !== checkedRecord || recordRevision.value !== revision || dirty.value) return
    try {
      const { data } = await labsAPI.getRun(runId)
      if (recordId.value !== checkedRecord || recordRevision.value !== revision || dirty.value) return
      if (data.stale) for (const target of targets) cellCheckResults.value[target] = { state: 'stale', message: '作答已变化，请重新运行检查' }
      else if (data.status === 'succeeded') {
        const items = Object.values(data.result?.cell_checks || {})
        for (const target of targets) {
          const marks = targets.length > 1 ? items.filter(item => item.cell_id === target) : items
          const passed = marks.length > 0 && marks.every(item => item.passed === true)
          cellCheckResults.value[target] = { state: passed ? 'passed' : 'failed', message: passed ? '单元格检查通过' : '尚未通过全部评分点，请检查实现' }
        }
      } else if (['queued', 'running', 'recovering'].includes(data.status) && attempts < 180) {
        cellCheckTimers.set(cellId, setTimeout(() => pollCellCheck(runId, cellId, checkedRecord, revision, attempts + 1, targets), 2000))
      } else for (const target of targets) cellCheckResults.value[target] = { state: 'unavailable', message: data.error_message || '检查未完成，可稍后重新运行' }
    } catch { for (const target of targets) cellCheckResults.value[target] = { state: 'unavailable', message: '检查状态加载失败，请重新运行或刷新' } }
  }

  async function executeAllCells() {
    if (recordReadOnly.value || !recordId.value) return
    const recGen = recordGeneration
    const execGen = executionGeneration
    const targetRecordId = recordId.value
    const codeCells = cells.value.filter(c => c.type === 'code')
    for (const cell of codeCells) {
      if (
        recordReadOnly.value
        || recordGeneration !== recGen
        || executionGeneration !== execGen
        || recordId.value !== targetRecordId
      ) {
        return
      }
      const res = await executeCell(cell.id, false)
      if (
        recordReadOnly.value
        || recordGeneration !== recGen
        || executionGeneration !== execGen
        || recordId.value !== targetRecordId
      ) {
        return
      }
      if (!res || res.status !== 'succeeded') return
    }
    if (
      !recordReadOnly.value
      && recordGeneration === recGen
      && executionGeneration === execGen
      && recordId.value === targetRecordId
      && cellCheckTargets.value.length
    ) {
      await checkCell(cellCheckTargets.value.at(-1), true)
    }
  }

  async function interruptKernel() {
    try { await experimentsAPI.interrupt(recordId.value); app.showToast('已中断', 'success') }
    catch { app.showToast('中断失败', 'error') }
  }

  /** 中断：优先取消当前执行任务（排队中直接取消、运行中由 worker 中断），无任务时退回内核中断 */
  async function cancelExecution() {
    const execRecordId = recordId.value
    const executionId = activeExecutionId.value
    if (!executionId) { await interruptKernel(); return }
    try {
      await experimentsAPI.cancelExecution(execRecordId, executionId)
      // 暂停自动轮询时取消：恢复一次轮询以接收取消/中断的终态并解除只读锁。
      if (executionPollingPaused.value?.executionId === executionId) resumeExecutionPolling()
      app.showToast('已中断本次执行', 'success')
    } catch {
      app.showToast('中断失败', 'error')
    }
  }

  async function restartKernel() {
    if (recordReadOnly.value || !recordId.value) return
    try {
      _clearExecutionState()
      await experimentsAPI.restart(recordId.value)
      for (const c of cells.value) { if (c.type === 'code') c.outputs = null }
      executionNotices.value = {}
      pendingExecutionRequests.clear()
      kernelStateLost.value = false
      app.showToast('Kernel 已重启', 'success')
    } catch { app.showToast('重启失败', 'error') }
  }

  // ── 提交 ──
  function showSubmissions(rows, total) {
    const ordered = [...rows].sort((a, b) => b.attempt_number - a.attempt_number)
    submissions.value = ordered
    submissionTotal.value = total ?? ordered.length
    submitAttemptCount.value = ordered[0]?.attempt_number ?? 0
    lastSubmitTime.value = ordered[0]?.submitted_at ?? null
  }

  async function submitExperiment(options) {
    if (!recordId.value || submitting.value || conflict.value || recordReadOnly.value) return false
    const generation = recordGeneration
    submitting.value = true

    // 先 flush 所有待保存数据
    if (dirty.value || saving.value || pendingFlush) {
      const ok = await flushSave()
      if (generation !== recordGeneration) return false
      if (!ok) {
        app.showToast('保存失败，请检查网络后重试提交', 'error')
        submitting.value = false
        return false
      }
    }

    const payload = { ...options, expected_record_revision: recordRevision.value }
    const submissionKey = JSON.stringify([recordId.value, recordRevision.value, payload])
    if (currentSubmissionKey !== submissionKey) { currentClientRequestId.value = null; currentSubmissionKey = submissionKey }
    // 生成/复用 client_request_id
    const recovering = Boolean(currentClientRequestId.value)
    if (!recovering) {
      currentClientRequestId.value = randomUuid()
    }

    submitting.value = true
    try {
      const res = await experimentsAPI.submitRecord(
        recordId.value,
        currentClientRequestId.value,
        payload,
      )
      if (generation !== recordGeneration) return false
      const sub = res.data
      recordRevision.value = Math.max(recordRevision.value, payload.expected_record_revision + 1)
      // 旧的历史查询不能覆盖刚受理的结果。回执时间以服务器为准，而非重试时的本地时间。
      historyRequest++
      const total = submitAttemptCount.value
        ? submissionTotal.value + Number(sub.attempt_number > submitAttemptCount.value)
        : sub.attempt_number
      showSubmissions([sub, ...submissions.value.filter(row => row.id !== sub.id)], total)
      currentClientRequestId.value = null

      // 补领同一回执时，另一个窗口可能已经提交了更新的版本。只刷新历史，
      // 不覆盖当前窗口的编辑内容或乐观锁版本；刷新失败也不再重复提交。
      if (recovering) {
        await loadSubmissions()
        if (generation !== recordGeneration) return false
      }
      if (submitAttemptCount.value > sub.attempt_number) {
        app.showToast(`已确认第 ${sub.attempt_number} 次提交，最新为第 ${submitAttemptCount.value} 次`, 'info')
      } else {
        app.showToast(`提交成功（第 ${sub.attempt_number} 次提交）`, 'success')
      }
      return true
    } catch (e) {
      if (generation !== recordGeneration) return false
      const detail = e.response?.data?.detail
      if (isRevisionConflict(detail?.code)) {
        conflict.value = true
        error.value = { code: detail.code, message: revisionConflictMessage(detail.code, detail) }
        app.showToast(error.value.message, 'error')
      } else if (detail?.code === 'ALREADY_GRADED') {
        app.showToast('实验已评分，无法再次提交', 'warning')
      } else {
        // 网络错误时保留 client_request_id 以便重试幂等
        app.showToast(detail?.message || '提交失败，请重试', 'error')
      }
      return false
    } finally {
      if (generation === recordGeneration) submitting.value = false
    }
  }

  /** 加载提交历史 */
  async function loadSubmissions() {
    if (!recordId.value) return
    const generation = recordGeneration
    const request = ++historyRequest
    try {
      const res = await experimentsAPI.listSubmissions({ record_id: recordId.value })
      if (generation !== recordGeneration || request !== historyRequest) return
      const rows = res.data?.items || []
      if (submitAttemptCount.value && !rows.some(row => row.attempt_number >= submitAttemptCount.value)) return
      showSubmissions(rows, res.data?.total)
    } catch {
      // 静默失败
    }
  }

  function destroy() {
    recordGeneration++
    clearTimeout(debounceTimer)
    _stopSafety()
    for (const timer of cellCheckTimers.values()) clearTimeout(timer)
    cellCheckTimers.clear()
    cellCheckTargets.value = []
    cellCheckResults.value = {}
    _clearExecutionState()
    executionNotices.value = {}
    kernelStateLost.value = false
    recordId.value = null
  }

  return {
    context, recordId, recordRevision, progressionRevision, cells, entryName, entryDescription,
    opensAt, deadline, deadlineSource, windowStatus, recordReadOnly,
    environmentSummary, labEnabled, progressionEnabled, cellCheckTargets, cellCheckResults,
    dirty, saving, saved, error, conflict, executingCellId,
    executionNotices, activeExecutionId, kernelStateLost, executionPollingPaused,
    submitting, lastSubmitTime, submitAttemptCount, submissionTotal, submissions, currentClientRequestId,
    openLesson, openModule,
    syncServerRevisions,
    updateCellSource, flushSave, canNavigate,
    executeCell, executeAllCells, interruptKernel, cancelExecution, restartKernel,
    resumeExecutionPolling,
    resumeActiveExecution,
    submitExperiment, loadSubmissions,
    destroy,
  }
})
