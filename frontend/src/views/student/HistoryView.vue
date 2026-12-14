<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import CodeBlock from '../../components/common/CodeBlock.vue'
import MarkdownCell from '../../components/notebook/MarkdownCell.vue'
import LabSubmissionFeedback from '../../components/labs/LabSubmissionFeedback.vue'
import AppLayout from '../../components/layout/AppLayout.vue'
import { accountAPI, errorMessage } from '../../api/accountManagement.js'
import { formatDateTime } from '../../utils/format.js'
const route = useRoute()
const detail = ref(null)
const error = ref('')
const loading = ref(false)
const returnTarget = computed(() => detail.value?.task_route || `/student/${({ assignment: 'assignments', exam: 'exams', experiment: 'experiments' })[route.params.kind] || 'courses'}`)
const labels = { assignment: '作业', exam: '考试', experiment: '实验' }
let generation = 0
async function load() {
  const request = ++generation
  loading.value = true; error.value = ''; detail.value = null
  try {
    const { data } = await accountAPI.historyDetail(route.params.kind, route.params.id)
    if (request === generation) detail.value = data
  } catch (e) { if (request === generation) error.value = errorMessage(e) }
  finally { if (request === generation) loading.value = false }
}
watch(() => route.fullPath, load, { immediate: true })
onBeforeUnmount(() => { ++generation })
</script>
<template>
  <AppLayout content-mode="list"><div class="account-page">
    <header><h1>{{ detail ? detail.entry_title : '提交详情' }}</h1><p class="account-muted">查看本次提交及已公开的成绩。</p></header>
    <p v-if="error" role="alert" class="account-error">{{ error }}</p><p v-if="loading" role="status">正在加载记录…</p>
    <template v-if="detail">
      <RouterLink :to="returnTarget">← {{ returnTarget === '/student/feedback' ? '返回提交与反馈' : '返回对应任务' }}</RouterLink>
      <section class="account-panel"><h2>{{ labels[detail.kind] }}提交</h2><p>{{ detail.course_title || '独立实验' }} · {{ formatDateTime(detail.submitted_at, { seconds: true }) }}</p><p>成绩：{{ detail.score_visible ? detail.score : '尚未公开' }}</p>
        <CodeBlock v-if="detail.code !== undefined" :code="detail.code || ''" filename="submission.py" />
        <article v-for="answer in detail.answers" :key="answer.question_id"><h3>题目 #{{ answer.question_id }}</h3><pre class="account-code">{{ answer.code ?? answer.selected_options ?? answer.text_answers }}</pre></article>
        <article v-for="cell in detail.cells" :key="cell.id"><h3>{{ cell.type }} · {{ cell.id }}</h3><MarkdownCell v-if="cell.type === 'markdown'" :cell="cell" /><CodeBlock v-else :code="cell.source || ''" /><pre v-if="cell.output" class="account-code">{{ JSON.stringify(cell.output, null, 2) }}</pre></article>
        <p v-if="detail.feedback">教师反馈：{{ detail.feedback }}</p>
        <LabSubmissionFeedback v-if="detail.kind === 'experiment' && detail.lab_enabled" :key="route.params.id" :submission-id="route.params.id" :read-only="detail.read_only" />
      </section>
    </template>

  </div></AppLayout>
</template>

<style scoped>
.account-data th:nth-child(2) { width: 48%; }
.account-data th:nth-child(3) { width: 14%; }
.account-data th:nth-child(4) { width: 26%; }
.account-panel > article { margin-top: 20px; }
.account-panel :deep(.codeblock-wrap) { max-width: 100%; }
</style>
