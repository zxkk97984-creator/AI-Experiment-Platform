<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getActivePinia } from 'pinia'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from 'vue-router'
import { formatDateTime } from '../../utils/format.js'
import MarkdownCell from './MarkdownCell.vue'
import ReportCell from './ReportCell.vue'
import LabStudentPanel from '../labs/LabStudentPanel.vue'
import CodeCell from './CodeCell.vue'
import StageProgressionPanel from './StageProgressionPanel.vue'
import WsDrawer from '../workspace/WsDrawer.vue'
import AppIcon from '../ui/AppIcon.vue'
import { useAuthStore } from '../../stores/auth.js'
import { useAppStore } from '../../stores/app.js'
import { useExperimentStore } from '../../stores/experiment.js'
import { useProgressionStore } from '../../stores/progression.js'
import { registerDraftSource } from '../../composables/useLeaveGuard.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'
import { stageStateLabel, stageStateTone } from '../labs/labProgressionHelpers.js'

const props = defineProps({
  mode: { type: String, required: true },
  entryId: { type: [String, Number], required: true },
  courseId: { type: [String, Number], default: null },
  contextLabel: { type: String, default: '' },
})

const router = useRouter()
const store = useExperimentStore()
const progression = useProgressionStore()
const activePinia = getActivePinia()
const auth = activePinia ? useAuthStore(activePinia) : null
const app = activePinia ? useAppStore(activePinia) : null

const loading = ref(true)
const loadError = ref(null)
const showMenu = ref(false)
const menuRef = ref(null)
const labEnabled = ref(false)
const labPanel = ref(null)
const stagePanel = ref(null)
const selectedStageId = ref('')
const mobileTab = ref('content')
const stageDrawerOpen = ref(false)
const copiedCellId = ref('')
const visualViewportOffset = ref(0)
let savedScrollY = 0
let drawerJumped = false

const navigation = createLatestRequestGuard()
let pendingNavigation = null
const notebookRequest = createLatestRequestGuard()
let unregisterDraft = null

// 绝不向学生展示隐藏格或参考解答格
const visibleCells = computed(() => (store.cells || []).filter(
  (cell) => !cell.source_hidden && !cell.hidden && !cell.is_reference && cell.role !== 'reference',
))

