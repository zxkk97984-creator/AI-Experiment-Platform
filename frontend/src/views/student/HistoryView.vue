<script setup>
// 往期只读提交详情（S43）：仅展示本人历史提交，按历史班级、冻结版本和公开范围读取。
// 严格只读：不提供任何重新提交或编辑旧分入口。
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import CodeBlock from '../../components/common/CodeBlock.vue'
import MarkdownCell from '../../components/notebook/MarkdownCell.vue'
import LabSubmissionFeedback from '../../components/labs/LabSubmissionFeedback.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { isSafeStudentRoute } from '../../components/practice/practiceNavigation.js'
import { accountAPI, errorMessage } from '../../api/accountManagement.js'
import { formatDateTime } from '../../utils/format.js'

const route = useRoute()
const detail = ref(null)
const error = ref('')
const loading = ref(false)

const labels = { assignment: '作业', exam: '考试', experiment: '实验' }

const returnTarget = computed(() => {
  const candidate = detail.value?.task_route
  if (isSafeStudentRoute(candidate)) return candidate
  const fallback = ({ assignment: 'assignments', exam: 'exams', experiment: 'experiments' })[route.params.kind] || 'courses'
  return `/student/${fallback}`
})

const scopeSubtitle = computed(() => {
  if (!detail.value) return ''
  return [
    detail.value.term_name,
    detail.value.class_name || detail.value.offering_name,
    detail.value.course_title || '独立实验',
    detail.value.version_label,
  ].filter(Boolean).join(' / ')
})

const hasScore = computed(() => (
  detail.value?.score_visible === true
  && detail.value?.score !== null
  && detail.value?.score !== undefined
))

let generation = 0
async function load() {
  const request = ++generation
  loading.value = true
  error.value = ''
  detail.value = null
  try {
    const { data } = await accountAPI.historyDetail(route.params.kind, route.params.id)
    if (request === generation) detail.value = data
  } catch (e) {
    if (request === generation) {
      error.value = typeof errorMessage === 'function' ? errorMessage(e) : '记录加载失败，请稍后重试。'
    }
  } finally {
    if (request === generation) loading.value = false
  }
}

watch(() => route.fullPath, load, { immediate: true })
onBeforeUnmount(() => { generation += 1 })
</script>

