<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from 'vue-router'
import { formatDateTime } from '../../utils/format.js'
import MarkdownCell from './MarkdownCell.vue'
import ReportCell from './ReportCell.vue'
import LabStudentPanel from '../labs/LabStudentPanel.vue'
import CodeCell from './CodeCell.vue'
import StageProgressionPanel from './StageProgressionPanel.vue'
import AppIcon from '../ui/AppIcon.vue'
import { useExperimentStore } from '../../stores/experiment.js'
import { useProgressionStore } from '../../stores/progression.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'

const props = defineProps({
  mode: { type: String, required: true },
  entryId: { type: [String, Number], required: true },
  courseId: { type: [String, Number], default: null },
})

const router = useRouter()
const store = useExperimentStore()
const progression = useProgressionStore()

const loading = ref(true)
const loadError = ref(null)
const showMenu = ref(false)
const labEnabled = ref(false)
const labPanel = ref(null)
const stagePanel = ref(null)
const navigation = createLatestRequestGuard()
let pendingNavigation = null
const notebookRequest = createLatestRequestGuard()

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

const errorView = computed(() => {
  const code = loadError.value?.code
  if (code === 'EXPERIMENT_NOT_RELEASED') {
    return {
      icon: 'lock',
      title: '实验尚未发布',
      hint: '请联系授课教师将本实验发布到本班后再进入。',
      back: '返回课程',
    }
  }
  if (code === 'EXPERIMENT_OUTSIDE_WINDOW') {
    return {
      icon: 'clock',
      title: '不在开放时间',
      hint: '请在教师设置的开放时间内完成实验。',
      back: '返回课程',
    }
  }
  if (code === 'NOT_FOUND' || code === 'LESSON_NOT_FOUND') {
    return {
      icon: 'book',
      title: '资源不存在',
      hint: '该内容可能已被删除或下架。',
      back: '返回上一页',
    }
  }
  if (code === 'FORBIDDEN' || code === 'LESSON_NOT_AVAILABLE' || code === 'COURSE_NOT_AVAILABLE') {
    return {
      icon: 'lock',
      title: '无权访问',
      hint: '请联系授课教师确认选课与发布状态。',
      back: '返回课程',
    }
  }
  return {
    icon: 'warning',
    title: '加载失败',
    hint: '请稍后重试，或返回课程查看其他内容。',
    back: '返回上一页',
  }
})

// 分关模式：未启用时所有判断恒为 false，原整份 Notebook 行为不变。
const staged = computed(() => progression.enabled)
// 自动轮询截止但服务端执行仍在进行：整份作答保持只读（规格 §5.6 / D15）。
const executionPaused = computed(() => Boolean(store.executionPollingPaused))
function cellLocked(cell) {
  return executionPaused.value || (staged.value && (progression.notebookReadonly || progression.isCellLocked(cell.id)))
}
function cellExecuteBlocked(cell) {
  return staged.value && progression.executeBlocked(cell.id)
}
const submitBlocked = computed(() => {
  if (store.submitting) return true
  if (staged.value) return !progression.canSubmit || progression.busy
  return Boolean(store.labEnabled && !labPanel.value?.canSubmit)
})
function runAllCells() {
  if (staged.value) progression.runAll()
  else store.executeAllCells()
}
function cancelRun() {
  if (staged.value) progression.cancelActive()
  else store.cancelExecution()
}
async function submit() {
  if (staged.value) await stagePanel.value?.submitStages()
  else if (labEnabled.value || store.labEnabled) await labPanel.value?.submit()
  else await store.submitExperiment()
}

async function loadNotebook(mode, entryId, courseId, query) {
  const token = notebookRequest.begin()
  const offering = positiveRouteId(query?.offering_id)
  const offeringArgs = offering ? [Number(offering)] : []
  loading.value = true
  loadError.value = null
  showMenu.value = false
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

onMounted(() => loadNotebook(props.mode, props.entryId, props.courseId, router.currentRoute?.value?.query))

// ── 路由保护 ──
// 连续点击只触发一次保存和离开确认，后一次导航也必须等待同一结果。
// 放行只对当前目标生效，不能让后续跳转沿用本次的许可。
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

// 同一路由切换 lesson/module 时重新 load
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

function goBack() {
  const context = store.context
  const path = context?.returnPath || '/student/courses'
  router.push(context?.type === 'lesson' && context.offeringId
    ? { path, query: { offering_id: String(context.offeringId) } }
    : path)
}

// beforeunload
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
  navigation.invalidate()
  notebookRequest.invalidate()
  progression.destroy()
  store.destroy()
})