const HOST_PATH_RE = /(?:File\s+"(?:[A-Za-z]:\\|\/)[^"]*"|(?:\/(?:app|opt|var|tmp|home|usr|srv|etc|root|Users|workspace|sandbox)\/[^\s:'",)]+)|[A-Za-z]:\\[^\s:'",)]+|__(?:DAI|JUDGE|RESULT|HIDDEN)[A-Z0-9_]*__)/

function stripHostPaths(text) {
  if (typeof text !== 'string') return text
  return text
    .replace(/File\s+"(?:[A-Za-z]:\\|\/)[^"]*"/g, 'File "<cell>"')
    .replace(/(?:\/(?:app|opt|var|tmp|home|usr|srv|etc|root|Users|workspace|sandbox)\/[^\s:'",)]+)/g, '<path>')
    .replace(/[A-Za-z]:\\[^\s:'",)]+/g, '<path>')
    .replace(/__(?:DAI|JUDGE|RESULT|HIDDEN)[A-Z0-9_]*__/gi, '')
}

function sanitizedCell(cell) {
  const list = cell?.outputs?.outputs
  if (cell?.type !== 'code' || !Array.isArray(list) || !list.length) return cell
  let changed = false
  const cleaned = list.map((output) => {
    const type = output?.msg_type || output?.output_type
    if (type !== 'error' && output?.name !== 'stderr' && output?.content?.name !== 'stderr') return output
    const rawText = output.text ?? output.content?.text ?? ''
    const rawEvalue = output.content?.evalue ?? ''
    const rawTb = Array.isArray(output.content?.traceback) ? output.content.traceback : null
    const needsClean = (typeof rawText === 'string' && HOST_PATH_RE.test(rawText))
      || (typeof rawEvalue === 'string' && HOST_PATH_RE.test(rawEvalue))
      || Boolean(rawTb && rawTb.some((line) => typeof line === 'string' && HOST_PATH_RE.test(line)))
    if (!needsClean) return output
    changed = true
    const next = { ...output }
    if (typeof next.text === 'string') next.text = stripHostPaths(next.text)
    if (next.content && typeof next.content === 'object') {
      next.content = { ...next.content }
      if (typeof next.content.text === 'string') next.content.text = stripHostPaths(next.content.text)
      if (typeof next.content.evalue === 'string') next.content.evalue = stripHostPaths(next.content.evalue)
      if (Array.isArray(next.content.traceback)) next.content.traceback = next.content.traceback.map(stripHostPaths)
    }
    return next
  })
  return changed ? { ...cell, outputs: { ...cell.outputs, outputs: cleaned } } : cell
}

function cellErrorSummary(cell) {
  const list = cell?.outputs?.outputs
  if (!Array.isArray(list)) return null
  const err = list.find((item) => (item?.msg_type || item?.output_type) === 'error')
  if (!err) return null
  const ename = err.content?.ename || err.ename || ''
  const evalue = stripHostPaths(err.content?.evalue || err.evalue || err.content?.text || err.text || '')
  const tb = Array.isArray(err.content?.traceback) ? err.content.traceback.join('\n') : ''
  const lineMatch = tb.match(/line\s+(\d+)/i)
  const line = lineMatch ? Number(lineMatch[1]) : null
  if (!ename && !evalue) return null
  return { ename, evalue: String(evalue).split('\n')[0].trim(), line }
}

const statusClass = computed(() => {
  if (store.saving) return 'saving'
  if (store.conflict) return 'conflict'
  if (store.dirty) return 'dirty'
  if (store.saved) return 'saved'
  return ''
})

const statusText = computed(() => {
  if (store.conflict) return '冲突：请刷新页面'
  if (store.saving) return '保存中…'
  if (store.error) return store.error.message
  if (store.dirty) return '未保存'
  return '已保存'
})

const kernelStatusLabel = computed(() => {
  if (staged.value && progression.recoveryRequired) return '需要恢复内核'
  if (staged.value && progression.kernelUnavailable) return '内核暂不可用'
  if (store.kernelStateLost) return '内核状态已丢失'
  if (store.executionPollingPaused) return '任务运行中（已暂停刷新）'
  if (store.executingCellId || (staged.value && progression.hasActiveTask)) return '运行中…'
  return '内核就绪'
})

const kernelStatusTone = computed(() => {
  if (store.kernelStateLost || (staged.value && (progression.recoveryRequired || progression.kernelUnavailable))) return 'is-danger'
  if (store.executionPollingPaused) return 'is-warning'
  if (store.executingCellId || (staged.value && progression.hasActiveTask)) return 'is-info'
  return 'is-primary'
})

const backLabel = computed(() => (props.mode === 'lesson' ? '课程章节' : '实验目录'))

const errorWindowText = computed(() => {
  const fields = loadError.value?.fields
  if (!fields) return ''
  const open = fields.opens_at
  const close = fields.deadline
  if (open && close) return `开放时间：${formatDateTime(open)} 至 ${formatDateTime(close)}`
  if (open) return `开放开始时间：${formatDateTime(open)}`
  if (close) return `开放截止时间：${formatDateTime(close)}`
  return ''
})

const errorView = computed(() => {
  const code = loadError.value?.code
  const windowStatus = loadError.value?.fields?.window_status
  const backTargetLabel = props.mode === 'module' ? '返回实验目录' : '返回课程'
  if (code === 'EXPERIMENT_NOT_RELEASED') {
    return {
      icon: 'lock',
      title: '实验尚未发布',
      hint: '请联系授课教师将本实验发布到本班后再进入。',
      back: backTargetLabel,
      showRetry: false,
    }
  }
  if (code === 'EXPERIMENT_OUTSIDE_WINDOW') {
    if (windowStatus === 'not_open') {
      return {
        icon: 'clock',
        title: '实验尚未开放',
        hint: '当前尚未到达开放时间，请在开放窗口内进入实验。',
        back: backTargetLabel,
        showRetry: true,
        retryLabel: '刷新状态',
      }
    }
    if (windowStatus === 'ended') {
      return {
        icon: 'clock',
        title: '实验已截止（不在开放时间）',
        hint: '该实验已过开放截止时间，当前无法继续作答。如需补交请联系授课教师。',
        back: backTargetLabel,
        showRetry: false,
      }
    }
    return {
      icon: 'clock',
      title: '不在开放时间',
      hint: '请在教师设置的开放时间内完成实验。',
      back: backTargetLabel,
      showRetry: false,
    }
  }
  if (code === 'NOT_FOUND' || code === 'LESSON_NOT_FOUND') {
    return {
      icon: 'book',
      title: '资源不存在',
      hint: '该内容可能已被删除或下架。',
      back: '返回上一页',
      showRetry: false,
    }
  }
  if (code === 'FORBIDDEN' || code === 'LESSON_NOT_AVAILABLE' || code === 'COURSE_NOT_AVAILABLE') {
    return {
      icon: 'lock',
      title: '无权访问',
      hint: '请联系授课教师确认选课与发布状态。',
      back: backTargetLabel,
      showRetry: false,
    }
  }
  return {
    icon: 'warning',
    title: '加载失败',
    hint: loadError.value?.requestId
      ? '请点击重试；如问题持续存在，请将下方请求编号反馈给教师或管理员。'
      : '请稍后点击重试，或返回查看其他内容。',
    back: backTargetLabel,
    showRetry: true,
    retryLabel: '重新加载',
  }
})

function retryLoad() {
  void loadNotebook(props.mode, props.entryId, props.courseId, router.currentRoute?.value?.query)
}

// 分关模式：未启用时所有判断恒为 false，原整份 Notebook 行为不变。
const staged = computed(() => progression.enabled)
const activeStage = computed(() => {
  if (!staged.value) return null
  return progression.stageById?.(selectedStageId.value) || progression.currentStage || progression.stages[0] || null
})
const activeStageIndex = computed(() => {
  if (!activeStage.value) return -1
  return progression.stages.findIndex((s) => s.id === activeStage.value.id)
})

// 自动轮询截止但服务端执行仍在进行：整份作答保持只读（规格 §5.6 / D15）。
const executionPaused = computed(() => Boolean(store.executionPollingPaused))
function cellLocked(cell) {
  return store.recordReadOnly || executionPaused.value || (staged.value && (progression.notebookReadonly || progression.isCellLocked(cell.id)))
}
function cellExecuteBlocked(cell) {
  return store.recordReadOnly || (staged.value && progression.executeBlocked(cell.id))
}
const submitBlocked = computed(() => {
  if (store.recordReadOnly || store.submitting) return true
  if (staged.value) return !progression.canSubmit || progression.busy
  return Boolean(store.labEnabled && !labPanel.value?.canSubmit)
})

function cellHeading(cell, index) {
  const num = String(index + 1).padStart(2, '0')
  if (cell.type === 'markdown' && cell.student_editable) return `${num} 实验报告`
  if (cell.type === 'code') {
    const firstComment = String(cell.source || '').split('\n').find((line) => line.trim().startsWith('#'))
    if (firstComment) return `${num} ${firstComment.replace(/^#+\s*/, '').trim().slice(0, 32)}`
    return `${num} ${cell.student_editable ? '编写代码' : '只读代码'}`
  }
  return `${num} 任务说明`
}

function stageBadgeForCell(cell) {
  if (!staged.value) return null
  const stage = progression.cellStage?.(cell.id)
  if (!stage) return null
  const idx = progression.stages.findIndex((s) => s.id === stage.id)
  return idx >= 0 ? `第 ${idx + 1} 关` : null
}

function runAllCells() {
  if (store.recordReadOnly) return
  if (staged.value) progression.runAll()
  else store.executeAllCells()
}
function cancelRun() {
  if (store.recordReadOnly) return
  if (staged.value) progression.cancelActive()
  else store.cancelExecution()
}
async function submit() {
  if (store.recordReadOnly) return
  if (staged.value) await stagePanel.value?.submitStages()
  else if (labEnabled.value || store.labEnabled) await labPanel.value?.submit()
  else await store.submitExperiment()
}

async function copyCellCode(cell) {
  if (typeof cell?.source !== 'string') return
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(cell.source)
    } else {
      const area = document.createElement('textarea')
      area.value = cell.source
      document.body.appendChild(area)
      area.select()
      document.execCommand?.('copy')
      area.remove()
    }
    copiedCellId.value = cell.id
    app?.showToast?.('代码已复制', 'success')
    window.setTimeout(() => { if (copiedCellId.value === cell.id) copiedCellId.value = '' }, 1800)
  } catch {
    app?.showToast?.('复制失败，请手动选择复制', 'warning')
  }
}

async function loadNotebook(mode, entryId, courseId, query) {
  const token = notebookRequest.begin()
  const offering = positiveRouteId(query?.offering_id)
  const offeringArgs = offering ? [Number(offering)] : []
  loading.value = true
  loadError.value = null
  showMenu.value = false
  stageDrawerOpen.value = false
  selectedStageId.value = ''
  mobileTab.value = 'content'
  labEnabled.value = false
  try {
    if (mode === 'lesson') {
      await store.openLesson(entryId, courseId, ...offeringArgs)
    } else {
      await store.openModule(entryId, ...offeringArgs)
    }
    if (!notebookRequest.isLatest(token)) return
    await store.loadSubmissions()
    if (!notebookRequest.isLatest(token)) return
    if (store.labEnabled || store.progressionEnabled) {
      try { await progression.open(store.recordId) } catch { /* 未启用分关时忽略 */ }
    }
  } catch {
    if (notebookRequest.isLatest(token)) loadError.value = store.error || { code: 'LOAD_FAILED', message: '加载笔记本失败' }
  } finally {
    if (notebookRequest.isLatest(token)) loading.value = false
  }
}

function updateVisualViewport() {
  if (typeof window === 'undefined' || !window.visualViewport) {
    visualViewportOffset.value = 0
    return
  }
  const vv = window.visualViewport
  visualViewportOffset.value = Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop))
}

function onDocumentPointerDown(event) {
  if (showMenu.value && menuRef.value && !menuRef.value.contains(event.target)) {
    showMenu.value = false
  }
}

function onWindowKeydown(event) {
  if (event.key === 'Escape' && showMenu.value) {
    showMenu.value = false
  }
}

onMounted(() => {
  loadNotebook(props.mode, props.entryId, props.courseId, router.currentRoute?.value?.query)
  unregisterDraft = registerDraftSource('notebook-player', {
    get label() { return store.entryName || '实验 Notebook' },
    handlesRouteGuard: true,
    isDirty: () => Boolean(store.dirty || store.saving),
    save: async () => {
      const ok = await store.flushSave()
      if (!ok || store.conflict) {
        throw new Error(store.error?.message || '保存失败，请先解决冲突或重试')
      }
    },
  })
  if (typeof document !== 'undefined') {
    document.addEventListener('pointerdown', onDocumentPointerDown, true)
  }
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', onWindowKeydown)
    window.visualViewport?.addEventListener?.('resize', updateVisualViewport)
    window.visualViewport?.addEventListener?.('scroll', updateVisualViewport)
    updateVisualViewport()
  }
})

// ── 路由保护 ──
async function mayNavigate() {
  const token = navigation.begin()
  const check = pendingNavigation ??= store.canNavigate()
  try {
    return (await check) && navigation.isLatest(token)
  } finally {
    if (pendingNavigation === check) pendingNavigation = null
  }
}

onBeforeRouteLeave(mayNavigate)

// 同一路由切换 lesson/module/offering 时原地重新 load（保留 preserveRouteView 语义且绝不串页）
onBeforeRouteUpdate(async (to, from) => {
  if (to.params.id === from.params?.id && to.params.lid === from.params?.lid
      && positiveRouteId(to.query?.offering_id) === positiveRouteId(from.query?.offering_id)) {
    navigation.invalidate()
    return
  }
  if (!(await mayNavigate())) return false
  progression.destroy()
  store.destroy()
  if (to.params.lid) await loadNotebook('lesson', to.params.lid, to.params.id, to.query)
  else if (to.params.id) await loadNotebook('module', to.params.id, null, to.query)
})

if (auth) {
  watch(
    () => [auth.user?.id ?? null, auth.role ?? null],
    ([nextId, nextRole], [prevId, prevRole]) => {
      if (nextId !== prevId || nextRole !== prevRole) {
        navigation.invalidate()
        notebookRequest.invalidate()
        progression.destroy()
        store.destroy()
      }
    },
  )
}

function goBack() {
  const context = store.context
  const path = context?.returnPath || '/student/courses'
  router.push(context?.type === 'lesson' && context.offeringId
    ? { path, query: { offering_id: String(context.offeringId) } }
    : path)
}

function onBeforeUnload(e) {
  if (store.dirty || store.saving) {
    e.preventDefault(); e.returnValue = ''
  }
}
if (typeof window !== 'undefined') {
  window.addEventListener('beforeunload', onBeforeUnload)
  onBeforeUnmount(() => window.removeEventListener('beforeunload', onBeforeUnload))
}

onBeforeUnmount(() => {
  unregisterDraft?.()
  unregisterDraft = null
  navigation.invalidate()
  notebookRequest.invalidate()
  progression.destroy()
  store.destroy()
  if (typeof document !== 'undefined') {
    document.removeEventListener('pointerdown', onDocumentPointerDown, true)
  }
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', onWindowKeydown)
    window.visualViewport?.removeEventListener?.('resize', updateVisualViewport)
    window.visualViewport?.removeEventListener?.('scroll', updateVisualViewport)
  }
})

