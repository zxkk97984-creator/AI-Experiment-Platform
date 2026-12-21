<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { labsAPI } from '../../api/labs.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { errorMessage, formatMetric, metricLabels } from './labHelpers.js'

const props = defineProps({ runs: { type: Array, required: true } })
const completed = computed(() => props.runs.filter((run) => ['succeeded', 'completed'].includes(run.status)).slice(0, 5))
const detailsRef = ref(null)
const loaded = ref([])
const loading = ref(false)
const error = ref('')
const guard = createLatestRequestGuard()
let disposed = false

const results = computed(() => loaded.value.map((run) => ({ ...run, last: run.result?.curves?.at(-1) })))

async function load(event) {
  if (event && !event.target.open) return
  if (loading.value || !completed.value.length) return
  const token = guard.begin()
  loading.value = true
  error.value = ''
  try {
    const responses = await Promise.all(completed.value.map((run) => labsAPI.getRun(run.id)))
    if (!disposed && guard.isLatest(token)) {
      loaded.value = responses.map((response) => response.data)
    }
  } catch (e) {
    if (!disposed && guard.isLatest(token)) {
      error.value = errorMessage(e, '实验比较结果加载失败')
    }
  } finally {
    if (!disposed && guard.isLatest(token)) {
      loading.value = false
    }
  }
}

function openAndLoad() {
  if (detailsRef.value) {
    detailsRef.value.open = true
    detailsRef.value.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
  }
  load()
}

onBeforeUnmount(() => {
  disposed = true
  guard.invalidate()
})

defineExpose({ load, openAndLoad })
</script>

<template>
  <details v-if="completed.length > 1" ref="detailsRef" class="lab-compare" @toggle="load">
    <summary class="compare-summary">
      <span>比较实验结果</span>
      <span class="compare-sub">最近 {{ completed.length }} 次已完成任务</span>
    </summary>
    <div class="compare-body">
      <div class="compare-bar">
        <p class="ws-help">对比最近五次已完成任务的训练曲线末轮指标与公开评测结果。</p>
        <button class="ws-btn ws-btn-sm ws-btn-ghost" type="button" :disabled="loading" @click="load()">
          {{ loading ? '刷新中…' : '刷新比较' }}
        </button>
      </div>
      <p v-if="loading && !results.length" class="ws-help" role="status">正在加载结果…</p>
      <p v-if="error" class="ws-alert is-danger" role="alert">{{ error }}</p>
      <div v-if="results.length" class="comparison-grid">
        <article v-for="run in results" :key="run.id" class="compare-card">
          <header class="compare-card-head">
            <strong class="ws-mono">任务 #{{ run.id }}</strong>
            <span class="compare-device">{{ run.device === 'gpu' ? 'GPU' : 'CPU' }}</span>
          </header>
          <dl class="compare-dl">
            <template v-if="run.last">
              <div class="compare-row">
                <dt>训练轮次</dt>
                <dd class="ws-mono">{{ run.last.epoch ?? run.last.step ?? '—' }}</dd>
              </div>
              <div class="compare-row">
                <dt>学习率</dt>
                <dd class="ws-mono">{{ formatMetric(run.last.learning_rate) }}</dd>
              </div>
              <div class="compare-row">
                <dt>训练 / 验证损失</dt>
                <dd class="ws-mono">{{ formatMetric(run.last.train_loss ?? run.last.loss) }} / {{ formatMetric(run.last.val_loss) }}</dd>
              </div>
              <div class="compare-row">
                <dt>训练 / 验证准确率</dt>
                <dd class="ws-mono">{{ formatMetric(run.last.train_accuracy ?? run.last.accuracy) }} / {{ formatMetric(run.last.val_accuracy) }}</dd>
              </div>
            </template>
            <div v-for="(value, key) in run.result?.metrics || {}" :key="key" class="compare-row">
              <dt>{{ metricLabels[key] || key }}</dt>
              <dd class="ws-mono">{{ formatMetric(value) }}</dd>
            </div>
          </dl>
        </article>
      </div>
    </div>
  </details>
</template>

<style scoped>
.lab-compare {
  border-top: 1px solid var(--ws-border, var(--border));
  border-bottom: 1px solid var(--ws-border, var(--border));
  padding: 0;
  margin: 0;
  border-left: 0;
  border-right: 0;
  border-radius: 0;
  background: transparent;
}

.compare-summary {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 0;
  cursor: pointer;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
  list-style: none;
}

.compare-summary::-webkit-details-marker {
  display: none;
}

.compare-sub {
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
  font-weight: 400;
}

.compare-body {
  padding: 4px 0 16px;
}

.compare-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.comparison-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 12px;
}

.compare-card {
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
  overflow: hidden;
}

.compare-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--ws-border, var(--border));
  background: var(--ws-sidebar, #f7f7f3);
  font-size: 13px;
}

.compare-device {
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
}

.compare-dl {
  margin: 0;
  padding: 4px 12px 8px;
}

.compare-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 0;
  border-bottom: 1px solid var(--ws-border-soft, var(--border));
  font-size: 12px;
}

.compare-row:last-child {
  border-bottom: 0;
}

.compare-row dt {
  color: var(--ws-muted, var(--muted));
}

.compare-row dd {
  margin: 0;
  color: var(--ws-ink, var(--fg));
  text-align: right;
  font-variant-numeric: tabular-nums;
}
</style>
