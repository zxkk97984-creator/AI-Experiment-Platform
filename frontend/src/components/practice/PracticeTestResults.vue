<script setup>
// 确定性（普通判题）结果：测试组逐项通过情况。
// 未完成的判题没有 deterministic 数据时整个区块不渲染，避免出现「0 / 0」的假成绩。
import { computed } from 'vue'
import { validTestCounts } from '../../utils/testGroupNormalize.js'
import { testSummary } from './practiceHelpers.js'

const props = defineProps({
  deterministic: { type: Object, default: null },
})

const GROUP_STATUS = {
  passed: { label: '通过', tone: 'primary' },
  failed: { label: '未通过', tone: 'danger' },
  error: { label: '运行错误', tone: 'warning' },
  skipped: { label: '未运行', tone: 'neutral' },
  unknown: { label: '暂无明细', tone: 'neutral' },
}

const groups = computed(() => (props.deterministic?.groups || []).map(group => ({
  ...group, counts: validTestCounts(group.passed, group.total),
})))
const counts = computed(() => validTestCounts(props.deterministic?.passed_count, props.deterministic?.total_count))
const summary = computed(() => testSummary(props) || '暂无测试用例汇总')
const allPassed = computed(() => counts.value && counts.value.passed === counts.value.total)
const overlaps = computed(() => counts.value && groups.value.every(g => g.counts)
  && groups.value.reduce((n, g) => n + g.counts.total, 0) > counts.value.total)

function groupName(group, index) {
  return group.name === '@binary' ? '基础测试' : group.name || `测试组 ${index + 1}`
}

function groupMeta(status) {
  return GROUP_STATUS[status] || GROUP_STATUS.skipped
}
</script>

<template>
  <section v-if="deterministic" class="test-results" aria-label="测试结果">
    <div class="ws-alert results-banner" :class="allPassed ? '' : 'is-warning'">
      <strong class="results-summary">{{ summary }}</strong>
    </div>
    <p v-if="overlaps" class="group-detail">各维度单独统计，可能包含相同用例。通过总数以提交记录为准。</p>
    <ul v-if="groups.length" class="group-list">
      <li v-for="(group, index) in groups" :key="group.name || index" class="group-row">
        <span class="group-name" :title="groupName(group, index)">{{ groupName(group, index) }}</span>
        <span class="group-count ws-mono">{{ group.counts ? `${group.counts.passed} / ${group.counts.total}` : '—' }}</span>
        <span class="group-state" :class="`is-${groupMeta(group.status).tone}`">
          {{ groupMeta(group.status).label }}
        </span>
      </li>
    </ul>
    <p v-else class="group-empty">本次判题没有可展示的测试组明细。</p>
    <p v-if="deterministic.detail" class="group-detail">{{ deterministic.detail }}</p>
  </section>
</template>

<style scoped>
.test-results {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.results-banner {
  padding: 10px 14px;
}

.results-summary {
  font-weight: 500;
}

.group-list {
  list-style: none;
  margin: 0;
  padding: 0;
  border-top: 1px solid var(--ws-border, var(--border));
}

.group-row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 44px;
  padding: 8px 4px;
  border-bottom: 1px solid var(--ws-border, var(--border));
  font-size: 14px;
}

.group-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ws-ink, var(--fg));
}

.group-count {
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.group-state {
  min-width: 56px;
  text-align: right;
  font-size: 13px;
  font-weight: 500;
}

.group-state.is-primary { color: var(--ws-primary, #136548); }
.group-state.is-danger { color: var(--ws-danger, #a23e33); }
.group-state.is-warning { color: var(--ws-warning, #9a5a16); }
.group-state.is-neutral { color: var(--ws-muted, #596862); }

.group-empty,
.group-detail {
  margin: 0;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
  line-height: 1.6;
}
</style>
