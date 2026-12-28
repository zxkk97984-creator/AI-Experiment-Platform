<script setup>
// 构建任务 tab：任务列表 + 2 秒轮询 + 脱敏日志抽屉（<pre> 纯文本）+ 失败重试
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import WsDrawer from '../../workspace/WsDrawer.vue'
import WsSelect from '../../workspace/WsSelect.vue'
import { environmentsAPI } from '../../../api/environments.js'
import { useAppStore } from '../../../stores/app.js'
import { formatDateTime } from '../../../utils/format.js'
import { statusBadge } from '../../../utils/status.js'
import { createLatestRequestGuard } from '../../../utils/latestRequest.js'

const emit = defineEmits(['open-profiles'])
const app = useAppStore()

const builds = ref([])
const loading = ref(true)
const statusFilter = ref('')
const activeLog = ref(null)
const logText = ref('')
const logLoading = ref(false)
const retryingId = ref(null)

const buildsRequest = createLatestRequestGuard()
const logRequest = createLatestRequestGuard()
let buildsPending = false

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'queued', label: '排队中' },
  { value: 'building', label: '构建中' },
  { value: 'succeeded', label: '成功' },
  { value: 'failed', label: '失败' },
  { value: 'timed_out', label: '超时' },
]

const BUILD_STATUS_MAP = {
  queued: { label: '排队中', color: 'info' },
  building: { label: '构建中', color: 'primary' },
  succeeded: { label: '成功', color: 'primary' },
  failed: { label: '失败', color: 'danger' },
  timed_out: { label: '超时', color: 'danger' },
}

const PHASE_LABELS = {
  queued: '等待调度',
  resolving: '解析依赖',
  building: '构建镜像',
  verifying: '校验环境',
  done: '已完成',
}

const hasActive = computed(() => (
  builds.value.some((b) => b.status === 'queued' || b.status === 'building')
))

const filteredBuilds = computed(() => (
  statusFilter.value
    ? builds.value.filter((b) => b.status === statusFilter.value)
    : builds.value
))

function fmtTime(value) {
  if (!value) return '—'
  return formatDateTime(value, { seconds: true })
}

function phaseLabel(phase) {
  if (!phase) return ''
  return PHASE_LABELS[phase] || phase
}

function jobTitle(job) {
  if (!job) return ''
  const base = job.profile_display_name || `版本 #${job.environment_version_id}`
  return job.version_number ? `${base} v${job.version_number}` : base
}

async function fetchBuilds() {
  const request = buildsRequest.begin()
  buildsPending = true
  try {
    const res = await environmentsAPI.listBuilds(100)
    if (buildsRequest.isLatest(request)) builds.value = res.data || []
  } catch {
    if (buildsRequest.isLatest(request)) app.showToast('加载失败', 'error')
  } finally {
    if (buildsRequest.isLatest(request)) {
      buildsPending = false
      loading.value = false
    }
  }
}

async function openLog(job) {
  const request = logRequest.begin()
  // 切换任务时立即清空上一次日志，避免跨任务闪现。
  activeLog.value = job
  logText.value = ''
  logLoading.value = true
  try {
    const res = await environmentsAPI.getBuildLog(job.id)
    if (logRequest.isLatest(request)) logText.value = res.data?.log_text || ''
  } catch {
    if (logRequest.isLatest(request)) logText.value = '日志加载失败'
  } finally {
    if (logRequest.isLatest(request)) logLoading.value = false
  }
}

function closeLog() {
  logRequest.invalidate()
  activeLog.value = null
  logText.value = ''
  logLoading.value = false
}

function canRetry(job) {
  if (!['failed', 'timed_out'].includes(job?.status)) return false
  return job?.capabilities ? job.capabilities.can_retry === true : true
}

async function handleRetry(job) {
  if (!job || !canRetry(job) || retryingId.value !== null) return
  retryingId.value = job.id
  try {
    await environmentsAPI.retryBuild(job.id)
    app.showToast('已重新入队', 'success')
    fetchBuilds()
  } catch (e) {
    app.showToast(e.response?.data?.detail?.message || '重试失败', 'error')
  } finally {
    retryingId.value = null
  }
}

