<script setup>
import { computed, onMounted, ref } from 'vue'
import { labsAPI } from '../../api/labs.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { errorMessage } from './labHelpers.js'
import './labs.css'

const props = defineProps({
  standalone: { type: Boolean, default: false },
})

const guard = createLatestRequestGuard()
const runtime = ref(null)
const loading = ref(false)
const error = ref('')
const updatedAt = ref('')

const gpuDevices = computed(() => (
  Array.isArray(runtime.value?.gpu_devices)
    ? runtime.value.gpu_devices.filter(Boolean)
    : String(runtime.value?.gpu_devices || '').split(',').map((v) => v.trim()).filter(Boolean)
))

const leases = computed(() => (Array.isArray(runtime.value?.leases) ? runtime.value.leases : []))
const showGpuColumn = computed(() => Boolean(runtime.value?.gpu_enabled) || leases.value.some((l) => l.gpu != null))

const numberFmt = new Intl.NumberFormat('zh-CN')
function fmtNum(value) {
  const n = Number(value)
  return Number.isFinite(n) ? numberFmt.format(n) : '—'
}

function leaseKindLabel(kind) {
  if (kind === 'kernel' || kind === 'interactive') return '交互内核'
  if (kind === 'evaluation' || kind === 'eval' || kind === 'validation' || kind === 'check') return '正式评测'
  if (kind === 'training' || kind === 'lab' || kind === 'training_run') return '后台训练'
  return kind ? `后台训练（${kind}）` : '后台训练'
}

function formatClock(date) {
  return date.toTimeString().slice(0, 5)
}

async function load(event) {
  if (event && !event.target.open) return
  const request = guard.begin()
  loading.value = true
  error.value = ''
  try {
    const res = await labsAPI.runtime()
    if (!guard.isLatest(request)) return
    runtime.value = res.data
    updatedAt.value = formatClock(new Date())
  } catch (e) {
    if (!guard.isLatest(request)) return
    error.value = errorMessage(e, '无法读取实验资源状态')
  } finally {
    if (guard.isLatest(request)) loading.value = false
  }
}

defineExpose({ load, loading, updatedAt })

onMounted(() => {
  if (props.standalone) load()
})
</script>