<template>
  <AppLayout content-mode="list">
    <section class="ws-page history-view">
      <header class="ws-page-head">
        <div>
          <h1 class="ws-page-title">
            {{ detail ? `${detail.entry_title} · 往期提交` : '提交详情' }}
          </h1>
          <nav v-if="detail" class="ws-page-sub" aria-label="返回导航">
            <RouterLink :to="returnTarget" class="ws-link">
              <AppIcon name="back" :size="14" aria-hidden="true" />
              {{ returnTarget === '/student/feedback' ? '返回提交与反馈' : '返回对应任务' }}
            </RouterLink>
            <span v-if="scopeSubtitle">{{ scopeSubtitle }}</span>
          </nav>
          <p v-else class="ws-page-sub">查看本次提交及已公开的成绩。</p>
        </div>
      </header>

      <p v-if="error" role="alert" class="ws-alert is-danger">{{ error }}</p>
      <p v-if="loading" role="status" class="ws-help">正在加载记录…</p>

      <template v-if="detail">
        <div class="readonly-banner" role="note">
          这是本人历史提交记录，当前页面只读，不可重新提交或修改成绩。
        </div>

        <section class="account-panel history-layout" aria-label="历史提交内容">
          <div class="history-main">
            <h2 class="ws-section-title">本次{{ labels[detail.kind] || '' }}提交</h2>

            <div v-if="detail.code !== undefined" class="history-code">
              <CodeBlock :code="detail.code || ''" language="python" filename="" />
            </div>

            <div
              v-if="detail.diagnostic?.message"
              class="ws-alert"
              :class="detail.diagnostic.code === 'SYNTAX_ERROR' ? 'is-danger' : 'is-warning'"
              role="status"
            >
              <strong>{{ detail.diagnostic.code === 'SYNTAX_ERROR' ? '语法 / 编译错误（脱敏定位）' : '运行诊断' }}：</strong>
              <span>{{ detail.diagnostic.message }}</span>
            </div>

            <article v-for="answer in detail.answers" :key="answer.question_id" class="history-block">
              <header class="history-block-head">
                <h3>题目 #{{ answer.question_id }}</h3>
                <span v-if="detail.score_visible && answer.score != null" class="ws-mono ws-muted">
                  {{ answer.score }} 分
                </span>
              </header>
              <pre class="history-pre">{{ answer.code ?? answer.selected_options ?? answer.text_answers ?? '—' }}</pre>
            </article>

            <article v-for="cell in detail.cells" :key="cell.id" class="history-block">
              <header class="history-block-head">
                <h3 class="ws-mono">{{ cell.type }} · {{ cell.id }}</h3>
              </header>
              <MarkdownCell v-if="cell.type === 'markdown'" :cell="cell" />
              <div v-else class="history-code">
                <CodeBlock :code="cell.source || ''" language="python" filename="" />
              </div>
              <pre v-if="cell.output" class="history-pre">{{ JSON.stringify(cell.output, null, 2) }}</pre>
            </article>

            <LabSubmissionFeedback
              v-if="detail.kind === 'experiment' && detail.lab_enabled"
              :key="route.params.id"
              :submission-id="route.params.id"
              :read-only="true"
            />
          </div>

          <aside class="history-rail" aria-label="成绩与提交信息">
            <h2 class="ws-section-title">{{ hasScore ? '已公开成绩' : '成绩状态' }}</h2>
            <p class="history-score ws-mono">
              <span class="history-score-prefix">成绩：</span>{{ hasScore ? detail.score : '尚未公开' }}<template v-if="hasScore && detail.max_score"> / {{ detail.max_score }}</template>
            </p>

            <dl class="rail-meta">
              <div class="rail-row">
                <dt>提交时间</dt>
                <dd class="ws-mono">{{ formatDateTime(detail.submitted_at, { seconds: true }) }}</dd>
              </div>
              <div class="rail-row">
                <dt>所属课程</dt>
                <dd>{{ detail.course_title || '独立实验' }}</dd>
              </div>
              <div class="rail-row">
                <dt>任务类型</dt>
                <dd>{{ labels[detail.kind] || detail.kind }}</dd>
              </div>
              <div v-if="detail.attempt_number" class="rail-row">
                <dt>提交次数</dt>
                <dd class="ws-mono">第 {{ detail.attempt_number }} 次</dd>
              </div>
              <div v-if="detail.score_visible && detail.tests_passed != null && detail.tests_total != null" class="rail-row">
                <dt>测试通过</dt>
                <dd class="ws-mono">{{ detail.tests_passed }} / {{ detail.tests_total }}</dd>
              </div>
            </dl>

            <div v-if="detail.feedback" class="rail-feedback">
              <h3>教师反馈</h3>
              <p>{{ detail.feedback }}</p>
            </div>
          </aside>
        </section>
      </template>
    </section>
  </AppLayout>
</template>

<style scoped>
.history-view {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.history-view .ws-page-head {
  margin-bottom: 0;
}

.readonly-banner {
  padding: 12px 16px;
  border-left: 3px solid var(--ws-ink);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
  font-size: 13px;
  line-height: 1.55;
}

.history-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 310px;
  gap: 36px;
  align-items: start;
}

.history-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.history-code :deep(.code-block) {
  margin: 0;
  border-left: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  box-shadow: none;
  max-width: 100%;
}

.history-code :deep(.cb-gutter) {
  border-right: 0;
  background: var(--ws-surface-subtle);
}

.history-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 16px;
  border-top: 1px solid var(--ws-border);
}

.history-block-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.history-block-head h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink);
}

.history-pre {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--ws-border);
  border-radius: var(--ws-radius);
  background: var(--ws-surface-subtle);
  color: var(--ws-ink);
  font-family: var(--ws-font-mono);
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-x: auto;
}

.history-rail {
  min-width: 0;
  padding-left: 28px;
  border-left: 1px solid var(--ws-border);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.history-score {
  margin: 0;
  font-size: 28px;
  font-weight: 700;
  line-height: 1.15;
  color: var(--ws-ink);
}

.history-score-prefix {
  font-family: var(--ws-font-body);
  font-size: 14px;
  font-weight: 500;
  color: var(--ws-muted);
}

.rail-meta {
  margin: 4px 0 0;
  border-top: 1px solid var(--ws-border);
}

.rail-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  min-height: 44px;
  padding: 10px 0;
  border-bottom: 1px solid var(--ws-border);
  font-size: 13px;
}

.rail-row dt {
  color: var(--ws-ink);
  font-weight: 500;
  flex-shrink: 0;
}

.rail-row dd {
  margin: 0;
  color: var(--ws-muted);
  text-align: right;
  overflow-wrap: anywhere;
}

.rail-feedback h3 {
  margin: 6px 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink);
}

.rail-feedback p {
  margin: 0;
  color: var(--ws-muted);
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

@media (max-width: 1024px) {
  .history-layout {
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }
  .history-rail {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--ws-border);
  }
}
</style>
