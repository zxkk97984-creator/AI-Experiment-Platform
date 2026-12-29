<script setup>
// 共享监控图表：按需加载 ECharts 折线/柱图、提示与缩放模块。
// 每个区块独立处理加载、空态、过期、失败与重试；数据表可作为键盘/读屏替代。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps({
  type: { type: String, default: 'line', validator: v => ['line', 'bar'].includes(v) },
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  categories: { type: Array, default: () => [] },
  series: { type: Array, default: () => [] },
  unit: { type: String, default: '' },
  height: { type: [Number, String], default: 260 },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  emptyText: { type: String, default: '暂无数据' },
  stale: { type: Boolean, default: false },
  staleText: { type: String, default: '数据已过期' },
  ariaLabel: { type: String, default: '' },
  zoom: { type: Boolean, default: true },
  showTable: { type: Boolean, default: true },
})

defineEmits(['retry'])

const chartEl = ref(null)
const tableVisible = ref(false)
const renderFailed = ref('')
let chart = null
let chartElBound = null
let renderSeq = 0
let disposed = false
let resizeObserver = null
let activeIndex = -1
let echartsLoader = null

const empty = computed(() => {
  if (!Array.isArray(props.categories) || props.categories.length === 0) return true
  const rows = Array.isArray(props.series) ? props.series : []
  return rows.length === 0 || rows.every(s => !Array.isArray(s.data) || s.data.every(v => v == null))
})

const chartSummary = computed(() => {
  if (props.ariaLabel) return props.ariaLabel
  const rows = (props.series || []).map(s => `${s.name || '序列'} ${Array.isArray(s.data) ? s.data.length : 0} 个数据点`)
  return `${props.title || '监控图表'}：${rows.join('，') || '无数据'}`
})

const tableColumns = computed(() => (props.series || []).map((s, i) => ({
  key: `${s.name || 'series'}-${i}`,
  name: s.name || `序列 ${i + 1}`,
})))

function tableRows() {
  return (props.categories || []).map((label, rowIndex) => ({
    label,
    values: (props.series || []).map(s => (Array.isArray(s.data) ? s.data[rowIndex] : null)),
  }))
}

function formatValue(value) {
  if (value == null) return '—'
  const num = Number(value)
  if (!Number.isFinite(num)) return String(value)
  const text = Number.isInteger(num) ? String(num) : num.toFixed(2)
  return props.unit ? `${text} ${props.unit}` : text
}

function palette() {
  const fallback = ['#136548', '#3e6a9a', '#9a5a16', '#a23e33', '#6b7280', '#4b5563']
  try {
    const style = getComputedStyle(chartEl.value || document.documentElement)
    const tokens = ['--ws-primary', '--ws-info', '--ws-warning', '--ws-danger', '--ws-muted']
    const found = tokens.map(name => style.getPropertyValue(name).trim()).filter(Boolean)
    return found.length ? [...found, ...fallback] : fallback
  } catch {
    return fallback
  }
}

function loadECharts() {
  if (!echartsLoader) {
    echartsLoader = Promise.all([
      import('echarts/core'),
      import('echarts/charts'),
      import('echarts/components'),
      import('echarts/renderers'),
    ]).then(([core, charts, components, renderers]) => {
      core.use([
        charts.LineChart,
        charts.BarChart,
        components.TooltipComponent,
        components.GridComponent,
        components.LegendComponent,
        components.DataZoomComponent,
        components.AriaComponent,
        renderers.CanvasRenderer,
      ])
      return core
    }).catch((error) => {
      echartsLoader = null
      throw error
    })
  }
  return echartsLoader
}

