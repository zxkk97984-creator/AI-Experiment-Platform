<script setup>
import { parseApiDateTime } from '../../utils/format.js'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from 'vue-router'
import CodeCell from './CodeCell.vue'
import MarkdownCell from './MarkdownCell.vue'
import AppIcon from '../ui/AppIcon.vue'
import ConfirmDialog from '../ui/ConfirmDialog.vue'
import TeacherActionMenu from '../teacher/ui/TeacherActionMenu.vue'
import ExperimentSettingsWizard from '../teacher/experiment/ExperimentSettingsWizard.vue'
import NotebookDatasetPanel from '../labs/NotebookDatasetPanel.vue'
import { environmentsAPI } from '../../api/environments.js'
import { useStudioStore } from '../../stores/studio.js'
import { useAppStore } from '../../stores/app.js'
import { cellDisplayTitle, formatClock } from '../teacher/experiment/experimentHelpers.js'
import '../teacher/experiment/experimentA01.css'

const props = defineProps({
  templateId: { type: [Number, String], required: true },
  /** 关联课时标题（由 LessonEditView 传入，用于提示课时与模板主题是否匹配） */
  lessonTitle: { type: String, default: '' },
  /** 返回路径；不传时回退浏览器历史（Studio 返回路径兼容行为） */
  backTo: { type: [String, Object], default: null },
})
const router = useRouter()
const store = useStudioStore()
const app = useAppStore()
const loading = ref(true)
const loadFailed = ref(false)
const rootEl = ref(null)
const hideOwnSidebar = ref(false)
const history = ref([])
const showHistory = ref(false)
const historyLoading = ref(false)
const historyFailed = ref(false)
const confirmExport = ref(false)
const exporting = ref(false)
const showLabPanel = ref(false)
const sideOpen = ref(false)
const activeCellId = ref(null)
const savedAt = ref(null)
const activeTab = ref('content')
const referenceCells = ref(null)
const referenceLoading = ref(false)
const referenceError = ref('')
const dataConfig = ref(null)
const dataDraftId = ref(null)
const dataLoading = ref(false)
const dataError = ref('')
const dataSaving = ref(false)
const dataDirty = ref(false)
const dataBaseStatus = ref('')
const notebookDataOpened = ref(true)
const lastDeleted = ref(null)
let undoTimer = null
let autoSaveTimer = null
let disposed = false

watch(() => (store.sortedCells || []).map((cell) => cell.id).join('|'), () => {
  const cells = store.sortedCells || []
  if (!cells.some((cell) => cell.id === activeCellId.value)) activeCellId.value = cells[0]?.id ?? null
}, { immediate: true })

watch(sideOpen, (open) => { if (open) document.body.classList.add('exp-side-open'); else document.body.classList.remove('exp-side-open') })

function resetWizardDraftState() {
  envDraftId.value = store.environmentVersionId
  envDraftPolicy.value = store.importPolicyMode
  envDraftAllowed.value = [...store.allowedImports]
}
watch(showLabPanel, (show) => {
  if (show) resetWizardDraftState()
  else { focusLabPublishing.value = 0; labDirty.value = false }
})
const labDirty = ref(false)
const labConfigured = ref(false)
const focusLabPublishing = ref(0)
const wizardInitialStep = ref(null)
const wizard = ref(null)
const manualBase = ref(null)
function restoreSettings(state) {
  envDraftPolicy.value = state.policy || 'unrestricted'
  envDraftAllowed.value = state.allowed || []
  envDraftId.value = state.config?.environment_version_id ?? envDraftId.value
}
function syncEnvironment(id) {
  envDraftId.value = id
  if (id === store.environmentVersionId && envDraftPolicy.value === store.importPolicyMode &&
      JSON.stringify(envDraftAllowed.value) === JSON.stringify(store.allowedImports)) return
  store.setEnvironment(id, envDraftPolicy.value, envDraftPolicy.value === 'restricted' ? [...envDraftAllowed.value] : [])
}
async function closeWizard() {
  if (await wizard.value?.close() !== false) showLabPanel.value = false
}
let clearProgress
function publishManual(base, flush) {
  clearProgress = flush
  manualBase.value = base
  showLabPanel.value = false
  openPublishDialog()
}
function openSettings(focus = '', initialStep = null) {
  if (!store.lessonId && !store.moduleId) return
  wizardInitialStep.value = initialStep
  showLabPanel.value = true
  sideOpen.value = false
  if (focus === 'publishing') focusLabPublishing.value += 1
}
function onAssessmentPublished() {
  try { store.status = 'published' } catch { /* store may be read-only in tests */ }
  savedAt.value = new Date()
}
function onWizardNavigate(path) {
  if (!path) return
  Promise.resolve(router.push(path)).catch(() => {})
}
function locateCell(cellId) {
  if (!cellId) return
  activeCellId.value = cellId
  showLabPanel.value = false
  nextTick(() => {
    const root = document.querySelector(`.studio-editor [data-cell-id="${String(cellId).replace(/"/g, '')}"]`)
    root?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  })
}
async function onWizardFinished() {
  showLabPanel.value = false
  labDirty.value = false
  if (store.moduleId && props.templateId) {
    try { await store.open(props.templateId); savedAt.value = new Date() } catch { /* keep current draft visible */ }
  }
}

const hasUnsavedChanges = computed(() => store.dirty || labDirty.value || dataDirty.value)
const templateSignature = computed(() => JSON.stringify({
  cells: store.sortedCells.map(({ id, type, source, order, student_editable, source_hidden }) => ({ id, type, source, order, student_editable, source_hidden })),
  environment: store.environmentVersionId, policy: store.importPolicyMode, imports: store.allowedImports,
}))
const editingMarkdownCell = ref(null)
const markdownEditSource = ref('')
const saveTimeText = computed(() => savedAt.value ? formatClock(savedAt.value) : '')
const saveText = computed(() => {
  if (store.conflict) return '保存冲突，请刷新核对'
  if (store.saving && store.saveQueued) return '保存中（已排队最新修改）…'
  if (store.saving) return '保存中…'
  if (store.dirty) return '有未保存修改'
  return saveTimeText.value ? `${saveTimeText.value} 已保存` : '已保存'
})

// ── 环境面板与发布确认 ─────────────────────────────────────────
const envOptions = ref([])
const historicalEnvLoads = new Map()
const showEnvPanel = ref(false)
const showPublishDialog = ref(false)
const publishBusy = ref(false)
const publishError = ref('')
const envDraftId = ref(null)
const envDraftPolicy = ref('unrestricted')
const envDraftAllowed = ref([])

const selectedEnv = computed(() => envOptions.value.find((o) => o.environment_version_id === store.environmentVersionId) || null)
const envDraftEnv = computed(() => envOptions.value.find((o) => o.environment_version_id === envDraftId.value) || null)
const envImportCandidates = computed(() => {
  if (!envDraftEnv.value) return []
  const seen = new Set()
  const names = []
  for (const p of envDraftEnv.value.packages || []) {
    for (const name of p.import_names || []) {
      if (!seen.has(name)) { seen.add(name); names.push(name) }
    }
  }
  return names
})
const envMismatch = computed(() => {
  if (envDraftPolicy.value !== 'restricted' || envDraftAllowed.value.length === 0) return ''
  const installed = new Set(envImportCandidates.value)
  const missing = envDraftAllowed.value.filter((name) => !installed.has(name))
  return missing.length ? `注意：${missing.join('、')} 未在当前环境安装` : ''
})

// 常见标准库（用于在浏览器端快速识别代码格中引用的第三方库；最终以服务端 missing_packages 兜底）
const COMMON_STDLIB = new Set([
  'abc', 'argparse', 'array', 'ast', 'asyncio', 'base64', 'bisect', 'builtins',
  'calendar', 'collections', 'concurrent', 'contextlib', 'copy', 'csv', 'ctypes',
  'dataclasses', 'datetime', 'decimal', 'difflib', 'enum', 'errno', 'fnmatch',
  'fractions', 'functools', 'gc', 'getopt', 'getpass', 'glob', 'gzip', 'hashlib',
  'heapq', 'hmac', 'html', 'http', 'importlib', 'inspect', 'io', 'ipaddress',
  'itertools', 'json', 'keyword', 'linecache', 'locale', 'logging', 'math',
  'mimetypes', 'multiprocessing', 'numbers', 'operator', 'os', 'pathlib', 'pickle',
  'platform', 'pprint', 'queue', 'random', 're', 'secrets', 'shlex', 'shutil',
  'signal', 'socket', 'sqlite3', 'ssl', 'stat', 'statistics', 'string', 'struct',
  'subprocess', 'sys', 'tarfile', 'tempfile', 'textwrap', 'threading', 'time',
  'timeit', 'traceback', 'types', 'typing', 'unicodedata', 'unittest', 'urllib',
  'uuid', 'warnings', 'weakref', 'xml', 'zipfile', 'zlib', '__future__',
])