async function handleRun(cellId) {
  await store.executeCell(cellId)
}

// 版本冲突（旧 REVISION_CONFLICT / 分关 RECORD_REVISION_CONFLICT）：统一提示并引导刷新。
function reloadPage() {
  try { window.location.reload() } catch { /* jsdom/嵌入式环境忽略 */ }
}

function handleUpdateSource(cellId, source) {
  store.updateCellSource(cellId, source)
}
</script>

<template>
  <div v-if="loading" class="player-loading">
    <div class="skeleton-bar" v-for="i in 3" :key="i" :style="{ width: `${70 + i * 10}%` }"></div>
  </div>

  <div v-else-if="loadError" class="player-error">
    <div class="error-icon"><AppIcon :name="errorView.icon" :size="46" /></div>
    <h2 class="error-title">{{ errorView.title }}</h2>
    <p class="error-msg">{{ loadError.message }}</p>
    <p class="error-hint">{{ errorView.hint }}</p>
    <button class="btn btn-secondary btn-sm player-error-back" @click="goBack">
      <AppIcon name="back" :size="14" />{{ errorView.back }}
    </button>
  </div>

  <!-- 明确启用了分关的记录不能因临时断线退回普通编辑器。旧记录仍可探测，
       且进度接口明确回答 enabled: false 时，保留普通实验流程。 -->
  <div v-else-if="store.progressionEnabled && !progression.data" class="player-error" role="alert">
    <h2 class="error-title">暂时无法读取分关进度</h2>
    <p class="error-hint">需要先确认哪些关卡已解锁，才能继续编辑和运行。</p>
    <button
      type="button" class="btn btn-primary btn-sm retry-progression"
      :disabled="progression.loading" @click="progression.refresh()"
    >{{ progression.loading ? '正在加载…' : '重新加载分关进度' }}</button>
    <button type="button" class="btn btn-secondary btn-sm player-error-back" @click="goBack">
      <AppIcon name="back" :size="14" />返回课程
    </button>
  </div>

  <div v-else class="notebook-player">
    <div class="player-topbar">
      <button class="btn-back" @click="goBack" title="返回">
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><path d="M10 3L5 8l5 5"/></svg>
        <span>返回</span>
      </button>

      <div class="topbar-center">
        <h1 class="player-title">{{ store.entryName || 'Notebook' }}</h1>
      </div>

      <div class="topbar-right">
        <span class="save-status" :class="statusClass">
          <span class="status-dot"></span>
          {{ statusText }}
        </span>

        <div class="menu-container">
          <button
            class="btn-icon"
            @click="showMenu = !showMenu"
            :aria-expanded="showMenu"
            aria-haspopup="menu"
            title="更多操作"
          >
            <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor"><circle cx="8" cy="3" r="1.5"/><circle cx="8" cy="8" r="1.5"/><circle cx="8" cy="13" r="1.5"/></svg>
          </button>
          <div v-if="showMenu" class="menu-dropdown" role="menu" @click.self="showMenu = false">
            <button class="menu-item" role="menuitem" @click="runAllCells(); showMenu = false" :disabled="staged ? progression.busy : store.executingCellId !== null">
              ▶ 全部运行
            </button>
            <button class="menu-item" role="menuitem" @click="cancelRun(); showMenu = false" :disabled="staged ? !progression.canCancelActive() : !store.executingCellId">
              ⏹ 中断运行
            </button>
            <button class="menu-item" role="menuitem" @click="store.restartKernel(); showMenu = false">
              ↻ 重启 Kernel
            </button>
            <button class="menu-item" role="menuitem" @click="store.flushSave(); showMenu = false" :disabled="!store.dirty">
              💾 强制保存
            </button>
            <div class="menu-divider"></div>
            <button class="menu-item menu-submit" role="menuitem"
              @click="submit(); showMenu = false"
              :disabled="submitBlocked">
              📤 {{ store.submitting ? '提交中…' : '提交实验' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <p v-if="store.deadline" class="player-desc">提交截止 {{ formatDateTime(store.deadline) }}（{{ store.deadlineSource === 'offering' ? '本班设置' : '共享实验设置' }}）</p>
    <p v-if="store.entryDescription" class="player-desc">{{ store.entryDescription }}</p>

    <div v-if="store.conflict" class="player-conflict" role="alert">
      <span>{{ store.error?.message || '作答已在其他页面更新，请刷新页面后重试' }}</span>
      <button class="btn btn-secondary btn-sm" type="button" @click="reloadPage">刷新页面</button>
    </div>

    <!-- 异步执行状态：运行中 / 内核状态丢失必须显式提示（不把未完成当成完整结果） -->
    <div v-if="!staged && store.kernelStateLost" class="player-exec-alert error" role="alert">
      内核状态已丢失，请从头重新运行全部单元格
    </div>
    <div v-else-if="!staged && store.executionPollingPaused" class="player-exec-alert warning" role="status">
      单元格任务仍在运行，已暂停自动刷新；可点击“继续等待”或刷新页面接续。
      <button class="paused-resume" type="button" @click="store.resumeExecutionPolling()">继续等待执行结果</button>
    </div>
    <div v-else-if="!staged && store.executingCellId" class="player-exec-alert running" role="status">
      正在运行单元格…可随时中断；中断不撤销代码已经产生的修改
    </div>

    <!-- Phase 5：环境提示（学生无需选择/切换/确认，只读展示） -->
    <div v-if="store.environmentSummary" class="player-env">
      <span class="env-dot"></span>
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

    <StageProgressionPanel v-if="staged" ref="stagePanel" @submitted="labPanel?.load()" />
    <LabStudentPanel v-if="store.recordId && store.labEnabled" :staged="staged" :key="store.recordId" ref="labPanel" @enabled="labEnabled = $event" />

    <!-- 提交状态栏 -->
    <div v-if="store.submitAttemptCount > 0 || store.submitting" class="submit-bar">
      <span v-if="store.submitting" class="submit-status submitting">📤 正在提交...</span>
      <span v-else class="submit-status submitted">
        ✅ 最近提交：第 {{ store.submitAttemptCount }} 次
        <span v-if="store.lastSubmitTime">
          （{{ formatDateTime(store.lastSubmitTime, { seconds: true }) }}）
        </span>
      </span>
      <span v-if="store.submissionTotal > 1" class="submit-history-hint">
        | 共 {{ store.submissionTotal }} 次提交记录
      </span>
    </div>

    <div v-if="store.cells.length === 0" class="player-empty">
      <p>暂无内容</p>
    </div>
    <div v-for="cell in store.cells" :key="cell.id" class="cell-wrapper">
      <ReportCell v-if="cell.type === 'markdown' && cell.student_editable" :cell="cell" :readonly="cellLocked(cell)" @update:source="handleUpdateSource" />
      <MarkdownCell v-else-if="cell.type === 'markdown'" :cell="cell" />
      <CodeCell
        v-else-if="cell.type === 'code'"
        :cell="cell"
        :execution-count="cell.outputs?.execution_count ?? null"
        :disabled="cellExecuteBlocked(cell) || (store.executingCellId !== null && store.executingCellId !== cell.id)"
        :readonly="!cell.student_editable || cellLocked(cell)"
        :is-executing="store.executingCellId === cell.id || cell.isRunning === true"
        :check-result="(store.cellCheckResults || {})[cell.id]"
        :notice="(store.executionNotices || {})[cell.id]"
        @execute="handleRun"
        @update:source="handleUpdateSource"
      />
    </div>
  </div>
</template>

<style scoped>
.player-loading { padding: var(--space-6); }
.player-error {
  max-width: 640px; margin: 0 auto; text-align: center;
  padding: var(--space-16) var(--space-6);
}
.error-icon {
  display: grid; place-items: center;
  width: 72px; height: 72px; margin: 0 auto var(--space-4);
  border-radius: 50%; background: var(--surface-sunken); color: var(--muted);
}
.error-title {
  font-size: var(--text-xl); font-weight: 600; color: var(--fg);
  margin: 0 0 var(--space-2);
}
.error-msg {
  font-size: var(--text-sm); color: var(--muted);
  margin: 0 0 var(--space-2);
}
.error-hint {
  color: var(--faint); font-size: var(--text-sm); line-height: var(--lh-body);
  margin: 0 0 var(--space-6);
}
.player-error-back { margin-top: 0; }
.skeleton-bar {
  height: 16px; margin-bottom: var(--space-3);
  background: var(--border); border-radius: var(--radius-sm);
  animation: pulse 1.2s infinite;
}
@keyframes pulse { 0%, 100% { opacity: 0.4; } 50% { opacity: 0.8; } }

.notebook-player { max-width: 900px; margin: 0 auto; }

.player-topbar {
  display: flex; align-items: center; gap: var(--space-3);
  padding: var(--space-2) 0; margin-bottom: var(--space-3);
  border-bottom: 1px solid var(--border);
}
.btn-back {
  display: inline-flex; align-items: center; gap: 4px;
  background: none; border: none; cursor: pointer;
  color: var(--muted); font-size: var(--text-sm);
  white-space: nowrap;
}
.btn-back:hover { color: var(--fg); }
.topbar-center { flex: 1; min-width: 0; }
.player-title {
  font-size: var(--text-lg); font-weight: 600; margin: 0;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.topbar-right { display: flex; align-items: center; gap: var(--space-3); }

.save-status { display: flex; align-items: center; gap: 6px; font-size: var(--text-xs); color: var(--muted); white-space: nowrap; }
.status-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--success); }
.save-status.dirty .status-dot { background: var(--accent); }
.save-status.saving .status-dot { animation: pulse 0.8s infinite; }
.save-status.conflict .status-dot { background: var(--error); }
.save-status.saved .status-dot { background: var(--success); }

/* 菜单容器确保相对定位 */
.menu-container { position: relative; }
.btn-icon {
  background: none; border: 1px solid var(--border); border-radius: var(--radius-sm);
  padding: 4px 8px; cursor: pointer; color: var(--muted);
}
.btn-icon:hover { border-color: var(--border-strong); color: var(--fg); }
.menu-dropdown {
  position: absolute; right: 0; top: calc(100% + 4px); z-index: 10;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--radius-md); box-shadow: var(--shadow-md);
  display: flex; flex-direction: column; min-width: 160px;
}
.menu-item {
  background: none; border: none; padding: 8px 16px; text-align: left;
  cursor: pointer; font-size: var(--text-sm); color: var(--fg);
}
.menu-item:hover { background: var(--surface-subtle); }
.menu-item:disabled { opacity: .4; cursor: not-allowed; }
.menu-divider { border-top: 1px solid var(--border); margin: 4px 0; }
.menu-submit { color: var(--accent); font-weight: 500; }