async function copyLog() {
  if (!logText.value) return
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(logText.value)
      app.showToast('已复制脱敏构建日志', 'success')
    }
  } catch {
    app.showToast('复制失败', 'error')
  }
}

// 有进行中任务时每 2 秒轮询；组件卸载/切页后立即停止 timer。
let timer = null
function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}
watch(hasActive, (active) => {
  stopPolling()
  if (active) {
    timer = setInterval(() => {
      if (!buildsPending) fetchBuilds()
    }, 2000)
  }
})

onMounted(fetchBuilds)
onBeforeUnmount(() => {
  buildsRequest.invalidate()
  logRequest.invalidate()
  stopPolling()
})
</script>

<template>
  <div class="panel">
    <div class="ws-toolbar">
      <div class="status-select">
        <WsSelect
          v-model="statusFilter"
          :options="STATUS_OPTIONS"
          :min-width="152"
          aria-label="按构建状态筛选"
        />
      </div>
      <span v-if="hasActive" class="ws-help">存在进行中任务，每 2 秒自动刷新。</span>
      <button type="button" class="ws-btn ws-btn-sm ws-toolbar-end" @click="fetchBuilds">
        <AppIcon name="refresh" :size="14" aria-hidden="true" />刷新
      </button>
    </div>

    <div v-if="loading" class="skel-list" aria-busy="true">
      <div v-for="i in 4" :key="i" class="skel-row"></div>
    </div>
    <div v-else-if="!filteredBuilds.length" class="ws-empty">
      <strong>{{ statusFilter ? '没有符合状态的构建任务' : '暂无构建任务' }}</strong>
      <p>{{ statusFilter ? '切换上方状态筛选查看其他记录。' : '在环境档位中保存草稿并提交构建后，任务会显示在此处。' }}</p>
      <button v-if="statusFilter" type="button" class="ws-btn ws-btn-sm" @click="statusFilter = ''">查看全部</button>
    </div>
    <template v-else>
      <div class="ws-table-wrap" tabindex="0" role="region" aria-label="构建任务列表">
        <table class="ws-table is-stackable">
          <thead>
            <tr>
              <th scope="col">任务</th>
              <th scope="col">档位版本</th>
              <th scope="col">状态</th>
              <th scope="col">尝试</th>
              <th scope="col">开始 / 结束</th>
              <th scope="col">镜像</th>
              <th scope="col" class="is-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="job in filteredBuilds" :key="job.id">
              <td data-label="任务" class="is-numeric">#{{ job.id }}</td>
              <td data-label="档位版本" class="job-name">{{ jobTitle(job) }}</td>
              <td data-label="状态">
                <span class="st-text" :class="`is-${statusBadge(BUILD_STATUS_MAP, job.status).color}`">
                  {{ statusBadge(BUILD_STATUS_MAP, job.status).label }}
                </span>
                <span v-if="job.phase && (job.status === 'building' || job.status === 'queued')" class="phase-tag">
                  {{ phaseLabel(job.phase) }}
                </span>
              </td>
              <td data-label="尝试" class="is-numeric">{{ job.attempt_number }}</td>
              <td data-label="开始 / 结束" class="is-numeric time-cell ws-muted">
                <span>{{ fmtTime(job.started_at) }}</span>
                <span v-if="job.finished_at">{{ fmtTime(job.finished_at) }}</span>
              </td>
              <td data-label="镜像" class="is-numeric ws-muted">
                <span v-if="job.image_digest_short" :title="job.image_digest_short">{{ job.image_digest_short }}</span>
                <span v-else>—</span>
              </td>
              <td data-label="操作" class="is-actions actions-cell">
                <button type="button" class="ws-link log-btn" @click="openLog(job)">日志</button>
                <button
                  v-if="canRetry(job)"
                  type="button"
                  class="ws-link retry-btn"
                  :disabled="retryingId === job.id"
                  @click="handleRetry(job)"
                >
                  {{ retryingId === job.id ? '重试中…' : '重试' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="count-line ws-muted">共 <span class="ws-mono">{{ filteredBuilds.length }}</span> 条</p>
    </template>

    <section class="scope-note">
      <h2>构建与发布</h2>
      <p>构建成功后请核对相应版本的报告。仅在发布完成后，新任务才能选择该版本。</p>
    </section>

    <!-- 日志抽屉：<pre> 纯文本，严禁 v-html (AD60) -->
    <WsDrawer
      :model-value="Boolean(activeLog)"
      :title="activeLog ? `构建日志 #${activeLog.id}` : '构建日志'"
      :subtitle="activeLog ? `${jobTitle(activeLog)} / 第 ${activeLog.attempt_number || 1} 次尝试` : ''"
      :width="560"
      @update:model-value="(val) => !val && closeLog()"
    >
      <div v-if="activeLog" class="drawer-content">
        <div
          v-if="(activeLog.status === 'failed' || activeLog.status === 'timed_out') && (activeLog.error_message || activeLog.error_code)"
          class="ws-alert is-danger"
          role="alert"
        >
          {{ activeLog.error_message || `构建失败（${activeLog.error_code}），请核对依赖配置后重试。` }}
        </div>

        <section class="log-box" aria-label="脱敏构建日志">
          <header class="log-box-head">
            <span>构建记录 · 已脱敏</span>
            <button type="button" class="ws-link" :disabled="logLoading || !logText" @click="copyLog">
              <AppIcon name="copy" :size="14" aria-hidden="true" />复制
            </button>
          </header>
          <pre v-if="logLoading" class="log-text ws-mono" role="status">加载中…</pre>
          <pre v-else class="log-text ws-mono">{{ logText || '暂无日志' }}</pre>
        </section>

        <button
          type="button"
          class="ws-link back-env-link"
          @click="closeLog(); emit('open-profiles')"
        >
          回到依赖设置 <AppIcon name="arrow-right" :size="14" aria-hidden="true" />
        </button>
      </div>

      <template #footer>
        <button type="button" class="ws-btn" @click="closeLog">关闭</button>
        <button
          v-if="activeLog && canRetry(activeLog)"
          type="button"
          class="ws-btn ws-btn-primary"
          :disabled="retryingId === activeLog.id"
          @click="handleRetry(activeLog)"
        >
          {{ retryingId === activeLog.id ? '重试中…' : '重试本次构建' }}
        </button>
      </template>
    </WsDrawer>
  </div>
</template>

<style scoped>
.panel { display: flex; flex-direction: column; gap: 18px; }
.status-select { width: 156px; flex: none; }
.job-name { font-weight: 500; overflow-wrap: anywhere; }
.st-text { font-weight: 500; white-space: nowrap; }
.st-text.is-primary { color: var(--ws-primary); }
.st-text.is-info { color: var(--ws-info); }
.st-text.is-danger { color: var(--ws-danger); }
.st-text.is-muted { color: var(--ws-muted); }
.phase-tag { display: block; margin-top: 2px; font-size: 12px; color: var(--ws-muted); }
.time-cell span { display: block; font-size: 12.5px; white-space: nowrap; }
.actions-cell { white-space: nowrap; }
.actions-cell .ws-link + .ws-link { margin-left: 14px; }
.count-line { margin: 0; font-size: var(--ws-secondary-size); }

.skel-list { border-top: 1px solid var(--ws-border); }
.skel-row { height: var(--ws-row-h); border-bottom: 1px solid var(--ws-border); background: #f4f5f1; }

.scope-note { margin-top: 4px; padding-top: 16px; border-top: 1px solid var(--ws-border); }
.scope-note h2 { margin: 0 0 6px; font-size: 14px; font-weight: 600; }
.scope-note p { margin: 0; color: var(--ws-muted); font-size: var(--ws-secondary-size); }

.drawer-content { display: flex; flex-direction: column; gap: 16px; }
.log-box {
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  overflow: hidden;
  background: var(--ws-canvas);
}
.log-box-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  border-bottom: 1px solid var(--ws-border);
  background: var(--ws-surface-subtle);
  color: var(--ws-muted);
  font-size: var(--ws-secondary-size);
}
.log-text {
  margin: 0;
  padding: 14px;
  max-height: 55dvh;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--ws-ink);
  background: var(--ws-canvas);
}
.back-env-link { align-self: flex-start; font-size: var(--ws-secondary-size); }
</style>
