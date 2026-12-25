<script setup>
import { computed } from 'vue'
import { normalizeTestGroup } from '../../utils/testGroupNormalize.js'

const props = defineProps({
  breakdown: {
    type: Object,
    required: true,
  },
  heading: {
    type: String,
    default: 'AI 评分详情',
  },
  scoreLabel: {
    type: String,
    default: '最终得分',
  },
})

const dimensions = computed(() => {
  const b = props.breakdown
  return [
    { key: 'functional', label: '功能正确性 F', score: b.functional_score, max: 60 },
    { key: 'algorithm', label: '算法关键步骤 A', score: b.algorithm_score, max: 20 },
    { key: 'robustness', label: '鲁棒性与性能 R', score: b.robustness_score, max: 10 },
    { key: 'quality', label: '代码质量 Q', score: b.quality_score, max: 10 },
  ]
})

const finalScore = computed(() => props.breakdown.final_score_100 ?? 0)
const scaledScore = computed(() => props.breakdown.scaled_score ?? null)
const strengths = computed(() => props.breakdown.strengths || [])
const issues = computed(() => props.breakdown.issues || [])
const suggestions = computed(() => props.breakdown.suggestions || [])
const codeSuggestions = computed(() => props.breakdown.code_suggestions || [])
const testGroups = computed(() => (props.breakdown.test_groups || []).map((raw, idx) => {
  const ng = normalizeTestGroup(raw)
  const hasCounts = ng.hasCounts
  return {
    id: ng.id || `group-${idx}`,
    name: ng.name || ng.id || `测试组 ${idx + 1}`,
    score: ng.score,
    maxScore: ng.maxScore,
    hasCounts,
    counts: hasCounts
      ? { passed: ng.passed ?? 0, failed: ng.failed ?? 0, errors: ng.errors ?? 0, skipped: ng.skipped ?? 0 }
      : null,
  }
}))
const breakdownSourceMeta = computed(() => {
  const parts = []
  if (props.breakdown?.grading_version_id != null) parts.push(`评分版本 #${props.breakdown.grading_version_id}`)
  if (Number.isInteger(props.breakdown?.result_revision) && props.breakdown.result_revision > 0) {
    parts.push(`结果修订 r${props.breakdown.result_revision}`)
  }
  return parts.join(' · ')
})

const deductions = computed(() => {
  const items = [
    ...(props.breakdown.algorithm_items || []),
    ...(props.breakdown.quality_items || []),
  ]
  return items.filter((item) => {
    const max = Number(item.max_score || 0)
    const score = Number(item.score || 0)
    return score < max || item.level === 'missing' || item.level === 'partial'
  })
})

function percent(score, max) {
  const value = Number(score)
  const limit = Number(max)
  if (!Number.isFinite(value) || !Number.isFinite(limit) || limit <= 0) return 0
  return Math.min(100, Math.max(0, (value / limit) * 100))
}

function diffLines(diff) {
  return String(diff || '').split('\n')
}

function diffClass(line) {
  if (line.startsWith('+++') || line.startsWith('---') || line.startsWith('@@')) return 'diff-header'
  if (line.startsWith('+')) return 'diff-add'
  if (line.startsWith('-')) return 'diff-del'
  return 'diff-context'
}
</script>