.submit-bar {
  display: flex; align-items: center; gap: 8px;
  padding: 8px 12px; margin-bottom: var(--space-3);
  background: var(--surface-subtle); border-radius: var(--radius-md);
  font-size: var(--text-xs); color: var(--muted);
  flex-wrap: wrap;
}
.submit-status.submitting { color: var(--accent); }
.submit-status.submitted { color: var(--success); }
.submit-history-hint { opacity: 0.7; }

.player-desc { font-size: var(--text-sm); color: var(--muted); margin-bottom: var(--space-4); }
.player-conflict { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); padding: var(--space-2) var(--space-3); margin-bottom: var(--space-3); border-left: 3px solid var(--danger); border-radius: var(--radius-sm); background: var(--danger-bg); color: var(--danger); font-size: var(--text-sm); }
.player-conflict button { margin-left: auto; }

/* 异步执行状态条 */
.player-exec-alert {
  padding: 10px 14px; margin-bottom: var(--space-3);
  border-radius: var(--radius-md); font-size: var(--text-sm);
}
.player-exec-alert.running { color: var(--accent); background: var(--accent-soft); }
.player-exec-alert.warning { color: var(--warning, var(--accent)); background: var(--warning-bg, var(--accent-soft)); display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); }
.paused-resume { margin-left: auto; border: 1px solid currentColor; border-radius: var(--radius-sm); background: var(--surface); color: inherit; padding: 2px 8px; font: inherit; cursor: pointer; }
.player-exec-alert.error { color: var(--danger); background: var(--danger-bg); font-weight: 600; }