function extractCodeImports(cells) {
  const found = new Set()
  const importRe = /^[ \t]*(?:from[ \t]+([A-Za-z_]\w*)(?:\.\w+)*[ \t]+import\b|import[ \t]+([^#;\r\n]+))/gm
  for (const cell of cells || []) {
    if ((cell?.type ?? cell?.cell_type) !== 'code') continue
    const src = Array.isArray(cell.source) ? cell.source.join('') : String(cell.source || '')
    let m
    importRe.lastIndex = 0
    while ((m = importRe.exec(src)) !== null) {
      if (m[1]) {
        found.add(m[1])
      } else if (m[2]) {
        for (const seg of m[2].split(',')) {
          const pkg = seg.trim().split(/\s+as\s+/i)[0].trim().split('.')[0]
          if (pkg && /^[A-Za-z_][A-Za-z0-9_]*$/.test(pkg)) found.add(pkg)
        }
      }
    }
  }
  return [...found]
}

const activeMissingPackages = computed(() => {
  const missing = new Set()
  if (selectedEnv.value) {
    const installed = new Set()
    for (const p of selectedEnv.value.packages || []) {
      for (const name of p.import_names || []) installed.add(name)
    }
    const referenced = new Set(extractCodeImports(store.sortedCells))
    if (store.importPolicyMode === 'restricted') {
      for (const name of store.allowedImports || []) referenced.add(name)
    }
    for (const name of referenced) {
      if (!COMMON_STDLIB.has(name) && !installed.has(name)) missing.add(name)
    }
  } else {
    for (const name of store.missingPackages || []) missing.add(name)
  }
  return [...missing].sort()
})

const envDependencyWarning = computed(() => {
  if (!activeMissingPackages.value.length) return ''
  const envLabel = selectedEnv.value ? `${selectedEnv.value.display_name} v${selectedEnv.value.version_number}` : '当前运行环境'
  return `当前草稿的运行环境 ${envLabel} 未安装 ${activeMissingPackages.value.join('、')}。请核对代码和导入白名单，或选择包含这些库的环境。`
})

const templateBindingWarning = computed(() => {
  const shared = Number(store.boundLessonCount || 0)
  const parts = []
  if (shared > 1) {
    parts.push(`当前模板被 ${shared} 个课时共享，修改草稿并发布将影响所有关联课时`)
  }
  const lessonTitle = String(props.lessonTitle || '').trim()
  const tplName = String(store.name || '').trim()
  if (lessonTitle && tplName) {
    const clean = (s) => s.replace(/Notebook\s*模板[：:]|课时实验[：:]|实验模块[：:]|动手实验|[：:（）()·\s]/g, '').toLowerCase()
    const a = clean(lessonTitle)
    const b = clean(tplName)
    const tokens = (a.match(/[\u4e00-\u9fa5]{2,}|[a-z0-9]{2,}/g) || [])
    const hasOverlap = !a || !b || a.includes(b) || b.includes(a) || tokens.some((tok) => b.includes(tok))
    if (!hasOverlap) {
      parts.push(`当前课时「${lessonTitle}」关联的模板名称为「${tplName}」，请核对课时与模板绑定是否一致`)
    }
  }
  return parts.join('；')
})
const publishSummary = computed(() => {
  const env = envOptions.value.find((o) => o.environment_version_id === store.environmentVersionId) || null
  return {
    title: store.name || '未命名模板',
    environment: env ? `${env.display_name} v${env.version_number}` : '',
    packages: env ? (env.packages || []).map((p) => p.pip_name) : [],
  }
})

async function appendHistoricalEnvironment(versionId) {
  if (!versionId || envOptions.value.some((option) => option.environment_version_id === versionId)) return
  if (typeof environmentsAPI.getVersionSummary !== 'function') return
  if (!historicalEnvLoads.has(versionId)) {
    historicalEnvLoads.set(versionId, environmentsAPI.getVersionSummary(versionId).then((res) => {
      if (res.data?.environment_version_id && !envOptions.value.some((option) => option.environment_version_id === versionId)) {
        envOptions.value = [...envOptions.value, { ...res.data, historical: true }]
      }
    }).catch(() => {}).finally(() => historicalEnvLoads.delete(versionId)))
  }
  await historicalEnvLoads.get(versionId)
}

async function fetchEnvOptions() {
  try {
    const res = await environmentsAPI.listAvailable()
    envOptions.value = res.data || []
    await appendHistoricalEnvironment(store.environmentVersionId)
  } catch { /* 环境列表加载失败不阻塞编辑 */ }
}

watch(
  () => [store.environmentVersionId, envOptions.value.length],
  () => {
    if (store.environmentVersionId && envOptions.value.length) void appendHistoricalEnvironment(store.environmentVersionId)
  },
)

function openEnvPanel() {
  envDraftId.value = store.environmentVersionId
  envDraftPolicy.value = store.importPolicyMode
  envDraftAllowed.value = [...store.allowedImports]
  showEnvPanel.value = true
}
function toggleEnvDraftImport(name) {
  const idx = envDraftAllowed.value.indexOf(name)
  if (idx >= 0) envDraftAllowed.value.splice(idx, 1)
  else envDraftAllowed.value.push(name)
}
function applyEnvSettings() {
  store.setEnvironment(envDraftId.value, envDraftPolicy.value, envDraftPolicy.value === 'restricted' ? [...envDraftAllowed.value] : [])
  showEnvPanel.value = false
  app.showToast('环境设置已修改，保存后生效', 'success')
}
function showLabPublishing() {
  showLabPanel.value = true
  focusLabPublishing.value += 1
}
function handleConvertReportCell(cellId) {
  if (store.convertReportCell(cellId)) app.showToast('已转换为可填写报告格，保存后生效', 'success')
}
function handleApplyCellSource(payload) {
  if (!payload?.cell_id || typeof payload.source !== 'string') return
  store.updateCellSource(payload.cell_id, payload.source)
  if (payload.message) app.showToast(`${payload.message}（已修改，保存后生效）`, 'success')
}

const publishTimeout = ref(120)
const publishIdleMinutes = ref(15)
const publishMessage = computed(() => (
  `本次将发布：${publishSummary.value.title}`
  + `${publishSummary.value.environment ? `；运行环境：${publishSummary.value.environment}` : ''}`
  + `${publishSummary.value.packages.length ? `；可用库：${publishSummary.value.packages.join(' · ')}` : ''}`
))
const publishConfigError = computed(() => {
  const timeout = Number(publishTimeout.value)
  const idleMinutes = Number(publishIdleMinutes.value)
  if (!Number.isFinite(timeout) || timeout < 10 || timeout > 1800) return '单格执行超时需在 10–1800 秒之间'
  if (!Number.isFinite(idleMinutes) || idleMinutes < 5 || idleMinutes > 120) return '内核空闲回收需在 5–120 分钟之间'
  return ''
})
function confirmPublish() {
  openPublishDialog()
}
function openPublishDialog() {
  publishError.value = ''
  publishTimeout.value = store.cellTimeoutSeconds ?? 120
  publishIdleMinutes.value = Math.round((store.kernelIdleSeconds ?? 900) / 60)
  showPublishDialog.value = true
}
async function doPublish() {
  if (publishBusy.value || store.saving || store.conflict || publishConfigError.value) return
  publishError.value = ''
  store.setKernelConfig({
    cellTimeoutSeconds: Number(publishTimeout.value),
    kernelIdleSeconds: Math.round(Number(publishIdleMinutes.value) * 60),
  })
  publishBusy.value = true
  try {
    const version = await store.publish(manualBase.value)
    if (version) {
      showPublishDialog.value = false
      savedAt.value = new Date()
      if (version.version_number != null) app.showToast(`实验模板第 ${version.version_number} 版已发布`, 'success')
      await clearProgress?.(true)
      clearProgress = undefined
      manualBase.value = null
    } else if (store.conflict) {
      showPublishDialog.value = false
    } else if (store.error?.code === 'LAB_ASSESSMENT_PUBLISH_REQUIRED') {
      showPublishDialog.value = false
      labConfigured.value = true
      showLabPublishing()
    } else {
      publishError.value = store.error?.message || '未能完成发布，请核对当前草稿后重试'
    }
  } finally {
    publishBusy.value = false
  }
}

// 未保存离开守卫：自定义确认弹窗
const showLeaveDialog = ref(false)
let confirmedLeave = false
let leaveResolver = null
const visibleCells = computed(() => store.studentPreview ? store.sortedCells.filter(c => !c.source_hidden) : store.sortedCells)

function checkUnsavedTemplate() {
  if (confirmedLeave || !((hasUnsavedChanges.value) && !store.conflict)) {
    store.destroy()
    return true
  }
  return new Promise((resolve) => {
    leaveResolver = resolve
    showLeaveDialog.value = true
  })
}
onBeforeRouteLeave(checkUnsavedTemplate)
onBeforeRouteUpdate((to, from) => to.path === from.path || checkUnsavedTemplate())
let pendingBack = false
function onConfirmLeave() {
  const resolve = leaveResolver
  leaveResolver = null
  if (pendingBack) {
    pendingBack = false
    confirmedLeave = true
    showLeaveDialog.value = false
    store.destroy()
    router.back()
    return
  }
  if (!resolve) return
  confirmedLeave = true
  showLeaveDialog.value = false
  store.destroy()
  resolve(true)
}
function onCancelLeave() {
  const resolve = leaveResolver
  leaveResolver = null
  pendingBack = false
  showLeaveDialog.value = false
  if (resolve) resolve(false)
}
function onBeforeUnload(e) {
  if (!confirmedLeave && hasUnsavedChanges.value && !store.conflict) e.preventDefault()
}
onMounted(() => window.addEventListener('beforeunload', onBeforeUnload))
onBeforeUnmount(() => window.removeEventListener('beforeunload', onBeforeUnload))
function goBack() {
  if (props.backTo) {
    router.push(props.backTo)
    return
  }
  if (hasUnsavedChanges.value && !store.conflict) {
    pendingBack = true
    showLeaveDialog.value = true
    return
  }
  router.back()
}

// ── 拖拽排序 ──────────────────────────────────────────────────
const DRAG_THRESHOLD_PX = 5
const AUTO_SCROLL_ZONE_PX = 60
const AUTO_SCROLL_MAX_STEP_PX = 16
const cellElMap = new Map()
const armedCellId = ref(null)
const draggingCellId = ref(null)
let dragSession = null

function setCellEl(el, cellId) {
  if (el) cellElMap.set(cellId, el)
  else cellElMap.delete(cellId)
}
function onDragPointerDown(e, cellId) {
  if (store.studentPreview) return
  e.preventDefault()
  if (dragSession) finishDrag(false)
  dragSession = {
    cellId,
    pointerId: e.pointerId,
    startY: e.clientY,
    active: false,
    fromIndex: visibleCells.value.findIndex((c) => c.id === cellId),
    dropIndex: -1,
    els: [],
    staticTops: [],
    staticHeights: [],
    draggedEl: null,
  }
  armedCellId.value = cellId
  window.addEventListener('pointermove', onDragPointerMove)
  window.addEventListener('pointerup', onDragPointerUp)
  window.addEventListener('pointercancel', onDragPointerCancel)
  window.addEventListener('keydown', onDragKeydown)
  window.addEventListener('blur', onDragWindowBlur)
  window.addEventListener('pointerdown', onGlobalPointerDown, true)
}
function onDragPointerMove(e) {
  const s = dragSession
  if (!s || e.pointerId !== s.pointerId) return
  if (!s.active) {
    if (Math.abs(e.clientY - s.startY) < DRAG_THRESHOLD_PX) return
    activateDrag()
  }
  updateDrag(e.clientY)
}
function activateDrag() {
  const s = dragSession
  if (s.fromIndex < 0) { finishDrag(false); return }
  s.active = true
  s.els = visibleCells.value.map((c) => cellElMap.get(c.id)).filter(Boolean)
  s.staticTops = s.els.map((el) => el.getBoundingClientRect().top)
  s.staticHeights = s.els.map((el) => el.getBoundingClientRect().height)
  s.draggedEl = cellElMap.get(s.cellId)
  s.dropIndex = s.fromIndex
  s.scroller = s.draggedEl?.closest('.content') || s.draggedEl?.closest('.studio-editor') || s.draggedEl?.closest('.studio-main') || document.scrollingElement
  s.scrollDelta = 0
  s.lastClientY = s.startY
  s.autoScrollRaf = null
  s.autoScrollDir = 0
  armedCellId.value = null
  draggingCellId.value = s.cellId
  document.body.classList.add('dragging-cells')
  updateDrag(s.startY)
}
function updateDrag(clientY) {
  const s = dragSession
  s.lastClientY = clientY
  applyDragVisual(s, clientY)
  updateAutoScroll(s, clientY)
}
function applyDragVisual(s, clientY) {
  const from = s.fromIndex
  const draggedCenter = s.staticTops[from] + s.staticHeights[from] / 2 + (clientY - s.startY)
  let dropIndex = s.els.length
  for (let i = 0; i < s.els.length; i++) {
    if (i === from) continue
    if (draggedCenter < s.staticTops[i] - s.scrollDelta + s.staticHeights[i] / 2) { dropIndex = i; break }
  }
  s.dropIndex = dropIndex
  s.draggedEl.style.transform = `translate3d(0px, ${clientY - s.startY + s.scrollDelta}px, 0px)`
  for (let i = 0; i < s.els.length; i++) {
    if (i === from) continue
    const el = s.els[i]
    let shift = 0
    if (from < dropIndex && i > from && i < dropIndex) shift = s.staticTops[i - 1] - s.staticTops[i]
    else if (from > dropIndex && i >= dropIndex && i < from) shift = s.staticTops[i + 1] - s.staticTops[i]
    el.style.transform = shift ? `translate3d(0px, ${shift}px, 0px)` : ''
  }
}
function updateAutoScroll(s, clientY) {
  const scroller = s.scroller
  if (!scroller) return
  const rect = scroller.getBoundingClientRect()
  let dir = 0
  if (clientY <= rect.top + AUTO_SCROLL_ZONE_PX) {
    if (scroller.scrollTop > 0) dir = -1
  } else if (clientY >= rect.bottom - AUTO_SCROLL_ZONE_PX) {
    if (scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight) dir = 1
  }
  if (dir) startAutoScroll(s, dir)
  else stopAutoScroll(s)
}
function startAutoScroll(s, dir) {
  if (s.autoScrollDir === dir) return
  stopAutoScroll(s)
  s.autoScrollDir = dir
  const tick = () => {
    const cur = dragSession
    if (!cur || cur.autoScrollDir !== dir) return
    stepAutoScroll(cur, dir)
    cur.autoScrollRaf = requestAnimationFrame(tick)
  }
  s.autoScrollRaf = requestAnimationFrame(tick)
}
function stopAutoScroll(s) {
  if (s.autoScrollRaf) cancelAnimationFrame(s.autoScrollRaf)
  s.autoScrollRaf = null
  s.autoScrollDir = 0
}
function stepAutoScroll(s, dir) {
  const scroller = s.scroller
  let distance
  if (dir === 1) {
    if (scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight) { stopAutoScroll(s); return }
    distance = Math.max(0, Math.min(AUTO_SCROLL_ZONE_PX, scroller.getBoundingClientRect().bottom - s.lastClientY))
  } else {
    if (scroller.scrollTop <= 0) { stopAutoScroll(s); return }
    distance = Math.max(0, Math.min(AUTO_SCROLL_ZONE_PX, s.lastClientY - scroller.getBoundingClientRect().top))
  }
  const step = Math.max(1, Math.round(((AUTO_SCROLL_ZONE_PX - distance) / AUTO_SCROLL_ZONE_PX) * AUTO_SCROLL_MAX_STEP_PX))
  scroller.scrollTop += dir * step
  s.scrollDelta += dir * step
}
function onDragPointerUp(e) {
  const s = dragSession
  if (!s || e.pointerId !== s.pointerId) return
  finishDrag(true)
}
function onDragPointerCancel() { finishDrag(false) }
function onDragWindowBlur() { if (dragSession) finishDrag(false) }
function onGlobalPointerDown() { if (dragSession) finishDrag(false) }
function onDragKeydown(e) { if (e.key === 'Escape') finishDrag(false) }
function finishDrag(commit) {
  const s = dragSession
  if (!s) return
  stopAutoScroll(s)
  dragSession = null
  armedCellId.value = null
  window.removeEventListener('pointermove', onDragPointerMove)
  window.removeEventListener('pointerup', onDragPointerUp)
  window.removeEventListener('pointercancel', onDragPointerCancel)
  window.removeEventListener('keydown', onDragKeydown)
  window.removeEventListener('blur', onDragWindowBlur)
  window.removeEventListener('pointerdown', onGlobalPointerDown, true)
  document.body.classList.remove('dragging-cells')
  if (!s.active) return
  if (commit) {
    store.moveCellTo(s.cellId, s.dropIndex)
    requestAnimationFrame(() => {
      draggingCellId.value = null
      void nextTick(clearDragTransforms)
    })
  } else {
    draggingCellId.value = null
    void nextTick(clearDragTransforms)
  }
}
function clearDragTransforms() {
  for (const el of cellElMap.values()) el.style.transform = ''
}
onBeforeUnmount(() => {
  if (dragSession) {
    stopAutoScroll(dragSession)
    dragSession = null
    window.removeEventListener('pointermove', onDragPointerMove)
    window.removeEventListener('pointerup', onDragPointerUp)
    window.removeEventListener('pointercancel', onDragPointerCancel)
    window.removeEventListener('keydown', onDragKeydown)
    window.removeEventListener('blur', onDragWindowBlur)
    window.removeEventListener('pointerdown', onGlobalPointerDown, true)
    document.body.classList.remove('dragging-cells')
    clearDragTransforms()
  }
})

// ── load / save ───────────────────────────────────────────────
async function init() {
  loading.value = true
  loadFailed.value = false
  disposed = false
  try {
    await Promise.all([store.open(props.templateId), fetchEnvOptions()])
    if (disposed) return
    savedAt.value = new Date()
    activeTab.value = 'content'
    referenceCells.value = null
    dataConfig.value = null
    lastDeleted.value = null
    // LessonEditView already renders the A01 shell sidebar; keep its Notebook editor single-column.
    await nextTick()
    hideOwnSidebar.value = Boolean(rootEl.value?.closest?.('.lesson-edit-page, .shell'))
  } catch { loadFailed.value = true } finally { loading.value = false }
}
init()

async function handleSave() {
  if (editingMarkdownCell.value) handleMarkdownEdit(editingMarkdownCell.value)
  if (store.conflict) return false
  // Browsing/preview must never write back an identical draft: that would bump
  // the backend revision/manifest and invalidate a matched reference trial.
  if (!store.dirty && !store.saving) return true
  const ok = await store.saveDraft()
  if (ok) {
    savedAt.value = new Date()
    if (activeTab.value === 'reference' && referenceCells.value !== null) void loadReference()
  }
  return ok
}
async function handleSaveClicked() {
  if (store.conflict) return
  if (!store.dirty && !store.saving) { app.showToast('草稿已是最新', 'success'); return }
  const ok = await handleSave()
  if (ok) app.showToast('草稿已保存', 'success')
}
function scheduleAutoSave() {
  clearTimeout(autoSaveTimer)
  autoSaveTimer = null
  if (!store.dirty || store.saving || store.conflict || store.error || store.studentPreview || showLabPanel.value || loadFailed.value) return
  autoSaveTimer = setTimeout(async () => {
    autoSaveTimer = null
    if (!store.dirty || store.saving || store.conflict || store.error || store.studentPreview || showLabPanel.value || loadFailed.value) return
    const ok = await store.saveDraft()
    if (ok) savedAt.value = new Date()
  }, 1800)
}
watch(() => [store.dirty, store.saving, store.conflict], () => {
  if (!store.dirty) { clearTimeout(autoSaveTimer); autoSaveTimer = null; return }
  if (!store.saving) scheduleAutoSave()
})

// ── tabs / reference / data ───────────────────────────────────
function selectTab(tab) {
  activeTab.value = tab
  if (tab === 'reference' && referenceCells.value === null) void loadReference()
  if (tab === 'data' && dataConfig.value === null && !dataLoading.value) void loadDataConfig()
}
async function loadReference() {
  if (referenceLoading.value) return
  referenceLoading.value = true
  referenceError.value = ''
  try {
    const kind = store.lessonId ? 'lesson' : (store.moduleId ? 'module' : null)
    const entryId = store.lessonId || store.moduleId
    if (!kind || !entryId) { referenceCells.value = []; return }
    const { labsAPI } = await import('../../api/labs.js')
    const { data } = await labsAPI.getAssessment(kind, entryId)
    const current = data?.draft || data?.published || null
    referenceCells.value = Array.isArray(current?.config?.reference_cells) ? current.config.reference_cells : []
  } catch (cause) {
    referenceError.value = cause?.response?.data?.detail?.message || '参考解答读取失败，请重试'
    referenceCells.value = []
  } finally { referenceLoading.value = false }
}
async function loadDataConfig() {
  if (dataLoading.value) return
  dataLoading.value = true
  dataError.value = ''
  try {
    const kind = store.lessonId ? 'lesson' : (store.moduleId ? 'module' : null)
    const entryId = store.lessonId || store.moduleId
    if (!kind || !entryId) { dataConfig.value = null; dataDraftId.value = null; return }
    const { labsAPI } = await import('../../api/labs.js')
    const { data } = await labsAPI.getAssessment(kind, entryId)
    const base = data?.draft || data?.published || null
    dataConfig.value = base ? JSON.parse(JSON.stringify(base.config || {})) : null
    dataBaseStatus.value = base?.status || ''
    dataDraftId.value = base?.config?.dataset_id ?? null
    dataDirty.value = false
  } catch (cause) {
    dataError.value = cause?.response?.data?.detail?.message || '教学数据读取失败，请重试'
  } finally { dataLoading.value = false }
}
watch(dataDraftId, (value) => {
  if (dataConfig.value) dataDirty.value = (value ?? null) !== (dataConfig.value.dataset_id ?? null)
})
function handleDataApplySource(payload) {
  if (!payload?.cell_id || typeof payload.source !== 'string') return
  const cell = store.cells.find((item) => item.id === payload.cell_id)
  if (!cell || cell.source === payload.source) return
  store.updateCellSource(payload.cell_id, payload.source)
  if (payload.message) app.showToast(`${payload.message}（已修改，保存后生效）`, 'success')
}
async function saveDataConfig() {
  if (dataSaving.value || !dataConfig.value || dataConfig.value.task_type !== 'notebook') return
  dataSaving.value = true
  dataError.value = ''
  try {
    const kind = store.lessonId ? 'lesson' : 'module'
    const entryId = store.lessonId || store.moduleId
    const { labsAPI } = await import('../../api/labs.js')
    const next = { ...dataConfig.value, dataset_id: dataDraftId.value ?? null }
    const { data } = await labsAPI.saveAssessment(kind, entryId, next)
    dataConfig.value = JSON.parse(JSON.stringify(data.config || next))
    dataBaseStatus.value = data.status || dataBaseStatus.value
    dataDirty.value = false
    // Keep an unsaved wizard progress draft from restoring an older dataset id.
    try {
      const progress = (await labsAPI.wizard(kind, entryId)).data
      if (progress?.state?.config) {
        await labsAPI.saveWizard(kind, entryId, {
          revision: progress.revision,
          state: { ...progress.state, config: { ...progress.state.config, dataset_id: next.dataset_id } },
        })
      }
    } catch { /* the saved assessment remains authoritative */ }
    app.showToast('教学数据已保存', 'success')
  } catch (cause) {
    dataError.value = cause?.response?.data?.detail?.message || '教学数据保存失败，请重试'
  } finally { dataSaving.value = false }
}

// ── history / export / import ─────────────────────────────────
async function exportDraft(saveFirst = false) {
  if (exporting.value || store.saving || store.conflict) return
  if (store.dirty && !saveFirst) {
    confirmExport.value = true
    return
  }
  confirmExport.value = false
  exporting.value = true
  try {
    if (store.dirty && !await handleSave()) {
      if (store.error?.message) app.showToast(store.error.message + '，未导出草稿', 'error')
      return
    }
    await store.exportDraft()
  } finally {
    exporting.value = false
  }
}
const pendingImport = ref(null)
const importing = ref(false)
function onFileChange(e) {
  const file = e.target.files[0]
  e.target.value = ''
  if (!file || importing.value || store.saving || store.conflict) return
  pendingImport.value = file
  if (!store.dirty) importFile()
}
async function importFile() {
  const file = pendingImport.value
  pendingImport.value = null
  if (!file || importing.value) return
  importing.value = true
  try {
    if (await store.importExisting(file)) {
      editingMarkdownCell.value = null
      savedAt.value = new Date()
      referenceCells.value = null
      dataConfig.value = null
      if (activeTab.value === 'reference') void loadReference()
      if (activeTab.value === 'data') void loadDataConfig()
      app.showToast('导入成功', 'success')
    }
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '导入失败', 'error')
  } finally {
    importing.value = false
  }
}
function envName(versionId) {
  const env = envOptions.value.find((o) => o.environment_version_id === versionId)
  return env ? `${env.display_name} v${env.version_number}` : ''
}
async function loadHistory() {
  showHistory.value = true
  if (historyLoading.value) return
  historyLoading.value = true
  historyFailed.value = false
  history.value = []
  try {
    const { studioAPI } = await import('../../api/studio.js')
    const res = await studioAPI.getVersions(props.templateId)
    history.value = res.data || []
  } catch {
    historyFailed.value = true
  } finally {
    historyLoading.value = false
  }
}
function replaceWithStarter(cells) {
  store.cells = cells.map((cell, index) => ({ ...cell, order: index }))
  store.dirty = true
  store.saved = false
  clearTimeout(autoSaveTimer)
}

// ── cell actions & menus ──────────────────────────────────────
function cellIndex(cell) {
  const idx = store.sortedCells.findIndex((item) => item.id === cell.id)
  return String(idx + 1).padStart(2, '0')
}
function cellTitle(cell) {
  const idx = store.sortedCells.findIndex((item) => item.id === cell.id)
  return cellDisplayTitle(cell, idx < 0 ? 0 : idx)
}
function handleRun(cellId) {
  if (store.runningCellId !== null) return
  if (editingMarkdownCell.value) handleMarkdownEdit(editingMarkdownCell.value)
  clearTimeout(autoSaveTimer)
  autoSaveTimer = null
  void Promise.resolve(store.previewRun(cellId)).then((result) => {
    if (result && !store.dirty) savedAt.value = new Date()
  })
}
function handleCancelRun() {
  store.cancelPreviewRun?.()
}
function handleRetryRun(cellId) {
  if (store.runningCellId !== null) return
  if (typeof store.retryPreviewRun === 'function') void store.retryPreviewRun(cellId)
  else handleRun(cellId)
}
function handleResetAndRetryRun(cellId) {
  if (store.runningCellId !== null) return
  if (typeof store.resetAndRetryPreviewRun === 'function') void store.resetAndRetryPreviewRun(cellId)
  else handleRun(cellId)
}
function runButtonLabel(cellId) {
  if (store.runningCellId !== cellId) return '运行'
  const stage = store.runState?.stage
  if (stage === 'saving') return '保存中…'
  if (stage === 'starting') return '启动环境中…'
  return '运行中…'
}
function cellRunBanner(cellId) {
  const rs = store.runState
  if (!rs || rs.cellId !== cellId || !rs.stage || rs.stage === 'idle' || rs.stage === 'completed') {
    return null
  }
  const elapsed = Number.isFinite(rs.elapsedSeconds) ? rs.elapsedSeconds : 0
  if (rs.stage === 'saving') {
    return {
      tone: 'is-info',
      active: true,
      text: `正在保存最新修改，保存完成后自动运行…${elapsed > 0 ? `（已等待 ${elapsed}s）` : ''}`,
      canCancel: true,
      canRetry: false,
      canReset: false,
    }
  }
  if (rs.stage === 'starting') {
    return {
      tone: 'is-info',
      active: true,
      text: `正在启动运行环境与内核（保存后重建容器通常需 10–40 秒）… 已等待 ${elapsed}s`,
      canCancel: true,
      canRetry: false,
      canReset: false,
    }
  }
  if (rs.stage === 'running') {
    return {
      tone: 'is-info',
      active: true,
      text: `代码运行中… 已耗时 ${elapsed}s`,
      canCancel: true,
      canRetry: false,
      canReset: false,
    }
  }
  if (rs.stage === 'stale') {
    return { tone: 'is-warning', text: rs.error, canRetry: rs.canRetry }
  }
  if (rs.stage === 'timeout') {
    return {
      tone: 'is-warning',
      active: false,
      text: rs.error || `运行超时（已等待 ${elapsed}s），可重试或重置内核后重试`,
      canCancel: false,
      canRetry: true,
      canReset: true,
    }
  }
  if (rs.stage === 'cancelled') {
    return {
      tone: 'is-warning',
      active: false,
      text: rs.error || '已取消本次运行',
      canCancel: false,
      canRetry: true,
      canReset: false,
    }
  }
  return {
    tone: 'is-danger',
    active: false,
    text: rs.error || '预览执行失败',
    canCancel: false,
    canRetry: Boolean(rs.canRetry),
    canReset: Boolean(rs.canRetry),
  }
}
function handleUpdateSource(cellId, source) {
  const cell = store.cells.find((item) => item.id === cellId)
  if (!cell || cell.source === source) return
  store.updateCellSource(cellId, source)
}
function handleMarkdownEdit(cellId) {
  if (editingMarkdownCell.value === cellId) {
    const cell = store.cells.find(c => c.id === cellId)
    if (cell && markdownEditSource.value !== (cell.source || '')) store.updateCellSource(cell.id, markdownEditSource.value)
    editingMarkdownCell.value = null
  } else {
    if (editingMarkdownCell.value) handleMarkdownEdit(editingMarkdownCell.value)
    const cell = store.cells.find(c => c.id === cellId)
    markdownEditSource.value = cell?.source || ''
    editingMarkdownCell.value = cellId
  }
}
function togglePreview() {
  if (showLabPanel.value) return
  if (activeTab.value !== 'content') activeTab.value = 'content'
  store.studentPreview = !store.studentPreview
  sideOpen.value = false
}
const insertItems = [
  { key: 'markdown', label: '+ 讲解', hint: '在下方插入 Markdown 内容块' },
  { key: 'code', label: '+ 代码', hint: '在下方插入 Python 代码格' },
]
function onInsertSelect(cell, item) {
  if (!item?.key) return
  store.addCell(item.key, cell.id)
}
function onFooterInsert(item) {
  if (!item?.key) return
  store.addCell(item.key, -1)
}
function cellMenuItems(cell) {
  const sorted = store.sortedCells
  const index = sorted.findIndex((item) => item.id === cell.id)
  const items = []
  if (cell.type === 'code') {
    items.push({ key: 'editable', label: cell.student_editable === true ? '设为学生只读' : '设为学生可编辑' })
    items.push({ key: 'hidden', label: cell.source_hidden ? '取消隐藏格' : '设为隐藏初始化格', hint: cell.source_hidden ? '隐藏格不对学生显示，不参与学生运行' : '学生不可见；仅用于参考/环境准备' })
    items.push({ key: 'copy', label: '复制代码格' })
  } else {
    items.push({ key: 'editable', label: cell.student_editable === true ? '设为只读讲解' : '设为可填写（实验报告）' })
    items.push({ key: 'copy', label: '复制讲解' })
  }
  items.push({ key: 'up', label: '上移', disabled: index <= 0 })
  items.push({ key: 'down', label: '下移', disabled: index < 0 || index >= sorted.length - 1 })
  items.push({ key: 'delete', label: '删除内容块', danger: true, dividerBefore: true })
  return items
}
function onCellMenuSelect(cell, item) {
  if (!item?.key) return
  switch (item.key) {
    case 'editable':
      store.setCellEditable(cell.id, cell.student_editable !== true)
      break
    case 'hidden':
      store.setCellHidden(cell.id, !cell.source_hidden)
      if (!cell.source_hidden && editingMarkdownCell.value === cell.id) editingMarkdownCell.value = null
      break
    case 'copy':
      store.duplicateCell(cell.id)
      break
    case 'up':
      store.moveCell(cell.id, 'up')
      break
    case 'down':
      store.moveCell(cell.id, 'down')
      break
    case 'delete':
      deleteCellWithUndo(cell)
      break
    default:
      break
  }
}
function deleteCellWithUndo(cell) {
  const snapshot = store.cells.map((item) => ({ ...item }))
  const index = store.sortedCells.findIndex((item) => item.id === cell.id)
  store.deleteCell(cell.id)
  lastDeleted.value = { cell: { ...cell }, index, cells: snapshot }
  clearTimeout(undoTimer)
  undoTimer = setTimeout(() => { lastDeleted.value = null }, 10000)
}
function undoDelete() {
  if (!lastDeleted.value) return
  store.cells = lastDeleted.value.cells.map((item) => ({ ...item }))
  store.dirty = true
  store.saved = false
  app.showToast(`已恢复「${cellDisplayTitle(lastDeleted.value.cell, 0)}」`, 'success')
  lastDeleted.value = null
  clearTimeout(undoTimer)
}
function addCell(type) { store.addCell(type, -1) }
function onMoreSelect(item) {
  if (item?.key === 'save') void handleSaveClicked()
  else if (item?.key === 'history') void loadHistory()
}
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(autoSaveTimer)
  clearTimeout(undoTimer)
  document.body.classList.remove('exp-side-open')
})
</script>
<template>
  <div v-if="loading" ref="rootEl" class="exp-studio exam-a01 studio-loading">
    <div class="skeleton-bar" v-for="i in 3" :key="i" :style="{ width: (60 + i * 15) + '%' }"></div>
  </div>
  <div v-else-if="loadFailed" class="exp-studio exam-a01 studio-load-error" role="alert">
    <p>模板加载失败，请检查网络或确认模板是否仍可访问。</p>
    <button type="button" class="tb-btn tb-btn-accent" @click="init">重新加载模板</button>
    <button type="button" class="tb-btn" @click="goBack">返回</button>
  </div>
  <div v-else class="exp-studio exam-a01 studio-editor" :inert="importing" ref="rootEl">
    <ExperimentSettingsWizard
      v-if="showLabPanel"
      ref="wizard"
      wizard
      :title="store.name || '未命名模板'"
      :kind="store.lessonId ? 'lesson' : 'module'"
      :entry-id="store.lessonId || store.moduleId"
      :environment-id="store.environmentVersionId"
      :cells="store.sortedCells"
      :template-dirty="store.dirty"
      :template-signature="templateSignature"
      :draft-revision="store.draftRevision"
      :focus-publishing="focusLabPublishing"
      :initial-step="wizardInitialStep"
      :policy="envDraftPolicy"
      :allowed="envDraftAllowed"
      :save-template="handleSave"
      @restore="restoreSettings"
      @pending="labDirty = $event"
      @preview-env="envDraftId = $event"
      @finished="onWizardFinished"
      @manual="publishManual"
      @close="closeWizard"
      @configured="labConfigured = $event"
      @environment="syncEnvironment"
      @import-starter="replaceWithStarter"
      @apply-cell-source="handleApplyCellSource"
      @convert-report-cell="handleConvertReportCell"
      @locate-cell="locateCell"
      @published="onAssessmentPublished"
      @navigate="onWizardNavigate"
    >
      <template #imports>
        <div class="wizard-field">
          <label class="field-label" for="studio-import-policy">导入规则</label>
          <DsSelect id="studio-import-policy" v-model="envDraftPolicy" class="wizard-select">
            <option value="unrestricted">不限制（学生可导入任何库）</option>
            <option value="restricted">限定白名单（教学规则）</option>
          </DsSelect>
          <div v-if="envDraftPolicy === 'restricted'" class="wizard-pills">
            <label v-for="name in envImportCandidates" :key="name" class="wizard-check">
              <input type="checkbox" :checked="envDraftAllowed.includes(name)" @change="toggleEnvDraftImport(name)" />
              <span>{{ name }}</span>
            </label>
            <p v-if="!envImportCandidates.length" class="wizard-help">当前环境未提供教学库，可留空白名单（仅标准库）</p>
          </div>
          <p v-if="envMismatch" class="wizard-error">{{ envMismatch }}</p>
        </div>
      </template>
    </ExperimentSettingsWizard>

    <div v-else class="studio-workspace" :class="{ 'is-side-open': sideOpen, 'is-embedded': hideOwnSidebar }">
      <button v-if="sideOpen && !hideOwnSidebar" type="button" class="studio-side-scrim" aria-label="关闭实验目录" @click="sideOpen = false"></button>
      <aside v-if="!hideOwnSidebar" class="studio-side" aria-label="实验内容目录">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
          <h2 style="margin:0 0 0 2px;font-size:16px;font-weight:600">实验内容</h2>
          <button type="button" class="studio-side-close" aria-label="收起实验目录" @click="sideOpen = false">✕</button>
        </div>
        <div class="studio-side-group">Notebook 目录</div>
        <ul class="studio-side-list">
          <li v-for="cell in store.sortedCells" :key="cell.id">
            <button type="button" class="studio-side-link" :class="{ 'is-active': activeCellId === cell.id }" :aria-current="activeCellId === cell.id ? 'true' : undefined" :data-cell-id-link="cell.id" @click="locateCell(cell.id); sideOpen = false">
              <span class="side-index">{{ cellIndex(cell) }}</span>
              <span class="side-label">{{ cellTitle(cell) }}</span>
            </button>
          </li>
        </ul>
        <template v-if="store.lessonId || store.moduleId">
          <div class="studio-side-rule"></div>
          <div class="studio-side-group">实验设置</div>
          <ul class="studio-side-list">
            <li><button type="button" class="studio-side-link" @click="openSettings('', 1)"><span class="side-label">环境与数据</span></button></li>
            <li><button type="button" class="studio-side-link" @click="openSettings('', 2)"><span class="side-label">评分与分关</span></button></li>
            <li><button type="button" class="studio-side-link" @click="openSettings('publishing')"><span class="side-label">试跑与发布</span></button></li>
          </ul>
        </template>
        <TeacherActionMenu
          :items="insertItems"
          label="插入内容块"
          trigger-text="插入内容块"
          icon="plus"
          trigger-class="ta-side-action"
          align="left"
          :disabled="store.studentPreview"
          @select="onFooterInsert"
        />
      </aside>

      <div class="studio-main">
        <header class="studio-toolbar">
          <div class="toolbar-left">
            <button v-if="!hideOwnSidebar" type="button" class="studio-mobile-bar" @click="sideOpen = true">☰ 实验目录</button>
            <button type="button" class="studio-back" @click="goBack"><AppIcon name="back" :size="14" /> 返回</button>
            <h1 class="studio-name">{{ store.name || '未命名模板' }}</h1>
            <p class="studio-crumbs">
              <span>实验模板</span><span class="sep">/</span>
              <span>草稿 r{{ store.draftRevision }}</span><span class="sep">/</span>
              <span class="save-state" :class="{ dirty: store.dirty, conflict: store.conflict }" role="status" aria-live="polite">{{ saveText }}</span>
            </p>
          </div>
          <div class="toolbar-right">
            <button type="button" class="tb-btn" @click="loadHistory">历史版本</button>
            <button
              v-if="store.lessonId || store.moduleId"
              type="button" class="tb-btn" data-action="open-settings" :aria-expanded="showLabPanel"
              @click="openSettings()"
            >实验设置{{ labDirty ? ' · 未保存' : '' }}</button>
            <button v-else type="button" class="tb-btn" :class="{ active: showEnvPanel }" :aria-expanded="showEnvPanel" @click="showEnvPanel ? (showEnvPanel = false) : openEnvPanel()" title="运行环境与导入规则">环境{{ selectedEnv ? `：${selectedEnv.display_name} v${selectedEnv.version_number}` : '' }}</button>
            <button type="button" class="tb-btn tb-btn-accent" :class="{ active: store.studentPreview }" :aria-pressed="store.studentPreview" @click="togglePreview">{{ store.studentPreview ? '退出学生预览' : '学生预览' }}</button>
          </div>
        </header>

        <div class="studio-tabs" role="tablist" aria-label="实验编辑视图">
          <button type="button" class="studio-tab" role="tab" :aria-selected="activeTab === 'content'" :class="{ 'is-active': activeTab === 'content' }" @click="selectTab('content')">编辑内容</button>
          <button type="button" class="studio-tab" role="tab" :aria-selected="activeTab === 'reference'" :class="{ 'is-active': activeTab === 'reference' }" @click="selectTab('reference')">参考解答</button>
          <button type="button" class="studio-tab" role="tab" :aria-selected="activeTab === 'data'" :class="{ 'is-active': activeTab === 'data' }" @click="selectTab('data')">教学数据</button>
          <div class="studio-tools">
            <label class="studio-tool-link">导入<input type="file" accept=".ipynb,.zip" class="hidden-input" aria-label="导入 Notebook" :disabled="store.saving || store.conflict" @change="onFileChange" /></label>
            <button type="button" class="studio-tool-link" :disabled="exporting || store.saving || store.conflict" @click="exportDraft()">导出</button>
            <TeacherActionMenu
              :items="[{ key: 'save', label: '保存草稿', disabled: store.saving || store.conflict }, { key: 'history', label: '查看历史版本' }]"
              label="更多操作"
              trigger-text="更多"
              icon="more"
              trigger-class="studio-tool-link"
              @select="onMoreSelect"
            />
          </div>
        </div>

        <div v-if="showEnvPanel" class="wizard-side-summary" style="margin-top:14px">
          <h3 style="margin:0 0 10px;font:600 17px/1.4 var(--ta-title-font)">环境设置</h3>
          <div class="wizard-grid">
            <div>
              <label class="wizard-field"><span>运行环境</span><select v-model="envDraftId" class="wizard-select" aria-label="运行环境"><option :value="null">未选择</option><option v-for="option in envOptions" :key="option.environment_version_id" :value="option.environment_version_id">{{ option.display_name }} v{{ option.version_number }}（最低内存 {{ option.minimum_memory_mb || '—' }} MB）</option></select></label>
              <p v-if="!envOptions.length" class="wizard-error">暂无可用环境，请联系管理员</p>
            </div>
            <label class="wizard-field">
              <span>导入规则</span>
              <select v-model="envDraftPolicy" class="wizard-select" aria-label="导入规则">
                <option value="unrestricted">不限制（学生可导入任何库）</option>
                <option value="restricted">限定白名单（教学规则）</option>
              </select>
            </label>
          </div>
          <div v-if="envDraftPolicy === 'restricted'" class="wizard-pills" style="margin-top:10px">
            <label v-for="name in envImportCandidates" :key="name" class="wizard-check"><input type="checkbox" :checked="envDraftAllowed.includes(name)" @change="toggleEnvDraftImport(name)" /><span>{{ name }}</span></label>
            <p v-if="!envImportCandidates.length" class="wizard-help">当前环境未提供教学库，可留空白名单（仅标准库）</p>
          </div>
          <p v-if="envMismatch" class="wizard-error">{{ envMismatch }}</p>
          <div class="studio-inline-actions">
            <button type="button" class="tb-btn" @click="showEnvPanel = false">取消</button>
            <button type="button" class="tb-btn tb-btn-accent" @click="applyEnvSettings">应用（保存后生效）</button>
          </div>
        </div>

        <div v-if="store.conflict" class="conflict-banner" role="alert">
          <span>{{ store.conflictMessage }}</span>
          <button type="button" class="conflict-reload" @click="init">刷新</button>
        </div>

        <div v-if="envDependencyWarning" class="ta-alert is-warning studio-dep-warning" role="alert" data-testid="studio-env-warning">
          <span>{{ envDependencyWarning }}</span>
          <button
            type="button"
            class="ta-link"
            @click="store.lessonId || store.moduleId ? openSettings('', 1) : openEnvPanel()"
          >切换运行环境</button>
        </div>

        <div v-if="templateBindingWarning" class="ta-alert is-warning studio-binding-warning" role="status" data-testid="studio-binding-warning">
          <span>{{ templateBindingWarning }}</span>
        </div>

        <template v-if="activeTab === 'content'">
          <div v-if="store.studentPreview" class="preview-notice" role="status">学生预览视角 — 隐藏格不显示，学生只读的单元格不可编辑；这是学生将会看到的起始内容，不会发布模板。</div>
          <div v-else-if="store.lessonId || store.moduleId" class="wizard-help" style="margin-top:14px">编辑内容（草稿）— 教师可编辑模板；点击“运行”只会在当前草稿中试运行，不是正式参考试跑。</div>
          <div v-if="store.description" class="wizard-help" style="margin-top:6px">{{ store.description }}</div>

          <div
            v-for="cell in visibleCells"
            :key="cell.id"
            class="cell-editor-wrapper"
            :class="{ armed: armedCellId === cell.id, dragging: draggingCellId === cell.id }"
            :data-cell-id="cell.id"
            :ref="(el) => setCellEl(el, cell.id)"
          >
            <div v-if="!store.studentPreview" class="cell-toolbar cell-heading">
              <button
                class="cell-drag-handle"
                :class="{ armed: armedCellId === cell.id || draggingCellId === cell.id }"
                type="button"
                aria-label="按住拖动排序"
                title="按住拖动排序"
                @pointerdown="onDragPointerDown($event, cell.id)"
              ><AppIcon name="drag" :size="14" /></button>
              <span class="cell-index">{{ cellIndex(cell) }}</span>
              <h2 class="cell-heading-title">{{ cellTitle(cell) }}</h2>
              <span class="cell-flags">
                <span v-if="cell.type === 'code' && cell.source_hidden" class="cell-flag is-hidden">隐藏格</span>
                <span v-if="cell.type === 'markdown' && cell.student_editable === true" class="cell-flag is-editable">实验报告 · 学生填写</span>
                <span v-if="cell.type === 'markdown' && cell.student_editable !== true" class="cell-flag">讲解</span>
              </span>
              <div class="cell-actions">
                <button
                  v-if="cell.type === 'markdown'"
                  type="button" class="cell-action-btn is-plain-text"
                  @click="handleMarkdownEdit(cell.id)"
                >{{ editingMarkdownCell === cell.id ? '完成编辑' : '编辑讲解' }}</button>
                <template v-else>
                  <button
                    type="button" class="cell-action-btn cell-run-btn"
                    :disabled="cell.source_hidden || store.runningCellId !== null || store.conflict"
                    :title="cell.source_hidden ? '隐藏格不参与试运行' : '运行当前草稿（自动等待最新修改保存后再运行）'"
                    @click="handleRun(cell.id)"
                  >{{ runButtonLabel(cell.id) }}</button>
                  <button
                    v-if="store.runningCellId === cell.id"
                    type="button" class="cell-action-btn cell-cancel-run-btn"
                    @click="handleCancelRun"
                  >取消</button>
                </template>
                <TeacherActionMenu
                  :items="insertItems"
                  label="插入内容块"
                  trigger-text="插入"
                  icon="chevron-down"
                  trigger-class="cell-action-btn"
                  :disabled="store.saving || store.conflict"
                  @select="onInsertSelect(cell, $event)"
                />
                <TeacherActionMenu
                  :items="cellMenuItems(cell)"
                  :label="`更多操作：${cellTitle(cell)}`"
                  trigger-text="更多"
                  icon="more"
                  trigger-class="cell-action-btn"
                  :disabled="store.saving || store.conflict"
                  @select="onCellMenuSelect(cell, $event)"
                />
              </div>
            </div>

            <template v-if="cell.type === 'markdown'">
              <div v-if="editingMarkdownCell === cell.id && !store.studentPreview" class="md-editor-wrap">
                <textarea :value="markdownEditSource" class="md-textarea" placeholder="Markdown 内容…" rows="6" aria-label="Markdown 内容" @input="markdownEditSource = $event.target.value; handleUpdateSource(cell.id, $event.target.value)"></textarea>
                <div class="md-editor-bar">
                  <span class="wizard-help" style="margin-right:auto">支持 Markdown；带“学生填写”的块会作为实验报告展示给学生。</span>
                  <button type="button" class="tb-btn tb-btn-sm" @click="handleMarkdownEdit(cell.id)">完成</button>
                </div>
              </div>
              <div v-else class="md-show-wrap" @dblclick="!store.studentPreview && handleMarkdownEdit(cell.id)">
                <MarkdownCell :cell="{ ...cell, source: cell.source || '', rendered_html: '' }" :chrome="false" />
                <button v-if="!store.studentPreview && cell.id !== editingMarkdownCell" type="button" class="md-edit-hint" @click="handleMarkdownEdit(cell.id)">双击或点击编辑</button>
              </div>
            </template>
            <div v-else class="cell-code-shell">
              <div class="cell-code-meta">
                <span>Python</span><span>/</span>
                <span class="meta-flag" :class="{ 'is-hidden': cell.source_hidden }">{{ cell.source_hidden ? '隐藏初始化格 · 学生不可见' : (cell.student_editable === false ? '学生只读' : '学生可编辑') }}</span>
                <span v-if="cell.student_editable === false && !cell.source_hidden" class="meta-flag">只读</span>
                <span v-if="store.runState?.cellId === cell.id && store.runState.revision" class="meta-flag" role="status">
                  草稿第 {{ store.runState.revision }} 版{{ store.runState.stage === 'completed' ? ' · 运行完成' : '' }}
                </span>
              </div>
              <div
                v-if="cellRunBanner(cell.id)"
                class="cell-run-status"
                :class="cellRunBanner(cell.id).tone"
                :role="cellRunBanner(cell.id).active ? 'status' : 'alert'"
                aria-live="polite"
              >
                <span class="cell-run-status-text">{{ cellRunBanner(cell.id).text }}</span>
                <div class="cell-run-status-actions">
                  <button
                    v-if="cellRunBanner(cell.id).canCancel"
                    type="button"
                    class="tb-btn tb-btn-sm"
                    @click="handleCancelRun"
                  >取消运行</button>
                  <button
                    v-if="cellRunBanner(cell.id).canRetry"
                    type="button"
                    class="tb-btn tb-btn-sm tb-btn-accent"
                    @click="handleRetryRun(cell.id)"
                  >重试</button>
                  <button
                    v-if="cellRunBanner(cell.id).canReset"
                    type="button"
                    class="tb-btn tb-btn-sm"
                    @click="handleResetAndRetryRun(cell.id)"
                  >重置内核并重试</button>
                  <button
                    v-if="!cellRunBanner(cell.id).active"
                    type="button"
                    class="cell-run-dismiss"
                    aria-label="关闭运行状态提示"
                    @click="store.clearRunNotice?.()"
                  >✕</button>
                </div>
              </div>
              <CodeCell
                :cell="{ id: cell.id, type: 'code', source: cell.source, outputs: cell._previewOutputs || null, student_editable: cell.student_editable !== false }"
                :execution-count="cell._previewOutputs?.execution_count ?? null"
                :disabled="cell.source_hidden || store.studentPreview || (store.runningCellId !== null && store.runningCellId !== cell.id)"
                :readonly="store.studentPreview && cell.student_editable === false"
                :is-executing="store.runningCellId === cell.id"
                :chrome="false"
                @execute="handleRun"
                @update:source="handleUpdateSource"
              />
            </div>
          </div>

          <div v-if="visibleCells.length === 0 && !loading" class="studio-empty">
            <p>暂无内容块。可以添加讲解或代码格，或导入 .ipynb / .zip。</p>
            <div class="empty-actions">
              <button type="button" class="tb-btn" @click="addCell('markdown')">+ 添加讲解</button>
              <button type="button" class="tb-btn" @click="addCell('code')">+ 添加代码</button>
            </div>
          </div>

          <div v-if="lastDeleted" class="undo-bar" role="status" aria-live="polite">
            <span>已删除内容块「{{ cellDisplayTitle(lastDeleted.cell, lastDeleted.index) }}」</span>
            <button type="button" class="tb-btn tb-btn-sm" @click="undoDelete">撤销</button>
          </div>

          <footer v-if="!store.studentPreview" class="studio-footer">
            <div class="studio-footer-left">
              <button type="button" class="wizard-btn-text" @click="addCell('markdown')">＋ 添加内容块（讲解）</button>
              <button type="button" class="wizard-btn-text" @click="addCell('code')">＋ 添加代码格</button>
            </div>
            <div class="studio-footer-right">
              <button type="button" class="tb-btn" :disabled="store.saving || store.conflict" @click="handleSaveClicked">保存草稿</button>
              <button type="button" class="tb-btn tb-btn-accent" :disabled="store.saving || store.conflict" @click="confirmPublish">发布模板</button>
            </div>
          </footer>
          <footer v-else class="studio-footer">
            <div class="studio-footer-left"><span class="wizard-help">正在学生预览；退出预览后可继续编辑并保存草稿。</span></div>
            <div class="studio-footer-right"><button type="button" class="tb-btn" @click="togglePreview">退出学生预览</button></div>
          </footer>
        </template>

        <section v-else-if="activeTab === 'reference'" class="studio-panel" aria-label="参考解答">
          <h2 class="studio-panel-title">参考解答 <span class="ta-badge is-warn">教师可见</span></h2>
          <p class="studio-panel-note">参考解答用于参考试跑与分关配对，不会显示给学生，也不会作为学生起始代码；修改参考解答后需要重新参考试跑。</p>
          <p v-if="referenceLoading" role="status" class="wizard-help">正在读取参考解答…</p>
          <div v-else-if="referenceError" class="wizard-alert is-danger" role="alert">
            {{ referenceError }}
            <div class="wizard-banner-actions"><button type="button" class="wizard-btn wizard-btn-sm" @click="loadReference">重新加载</button></div>
          </div>
          <template v-else-if="referenceCells && referenceCells.length">
            <div v-for="(cell, index) in referenceCells" :key="cell.id || index" class="reference-block">
              <div class="reference-block-head"><strong>{{ cell.id || `参考代码格 ${index + 1}` }}</strong><span class="wizard-help">{{ cell.type === 'markdown' ? '讲解' : 'Python 参考实现' }}</span></div>
              <pre>{{ cell.source || '' }}</pre>
            </div>
          </template>
          <div v-else class="studio-empty" style="margin-top:12px">
            <p>尚未设置参考解答。<span v-if="store.lessonId || store.moduleId">可在实验设置的“确认与试跑”中配置参考实现。</span></p>
          </div>
          <div class="studio-inline-actions">
            <button type="button" class="tb-btn" :disabled="referenceLoading" @click="loadReference"><AppIcon name="refresh" :size="16" />刷新参考解答</button>
            <button v-if="store.lessonId || store.moduleId" type="button" class="tb-btn tb-btn-accent" @click="openSettings('publishing')"><AppIcon name="settings" :size="16" />确认与试跑</button>
          </div>
        </section>

        <section v-else class="studio-panel" aria-label="教学数据">
          <h2 class="studio-panel-title">教学数据</h2>
          <p class="studio-panel-note">Notebook 数据通过只读 /course 路径提供；学生生成的模型与文件请写入 /work。数据变更需保存并重新参考试跑。</p>
          <p v-if="dataLoading" role="status" class="wizard-help">正在读取教学数据设置…</p>
          <div v-else-if="dataError" class="wizard-alert is-danger" role="alert">
            {{ dataError }}
            <div class="wizard-banner-actions"><button type="button" class="wizard-btn wizard-btn-sm" @click="loadDataConfig">重试</button></div>
          </div>
          <template v-else-if="dataConfig && dataConfig.task_type === 'notebook'">
            <p class="wizard-help" style="margin-bottom:10px">{{ dataDraftId ? `当前数据集 #${dataDraftId}` : '当前使用 Notebook 内置数据' }}{{ dataBaseStatus === 'published' ? ' · 来自已发布评测配置，保存会创建新的评测草稿' : '' }}</p>
            <NotebookDatasetPanel v-if="notebookDataOpened" v-model="dataDraftId" :cells="store.sortedCells" :disabled="dataSaving" @apply-source="handleDataApplySource" />
            <div class="data-panel-actions">
              <span class="ta-help">保存教学数据只会更新数据集配置；Notebook 的路径建议修改仍需保存草稿。</span>
              <button type="button" class="tb-btn" :disabled="dataSaving || !dataDirty" @click="dataDraftId = dataConfig.dataset_id ?? null; dataDirty = false">重置</button>
              <button type="button" class="tb-btn tb-btn-accent" :disabled="dataSaving || !dataDirty" @click="saveDataConfig">{{ dataSaving ? '保存中…' : '保存教学数据' }}</button>
            </div>
          </template>
          <div v-else-if="dataConfig" class="studio-empty" style="margin-top:12px">
            <p>当前实验类型为模型实验，请在“实验设置 → 实验任务”中管理数据集。</p>
            <button v-if="store.lessonId || store.moduleId" type="button" class="tb-btn" @click="openSettings()">去实验设置</button>
          </div>
          <div v-else class="studio-empty" style="margin-top:12px">
            <p>尚未保存自动评测配置，暂无教学数据集。你仍可使用 Notebook 内置数据。</p>
            <button v-if="store.lessonId || store.moduleId" type="button" class="tb-btn" @click="openSettings()">去实验设置</button>
          </div>
        </section>
      </div>
    </div>

    <!-- 版本历史 -->
    <div v-if="showHistory" class="modal-overlay" @click.self="showHistory = false">
      <div class="modal-content history-modal" role="dialog" aria-modal="true" aria-label="版本历史" @keydown.esc="showHistory = false">
        <div class="modal-header"><h3>版本历史</h3><button type="button" class="modal-close" aria-label="关闭版本历史" @click="showHistory = false">✕</button></div>
        <div class="modal-body">
          <p v-if="historyLoading" role="status">正在加载版本历史…</p>
          <div v-else-if="historyFailed" role="alert">
            版本历史加载失败。
            <button class="tb-btn" type="button" @click="loadHistory">重新加载历史</button>
          </div>
          <p v-else-if="history.length === 0" class="text-secondary">暂无已发布版本</p>
          <div v-for="v in history" :key="v.id" class="history-item">
            <span class="version-num">v{{ v.version_number }}</span>
            <span class="version-env">{{ envName(v.environment_version_id) }}</span>
            <span class="version-sha">{{ (v.sha256 || '').slice(0, 12) }}</span>
            <span class="version-date">{{ parseApiDateTime(v.published_at).toLocaleString() }}</span>
            <button type="button" class="tb-btn tb-btn-sm" @click="store.exportVersion(v.id)">导出</button>
          </div>
        </div>
      </div>
    </div>

    <!-- 发布模板确认：与“发布实验评测”是两个独立动作 -->
    <div v-if="showPublishDialog" class="modal-overlay" @click.self="showPublishDialog = false">
      <div class="modal-content publish-modal" role="dialog" aria-modal="true" aria-label="发布实验模板" @keydown.esc="showPublishDialog = false">
        <div class="modal-header">
          <h3>发布实验模板？</h3>
          <button type="button" class="modal-close" aria-label="关闭发布" :disabled="publishBusy" @click="showPublishDialog = false">✕</button>
        </div>
        <div class="modal-body">
          <p class="publish-summary">{{ publishMessage }}</p>
          <p v-if="envDependencyWarning" class="ta-alert is-warning" role="alert">{{ envDependencyWarning }}</p>
          <div class="run-config">
            <label class="rc-field">
              <span class="rc-label">单格执行超时（秒）</span>
              <input v-model.number="publishTimeout" type="number" min="10" max="1800" step="10" aria-label="单格执行超时秒数" />
            </label>
            <label class="rc-field">
              <span class="rc-label">内核空闲回收（分钟）</span>
              <input v-model.number="publishIdleMinutes" type="number" min="5" max="120" step="1" aria-label="内核空闲回收分钟数" />
            </label>
            <p v-if="publishConfigError" class="rc-error" role="alert">{{ publishConfigError }}</p>
            <p v-else-if="publishError" class="rc-error" role="alert">{{ publishError }}</p>
            <p class="rc-hint">发布后锁定本次 Notebook 模板版本，调整需发布新版本；已有实验继续使用原版本配置。此操作只发布模板，不会自动发布新的自动评测版本或整班重评——自动评测请在“实验设置”中完成参考试跑并单独发布。</p>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="tb-btn" :disabled="publishBusy" @click="showPublishDialog = false">取消</button>
          <button type="button" class="tb-btn tb-btn-accent" :disabled="publishBusy || !!publishConfigError" @click="doPublish">{{ publishBusy ? '处理中…' : '发布模板' }}</button>
        </div>
      </div>
    </div>
  </div>

  <div v-if="importing" class="modal-overlay exp-studio exam-a01" role="status">
    <p class="modal-content" style="padding:20px">正在导入模板，请稍候…</p>
  </div>
  <ConfirmDialog
    v-if="confirmExport && !showLeaveDialog"
    title="保存最新修改后导出？"
    message="当前草稿有未保存的修改。导出前需要先保存到服务器。"
    confirm-text="保存并导出"
    @confirm="exportDraft(true)"
    @cancel="confirmExport = false"
  />
  <ConfirmDialog
    v-if="pendingImport && !showLeaveDialog"
    title="替换当前草稿？"
    message="导入会替换当前草稿，未保存的修改将丢失。"
    confirm-text="替换草稿"
    danger
    @confirm="importFile"
    @cancel="pendingImport = null"
  />
  <ConfirmDialog
    v-if="showLeaveDialog"
    title="有未保存的修改"
    message="确定离开吗？未保存的内容将丢失。"
    confirm-text="离开"
    cancel-text="取消"
    @confirm="onConfirmLeave"
    @cancel="onCancelLeave"
  />