async function handleRun(cellId) {
  await store.executeCell(cellId)
}

function onCellKeydown(event, cell) {
  if (event.isComposing || !event.shiftKey || event.key !== 'Enter') return
  if (cell.type !== 'code') return
  if (cellExecuteBlocked(cell) || (store.executingCellId !== null && store.executingCellId !== cell.id)) return
  event.preventDefault()
  handleRun(cell.id)
}

function reloadPage() {
  try { window.location.reload() } catch { /* jsdom/嵌入式环境忽略 */ }
}

function handleUpdateSource(cellId, source) {
  store.updateCellSource(cellId, source)
}

function scrollToCell(cellId) {
  mobileTab.value = 'content'
  nextTick(() => {
    document.getElementById(`cell-${cellId}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  })
}

function focusStage(stageId, { fromDrawer = false } = {}) {
  selectedStageId.value = stageId
  if (fromDrawer) {
    drawerJumped = true
    stageDrawerOpen.value = false
  }
  mobileTab.value = 'content'
  const stage = progression.stageById?.(stageId)
  const firstCell = stage?.cell_ids?.find((id) => visibleCells.value.some((c) => c.id === id))
  nextTick(() => {
    if (firstCell) {
      document.getElementById(`cell-${firstCell}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
    } else {
      document.querySelector(`[data-stage-id="${stageId}"]`)?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
    }
  })
}