function buildOptions() {
  const colors = palette()
  const series = (props.series || []).map((item, index) => ({
    name: item.name || `序列 ${index + 1}`,
    type: props.type,
    data: Array.isArray(item.data) ? item.data : [],
    showSymbol: false,
    smooth: false,
    barMaxWidth: 28,
    itemStyle: item.color ? { color: item.color } : undefined,
    lineStyle: props.type === 'line' ? { width: 2 } : undefined,
    areaStyle: props.type === 'line' && (props.series || []).length <= 2 ? { opacity: 0.08 } : undefined,
  }))
  const useZoom = props.zoom && props.categories.length > 12
  return {
    animation: false,
    color: colors,
    aria: { enabled: true, label: { description: chartSummary.value } },
    tooltip: {
      trigger: 'axis',
      confine: true,
      valueFormatter: value => formatValue(value),
    },
    legend: { show: series.length > 1, type: 'scroll', top: 0, textStyle: { fontSize: 12 } },
    grid: { left: 12, right: 16, top: series.length > 1 ? 38 : 16, bottom: useZoom ? 46 : 12,
      outerBoundsMode: 'same', outerBoundsContain: 'axisLabel' },
    xAxis: {
      type: 'category',
      data: props.categories,
      axisLabel: { hideOverlap: true, fontSize: 11 },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      axisLabel: { fontSize: 11, formatter: value => (props.unit ? `${value}${props.unit}` : String(value)) },
      splitLine: { lineStyle: { color: 'rgba(120, 130, 125, 0.18)' } },
    },
    dataZoom: useZoom
      ? [{ type: 'inside', filterMode: 'none' }, { type: 'slider', height: 16, bottom: 6 }]
      : undefined,
    series,
  }
}

async function renderChart() {
  const seq = ++renderSeq
  renderFailed.value = ''
  if (props.loading || props.error || empty.value) {
    if (chart) {
      chart.clear()
      chart.dispose()
      chart = null
    }
    return
  }
  await nextTick()
  const el = chartEl.value
  if (!el || disposed) return
  try {
    const core = await loadECharts()
    if (seq !== renderSeq || disposed || !chartEl.value) return
    if (chart && chartElBound !== el) {
      chart.dispose()
      chart = null
      chartElBound = null
    }
    if (!chart) {
      chart = core.init(el, null, { renderer: 'canvas' })
      chartElBound = el
    }
    chart.setOption(buildOptions(), true)
    activeIndex = -1
    if (typeof ResizeObserver !== 'undefined' && !resizeObserver) {
      resizeObserver = new ResizeObserver(() => { if (chart) chart.resize() })
      resizeObserver.observe(el)
    }
  } catch {
    if (seq !== renderSeq || disposed) return
    if (chart) {
      chart.dispose()
      chart = null
    }
    renderFailed.value = '图表渲染失败'
  }
}

function onKeydown(event) {
  const total = props.categories.length
  if (!chart || total === 0) return
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  if (event.key === 'Home') activeIndex = 0
  else if (event.key === 'End') activeIndex = total - 1
  else if (event.key === 'ArrowLeft') activeIndex = activeIndex <= 0 ? total - 1 : activeIndex - 1
  else activeIndex = activeIndex < 0 || activeIndex >= total - 1 ? 0 : activeIndex + 1
  chart.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: activeIndex })
}

function onResize() {
  if (chart) chart.resize()
}

watch(
  () => [props.categories, props.series, props.type, props.loading, props.error, props.unit],
  () => { renderChart() },
  { deep: true },
)
watch(() => props.zoom, () => renderChart())

onMounted(() => {
  window.addEventListener('resize', onResize)
  renderChart()
})

onBeforeUnmount(() => {
  disposed = true
  renderSeq += 1
  window.removeEventListener('resize', onResize)
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
  if (chart) {
    chart.dispose()
    chart = null
    chartElBound = null
  }
})

defineExpose({ renderChart, chartEl })
</script>