</template>

<style scoped>
/* Layout and A01 vocabulary live in experimentA01.css; only local layout glue here. */
.exp-studio .cell-editor-wrapper { min-width: 0; }
.exp-studio .studio-editor { min-width: 0; }
.exp-studio .studio-tools :deep(.ta-action-menu-anchor) { display: inline-flex; }
.exp-studio .cell-actions :deep(.ta-action-menu-anchor) { display: inline-flex; }
.exp-studio .studio-side :deep(.ta-action-menu-anchor) { display: inline-flex; }
.exp-studio .md-show-wrap :deep(.markdown-cell) { border: 0; padding: 0; background: transparent; }
.exp-studio .cell-cancel-run-btn { color: var(--ta-warn, #9a5a16); }
.exp-studio .cell-run-status {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 12px;
  padding: 9px 14px; border-bottom: 1px solid var(--ta-line, #e1e4df); font-size: 13px; line-height: 1.5;
}
.exp-studio .cell-run-status.is-info { background: var(--ta-info-bg, #edf4fa); color: #274a70; }
.exp-studio .cell-run-status.is-warning { background: var(--ta-warm, #fff6df); color: #6d4a17; }
.exp-studio .cell-run-status.is-danger { background: var(--ta-danger-bg, #faeae6); color: #7a3028; }
.exp-studio .cell-run-status-text { flex: 1 1 220px; min-width: 0; }
.exp-studio .cell-run-status-actions { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 6px; flex: none; }
.exp-studio .cell-run-dismiss {
  border: 0; background: transparent; color: inherit; opacity: .7; padding: 2px 6px; font-size: 13px;
}
.exp-studio .cell-run-dismiss:hover { opacity: 1; }
</style>