function scrollToSection(section) {
  if (section === 'feedback') mobileTab.value = 'feedback'
  else if (section === 'stage' || section === 'lab') mobileTab.value = 'runs'
  else mobileTab.value = 'content'
  nextTick(() => {
    const idMap = {
      top: 'notebook-player-top',
      env: 'notebook-env-strip',
      cells: 'notebook-cells-list',
      stage: 'notebook-stage-rail',
      lab: 'lab-student-section',
      feedback: 'lab-feedback-section',
      submit: 'notebook-submit-bar',
    }
    const target = document.getElementById(idMap[section] || section)
      || (section === 'feedback' ? document.getElementById('lab-student-section') || document.getElementById('notebook-submit-bar') : null)
    target?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  })
}

function openStageDrawer() {
  savedScrollY = typeof window !== 'undefined' ? window.scrollY : 0
  drawerJumped = false
  stageDrawerOpen.value = true
}

function onStageDrawerToggle(open) {
  stageDrawerOpen.value = open
  if (!open && !drawerJumped && typeof window !== 'undefined') {
    const targetY = savedScrollY
    nextTick(() => window.scrollTo?.(0, targetY))
  }
  if (!open) drawerJumped = false
}

defineExpose({ scrollToCell, focusStage, scrollToSection, selectedStageId })
</script>

