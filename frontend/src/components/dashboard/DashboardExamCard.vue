<script setup>
// A01 current-exam strip: real exam snapshot, read-only status blocks and the
// proctor entry. Missing counters are shown as “—”, never fabricated as zero.
import { computed } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import DashboardAsyncState from './DashboardAsyncState.vue'
import {
  buildProgressCells,
  displayCount,
  examCountsAria,
  examKindLabel,
  examPhase,
  examScheduleText,
  examUpdatedLabel,
} from './dashboardUi.js'

const props = defineProps({
  exam: { type: Object, default: null },
  counts: {
    type: Object,
    default: () => ({ inProgress: null, submitted: null, notEntered: null }),
  },
  loading: { type: Boolean, default: false },
  error: { type: Boolean, default: false },
  updatedAt: { type: [Number, String, Date], default: null },
})
const emit = defineEmits(['retry', 'proctor'])

const phase = computed(() => examPhase(props.exam, Number(props.updatedAt) || Date.now()))
const kindLabel = computed(() => examKindLabel(props.exam))
const scheduleText = computed(() => examScheduleText(props.exam))
const updatedLabel = computed(() => examUpdatedLabel(props.exam, props.updatedAt))
const progressCells = computed(() => buildProgressCells(props.counts))
const errorText = computed(() => (props.error ? '考试信息加载失败' : false))
</script>

<template>
  <DashboardAsyncState
    :loading="loading"
    :error="errorText"
    :empty="!exam"
    empty-title="暂无考试安排"
    empty-body="当前教学班暂无已发布的考试。"
    @retry="emit('retry')"
  >
    <article v-if="exam" class="exam-card" aria-label="当前考试">
      <div class="exam-row">
        <div class="exam-main">
          <span class="exam-dot" :class="`is-${phase}`" aria-hidden="true"></span>
          <span v-if="!exam.title?.startsWith(kindLabel)" class="exam-kind">{{ kindLabel }}</span>
          <span v-if="phase === 'upcoming'" class="exam-phase is-upcoming">计划考试</span>
          <span v-else-if="phase === 'ended'" class="exam-phase">已结束</span>
          <span v-else-if="phase === 'ongoing'" class="sr-only">进行中</span>
          <strong class="exam-title">{{ exam.title || '未命名考试' }}</strong>
          <span class="exam-schedule">{{ scheduleText }}</span>
        </div>
        <button type="button" class="exam-link" @click="emit('proctor')">
          进入监考 <AppIcon name="arrow-right" :size="17" />
        </button>
      </div>

      <div v-if="progressCells.length" class="exam-progress" role="img" :aria-label="examCountsAria(counts)">
        <span
          v-for="(cell, index) in progressCells"
          :key="`${cell}-${index}`"
          class="exam-cell"
          :class="`is-${cell}`"
        ></span>
      </div>
      <div v-else class="exam-progress-empty">暂无考情数据</div>

      <div class="exam-legend">
        <span class="legend-item"><i class="legend-swatch is-in-progress" aria-hidden="true"></i>作答中 <b>{{ displayCount(counts.inProgress) }}</b></span>
        <span class="legend-item"><i class="legend-swatch is-submitted" aria-hidden="true"></i>已交卷 <b>{{ displayCount(counts.submitted) }}</b></span>
        <span class="legend-item"><i class="legend-swatch is-not-entered" aria-hidden="true"></i>未入场 <b>{{ displayCount(counts.notEntered) }}</b></span>
        <span v-if="updatedLabel" class="legend-updated">{{ updatedLabel }}</span>
      </div>
    </article>
  </DashboardAsyncState>
</template>

<style scoped>
.exam-card { padding: 2px 0 0; color: var(--ta-ink, #222a29); }
.exam-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }
.exam-main { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 12px; min-width: 0; }
.exam-dot { flex: none; align-self: center; width: 7px; height: 7px; border-radius: 50%; background: var(--ta-faint, #8a938f); }
.exam-dot.is-ongoing { background: #b44736; }
.exam-dot.is-upcoming { background: var(--ta-green, #136548); }
.exam-kind { color: #33423e; font-size: 15px; font-weight: 600; }
.exam-phase { display: inline-flex; align-items: center; min-height: 22px; padding: 1px 7px; border-radius: 4px; background: #eef0ec; color: #5c6864; font-size: 12px; }
.exam-phase.is-upcoming { background: var(--ta-selected, #e1ebe3); color: var(--ta-green, #136548); }
.exam-title { font-family: var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); font-size: 16px; font-weight: 700; color: #202827; }
.exam-schedule { color: var(--ta-muted, #66706c); font-size: 13px; font-variant-numeric: tabular-nums; }
.exam-link { flex: none; display: inline-flex; align-items: center; gap: 5px; min-height: 36px; padding: 0 2px; border: 0; background: transparent; color: var(--ta-green, #136548); font: inherit; font-size: 14px; font-weight: 500; white-space: nowrap; }
.exam-link:hover { color: var(--ta-green-hover, #0e5239); text-decoration: underline; text-underline-offset: 4px; }
.exam-progress { display: flex; flex-wrap: nowrap; gap: 4px; margin-top: 15px; overflow: hidden; }
.exam-cell { flex: 1 1 0; min-width: 3px; max-width: 16px; height: 16px; background: #e6e8e3; }
.exam-cell.is-in-progress { background: #6d89b0; }
.exam-cell.is-submitted { background: var(--ta-green, #136548); }
.exam-cell.is-not-entered { background: #e6e8e3; }
.exam-progress-empty { display: flex; align-items: center; min-height: 16px; margin-top: 15px; padding: 8px 0 0; border-top: 1px dashed var(--ta-line, #e1e4df); color: var(--ta-faint, #8a938f); font-size: 12px; }
.exam-legend { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 24px; margin-top: 13px; color: #3f4c48; font-size: 13px; }
.legend-item { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.legend-item b { font-weight: 500; font-variant-numeric: tabular-nums; }
.legend-swatch { display: inline-block; width: 8px; height: 8px; border-radius: 1px; }
.legend-swatch.is-in-progress { background: #6d89b0; }
.legend-swatch.is-submitted { background: var(--ta-green, #136548); }
.legend-swatch.is-not-entered { background: #e6e8e3; box-shadow: inset 0 0 0 1px #d5dad3; }
.legend-updated { margin-left: auto; color: var(--ta-muted, #66706c); font-size: 12px; font-variant-numeric: tabular-nums; white-space: nowrap; }

@media (max-width: 720px) {
  .exam-row { flex-direction: column; gap: 10px; }
  .exam-link { min-height: 44px; }
  .exam-progress { flex-wrap: wrap; }
  .exam-cell { flex: 0 0 auto; width: 10px; height: 16px; }
  .legend-updated { margin-left: 0; flex-basis: 100%; }
}
</style>
