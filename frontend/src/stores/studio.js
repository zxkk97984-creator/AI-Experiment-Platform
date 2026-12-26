import { randomUuid } from '../utils/randomUuid.js'
import { ref, computed } from 'vue'
import { defineStore } from 'pinia'
import { studioAPI } from '../api/studio.js'
import { experimentsAPI } from '../api/experiments.js'
import { useAppStore } from './app.js'

export const useStudioStore = defineStore('studio', () => {
  const app = useAppStore()

  const templateId = ref(null)
  const name = ref('')
  const description = ref('')
  const status = ref('draft')
  const draftRevision = ref(1)
  const draftRevisionSaved = ref(1)
  const cells = ref([])
  const currentVersionId = ref(null)
  const lessonId = ref(null)
  const moduleId = ref(null)
  const ownerId = ref(null)
  const boundLessonCount = ref(0)
  const missingPackages = ref([])
  // ── 草稿环境绑定（Phase 4：教师选择） ─────────────────────
  const environmentVersionId = ref(null)
  const importPolicyMode = ref('unrestricted')
  const allowedImports = ref([])
  // ── 运行配置（Q1：发布前配置、发布后锁定） ────────────────
  // 单格超时秒数 10–1800；内核空闲回收秒数 300–7200（UI 按分钟输入）
  const cellTimeoutSeconds = ref(120)
  const kernelIdleSeconds = ref(900)

  const dirty = ref(false)
  const saving = ref(false)
  const saveQueued = ref(false)
  const saved = ref(false)
  const conflict = ref(false)
  const conflictMessage = ref('')
  const error = ref(null)
  const studentPreview = ref(false)
  const executingCellId = ref(null)
  const runningCellId = ref(null)
  const runState = ref({
    cellId: null,
    stage: 'idle',
    startedAt: null,
    elapsedSeconds: 0,
    error: null,
    timedOut: false,
    cancelled: false,
    canRetry: false,
  })

  const sortedCells = computed(() => {
    return [...cells.value].sort((a, b) => a.order - b.order)
  })

  function _genId() {
    return 'cell-' + randomUuid().slice(0, 8)
  }

  // Pinia 在编辑页间复用；即使再次打开同一模板，旧请求也不属于新会话。
  let session = 0
  let pendingSavePromise = null
  let activeRunToken = 0
  let runAbortController = null
  let runElapsedTimer = null
  let runStageTimer = null

  function _stopRunTimers() {
    if (runElapsedTimer) {
      clearInterval(runElapsedTimer)
      runElapsedTimer = null
    }
    if (runStageTimer) {
      clearTimeout(runStageTimer)
      runStageTimer = null
    }
  }

  function _resetRunState() {
    activeRunToken += 1
    _stopRunTimers()
    if (runAbortController) {
      try { runAbortController.abort() } catch { /* ignore */ }
      runAbortController = null
    }
    runningCellId.value = null
    runState.value = {
      cellId: null,
      stage: 'idle',
      startedAt: null,
      elapsedSeconds: 0,
      error: null,
      timedOut: false,
      cancelled: false,
      canRetry: false,
    }
  }

  function invalidateSession() {
    session += 1
    pendingSavePromise = null
    saving.value = false
    saveQueued.value = false
    _resetRunState()
  }

  async function open(id) {
    invalidateSession()
    const owner = session
    const res = await studioAPI.getTemplate(id)
    if (owner !== session) return
    templateId.value = id
    const d = res.data
    name.value = d.name
    description.value = d.description || ''
    status.value = d.status
    draftRevision.value = d.draft_revision
    draftRevisionSaved.value = d.draft_revision
    cells.value = (d.draft_cells || []).map(c => ({ ...c })).sort((a, b) => a.order - b.order)
    currentVersionId.value = d.current_version_id
    lessonId.value = d.lesson_id
    moduleId.value = d.module_id
    ownerId.value = d.owner_id
    boundLessonCount.value = Number(d.bound_lesson_count || 0)
    missingPackages.value = Array.isArray(d.missing_packages) ? [...d.missing_packages] : []
    environmentVersionId.value = d.draft_environment_version_id ?? null
    importPolicyMode.value = d.draft_import_policy_mode || 'unrestricted'
    allowedImports.value = [...(d.draft_allowed_imports || [])]
    cellTimeoutSeconds.value = d.draft_cell_timeout_seconds ?? 120
    kernelIdleSeconds.value = d.draft_kernel_idle_seconds ?? 900
    dirty.value = false
    saved.value = true
    conflict.value = false
    error.value = null
    studentPreview.value = false
  }

  // 空白创建（Phase 4：携带草稿环境三件套）
  async function create(payload) {
    const res = await studioAPI.createTemplate(payload)
    await open(res.data.id)
    return res.data
  }

  // 导入创建（Phase 4：环境字段以 FormData 传输）
  async function importNew(name, desc, file, lessonIdVal, moduleIdVal, env) {
    const fd = new FormData()
    fd.append('name', name)
    if (desc) fd.append('description', desc)
    if (lessonIdVal) fd.append('lesson_id', String(lessonIdVal))
    if (moduleIdVal) fd.append('module_id', String(moduleIdVal))
    if (env) {
      if (env.environment_version_id) fd.append('environment_version_id', String(env.environment_version_id))
      if (env.import_policy_mode) fd.append('import_policy_mode', env.import_policy_mode)
      if (env.allowed_imports?.length) fd.append('allowed_imports_json', JSON.stringify(env.allowed_imports))
    }
    fd.append('file', file)
    const res = await studioAPI.importNew(fd)
    await open(res.data.id)
    return res.data
  }

  // 导入已有模板
  async function importExisting(file) {
    const fd = new FormData()
    fd.append('draft_revision', String(draftRevision.value))
    fd.append('file', file)
    if (saving.value || conflict.value || !templateId.value) return null
    const owner = session
    saving.value = true
    try {
      const res = await studioAPI.importExisting(templateId.value, fd)
      if (owner !== session) return null
      _updateFromRead(res.data)
      error.value = null
      dirty.value = false
      saved.value = true
      return res.data
    } catch (cause) {
      if (owner !== session) return null
      throw cause
    } finally {
      if (owner === session) saving.value = false
    }
  }

  // 更新元数据
  async function updateMetadata(payload) {
    const res = await studioAPI.updateTemplate(templateId.value, payload)
    name.value = res.data.name
    description.value = res.data.description || ''
  }

  // 绑定
  async function bind(payload) {
    const res = await studioAPI.bindTemplate(templateId.value, payload)
    lessonId.value = res.data.lesson_id
    moduleId.value = res.data.module_id
  }

  // Cell 操作
  function addCell(type, afterCellId) {
    const arr = [...sortedCells.value]
    const anchorIndex = afterCellId == null ? -1 : arr.findIndex(c => c.id === afterCellId)
    const insertIndex = anchorIndex >= 0 ? anchorIndex + 1 : arr.length
    const id = _genId()
    const newCell = {
      id,
      type,
      source: '',
      order: insertIndex,
      student_editable: type === 'code',
      source_hidden: false,
    }
    arr.splice(insertIndex, 0, newCell)
    cells.value = rebaseOrders(arr)
    dirty.value = true
    saved.value = false
  }

  function duplicateCell(cellId) {
    const arr = [...sortedCells.value]
    const idx = arr.findIndex(c => c.id === cellId)
    if (idx < 0) return
    const src = arr[idx]
    const newCell = {
      ...src,
      id: _genId(),
      order: idx + 1,
    }
    arr.splice(idx + 1, 0, newCell)
    cells.value = rebaseOrders(arr)
    dirty.value = true
    saved.value = false
  }

  function deleteCell(cellId) {
    cells.value = rebaseOrders(cells.value.filter(c => c.id !== cellId))
    dirty.value = true
    saved.value = false
  }

  function moveCell(cellId, direction) {
    // 基于按 order 排序后的视图操作（此前在原始数组上交换会被 rebaseOrders 按 order 排序抵消，导致移动无效）
    const sorted = sortedCells.value
    const idx = sorted.findIndex(c => c.id === cellId)
    if (idx < 0) return
    const target = direction === 'up' ? idx - 1 : idx + 1
    if (target < 0 || target >= sorted.length) return
    const arr = [...sorted]
    ;[arr[idx], arr[target]] = [arr[target], arr[idx]]
    cells.value = rebaseOrders(arr)
    dirty.value = true
    saved.value = false
  }

  /** 拖拽排序：把 cell 移动到 targetIndex 位置（排序后视图下标；targetIndex === length 表示末尾） */
  function moveCellTo(cellId, targetIndex) {
    const sorted = sortedCells.value
    const idx = sorted.findIndex(c => c.id === cellId)
    if (idx < 0) return
    // 原地（含拖到自身紧邻后方，splice 后实际位置不变）
    if (targetIndex === idx || targetIndex === idx + 1) return
    if (targetIndex < 0 || targetIndex > sorted.length) return
    const arr = [...sorted]
    const [cell] = arr.splice(idx, 1)
    const insertAt = idx < targetIndex ? targetIndex - 1 : targetIndex
    arr.splice(insertAt, 0, cell)
    cells.value = rebaseOrders(arr)
    dirty.value = true
    saved.value = false
  }

  function updateCellSource(cellId, source) {
    const cell = cells.value.find(c => c.id === cellId)
    if (!cell || cell.source === source) return
    cell.source = source
    if (cell._previewOutputs) cell._previewOutputs = null
    if (runState.value.cellId === cellId && runState.value.stage === 'completed') {
      _resetRunState()
    }
    dirty.value = true
    saved.value = false
  }

  function convertReportCell(cellId) {
    const cell = cells.value.find(c => c.id === cellId)
    if (cell?.type !== 'code' || !/^\s*答[：:]/.test(cell.source || '')) return false
    cell.type = 'markdown'
    cell.student_editable = true
    cell.source_hidden = false
    dirty.value = true
    saved.value = false
    return true
  }

  function setCellEditable(cellId, val) {
    const cell = cells.value.find(c => c.id === cellId)
    if (!cell || !['code', 'markdown'].includes(cell.type)) return
    cell.student_editable = val
    dirty.value = true
    saved.value = false
  }

  function setCellHidden(cellId, val) {
    const cell = cells.value.find(c => c.id === cellId)
    if (!cell || cell.type !== 'code') return
    cell.source_hidden = val
    dirty.value = true
    saved.value = false
  }

  function rebaseOrders(arr) {
    // 把当前数组顺序固化为 order 0..n-1（数组顺序即意图顺序）
    return arr.map((c, i) => ({ ...c, order: i }))
  }

  // 保存草稿（环境、运行参数及格子同一 revision 提交；不含预览输出等临时状态）
  function draftPayload() {
    return {
      draft_revision: draftRevision.value,
      cells: cells.value.map(c => {
        const payload = {
          id: c.id,
          type: c.type,
          source: c.source,
          order: c.order,
          student_editable: c.student_editable !== false,
          source_hidden: c.source_hidden === true,
        }
        if (c.type === 'markdown' && c.attachments && Object.keys(c.attachments).length) {
          payload.attachments = c.attachments
        }
        return payload
      }),
      environment_version_id: environmentVersionId.value,
      import_policy_mode: importPolicyMode.value,
      allowed_imports: [...allowedImports.value],
      // 后端 strict=True：必须是 number，字符串会 422
      cell_timeout_seconds: Number(cellTimeoutSeconds.value),
      kernel_idle_seconds: Number(kernelIdleSeconds.value),
    }
  }

  function _comparableDraft(payload) {
    return JSON.stringify({ ...payload, draft_revision: null })
  }

  async function saveDraft() {
    if (conflict.value || !templateId.value) return false
    if (pendingSavePromise) return pendingSavePromise
    if (saving.value) return false

    const owner = session
    let settled = false
    let current = null
    const run = async () => {
      saving.value = true
      saveQueued.value = false
      error.value = null
      try {
        let attempts = 0
        while (owner === session && !conflict.value && attempts < 20) {
          attempts += 1
          const payload = draftPayload()
          const sentComparable = _comparableDraft(payload)
          saveQueued.value = false

          const res = await studioAPI.saveDraft(templateId.value, payload)
          if (owner !== session) return false

          acceptRevision(res.data)
          // 保存期间有新修改：保留最新本地草稿与修订号，自动合并并紧接着保存下一版，
          // 不打断教师编辑或运行，也不覆盖本地最新内容。
          if (sentComparable !== _comparableDraft(draftPayload())) {
            dirty.value = true
            saved.value = false
            saveQueued.value = true
            continue
          }

          _updateFromRead(res.data)
          dirty.value = false
          saved.value = true
          saveQueued.value = false
          return true
        }
        return false
      } catch (e) {
        if (owner !== session) return false
        const code = e.response?.data?.detail?.code
        if (code === 'REVISION_CONFLICT') {
          conflict.value = true
          conflictMessage.value = e.response?.data?.detail?.message || '草稿已被其他会话修改，请刷新后重试'
        } else {
          error.value = { code: code || 'SAVE_FAILED', message: e.response?.data?.detail?.message || '保存失败' }
        }
        saved.value = false
        saveQueued.value = false
        return false
      } finally {
        settled = true
        if (pendingSavePromise === current) pendingSavePromise = null
        if (owner === session) {
          saving.value = false
          saveQueued.value = false
        }
      }
    }

    current = run()
    if (!settled) pendingSavePromise = current
    return current
  }

  // 发布
  async function publish(base) {
    if (conflict.value || !templateId.value) return null
    const owner = session
    const targetModule = moduleId.value
    error.value = null
    const confirmedComparable = _comparableDraft(draftPayload())
    if (dirty.value || pendingSavePromise || saving.value) {
      const ok = await saveDraft()
      if (!ok || owner !== session) return null
      // 若发布确认后草稿又被修改，新修改已自动保存，但中止本次发布以便教师核对后再发。
      if (_comparableDraft(draftPayload()) !== confirmedComparable) {
        app.showToast('草稿在保存期间有新修改并已自动保存，请核对后重新发布', 'warning')
        return null
      }
    }
    saving.value = true
    try {
      const res = base == null ? await studioAPI.publish(templateId.value) : await studioAPI.publish(templateId.value, base)
      if (owner !== session) return null
      status.value = 'published'
      currentVersionId.value = res.data.id
      // 实验模板：模板版本发布成功后，显式发布绑定的实验模块。
      // 模块状态变更只能走 /experiments/modules/{id}/publish（后端发布门禁保留），
      // 通用 studio_service.publish_template 不做模块联动。
      if (targetModule == null) {
        app.showToast(`已发布版本 ${res.data.version_number}`, 'success')
        return res.data
      }
      try {
        await experimentsAPI.publishModule(targetModule)
        if (owner !== session) return null
        app.showToast('实验发布成功', 'success')
      } catch (e) {
        if (owner !== session) return null
        // 部分成功：模板版本已发布、模块仍为草稿。明确报错，避免假成功提示；
        // 模块发布可在实验列表页重试（此时模板版本已就绪，门禁可通过）。
        const detail = e.response?.data?.detail?.message || '实验发布失败'
        error.value = { code: 'MODULE_PUBLISH_FAILED', message: detail }
        app.showToast(`模板版本已发布，但实验发布失败：${detail}，请返回实验列表重试`, 'error')
      }
      return res.data
    } catch (e) {
      if (owner !== session) return null
      const detail = e.response?.data?.detail
      // 导入与发布之间草稿或已发布基线可能变化；保留本地版本，待教师主动刷新核对。
      if (detail?.code === 'REVISION_CONFLICT' || detail?.code === 'VERSION_CHANGED') {
        conflict.value = true
        conflictMessage.value = detail.message || '模板已被其他会话修改，请刷新后核对'
      } else {
        error.value = { code: detail?.code === 'LAB_ASSESSMENT_PUBLISH_REQUIRED' ? detail.code : 'PUBLISH_FAILED', message: detail?.message || '发布失败' }
      }
      return null
    } finally {
      if (owner === session) saving.value = false
    }
  }

  // 导出
  function downloadBlob(resp, filename) {
    const blob = resp.data instanceof Blob ? resp.data : new Blob([resp.data])
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.click()
    URL.revokeObjectURL(url)
  }

  async function exportDraft() {
    if (conflict.value || !templateId.value) return
    const owner = session
    try {
      const res = await studioAPI.exportDraft(templateId.value)
      if (owner !== session) return
      downloadBlob(res, `template-${templateId.value}-draft.zip`)
    } catch (e) {
      // 下载请求使用 responseType: blob，服务端的冲突 JSON 也可能是 Blob。
      let body = e.response?.data
      if (e.response?.status === 409 && body instanceof Blob) {
        try { body = JSON.parse(await body.text()) } catch { body = null }
      }
      if (owner !== session) return
      if (body?.detail?.code === 'REVISION_CONFLICT') {
        conflict.value = true
        conflictMessage.value = body.detail.message || '草稿已被其他会话修改，请刷新后核对'
        return
      }
      app.showToast('导出失败', 'error')
    }
  }

  async function exportVersion(versionId) {
    try {
      const id = templateId.value
      const res = await studioAPI.exportVersion(id, versionId)
      // 版本记录 ID 跨模板递增，不是教师所见的版本号。采用服务端导出的本模板版本号。
      const match = res.headers?.['content-disposition']?.match(/filename="template-(\d+)-v(\d+)\.zip"/i)
      const suffix = match?.[1] === String(id) ? `v${match[2]}` : `record-${versionId}`
      downloadBlob(res, `template-${id}-${suffix}.zip`)
    } catch {
      app.showToast('导出失败', 'error')
    }
  }

  // 预览运行（等待在途/队列保存完成后使用最新内容执行，提供阶段/耗时/超时/取消/重试）
  function _startRunTimer(runToken, startedAt) {
    _stopRunTimers()
    runElapsedTimer = setInterval(() => {
      if (runToken !== activeRunToken) {
        _stopRunTimers()
        return
      }
      runState.value = {
        ...runState.value,
        elapsedSeconds: Math.max(0, Math.floor((Date.now() - startedAt) / 1000)),
      }
    }, 1000)
  }

  async function previewRun(cellId) {
    if (!templateId.value || conflict.value) return null
    if (!cellId) {
      app.showToast('请先运行某个代码 Cell', 'error')
      return null
    }
    if (runningCellId.value !== null) return null

    const owner = session
    const runToken = ++activeRunToken
    const startedAt = Date.now()
    runningCellId.value = cellId
    runState.value = {
      cellId,
      stage: (dirty.value || saving.value || pendingSavePromise) ? 'saving' : 'starting',
      startedAt,
      elapsedSeconds: 0,
      error: null,
      timedOut: false,
      cancelled: false,
      canRetry: false,
    }
    _startRunTimer(runToken, startedAt)

    try {
      // 后端 preview_run 只读数据库中的 draft_cells；无论当前是否正在自动保存，
      // 都必须等待最新修改完整落库后再运行，绝不丢弃运行或执行旧代码。
      while (dirty.value || saving.value || pendingSavePromise) {
        if (owner !== session || runToken !== activeRunToken) return null
        runState.value = { ...runState.value, stage: 'saving' }
        const ok = await saveDraft()
        if (owner !== session || runToken !== activeRunToken) return null
        if (!ok) {
          const message = conflict.value
            ? (conflictMessage.value || '草稿存在版本冲突，请先刷新核对')
            : (error.value?.message || '保存最新修改失败，未发起运行')
          runState.value = {
            ...runState.value,
            stage: 'error',
            error: message,
            canRetry: !conflict.value,
            elapsedSeconds: Math.max(0, Math.floor((Date.now() - startedAt) / 1000)),
          }
          app.showToast(message, 'error')
          return null
        }
      }

      if (owner !== session || runToken !== activeRunToken) return null
      const targetCell = cells.value.find(c => c.id === cellId)
      if (!targetCell || targetCell.source_hidden || targetCell.type !== 'code') {
        runState.value = {
          ...runState.value,
          stage: 'error',
          error: '目标代码格不存在或不可运行',
          canRetry: false,
          elapsedSeconds: Math.max(0, Math.floor((Date.now() - startedAt) / 1000)),
        }
        return null
      }

      const revision = draftRevision.value
      const submittedDraft = _comparableDraft(draftPayload())
      if (targetCell._previewOutputs) targetCell._previewOutputs = null
      runState.value = { ...runState.value, stage: 'starting', revision }
      runStageTimer = setTimeout(() => {
        if (owner === session && runToken === activeRunToken && runState.value.stage === 'starting') {
          runState.value = { ...runState.value, stage: 'running' }
        }
      }, 2500)

      const controller = typeof AbortController !== 'undefined' ? new AbortController() : null
      runAbortController = controller
      const configuredTimeout = Number(cellTimeoutSeconds.value)
      const clientTimeoutMs = Math.max(
        (Number.isFinite(configuredTimeout) && configuredTimeout > 0 ? configuredTimeout : 120) * 1000 + 15000,
        60000,
      )
      const requestConfig = controller
        ? { timeout: clientTimeoutMs, signal: controller.signal }
        : { timeout: clientTimeoutMs }

      const res = await studioAPI.previewRun(templateId.value, { cell_id: cellId, draft_revision: revision }, requestConfig)
      if (owner !== session || runToken !== activeRunToken) return null

      const cell = cells.value.find(c => c.id === cellId)
      if (!cell || revision !== draftRevision.value || submittedDraft !== _comparableDraft(draftPayload())
          || (res.data.draft_revision != null && res.data.draft_revision !== revision)) {
        runState.value = {
          ...runState.value, stage: 'stale', canRetry: Boolean(cell),
          error: `运行的是草稿第 ${revision} 版，内容已更新，请重新运行查看最新结果。`,
        }
        return null
      }
      cell._previewOutputs = {
        outputs: res.data.outputs,
        execution_time_ms: res.data.execution_time_ms,
      }
      runState.value = {
        cellId,
        stage: 'completed',
        revision,
        startedAt,
        elapsedSeconds: Math.max(0, Math.floor((Date.now() - startedAt) / 1000)),
        error: null,
        timedOut: false,
        cancelled: false,
        canRetry: false,
      }
      return res.data
    } catch (e) {
      if (owner !== session || runToken !== activeRunToken) return null
      if (e?.code === 'ERR_CANCELED' || e?.name === 'CanceledError' || e?.name === 'AbortError') {
        return null
      }
      const code = e?.response?.data?.detail?.code
      const serverMsg = e?.response?.data?.detail?.message
      const isTimeout = e?.code === 'ECONNABORTED' || code === 'KERNEL_TIMEOUT' || /timeout/i.test(e?.message || '')
      const elapsedSeconds = Math.max(0, Math.floor((Date.now() - startedAt) / 1000))
      if (isTimeout) {
        void previewInterrupt()
        const msg = serverMsg || `运行已等待 ${elapsedSeconds} 秒并超时，已请求中断内核，可点击重试或重置内核`
        runState.value = {
          cellId,
          stage: 'timeout',
          startedAt,
          elapsedSeconds,
          error: msg,
          timedOut: true,
          cancelled: false,
          canRetry: true,
        }
        app.showToast('运行超时，可重试或重置内核', 'warning')
        return null
      }
      let msg = serverMsg || '预览执行失败'
      if (code === 'REVISION_CONFLICT') {
        conflict.value = true
        msg = serverMsg || '草稿已在其他窗口更新，请刷新核对后再运行'
        conflictMessage.value = msg
      } else if (code === 'KERNEL_INIT_FAILED') {
        msg = '隐藏 Cell 初始化失败，Kernel 已销毁'
      } else if (code === 'KERNEL_STATE_LOST') {
        msg = serverMsg || '预览内核状态已丢失，请重试'
      }
      runState.value = {
        cellId,
        stage: 'error',
        startedAt,
        elapsedSeconds,
        error: msg,
        timedOut: false,
        cancelled: false,
        canRetry: !conflict.value,
      }
      app.showToast(msg, 'error')
      return null
    } finally {
      if (owner === session && runToken === activeRunToken) {
        _stopRunTimers()
        runAbortController = null
        runningCellId.value = null
      }
    }
  }

  async function cancelPreviewRun() {
    const cellId = runningCellId.value || runState.value.cellId
    const stage = runState.value.stage
    if (!cellId || !['saving', 'starting', 'running'].includes(stage)) return
    const elapsedSeconds = runState.value.startedAt
      ? Math.max(0, Math.floor((Date.now() - runState.value.startedAt) / 1000))
      : runState.value.elapsedSeconds
    activeRunToken += 1
    _stopRunTimers()
    if (runAbortController) {
      try { runAbortController.abort() } catch { /* ignore */ }
      runAbortController = null
    }
    runningCellId.value = null
    if (stage === 'starting' || stage === 'running') {
      void previewInterrupt()
    }
    runState.value = {
      cellId,
      stage: 'cancelled',
      startedAt: null,
      elapsedSeconds,
      error: stage === 'saving' ? '已取消本次运行（草稿修改仍会继续保存）' : '已取消本次运行，可随时重新运行',
      timedOut: false,
      cancelled: true,
      canRetry: true,
    }
    app.showToast('已取消本次运行', 'info')
  }

  async function retryPreviewRun(cellId = null) {
    const target = cellId || runState.value.cellId
    if (!target) return null
    return previewRun(target)
  }

  async function resetAndRetryPreviewRun(cellId = null) {
    const target = cellId || runState.value.cellId
    await previewReset()
    if (!target) return null
    return previewRun(target)
  }

  function clearRunNotice() {
    if (runningCellId.value !== null) return
    runState.value = {
      cellId: null,
      stage: 'idle',
      startedAt: null,
      elapsedSeconds: 0,
      error: null,
      timedOut: false,
      cancelled: false,
      canRetry: false,
    }
  }

  async function previewInterrupt() {
    if (!templateId.value) return
    try { await studioAPI.previewInterrupt(templateId.value) }
    catch { /* ignore */ }
  }

  async function previewReset() {
    if (!templateId.value) return
    try {
      const owner = session
      await studioAPI.previewReset(templateId.value)
      if (owner !== session) return
      cells.value.forEach(c => { c._previewOutputs = null })
    } catch { /* ignore */ }
  }

  function acceptRevision(data) {
    if (data.draft_revision != null) {
      draftRevision.value = data.draft_revision
      draftRevisionSaved.value = data.draft_revision
    }
  }

  function _updateFromRead(data) {
    acceptRevision(data)
    if (data.draft_cells) {
      const prevOutputs = new Map(cells.value.map(c => [c.id, c._previewOutputs]))
      cells.value = data.draft_cells.map(c => {
        const next = { ...c }
        const existingOutput = prevOutputs.get(c.id)
        if (existingOutput !== undefined) next._previewOutputs = existingOutput
        return next
      }).sort((a, b) => a.order - b.order)
    }
    if (data.current_version_id != null) currentVersionId.value = data.current_version_id
    status.value = data.status || 'draft'
    name.value = data.name
    description.value = data.description || ''
    if ('draft_environment_version_id' in data) {
      environmentVersionId.value = data.draft_environment_version_id ?? null
      importPolicyMode.value = data.draft_import_policy_mode || 'unrestricted'
      allowedImports.value = [...(data.draft_allowed_imports || [])]
    }
    if (data.draft_cell_timeout_seconds != null) cellTimeoutSeconds.value = data.draft_cell_timeout_seconds
    if (data.draft_kernel_idle_seconds != null) kernelIdleSeconds.value = data.draft_kernel_idle_seconds
  }

  // ── 环境设置（Phase 4）：修改后纳入 dirty，随草稿保存 ──────
  function setEnvironment(envId, mode = null, allowed = null) {
    environmentVersionId.value = envId ?? null
    if (mode !== null) importPolicyMode.value = mode
    if (allowed !== null) allowedImports.value = [...allowed]
    dirty.value = true
    saved.value = false
  }

  // ── 运行配置（Q1）：修改后纳入 dirty，随草稿保存并在发布时冻结 ──
  function setKernelConfig({ cellTimeoutSeconds: timeout, kernelIdleSeconds: idle } = {}) {
    if (timeout != null) cellTimeoutSeconds.value = Number(timeout)
    if (idle != null) kernelIdleSeconds.value = Number(idle)
    dirty.value = true
    saved.value = false
  }

  function setImportPolicy(mode, allowed = []) {
    importPolicyMode.value = mode
    allowedImports.value = [...allowed]
    dirty.value = true
    saved.value = false
  }

  function destroy() {
    invalidateSession()
    cells.value.forEach(c => { c._previewOutputs = null })
  }

  return {
    templateId, name, description, status, draftRevision, draftRevisionSaved,
    cells, sortedCells, currentVersionId, lessonId, moduleId, ownerId,
    boundLessonCount, missingPackages,
    environmentVersionId, importPolicyMode, allowedImports,
    cellTimeoutSeconds, kernelIdleSeconds,
    dirty, saving, saveQueued, saved, conflict, conflictMessage, error, studentPreview,
    executingCellId, runningCellId, runState,
    open, create, importNew, importExisting, updateMetadata, bind,
    addCell, duplicateCell, deleteCell, moveCell, moveCellTo,
    updateCellSource, convertReportCell, setCellEditable, setCellHidden,
    setEnvironment, setImportPolicy, setKernelConfig,
    saveDraft, publish, exportDraft, exportVersion,
    previewRun, cancelPreviewRun, retryPreviewRun, resetAndRetryPreviewRun, clearRunNotice,
    previewInterrupt, previewReset,
    destroy,
  }
})