<template>
  <div v-if="loading" class="player-loading" role="status" aria-label="正在加载实验内容">
    <div v-for="i in 4" :key="i" class="skeleton-bar" :style="{ width: `${55 + i * 10}%` }"></div>
  </div>

  <div v-else-if="loadError" class="ws-empty player-error" role="alert">
    <div class="error-icon"><AppIcon :name="errorView.icon" :size="36" aria-hidden="true" /></div>
    <h2 class="error-title">{{ errorView.title }}</h2>
    <p class="error-msg">{{ loadError.message }}</p>
    <p v-if="errorWindowText" class="error-window ws-mono">{{ errorWindowText }}</p>
    <p class="error-hint">{{ errorView.hint }}</p>
    <p v-if="loadError.requestId" class="error-request-id ws-mono">请求编号：{{ loadError.requestId }}</p>
    <div class="error-actions">
      <button v-if="errorView.showRetry" type="button" class="ws-btn ws-btn-primary player-error-retry" @click="retryLoad">
        {{ errorView.retryLabel || '重试' }}
      </button>
      <button type="button" class="ws-btn player-error-back" @click="goBack">
        <AppIcon name="back" :size="14" aria-hidden="true" />
        {{ errorView.back }}
      </button>
    </div>
  </div>

  <!-- 明确启用了分关的记录不能因临时断线退回普通编辑器。 -->
  <div v-else-if="store.progressionEnabled && !progression.data" class="ws-empty player-error" role="alert">
    <h2 class="error-title">暂时无法读取分关进度</h2>
    <p class="error-hint">需要先确认哪些关卡已解锁，才能继续编辑和运行。</p>
    <div class="error-actions">
      <button
        type="button"
        class="ws-btn ws-btn-primary retry-progression"
        :disabled="progression.loading"
        @click="progression.refresh()"
      >{{ progression.loading ? '正在加载…' : '重新加载分关进度' }}</button>
      <button type="button" class="ws-btn player-error-back" @click="goBack">
        <AppIcon name="back" :size="14" aria-hidden="true" />返回课程
      </button>
    </div>
  </div>

  <div
    v-else
    id="notebook-player-top"
    class="notebook-player"
    :style="{ '--vv-bottom-offset': `${visualViewportOffset}px` }"
  >
    <!-- ── Header (S19 / S20 / S21) ───────────────────────────────── -->
    <header class="ws-page-head player-header">
      <div class="header-copy">
        <h1 class="ws-page-title player-title">{{ store.entryName || 'Notebook' }}</h1>
        <p class="ws-page-sub header-sub">
          <button type="button" class="ws-link btn-back" title="返回" @click="goBack">
            <AppIcon name="back" :size="14" aria-hidden="true" />
            <span>{{ backLabel }}</span>
          </button>
          <template v-if="contextLabel">
            <span class="sub-sep" aria-hidden="true">/</span>
            <span>{{ contextLabel }}</span>
          </template>
          <template v-else-if="staged && activeStage">
            <span class="sub-sep" aria-hidden="true">/</span>
            <span>第 {{ activeStageIndex + 1 }} 关 · {{ activeStage.title || activeStage.id }}</span>
          </template>
          <template v-if="store.opensAt && store.deadline">
            <span class="sub-sep" aria-hidden="true">·</span>
            <span class="ws-mono">
              开放 {{ formatDateTime(store.opensAt) }} – 截止 {{ formatDateTime(store.deadline) }}（{{ store.deadlineSource === 'offering' ? '本班设置' : '共享实验设置' }}）
            </span>
          </template>
          <template v-else-if="store.deadline">
            <span class="sub-sep" aria-hidden="true">·</span>
            <span class="ws-mono">
              提交截止 {{ formatDateTime(store.deadline) }}（{{ store.deadlineSource === 'offering' ? '本班设置' : '共享实验设置' }}）
            </span>
          </template>
          <template v-else-if="store.opensAt">
            <span class="sub-sep" aria-hidden="true">·</span>
            <span class="ws-mono">开放时间 {{ formatDateTime(store.opensAt) }}</span>
          </template>
        </p>
      </div>

      <div class="ws-page-actions player-actions">
        <span class="save-status" :class="statusClass">
          <span class="status-dot" aria-hidden="true"></span>
          {{ statusText }}
        </span>

        <button
          v-if="staged"
          type="button"
          class="ws-btn desktop-only-btn"
          :disabled="store.recordReadOnly || !store.dirty || store.saving || store.conflict"
          @click="store.flushSave()"
        >
          保存草稿
        </button>
        <button
          v-else-if="mode === 'lesson'"
          type="button"
          class="ws-btn desktop-only-btn"
          :disabled="store.recordReadOnly || store.executingCellId !== null"
          @click="runAllCells"
        >
          运行全部
        </button>
        <button
          v-else
          type="button"
          class="ws-btn desktop-only-btn"
          :disabled="store.recordReadOnly || !store.dirty || store.saving || store.conflict"
          @click="store.flushSave()"
        >
          保存草稿
        </button>

        <button
          v-if="staged"
          type="button"
          class="ws-btn ws-btn-primary desktop-only-btn"
          :disabled="store.recordReadOnly || !progression.currentStage || !progression.canRunStage(progression.currentStage) || progression.busy || executionPaused"
          @click="progression.currentStage && progression.runStage(progression.currentStage.id)"
        >
          检查本关
        </button>
        <button
          v-else
          type="button"
          class="ws-btn ws-btn-primary desktop-only-btn"
          :disabled="submitBlocked"
          @click="submit"
        >
          {{ store.submitting ? '提交中…' : '提交实验' }}
        </button>

        <!-- 次级操作菜单（保持内联与既有选择符兼容，重启 Kernel 仅在展开后展示） -->
        <div ref="menuRef" class="menu-container">
          <button
            type="button"
            class="ws-btn ws-btn-text menu-trigger"
            :aria-expanded="showMenu"
            aria-haspopup="menu"
            aria-label="更多操作"
            title="更多操作"
            @click="showMenu = !showMenu"
          >
            <span>更多</span>
            <AppIcon name="chevron-down" :size="15" aria-hidden="true" />
          </button>
          <div v-if="showMenu" class="ws-menu menu-dropdown" role="menu" aria-label="更多操作">
            <button
              type="button"
              class="ws-menu-item menu-item"
              role="menuitem"
              :disabled="store.recordReadOnly || (staged ? (progression.busy || !progression.canExecute) : store.executingCellId !== null)"
              @click="runAllCells(); showMenu = false"
            >
              全部运行
            </button>
            <button
              type="button"
              class="ws-menu-item menu-item"
              role="menuitem"
              :disabled="store.recordReadOnly || (staged ? !progression.canCancelActive() : !store.executingCellId)"
              @click="cancelRun(); showMenu = false"
            >
              中断运行
            </button>
            <button
              type="button"
              class="ws-menu-item menu-item"
              role="menuitem"
              :disabled="store.recordReadOnly"
              @click="store.restartKernel(); showMenu = false"
            >
              重启 Kernel
            </button>
            <button
              type="button"
              class="ws-menu-item menu-item"
              role="menuitem"
              :disabled="store.recordReadOnly || !store.dirty"
              @click="store.flushSave(); showMenu = false"
            >
              强制保存
            </button>
            <div class="ws-menu-sep" role="separator"></div>
            <button
              type="button"
              class="ws-menu-item menu-item menu-submit"
              role="menuitem"
              :disabled="submitBlocked"
              @click="submit(); showMenu = false"
            >
              {{ store.submitting ? '提交中…' : '提交实验' }}
            </button>
          </div>
        </div>
      </div>
    </header>

    <!-- ── Inline Kernel & Environment Control Strip (S19 / S20) ──── -->
    <div id="notebook-env-strip" class="control-strip">
      <div v-if="store.environmentSummary" class="player-env">
        <span class="env-name">{{ store.environmentSummary.display_name }} {{ store.environmentSummary.version_label }}</span>
        <span v-if="store.environmentSummary.imports?.length" class="env-imports">
          可用库：{{ store.environmentSummary.imports.join(' · ') }}
        </span>
        <span
          v-if="store.environmentSummary.import_policy_mode === 'restricted' && store.environmentSummary.allowed_imports?.length"
          class="env-imports"
        >
          允许导入：{{ store.environmentSummary.allowed_imports.join(' · ') }}
        </span>
      </div>
      <span class="kernel-status" :class="kernelStatusTone">{{ kernelStatusLabel }}</span>
      <button
        v-if="!staged && mode === 'module'"
        type="button"
        class="strip-action"
        :disabled="store.recordReadOnly || store.executingCellId !== null"
        @click="runAllCells"
      >
        运行全部
      </button>
      <button
        v-if="!store.recordReadOnly && (staged ? progression.canCancelActive() : Boolean(store.executingCellId))"
        type="button"
        class="strip-action is-warning"
        @click="cancelRun"
      >
        中断运行
      </button>
      <span class="strip-hint">运行代码格不会自动提交实验</span>
    </div>

    <!-- ── S59 Mobile 3-Tab Switcher (<=768px) ────────────────────── -->
    <div class="ws-tabs mobile-tabs" role="tablist" aria-label="实验视图切换">
      <button
        type="button"
        role="tab"
        class="ws-tab"
        :class="{ 'is-active': mobileTab === 'content' }"
        :aria-selected="mobileTab === 'content'"
        @click="mobileTab = 'content'"
      >实验内容</button>
      <button
        type="button"
        role="tab"
        class="ws-tab"
        :class="{ 'is-active': mobileTab === 'runs' }"
        :aria-selected="mobileTab === 'runs'"
        @click="mobileTab = 'runs'"
      >{{ staged ? '关卡进度' : '运行记录' }}</button>
      <button
        type="button"
        role="tab"
        class="ws-tab"
        :class="{ 'is-active': mobileTab === 'feedback' }"
        :aria-selected="mobileTab === 'feedback'"
        @click="mobileTab = 'feedback'"
      >反馈</button>
    </div>

    <!-- S59 Mobile Stage Picker Trigger -->
    <div v-if="staged && activeStage" class="mobile-stage-bar">
      <span class="mobile-stage-title">{{ activeStage.title || activeStage.id }}</span>
      <button type="button" class="ws-link" @click="openStageDrawer">
        关卡 <AppIcon name="chevron-down" :size="14" aria-hidden="true" />
      </button>
    </div>

    <!-- ── Global Status & Conflict Banners ───────────────────────── -->
    <div v-if="store.recordReadOnly" class="ws-alert is-warning player-readonly-banner" role="status">
      当前实验已过开放时间或所属教学班已归档，现处于只读查看模式，无法保存或重新提交。
    </div>
    <div v-if="store.conflict" class="ws-alert is-danger player-conflict" role="alert">
      <span>{{ store.error?.message || '作答已在其他页面更新，请刷新页面后重试' }}</span>
      <button class="ws-btn ws-btn-sm ws-btn-ghost" type="button" @click="reloadPage">刷新页面</button>
    </div>

    <div v-if="!staged && store.kernelStateLost" class="ws-alert is-danger player-exec-alert error" role="alert">
      内核状态已丢失，请从头重新运行全部单元格
    </div>
    <div v-else-if="!staged && store.executionPollingPaused" class="ws-alert is-warning player-exec-alert warning" role="status">
      <span>单元格任务仍在运行，已暂停自动刷新；可点击“继续等待”或刷新页面接续。</span>
      <button class="ws-btn ws-btn-sm ws-btn-ghost paused-resume" type="button" @click="store.resumeExecutionPolling()">继续等待执行结果</button>
    </div>
    <div v-else-if="!staged && store.executingCellId" class="ws-alert is-info player-exec-alert running" role="status">
      正在运行单元格…可随时中断；中断不撤销代码已经产生的修改
    </div>

    <!-- 提交状态栏 -->
    <div
      v-if="store.submitAttemptCount > 0 || store.submitting"
      id="notebook-submit-bar"
      class="ws-alert submit-bar"
      :class="{ 'is-info': store.submitting }"
      role="status"
    >
      <span v-if="store.submitting" class="submit-status submitting">正在提交…</span>
      <span v-else class="submit-status submitted">
        最近提交：第 {{ store.submitAttemptCount }} 次
        <span v-if="store.lastSubmitTime">（{{ formatDateTime(store.lastSubmitTime, { seconds: true }) }}）</span>
      </span>
      <span v-if="store.submissionTotal > 1" class="submit-history-hint">
        · 共 {{ store.submissionTotal }} 次提交记录
      </span>
    </div>

    <!-- ── Main Workspace (S21 2-col when staged, single-col otherwise) -->
    <div class="notebook-workspace" :class="{ 'is-staged': staged }">
      <div id="notebook-cells-list" class="cells-column">
        <div class="cells-inner" :class="{ 'is-mobile-hidden': mobileTab !== 'content' }">
          <p v-if="store.entryDescription" class="player-desc">{{ store.entryDescription }}</p>

          <div v-if="visibleCells.length === 0" class="ws-empty player-empty">
            <strong>暂无内容</strong>
            <p>该实验暂未配置可展示的单元格。</p>
          </div>

          <div
            v-for="(cell, index) in visibleCells"
            :id="`cell-${cell.id}`"
            :key="cell.id"
            class="cell-wrapper"
            @keydown="onCellKeydown($event, cell)"
          >
            <div v-if="cell.type === 'code' || (cell.type === 'markdown' && cell.student_editable)" class="cell-meta-row">
              <span class="cell-meta-title">{{ cellHeading(cell, index) }}</span>
              <span v-if="stageBadgeForCell(cell)" class="ws-badge cell-stage-tag">{{ stageBadgeForCell(cell) }}</span>
              <span v-if="cell.type === 'code' && !cell.student_editable" class="cell-meta-flag">只读</span>
              <button
                v-if="cell.type === 'code'"
                type="button"
                class="ws-link cell-copy-btn"
                @click="copyCellCode(cell)"
              >
                <AppIcon name="copy" :size="13" aria-hidden="true" />
                {{ copiedCellId === cell.id ? '已复制' : '复制代码' }}
              </button>
            </div>

            <ReportCell
              v-if="cell.type === 'markdown' && cell.student_editable"
              :cell="cell"
              :readonly="cellLocked(cell)"
              @update:source="handleUpdateSource"
            />
            <MarkdownCell
              v-else-if="cell.type === 'markdown'"
              :cell="cell"
              class="markdown-wrap"
            />
            <template v-else-if="cell.type === 'code'">
              <CodeCell
                :cell="sanitizedCell(cell)"
                :execution-count="cell.outputs?.execution_count ?? null"
                :disabled="cellExecuteBlocked(cell) || (store.executingCellId !== null && store.executingCellId !== cell.id)"
                :readonly="!cell.student_editable || cellLocked(cell)"
                :is-executing="store.executingCellId === cell.id || cell.isRunning === true"
                :check-result="(store.cellCheckResults || {})[cell.id]"
                :notice="(store.executionNotices || {})[cell.id]"
                @execute="handleRun"
                @update:source="handleUpdateSource"
              />
              <div v-if="cellErrorSummary(cell)" class="ws-alert is-danger cell-error-callout" role="alert">
                <strong class="ws-mono">
                  <template v-if="cellErrorSummary(cell).line != null">第 {{ cellErrorSummary(cell).line }} 行 </template>
                  {{ cellErrorSummary(cell).ename || '运行错误' }}
                </strong>
                <span v-if="cellErrorSummary(cell).evalue">{{ cellErrorSummary(cell).evalue }}</span>
              </div>
            </template>
          </div>
        </div>

        <!-- Lab 训练与评测 / 反馈面板（非分关或分关共用） -->
        <div
          v-if="store.recordId && store.labEnabled"
          class="lab-panel-host"
          :class="{ 'is-mobile-hidden': mobileTab === 'content' }"
        >
          <LabStudentPanel
            :key="store.recordId"
            ref="labPanel"
            :staged="staged"
            @enabled="labEnabled = $event"
          />
        </div>

        <div
          v-if="mobileTab === 'feedback' && !(store.recordId && store.labEnabled)"
          class="mobile-feedback-fallback"
        >
          <p v-if="store.submitAttemptCount > 0" class="ws-alert">
            最近提交：第 {{ store.submitAttemptCount }} 次
            <template v-if="store.lastSubmitTime">（{{ formatDateTime(store.lastSubmitTime, { seconds: true }) }}）</template>
          </p>
          <p v-else class="ws-help">尚未提交实验。完成运行验证后可点击“提交实验”。</p>
        </div>

        <div
          v-if="mobileTab === 'runs' && !staged && !(store.recordId && store.labEnabled)"
          class="mobile-feedback-fallback"
        >
          <p class="ws-help">当前内核状态：{{ kernelStatusLabel }}。在“实验内容”中可逐格运行代码或通过“更多”重启内核。</p>
        </div>
      </div>

      <!-- S21 右栏：分关学习面板 -->
      <aside
        v-if="staged"
        id="notebook-stage-rail"
        class="stage-rail"
        :class="{ 'is-mobile-hidden': mobileTab !== 'runs' }"
        aria-label="分关进度与过关条件"
      >
        <StageProgressionPanel
          ref="stagePanel"
          :selected-stage-id="selectedStageId"
          @submitted="labPanel?.load()"
          @select-stage="focusStage($event)"
        />
      </aside>
    </div>

    <!-- ── S59 Mobile Fixed Bottom Bar ────────────────────────────── -->
    <div class="mobile-bottom-bar" role="region" aria-label="实验快捷操作">
      <template v-if="staged">
        <button type="button" class="ws-link" @click="mobileTab = 'runs'">查看要求</button>
        <button
          v-if="progression.canSubmit"
          type="button"
          class="ws-btn ws-btn-primary"
          :disabled="submitBlocked"
          @click="submit"
        >{{ store.submitting ? '提交中…' : '提交实验' }}</button>
        <button
          v-else
          type="button"
          class="ws-btn ws-btn-primary"
          :disabled="store.recordReadOnly || !progression.currentStage || !progression.canRunStage(progression.currentStage) || progression.busy || executionPaused"
          @click="progression.currentStage && progression.runStage(progression.currentStage.id)"
        >检查本关</button>
      </template>
      <template v-else>
        <button
          type="button"
          class="ws-link"
          :disabled="store.recordReadOnly || !store.dirty || store.saving || store.conflict"
          @click="store.flushSave()"
        >{{ store.saving ? '保存中…' : store.dirty ? '保存草稿' : '已保存' }}</button>
        <button
          type="button"
          class="ws-btn ws-btn-primary"
          :disabled="submitBlocked"
          @click="submit"
        >{{ store.submitting ? '提交中…' : '提交实验' }}</button>
      </template>
    </div>

    <!-- S59 Mobile Stage Drawer (restores scroll position on close) -->
    <WsDrawer
      :model-value="stageDrawerOpen"
      title="关卡目录"
      :subtitle="`必做关 ${progression.passedRequiredCount} / ${progression.requiredStages.length} 已通过`"
      :width="360"
      @update:model-value="onStageDrawerToggle"
    >
      <ul class="ws-side-list">
        <li v-for="(stage, index) in progression.stages" :key="stage.id">
          <button
            type="button"
            class="ws-side-item"
            :class="{ 'is-active': activeStage?.id === stage.id }"
            @click="focusStage(stage.id, { fromDrawer: true })"
          >
            <span class="ws-side-item-title">
              {{ String(index + 1).padStart(2, '0') }} {{ stage.title || stage.id }}
            </span>
            <span class="ws-side-item-meta" :class="`tone-${stageStateTone(stage.state)}`">
              {{ stageStateLabel(stage.state) }}
            </span>
          </button>
        </li>
      </ul>
    </WsDrawer>
  </div>