<template>
  <section class="ai-result" aria-label="AI 评分详情">
    <div class="ai-result-head">
      <h3 class="ai-result-title">{{ heading }}</h3>
      <div v-if="breakdown.raw_total != null" class="ai-result-meta">
        原始 {{ breakdown.raw_total }}
        <template v-if="breakdown.score_cap != null"> · 上限 {{ breakdown.score_cap }}</template>
      </div>
    </div>

    <div class="ai-result-overview">
      <div class="ai-score">
        <div class="ai-score-value">{{ finalScore }}</div>
        <div class="ai-score-label">{{ scoreLabel }}</div>
        <div v-if="scaledScore != null" class="ai-score-scaled">本题折算 {{ scaledScore }}</div>
      </div>

      <div class="ai-dimensions">
        <div v-for="dim in dimensions" :key="dim.key" class="ai-dimension">
          <div class="ai-dimension-top">
            <span class="ai-dimension-label">{{ dim.label }}</span>
            <strong class="ai-dimension-score">{{ dim.score ?? '-' }} / {{ dim.max }}</strong>
          </div>
          <div class="ai-dimension-track">
            <span
              class="ai-dimension-fill"
              :style="{ width: percent(dim.score, dim.max) + '%' }"
            ></span>
          </div>
        </div>
      </div>
    </div>

    <div v-if="strengths.length" class="ai-card ai-card-neutral">
      <h4 class="ai-card-title">优点</h4>
      <ul class="ai-card-list">
        <li v-for="(item, index) in strengths" :key="index">{{ item }}</li>
      </ul>
    </div>

    <div v-if="issues.length" class="ai-card ai-card-issue">
      <h4 class="ai-card-title">问题</h4>
      <ul class="ai-card-list">
        <li v-for="(item, index) in issues" :key="index">{{ item }}</li>
      </ul>
    </div>

    <div v-if="suggestions.length || codeSuggestions.length" class="ai-card ai-card-suggestion">
      <h4 class="ai-card-title">改进建议</h4>
      <ul v-if="suggestions.length" class="ai-card-list">
        <li v-for="(item, index) in suggestions" :key="index">{{ item }}</li>
      </ul>

      <div v-for="(suggestion, index) in codeSuggestions" :key="index" class="ai-diff">
        <div class="ai-diff-title">{{ suggestion.title || '代码修改建议' }}</div>
        <pre class="ai-diff-body"><code><span v-for="(line, lineIndex) in diffLines(suggestion.diff)" :key="lineIndex" :class="diffClass(line)">{{ line }}</span></code></pre>
      </div>
    </div>

    <details v-if="deductions.length" class="ai-collapse">
      <summary>扣分依据</summary>
      <div class="ai-collapse-body">
        <div v-for="(item, index) in deductions" :key="index" class="ai-deduction">
          <div class="ai-deduction-head">
            <span class="ai-deduction-name">{{ item.criterion }}</span>
            <span class="ai-deduction-score">{{ item.score }} / {{ item.max_score }}</span>
          </div>
          <div class="ai-deduction-meta">
            <span>{{ item.level }}</span>
            <span v-if="item.code_lines?.length">行 {{ item.code_lines.join(', ') }}</span>
          </div>
          <p class="ai-deduction-evidence">{{ item.evidence }}</p>
          <p v-if="item.deduction_reason" class="ai-deduction-reason">{{ item.deduction_reason }}</p>
        </div>
      </div>
    </details>

    <details v-if="testGroups.length" class="ai-collapse">
      <summary>测试用例结果<span v-if="breakdownSourceMeta" class="ai-test-source">（{{ breakdownSourceMeta }}）</span></summary>
      <div class="ai-collapse-body">
        <div v-for="group in testGroups" :key="group.id" class="ai-test-group">
          <div class="ai-test-group-head">
            <span class="ai-test-group-name">{{ group.name }}</span>
            <span class="ai-test-group-score">{{ group.score != null ? group.score : '—' }} / {{ group.maxScore != null ? group.maxScore : '—' }}</span>
          </div>
          <div v-if="group.hasCounts && group.counts" class="ai-test-counts">
            <span class="test-pass">通过 {{ group.counts.passed }}</span>
            <span v-if="group.counts.failed > 0" class="test-fail">失败 {{ group.counts.failed }}</span>
            <span v-if="group.counts.errors > 0" class="test-fail">错误 {{ group.counts.errors }}</span>
            <span v-if="group.counts.skipped > 0" class="test-muted">跳过 {{ group.counts.skipped }}</span>
          </div>
          <div v-else class="ai-test-counts">
            <span class="test-muted">暂无用例明细</span>
          </div>
        </div>
      </div>
    </details>
  </section>
</template>

<style scoped>
/* 学生端 AI 评分结果：浅色纸面排印，细线分隔，无深色终端、渐变或阴影。 */
.ai-result {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  padding: 18px 20px;
  border: 1px solid var(--ws-border, var(--border));
  border-left: 3px solid var(--ws-info, var(--info));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
}

.ai-result-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.ai-result-title {
  margin: 0;
  color: var(--ws-ink, var(--fg));
  font-family: var(--ws-font-title, var(--font-display));
  font-size: 18px;
  font-weight: 600;
}

.ai-result-meta {
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
  font-family: var(--ws-font-mono, var(--font-mono));
  font-variant-numeric: tabular-nums;
}

.ai-result-overview {
  display: grid;
  grid-template-columns: 156px minmax(0, 1fr);
  gap: 24px;
  align-items: stretch;
  padding: 16px 0;
  border-top: 1px solid var(--ws-border, var(--border));
  border-bottom: 1px solid var(--ws-border, var(--border));
}

.ai-score {
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: flex-start;
  padding-right: 20px;
  border-right: 1px solid var(--ws-border, var(--border));
}

.ai-score-value {
  color: var(--ws-ink, var(--fg));
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 40px;
  font-weight: 600;
  line-height: 1;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.02em;
}