<template>
  <section v-if="standalone" class="rt-standalone" aria-label="实验训练资源与队列">
    <p v-if="loading && !runtime" class="ws-muted" role="status">正在读取资源状态…</p>
    <div v-else-if="error && !runtime" class="ws-alert is-danger rt-error" role="alert">
      <span>{{ error }}</span>
      <button type="button" class="ws-btn ws-btn-sm" @click="load()">重试</button>
    </div>

    <template v-else-if="runtime">
      <div v-if="error" class="ws-alert is-danger rt-error" role="alert">
        <span>刷新失败：{{ error }}（以下为上次成功读取的数据）</span>
        <button type="button" class="ws-btn ws-btn-sm" @click="load()">重试</button>
      </div>

      <div class="rt-strip" role="region" aria-label="队列与能力概览">
        <span class="rt-stat">
          <span class="ws-muted">后台实验</span>
          <strong>{{ runtime.enabled ? '已启用' : '未启用' }}</strong>
        </span>
        <span class="rt-stat">
          <span class="ws-muted">训练并发</span>
          <strong class="ws-mono is-primary">{{ fmtNum(runtime.training_concurrency) }}</strong>
        </span>
        <span class="rt-stat">
          <span class="ws-muted">排队</span>
          <strong class="ws-mono">{{ fmtNum(runtime.queued) }}</strong>
        </span>
        <span class="rt-stat">
          <span class="ws-muted">运行</span>
          <strong class="ws-mono">{{ fmtNum(runtime.running) }}</strong>
        </span>
        <span class="rt-stat">
          <span class="ws-muted">{{ runtime.gpu_enabled ? 'GPU 已启用' : 'GPU 未启用' }}</span>
        </span>
      </div>

      <div class="rt-grid">
        <div class="rt-main">
          <h2 class="ws-section-title">当前租约</h2>
          <div v-if="leases.length" class="ws-table-wrap" tabindex="0" role="region" aria-label="当前资源租约">
            <table class="ws-table is-stackable">
              <thead>
                <tr>
                  <th scope="col">类型</th>
                  <th scope="col">CPU</th>
                  <th scope="col">内存</th>
                  <th scope="col">设备</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(lease, i) in leases" :key="i">
                  <td data-label="类型" class="rt-kind">{{ leaseKindLabel(lease.kind) }}</td>
                  <td data-label="CPU" class="is-numeric">{{ fmtNum(lease.cpus) }} 核</td>
                  <td data-label="内存" class="is-numeric">{{ fmtNum(lease.memory_mb) }} MiB</td>
                  <td data-label="设备" class="is-numeric">
                    {{ showGpuColumn && lease.gpu != null ? `GPU ${lease.gpu}` : 'CPU' }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else class="ws-empty rt-empty">
            <strong>当前没有活跃资源租约</strong>
            <span>有实验内核或后台训练运行时会在此显示占用明细。</span>
          </p>

          <p class="ws-alert rt-note">
            资源额度来自部署配置。配置调整后需要由运维重启相关服务；本页仅展示当前生效的只读值。
          </p>
        </div>

        <aside class="rt-rail" aria-label="生效资源配置">
          <h2 class="ws-section-title">资源配置</h2>
          <dl class="rt-kv">
            <div>
              <dt>CPU 额度</dt>
              <dd class="ws-mono">{{ fmtNum(runtime.total_cpus) }} 核</dd>
            </div>
            <div>
              <dt>总内存</dt>
              <dd class="ws-mono">{{ fmtNum(runtime.total_memory_mb) }} MiB</dd>
            </div>
            <div>
              <dt>交互预留</dt>
              <dd class="ws-mono">{{ fmtNum(runtime.interactive_reserved_memory_mb) }} MiB</dd>
            </div>
            <div>
              <dt>交互内核上限</dt>
              <dd class="ws-mono">{{ fmtNum(runtime.max_kernels) }} 个</dd>
            </div>
            <div v-if="runtime.gpu_enabled">
              <dt>GPU 设备</dt>
              <dd class="ws-mono">{{ gpuDevices.join('、') || '未检测到可用设备' }}</dd>
            </div>
          </dl>
        </aside>
      </div>
    </template>
  </section>

  <section v-else class="lab-panel rt-compact">
    <details @toggle="load">
      <summary>实验训练资源与队列</summary>
      <p class="lab-muted">额度来自部署配置。调整后需由运维重启相关服务；此处显示当前生效值。</p>
      <p v-if="loading" role="status">正在读取资源状态…</p>
      <p v-if="error" class="lab-error" role="alert">{{ error }}</p>
      <template v-if="runtime">
        <p class="lab-notice">后台实验：{{ runtime.enabled ? '已启用' : '未启用' }} · GPU：{{ runtime.gpu_enabled ? '已启用' : '未启用' }}</p>
        <dl class="lab-metrics">
          <div><dt>训练并发</dt><dd>{{ runtime.training_concurrency }}</dd></div>
          <div><dt>CPU 额度</dt><dd>{{ runtime.total_cpus }} 核</dd></div>
          <div><dt>总内存</dt><dd>{{ runtime.total_memory_mb }} MiB</dd></div>
          <div><dt>交互预留内存</dt><dd>{{ runtime.interactive_reserved_memory_mb }} MiB</dd></div>
          <div><dt>交互内核上限</dt><dd>{{ runtime.max_kernels }}</dd></div>
          <div><dt>排队 / 运行</dt><dd>{{ runtime.queued }} / {{ runtime.running }}</dd></div>
        </dl>
        <p v-if="runtime.gpu_enabled" class="lab-muted">GPU 设备：{{ gpuDevices.join('、') || '未检测到可用设备' }}</p>
        <ul v-if="leases.length">
          <li v-for="(lease, i) in leases" :key="i">
            {{ leaseKindLabel(lease.kind) }}：{{ lease.cpus }} 核 · {{ lease.memory_mb }} MiB<span v-if="lease.gpu != null"> · GPU {{ lease.gpu }}</span>
          </li>
        </ul>
      </template>
      <button type="button" class="ws-btn ws-btn-sm" :disabled="loading" @click="load()">刷新资源状态</button>
    </details>
  </section>
</template>

<style scoped>
.rt-standalone { display: flex; flex-direction: column; gap: 22px; }
.rt-error { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.rt-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 12px 28px;
  padding: 14px 0;
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
  font-size: var(--ws-body-size);
}
.rt-stat { display: inline-flex; align-items: baseline; gap: 8px; }
.rt-stat strong { font-size: 17px; font-weight: 600; color: var(--ws-ink); }
.rt-stat strong.is-primary { color: var(--ws-primary); }

.rt-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 310px;
  gap: 32px;
  align-items: start;
}
.rt-main { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.rt-kind { font-weight: 500; }
.rt-empty {
  border-top: 1px solid var(--ws-border);
  border-bottom: 1px solid var(--ws-border);
  margin: 0;
}
.rt-note {
  margin: 4px 0 0;
  border-left-color: var(--ws-muted);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
}
.rt-rail {
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}
.rt-kv { margin: 0; display: flex; flex-direction: column; }
.rt-kv > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border);
}
.rt-kv dt { color: var(--ws-muted); font-size: var(--ws-body-size); }
.rt-kv dd { margin: 0; color: var(--ws-ink); font-size: var(--ws-body-size); text-align: right; overflow-wrap: anywhere; }

@media (max-width: 960px) {
  .rt-grid { grid-template-columns: 1fr; gap: 24px; }
  .rt-rail { padding-left: 0; padding-top: 20px; border-left: 0; border-top: 1px solid var(--ws-border); }
}
</style>