</template>

<style scoped>
.player-loading {
  padding: 24px 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.skeleton-bar {
  height: 16px;
  border-radius: 3px;
  background: #eceee8;
}

.player-error {
  max-width: 560px;
  margin: 24px auto;
}

.error-icon {
  display: grid;
  place-items: center;
  width: 60px;
  height: 60px;
  border-radius: 50%;
  background: var(--ws-sidebar, #f7f7f3);
  color: var(--ws-muted, var(--muted));
}

.error-title {
  margin: 0;
  font-family: var(--ws-font-title, var(--font-display));
  font-size: 22px;
  color: var(--ws-ink, var(--fg));
}

.error-msg,
.error-hint {
  margin: 0;
  color: var(--ws-muted, var(--muted));
  font-size: 14px;
}

.error-window {
  margin: 4px 0 0;
  padding: 8px 14px;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-sidebar, #f7f7f3);
  color: var(--ws-ink, var(--fg));
  font-size: 13px;
}

.error-request-id {
  margin: 4px 0 0;
  color: var(--ws-faint, var(--faint));
  font-size: 12px;
}

.player-readonly-banner {
  margin-bottom: 14px;
}

.error-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 10px;
  margin-top: 8px;
}

.notebook-player {
  max-width: 1180px;
  width: 100%;
  margin: 0;
  min-width: 0;
  overflow-x: clip;
}

.player-header {
  margin-bottom: 14px;
}

.header-copy {
  min-width: 0;
}

.player-title {
  overflow-wrap: anywhere;
}

.header-sub {
  margin-top: 8px;
}

.sub-sep {
  color: var(--ws-border-strong, var(--border-strong));
}

.player-actions {
  gap: 10px;
}

.save-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--ws-primary, #136548);
  white-space: nowrap;
}