.ai-score-label {
  margin-top: 6px;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
  font-weight: 500;
}

.ai-score-scaled {
  margin-top: 6px;
  color: var(--ws-info, var(--info));
  font-size: 12px;
}

.ai-dimensions {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 12px;
  min-width: 0;
}

.ai-dimension {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.ai-dimension-top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.ai-dimension-label {
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
}

.ai-dimension-score {
  color: var(--ws-ink, var(--fg));
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 13px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.ai-dimension-track {
  height: 5px;
  overflow: hidden;
  border-radius: 2px;
  background: var(--ws-sidebar, #f7f7f3);
}

.ai-dimension-fill {
  display: block;
  height: 100%;
  border-radius: 2px;
  background: var(--ws-primary, #136548);
}

.ai-card {
  padding: 12px 16px;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
}

.ai-card-issue {
  border-color: var(--ws-border, var(--border));
  border-left: 3px solid var(--ws-danger, #a23e33);
  background: #fdf9f8;
}

.ai-card-title {
  margin: 0 0 8px;
  color: var(--ws-ink, var(--fg));
  font-size: 14px;
  font-weight: 600;
}

.ai-card-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0 0 0 18px;
  color: var(--ws-ink, var(--fg));
  font-size: 14px;
  line-height: 1.6;
}

.ai-card-issue .ai-card-list {
  color: #7a3028;
}

.ai-diff {
  margin-top: 12px;
  overflow: hidden;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
}

.ai-diff-title {
  padding: 8px 12px;
  border-bottom: 1px solid var(--ws-border, var(--border));
  background: var(--ws-sidebar, #f7f7f3);
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
  font-weight: 600;
}

.ai-diff-body {
  margin: 0;
  padding: 10px 0;
  overflow-x: auto;
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 13px;
  line-height: 1.65;
  color: var(--ws-ink, var(--fg));
  background: var(--ws-canvas, var(--surface));
}

.ai-diff-body code {
  display: block;
  min-width: max-content;
}

.ai-diff-body span {
  display: block;
  padding: 0 14px;
  white-space: pre;
}

.diff-header {
  color: var(--ws-muted, var(--muted));
  background: var(--ws-sidebar, #f7f7f3);
}

.diff-add {
  color: #14533c;
  background: #eef4ef;
}

.diff-del {
  color: #7a3028;
  background: #faeae6;
}

.diff-context {
  color: var(--ws-muted, var(--muted));
}

.ai-collapse {
  border-top: 1px solid var(--ws-border, var(--border));
  padding-top: 4px;
  background: transparent;
}

.ai-collapse summary {
  cursor: pointer;
  padding: 10px 0;
  color: var(--ws-ink, var(--fg));
  font-size: 14px;
  font-weight: 600;
  list-style: none;
}

.ai-collapse summary::-webkit-details-marker {
  display: none;
}

.ai-collapse summary::after {
  content: '+';
  float: right;
  color: var(--ws-muted, var(--muted));
  font-weight: 500;
}

.ai-collapse[open] summary::after {
  content: '−';
}

.ai-collapse-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 4px 0 8px;
}

.ai-deduction,
.ai-test-group {
  padding: 10px 12px;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
}

.ai-deduction-head,
.ai-test-group-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.ai-deduction-name,
.ai-test-group-name {
  color: var(--ws-ink, var(--fg));
  font-size: 14px;
  font-weight: 600;
}

.ai-deduction-score,
.ai-test-group-score {
  color: var(--ws-muted, var(--muted));
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.ai-deduction-meta {
  display: flex;
  gap: 10px;
  margin-top: 4px;
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
}

.ai-deduction-evidence,
.ai-deduction-reason {
  margin: 6px 0 0;
  color: var(--ws-muted, var(--muted));
  font-size: 13px;
  line-height: 1.6;
}

.ai-deduction-reason {
  color: var(--ws-danger, #a23e33);
}

.ai-test-counts {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 6px;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}

.test-pass { color: var(--ws-primary, #136548); }
.test-fail { color: var(--ws-danger, #a23e33); }
.test-muted { color: var(--ws-muted, var(--muted)); }

@media (max-width: 720px) {
  .ai-result {
    padding: 14px;
  }
  .ai-result-overview {
    grid-template-columns: 1fr;
    gap: 14px;
  }
  .ai-score {
    padding-right: 0;
    padding-bottom: 14px;
    border-right: 0;
    border-bottom: 1px solid var(--ws-border, var(--border));
  }
  .ai-score-value {
    font-size: 32px;
  }
}
</style>