<template>
  <section class="ws-chart" :aria-label="title || '监控图表'">
    <header v-if="title || stale || showTable" class="ws-chart-head">
      <div class="ws-chart-titles">
        <h3 v-if="title" class="ws-chart-title">{{ title }}</h3>
        <p v-if="subtitle" class="ws-chart-subtitle">{{ subtitle }}</p>
      </div>
      <div class="ws-chart-actions">
        <span v-if="stale" class="ws-chart-stale" role="status">{{ staleText }}</span>
        <button
          v-if="showTable && !loading && !error && !empty"
          type="button"
          class="ws-btn ws-btn-sm"
          :aria-pressed="tableVisible"
          @click="tableVisible = !tableVisible"
        >
          {{ tableVisible ? '收起数据表' : '数据表' }}
        </button>
      </div>
    </header>

    <div v-if="loading" class="ws-chart-state" role="status" aria-busy="true">正在加载图表数据…</div>
    <div v-else-if="error" class="ws-chart-state is-error" role="alert">
      <span>{{ error }}</span>
      <button type="button" class="ws-btn ws-btn-sm" @click="$emit('retry')">重试</button>
    </div>
    <div v-else-if="renderFailed" class="ws-chart-state is-error" role="alert">
      <span>{{ renderFailed }}</span>
      <button type="button" class="ws-btn ws-btn-sm" @click="renderChart">重试</button>
    </div>
    <div v-else-if="empty" class="ws-chart-state">{{ emptyText }}</div>
    <template v-else>
      <div
        ref="chartEl"
        class="ws-chart-canvas"
        :style="{ height: typeof height === 'number' ? `${height}px` : height }"
        tabindex="0"
        role="img"
        :aria-label="chartSummary"
        @keydown="onKeydown"
      />
      <div v-if="tableVisible" class="ws-table-wrap" tabindex="0" role="region" :aria-label="`${title || '图表'}数据表`">
        <table class="ws-table ws-chart-table">
          <caption class="ws-sr-only">{{ title || '图表' }}数据表</caption>
          <thead>
            <tr>
              <th scope="col">时间/类别</th>
              <th v-for="col in tableColumns" :key="col.key" scope="col">{{ col.name }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, i) in tableRows()" :key="i">
              <th scope="row">{{ row.label }}</th>
              <td v-for="(value, index) in row.values" :key="index" class="is-numeric">{{ formatValue(value) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </section>
</template>

<style scoped>
.ws-chart {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.ws-chart-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: nowrap;
}
.ws-chart-titles {
  min-width: 0;
  flex: 1 1 auto;
}
.ws-chart-title {
  margin: 0;
  font-family: var(--ws-font-title, Georgia, serif);
  font-size: 16px;
  color: var(--ws-ink, #222a29);
}
.ws-chart-subtitle {
  margin: 2px 0 0;
  font-size: var(--ws-secondary-size, 13px);
  color: var(--ws-muted, #596862);
}
.ws-chart-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}
.ws-chart-stale {
  color: var(--ws-warning, #9a5a16);
  background: var(--ws-warning-bg, #fff6df);
  border: 1px solid var(--ws-warning-line, #e3c98e);
  border-radius: var(--ws-radius, 4px);
  padding: 2px 8px;
  font-size: 12px;
}
.ws-chart-canvas {
  width: 100%;
  min-width: 0;
  border-radius: var(--ws-radius-md, 6px);
  outline: none;
}
.ws-chart-canvas:focus-visible {
  box-shadow: 0 0 0 2px var(--ws-primary, #136548);
}
.ws-chart-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 120px;
  padding: 16px;
  color: var(--ws-muted, #596862);
  text-align: center;
  background: var(--ws-surface-subtle, #f6f6f2);
  border-radius: var(--ws-radius-md, 6px);
}
.ws-chart-state.is-error {
  color: var(--ws-danger, #a23e33);
  background: var(--ws-danger-bg, #faeae6);
}
.ws-chart-table {
  font-size: 13px;
}
.ws-sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}
@media (max-width: 720px) {
  .ws-chart-head {
    flex-direction: column;
  }
  .ws-chart-actions {
    width: 100%;
    justify-content: space-between;
  }
}
</style>