.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.save-status.dirty { color: var(--ws-warning, #9a5a16); }
.save-status.saving { color: var(--ws-muted, var(--muted)); }
.save-status.conflict { color: var(--ws-danger, #a23e33); }
.save-status.saved { color: var(--ws-primary, #136548); }

.menu-container {
  position: relative;
}

.menu-trigger {
  color: var(--ws-ink, var(--fg));
  padding-inline: 10px;
}

.menu-dropdown {
  min-width: 176px;
}

.menu-submit {
  color: var(--ws-primary, #136548);
  font-weight: 500;
}

/* ── Control Strip (S19 / S20) ──────────────────────────────────────── */
.control-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 18px;
  padding: 10px 0 12px;
  margin-bottom: 20px;
  border-top: 1px solid var(--ws-border, var(--border));
  border-bottom: 1px solid var(--ws-border, var(--border));
  font-size: 13px;
  color: var(--ws-muted, var(--muted));
}

.player-env {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
}

.env-name {
  color: var(--ws-ink, var(--fg));
  font-weight: 500;
}

.env-imports {
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 12px;
  color: var(--ws-muted, var(--muted));
}

.kernel-status {
  font-weight: 500;
}

.kernel-status.is-primary { color: var(--ws-primary, #136548); }
.kernel-status.is-info { color: var(--ws-info, #3e6a9a); }
.kernel-status.is-warning { color: var(--ws-warning, #9a5a16); }
.kernel-status.is-danger { color: var(--ws-danger, #a23e33); }

.strip-action {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--ws-primary, #136548);
  font-size: 13px;
  font-weight: 500;
}

.strip-action:hover:not(:disabled) {
  text-decoration: underline;
}

.strip-action:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.strip-action.is-warning {
  color: var(--ws-warning, #9a5a16);
}

.strip-hint {
  margin-left: auto;
  font-size: 12px;
  color: var(--ws-faint, var(--faint));
}

.player-conflict,
.player-exec-alert,
.submit-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 14px;
}

.submit-bar {
  justify-content: flex-start;
}

.submit-status {
  font-weight: 500;
}

.submit-history-hint {
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
}

.player-desc {
  margin: 0 0 18px;
  color: var(--ws-ink, var(--fg));
  font-size: 14px;
  line-height: 1.7;
  max-width: 78ch;
}

/* ── Workspace Grid (S21 2-col when staged) ─────────────────────────── */
.notebook-workspace {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 28px;
  align-items: start;
  min-width: 0;
}

.notebook-workspace.is-staged {
  grid-template-columns: minmax(0, 1fr) 330px;
}

.cells-column {
  min-width: 0;
}

.cells-inner {
  min-width: 0;
}

.stage-rail {
  min-width: 0;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border, var(--border));
}

.cell-wrapper {
  margin-bottom: 20px;
  min-width: 0;
}

.cell-meta-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.cell-meta-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
  overflow-wrap: anywhere;
}

.cell-meta-flag {
  font-size: 12px;
  color: var(--ws-muted, var(--muted));
}

.cell-copy-btn {
  margin-left: auto;
  font-size: 13px;
  white-space: nowrap;
}

.cell-error-callout {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

/* ── :deep() alignment for shared CodeCell & MarkdownCell ───────────── */
.cell-wrapper :deep(.code-cell) {
  margin-bottom: 0;
  border: 1px solid var(--ws-border, var(--border));
  border-left: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  box-shadow: none;
  background: var(--ws-canvas, var(--surface));
}

.cell-wrapper :deep(.code-cell.executing) {
  border-color: var(--ws-primary, #136548);
  box-shadow: none;
}

.cell-wrapper :deep(.cell-indicator) {
  padding: 7px 14px;
  background: var(--ws-sidebar, #f7f7f3);
  border-bottom: 1px solid var(--ws-border, var(--border));
  color: var(--ws-muted, var(--muted));
  font-weight: 500;
  text-transform: none;
  letter-spacing: 0;
}

.cell-wrapper :deep(.cm-editor .cm-gutters) {
  background-color: var(--ws-canvas, var(--surface));
  border-right: 0;
  color: var(--ws-faint, var(--faint));
}

.cell-wrapper :deep(.cm-editor .cm-scroller),
.cell-wrapper :deep(pre) {
  max-width: 100%;
  overflow-x: auto;
}

.cell-wrapper :deep(.code-toolbar) {
  padding: 8px 14px;
  background: var(--ws-canvas, var(--surface));
  border-top: 1px solid var(--ws-border-soft, var(--border));
}

.cell-wrapper :deep(.btn-run) {
  padding: 5px 12px;
  border: 1px solid var(--ws-primary, #136548);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
  color: var(--ws-primary, #136548);
  font-size: 13px;
}

.cell-wrapper :deep(.btn-run:hover:not(:disabled)) {
  background: var(--ws-selected, #e1ebe3);
  color: var(--ws-primary, #136548);
}

.cell-wrapper :deep(.output-area) {
  padding: 10px 14px;
  background: var(--ws-sidebar, #f7f7f3);
  border-top: 1px solid var(--ws-border, var(--border));
}

.cell-wrapper :deep(.output-error) {
  border: 0;
  border-left: 3px solid var(--ws-danger, #a23e33);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-danger-bg, #faeae6);
  color: #7a3028;
}

.markdown-wrap {
  min-width: 0;
  overflow-wrap: anywhere;
}

.mobile-tabs,
.mobile-stage-bar,
.mobile-bottom-bar,
.mobile-feedback-fallback {
  display: none;
}

@media (max-width: 1080px) {
  .notebook-workspace.is-staged {
    grid-template-columns: minmax(0, 1fr);
  }
  .stage-rail {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--ws-border, var(--border));
  }
}

/* ── S59 Mobile (390×844) ───────────────────────────────────────────── */
@media (max-width: 768px) {
  .notebook-player {
    padding-bottom: calc(80px + env(safe-area-inset-bottom, 0px) + var(--vv-bottom-offset, 0px));
  }
  .desktop-only-btn,
  .strip-hint {
    display: none;
  }
  .control-strip {
    gap: 6px 12px;
    margin-bottom: 14px;
  }
  .mobile-tabs {
    display: flex;
    margin-bottom: 14px;
  }
  .mobile-stage-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 12px;
  }
  .mobile-stage-title {
    font-size: 16px;
    font-weight: 600;
    color: var(--ws-ink, var(--fg));
  }
  .is-mobile-hidden {
    display: none;
  }
  .mobile-feedback-fallback {
    display: block;
    padding-top: 8px;
  }
  .stage-rail {
    padding-top: 0;
    border-top: 0;
  }
  .mobile-bottom-bar {
    position: fixed;
    left: 0;
    right: 0;
    bottom: var(--vv-bottom-offset, 0px);
    z-index: 35;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 16px calc(10px + env(safe-area-inset-bottom, 0px));
    border-top: 1px solid var(--ws-border, var(--border));
    background: var(--ws-canvas, var(--surface));
  }
}
</style>