/* Phase 5：学生端环境提示条 */
.player-env {
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  padding: 8px 12px; margin-bottom: var(--space-3);
  background: var(--surface-subtle); border: 1px solid var(--border);
  border-left: 3px solid var(--accent); border-radius: var(--radius-md);
  font-size: var(--text-xs); color: var(--muted);
}
.env-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); flex-shrink: 0; }
.env-name { color: var(--fg); font-weight: 600; white-space: nowrap; }
.env-imports { font-family: var(--font-mono); opacity: 0.85; }
.player-empty { text-align: center; padding: var(--space-12); color: var(--muted); }
.cell-wrapper { margin-bottom: var(--space-3); }

@media (max-width: 768px) {
  .notebook-player { max-width: 100%; padding: 0 var(--space-2); }
  .player-title { font-size: var(--text-base); }
}

@media (max-width: 600px) {
  .player-topbar { display: grid; grid-template-columns: minmax(0, 1fr) auto; }
  .topbar-center { grid-row: 2; grid-column: 1 / -1; }
  .topbar-right { justify-content: flex-end; }
  .btn-back { justify-self: start; }
}

.notebook-player { max-width: 1180px; }
.player-topbar { position: sticky; top: var(--header-height); z-index: 15; padding: 12px 0; background: var(--bg); }
.player-title { font-size: 24px; white-space: normal; overflow-wrap: anywhere; }
.player-description { max-width: 80ch; line-height: 1.7; }
</style>
