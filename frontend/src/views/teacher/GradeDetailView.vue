<script setup>
// E08 答卷详情：按原始答卷快照展示学生作答、标准答案与评分依据；
// 保留逐题改分（理由 + 结果修订号）、编程/填空/AI 评分展示、打印与返回。
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherExamPaper from '../../components/teacher/exam/TeacherExamPaper.vue'
import { examsAPI } from '../../api/exams.js'
import { useAppStore } from '../../stores/app.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { formatDateTime } from '../../utils/format.js'
import { formatScore } from '../../components/teacher/exam/examMeta.js'
import '../../components/teacher/exam/examA01.css'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const isAdmin = computed(() => String(route.path || '').startsWith('/admin'))
const area = suffix => areaPathForRole(isAdmin.value ? 'admin' : 'teacher', suffix)
const loading = ref(true)
const loadFailed = ref(false)
const scoreNotice = ref('')
const savingKey = ref(null)
const revertKey = ref(0)
const scoreErrors = reactive({})
const scoreDialog = ref(null)
const scoreReason = ref('')
const scoreReasonError = ref('')
const activeQuestionId = ref(null)
const payload = ref({ exam: {}, student: {}, submission: {}, analysis: {}, answers: [], questions: [] })

const QUESTION_TYPE_LABELS = {
  single_choice: '单选题', multi_choice: '多选题', true_false: '判断题', fill_blank: '填空题', code: '编程题',
}
const STATUS_LABELS = {
  graded: '已完成', started: '进行中', in_progress: '进行中', submitted: '已交卷',
  grading: '评分中', review_required: '待复核', missed: '缺考',
}

const pointsSnapshotMissing = computed(() => payload.value.submission.points_snapshot_complete === false
  || (payload.value.questions || []).some(question => question.points == null))
const statusLabel = computed(() => STATUS_LABELS[payload.value.submission.status] || payload.value.submission.status || '—')
const statusTone = computed(() => {
  const status = payload.value.submission.status
  if (status === 'graded') return 'is-green'
  if (status === 'review_required') return 'is-warn'
  return ''
})
const totalPossible = computed(() => {
  const source = payload.value.questions?.length ? payload.value.questions : payload.value.answers || []
  if (pointsSnapshotMissing.value || source.some(row => row.points == null)) return null
  return source.reduce((sum, row) => sum + Number(row.points), 0)
})
const scoreRate = computed(() => {
  const { score, status } = payload.value.submission
  if (status !== 'graded' || score == null || !totalPossible.value) return null
  return Number(score) * 100 / totalPossible.value
})
const scorePercent = computed(() => scoreRate.value == null ? null : Number(scoreRate.value.toFixed(2)))
const accuracy = computed(() => payload.value.analysis.question_count
  ? Math.round(payload.value.analysis.correct_count * 100 / payload.value.analysis.question_count)
  : null)
const isReadonly = computed(() => Boolean(
  payload.value?.read_only ?? payload.value?.readonly ?? payload.value?.is_readonly
  ?? payload.value?.exam?.read_only ?? payload.value?.exam?.readonly ?? payload.value?.exam?.is_readonly
  ?? payload.value?.submission?.read_only ?? payload.value?.submission?.readonly ?? false,
))
const canEditScores = computed(() => !isReadonly.value && !pointsSnapshotMissing.value
  && ['graded', 'review_required'].includes(payload.value.submission.status))
const editModeLabel = computed(() => isReadonly.value
  ? '教学班只读 · 不可改分'
  : pointsSnapshotMissing.value
    ? '缺少可信分值基线'
    : payload.value.submission.status === 'review_required'
      ? '待复核 · 可逐题改分'
      : '已完成 · 可逐题改分')
const scoreSaving = computed(() => savingKey.value != null)
const gradingMethod = computed(() => {
  const answers = payload.value.answers || []
  const hasAi = answers.some(answer => Boolean(answer.ai_grading))
  const hasManual = answers.some(answer => Boolean(answer.manual_score_reason)) || answers.some(answer => answer.manual_score === true)
  if (hasAi && hasManual) return '自动判题/评分 + 教师人工改分'
  if (hasAi) return '客观题自动评分 + 编程题判题/AI 评分'
  if (hasManual) return '客观题自动评分 + 教师人工改分'
  return '客观题自动评分'
})
const navGroups = computed(() => {
  const hasQuestions = (payload.value.questions || []).length > 0
  const source = (hasQuestions ? payload.value.questions : payload.value.answers || [])
    .slice()
    .sort((a, b) => Number(a.order_index ?? 0) - Number(b.order_index ?? 0))
  const map = new Map()
  source.forEach((item, index) => {
    const type = item.question_type || 'other'
    if (!map.has(type)) map.set(type, { type, label: QUESTION_TYPE_LABELS[type] || '其他题型', rows: [] })
    const prompt = String(item.prompt || '').replace(/\[\[blank:[^\]]+\]\]/g, '____').replace(/\s+/g, ' ').trim()
    map.get(type).rows.push({
      id: hasQuestions ? item.id : item.question_id,
      number: String(index + 1).padStart(2, '0'),
      short: prompt.length > 14 ? `${prompt.slice(0, 14)}…` : (prompt || '未命名题目'),
    })
  })
  return [...map.values()]
})

function linkQuery(extra = {}) {
  const query = { ...(extra || {}) }
  if (route.query?.offering_id) query.offering_id = String(route.query.offering_id)
  if (route.query?.from) query.from = route.query.from
  return query
}
function navigate(path, extra = {}) {
  const query = linkQuery(extra)
  return router.push(Object.keys(query).length ? { path, query } : path)
}
function goGrades() { navigate(area(`/exams/${route.params.id}/grades`)) }
function goPolicySettings() { navigate(area(`/exams/${route.params.id}/grades`), { policy: '1' }) }
function printReport() { window.print() }
function scrollToQuestion(id) {
  activeQuestionId.value = id
  if (typeof document === 'undefined') return
  const node = document.getElementById(`exam-question-${id}`)
  node?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}

async function load() {
  loading.value = true
  loadFailed.value = false
  try {
    const res = await examsAPI.getGradeDetail(route.params.id, route.params.submissionId)
    payload.value = res.data
    for (const key of Object.keys(scoreErrors)) delete scoreErrors[key]
    const firstQuestion = payload.value.questions?.[0] || payload.value.answers?.[0]
    if (!activeQuestionId.value) activeQuestionId.value = firstQuestion?.id ?? firstQuestion?.question_id ?? null
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}

function findQuestion(questionId) {
  return (payload.value.questions || []).find(question => Number(question.id) === Number(questionId))
}
function openScoreDialog({ answerId, questionId, questionNumber, score }) {
  if (!canEditScores.value || savingKey.value != null || loadFailed.value || loading.value) return
  const question = findQuestion(questionId) || {}
  const answer = (payload.value.answers || []).find(item => Number(item.question_id) === Number(questionId))
  scoreDialog.value = {
    answerId,
    questionId,
    score,
    expectedResultRevision: answer?.result_revision ?? 0,
    points: question.points ?? answer?.points ?? 0,
    originalScore: answer?.score,
    number: questionNumber,
  }
  scoreReason.value = ''
  scoreReasonError.value = ''
}
function cancelScoreChange() {
  if (savingKey.value != null) return
  scoreDialog.value = null
  scoreReason.value = ''
  scoreReasonError.value = ''
  revertKey.value += 1
}
async function confirmScoreChange() {
  const pending = scoreDialog.value
  if (!pending || savingKey.value != null) return
  const reason = scoreReason.value.trim()
  if (reason.length < 3) {
    scoreReasonError.value = '请填写改分理由（至少 3 个字）'
    return
  }
  const key = pending.answerId ?? `question-${pending.questionId}`
  scoreDialog.value = null
  scoreReasonError.value = ''
  savingKey.value = key
  delete scoreErrors[key]
  try {
    const request = pending.answerId == null
      ? examsAPI.updateGradeQuestionScore(route.params.id, route.params.submissionId, pending.questionId, pending.score, reason, pending.expectedResultRevision)
      : examsAPI.updateGradeAnswerScore(route.params.id, route.params.submissionId, pending.answerId, pending.score, reason, pending.expectedResultRevision)
    const res = await request
    payload.value = res.data
    scoreNotice.value = ''
    app.showToast('本题得分已更新', 'success')
  } catch (error) {
    // 版本冲突或回执丢失时，原 PATCH 可能已生效。只能重新读，不能自动重发。
    const status = error.response?.status
    if (!status || status === 409 || status >= 500) {
      scoreNotice.value = status === 409
        ? (error.response?.data?.detail?.message || '成绩状态已变化') + '。请核对最新成绩后再修改。'
        : '未收到明确的改分结果，请核对最新成绩。系统不会自动重发。'
      await load()
      return
    }
    const message = error.response?.data?.detail?.message || '保存分数失败'
    scoreErrors[key] = message
    revertKey.value += 1
    app.showToast(message, 'error')
  } finally {
    savingKey.value = null
  }
}

onMounted(load)
</script>

<template>
  <AppLayout content-mode="workspace">
    <section v-if="loadFailed" class="exam-a01 detail-error" role="alert">
      <h2>成绩详情加载失败</h2>
      <p>{{ scoreNotice || '暂时无法读取试卷，请稍后重试。如无权限查看，本页不会展示其他考生数据。' }}</p>
      <button type="button" class="ta-btn ta-btn-primary retry-btn" @click="load">重试</button>
      <button type="button" class="ta-btn ta-btn-ghost" @click="goGrades">返回成绩总览</button>
    </section>
    <section v-else-if="loading" class="exam-a01 detail-loading exam-skeleton" aria-label="正在加载答卷">
      <span v-for="i in 5" :key="i"></span>
    </section>
    <div v-else class="exam-a01 detail-shell">
      <aside class="answer-nav" aria-label="答卷目录">
        <button type="button" class="exam-back nav-back" @click="goGrades"><AppIcon name="back" :size="16" />本场成绩</button>
        <h2 class="nav-title">答卷目录</h2>
        <nav class="answer-nav-scroll" aria-label="题目导航">
          <section v-for="group in navGroups" :key="group.type" class="nav-group">
            <p class="nav-group-title">{{ group.label }}</p>
            <button
              v-for="row in group.rows"
              :key="row.id"
              type="button"
              class="nav-question"
              :class="{ 'is-active': activeQuestionId === row.id }"
              :aria-current="activeQuestionId === row.id ? 'true' : undefined"
              @click="scrollToQuestion(row.id)"
            ><span class="nav-number">{{ row.number }}</span><span class="nav-label">{{ row.short }}</span></button>
          </section>
        </nav>
        <div class="nav-foot">
          <p class="nav-group-title">更多操作</p>
          <button type="button" class="ta-link" @click="printReport">打印 / 保存 PDF</button>
        </div>
      </aside>

      <div class="detail-content">
        <header class="detail-head">
          <div class="head-title">
            <h1>{{ payload.student.name || '考生' }} · 答卷详情</h1>
            <div class="exam-crumbs">
              <span>{{ payload.exam.title }}</span>
              <template v-if="payload.exam.course_title"><span class="exam-crumb-sep">/</span><span>{{ payload.exam.course_title }}</span></template>
            </div>
          </div>
          <div class="ta-page-actions">
            <button type="button" class="ta-btn ta-btn-ghost print-button" @click="printReport">打印试卷</button>
            <button type="button" class="ta-btn" @click="goGrades">返回成绩</button>
          </div>
        </header>

        <div class="candidate-line">
          <span>学号 <strong class="ta-mono">{{ payload.student.number || '—' }}</strong></span>
          <span>交卷时间 <strong class="ta-mono">{{ formatDateTime(payload.submission.submitted_at, { seconds: true }) }}</strong></span>
          <span>原始分 <strong>{{ formatScore(payload.submission.score) }}</strong><template v-if="totalPossible != null"> / {{ formatScore(totalPossible) }}</template></span>
          <span class="ta-badge complete-pill" :class="statusTone">{{ statusLabel }}</span>
        </div>
        <p v-if="scoreNotice" class="ta-alert is-warning score-notice" role="alert">{{ scoreNotice }}</p>
        <p v-if="isReadonly" class="ta-alert is-warning readonly-warning" role="status">
          当前学期已关闭或教学班为只读，仅可查看答卷与评分依据，不能修改分数。
        </p>
        <p v-if="pointsSnapshotMissing" class="ta-alert is-warning snapshot-warning" role="alert">
          该提交缺少考试开始时的分值快照，系统不会使用当前题目分值代替；请先修复历史基线后再修改正式成绩。
        </p>

        <div class="answer-layout">
          <article class="paper-column" aria-label="原始答卷快照">
            <TeacherExamPaper
              :questions="payload.questions || []"
              :answers="payload.answers || []"
              :editable="canEditScores"
              :saving-key="savingKey"
              :revert-key="revertKey"
              :score-errors="scoreErrors"
              flat
              @save-score="openScoreDialog"
            />
          </article>

          <aside class="basis-column" aria-label="评分依据与说明">
            <section class="basis-card">
              <h2>评分依据</h2>
              <dl class="basis-list">
                <div><dt>计分方式</dt><dd>{{ gradingMethod }}</dd></div>
                <div><dt>答对</dt><dd>{{ payload.analysis.correct_count ?? 0 }} / {{ payload.analysis.question_count ?? 0 }} 题</dd></div>
                <div><dt>百分制</dt><dd>{{ scorePercent == null ? '—' : `${scorePercent} 分` }}</dd></div>
                <div><dt>原始分</dt><dd>{{ formatScore(payload.submission.score) }}<template v-if="totalPossible != null"> / {{ formatScore(totalPossible) }}</template></dd></div>
              </dl>
              <p class="edit-mode-badge" :class="{ review: payload.submission.status === 'review_required' }">{{ canEditScores ? editModeLabel : '当前状态不可改分' }}</p>
            </section>

            <section v-if="scorePercent != null" class="basis-card analysis-card">
              <h2>考试表现</h2>
              <div class="analysis-grid">
                <span><small>客观题得分</small><strong>{{ payload.analysis.objective_score }} <em>/ {{ payload.analysis.objective_total }}</em></strong></span>
                <span><small>编程题得分</small><strong>{{ payload.analysis.code_score }} <em>/ {{ payload.analysis.code_total }}</em></strong></span>
                <span><small>正确率</small><strong>{{ accuracy == null ? '—' : `${accuracy}%` }}</strong></span>
                <span><small>用时</small><strong>{{ payload.submission.elapsed_minutes ?? '—' }} <em>分钟</em></strong></span>
                <span><small>成绩水平</small><strong>{{ scoreRate >= 90 ? '优秀' : scoreRate >= 60 ? '合格' : '待提升' }}</strong></span>
                <span><small>得分率</small><strong>{{ scorePercent }}%</strong></span>
              </div>
              <p class="ta-help">成绩按考试开始时冻结的分值快照计算，不按当前题目分值回填历史得分。</p>
            </section>

            <section class="basis-card">
              <h2>评阅说明</h2>
              <p v-if="payload.submission.review_reason" class="basis-copy">{{ payload.submission.review_reason }}</p>
              <p v-else-if="pointsSnapshotMissing" class="basis-copy">分值基线缺失，暂不展示成绩分析。</p>
              <p v-else-if="payload.submission.status === 'review_required'" class="basis-copy">本次考试待复核，请核对试卷中的作答和逐题得分。</p>
              <p v-else-if="scorePercent == null" class="basis-copy">当前状态：{{ statusLabel }}。总分和满分确认后再展示成绩分析。</p>
              <p v-else class="basis-copy">系统已完成本次考试评分。请对照标准答案与学生作答核对分数。</p>
            </section>

            <section class="basis-card policy-card">
              <h2>公开策略</h2>
              <p class="basis-copy">本页包含标准答案与评分依据，仅供有权限的教师查看。学生端只会看到公开策略允许且讲评发布后的内容。</p>
              <button type="button" class="ta-link" @click="goPolicySettings">查看讲评设置 →</button>
            </section>
          </aside>
        </div>

        <footer class="action-footer">
          <button type="button" class="ta-btn ta-btn-ghost" @click="printReport">打印 / 保存 PDF</button>
          <button type="button" class="ta-btn ta-btn-primary" @click="goGrades">返回成绩</button>
        </footer>
      </div>
    </div>

    <TeacherDialog
      :model-value="Boolean(scoreDialog)"
      title="确认修改分数"
      size="confirm"
      :busy="scoreSaving"
      :close-on-backdrop="false"
      @update:model-value="value => { if (!value) cancelScoreChange() }"
    >
      <div v-if="scoreDialog" class="score-dialog">
        <p class="score-dialog__summary">
          第 {{ scoreDialog.number }} 题：将得分从
          <strong>{{ scoreDialog.originalScore ?? '未作答' }}</strong>
          修改为 <strong>{{ scoreDialog.score }}</strong> / {{ scoreDialog.points }} 分
        </p>
        <label class="score-dialog__reason">
          <span>改分理由</span>
          <textarea v-model="scoreReason" class="ta-textarea" maxlength="1000" rows="4" placeholder="请填写修改分数的理由（至少 3 个字）" :disabled="scoreSaving"></textarea>
        </label>
        <p v-if="scoreReasonError" class="score-dialog__error" role="alert">{{ scoreReasonError }}</p>
        <p class="ta-help">提交时会携带当前结果修订号；若他人已更新，系统会重新读取最新成绩而不会自动覆盖。</p>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions score-dialog__actions">
          <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="scoreSaving" @click="cancelScoreChange">取消</button>
          <button type="button" class="ta-btn ta-btn-primary" :disabled="scoreSaving" :aria-busy="scoreSaving" @click="confirmScoreChange">{{ scoreSaving ? '正在保存…' : '确认修改' }}</button>
        </div>
      </template>
    </TeacherDialog>
  </AppLayout>
</template>

<style scoped>
.detail-error { max-width: 560px; margin: 48px auto; text-align: center; }
.detail-error h2 { margin: 0 0 8px; font: 600 24px/1.3 var(--ta-title-font); }
.detail-error p { margin: 0 0 14px; color: var(--ta-muted); line-height: 1.7; }
.detail-error .retry-btn { margin-right: 8px; }
.detail-loading { display: grid; gap: 12px; }
.detail-loading span { height: 86px; }
.detail-shell { display: grid; grid-template-columns: 220px minmax(0, 1fr); gap: 0; align-items: start; margin: -8px -4px 0; }
.answer-nav { position: sticky; top: 92px; align-self: start; display: flex; flex-direction: column; gap: 10px; min-height: 360px; padding: 18px 20px 18px 0; border-right: 1px solid var(--ta-line); }
.nav-back { margin: 0 0 6px; }
.nav-title { margin: 0 0 8px; font: 600 20px/1.3 var(--ta-title-font); color: #202827; }
.answer-nav-scroll { display: grid; gap: 14px; }
.nav-group-title { margin: 0 0 5px; color: var(--ta-muted); font-size: 12px; }
.nav-question { display: flex; align-items: baseline; gap: 8px; width: 100%; padding: 8px 10px; border: 0; border-radius: 3px; background: transparent; color: var(--ta-ink); text-align: left; font-size: 13px; line-height: 1.5; }
.nav-question:hover { background: #f0f2ed; }
.nav-question.is-active { background: var(--ta-selected); color: var(--ta-green); font-weight: 600; }
.nav-number { flex: none; font-variant-numeric: tabular-nums; }
.nav-label { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nav-foot { margin-top: 12px; padding-top: 14px; border-top: 1px solid var(--ta-line); }
.detail-content { min-width: 0; padding-left: 32px; }
.detail-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; }
.detail-head h1 { margin: 0; font: 600 32px/1.22 var(--ta-title-font); letter-spacing: -.015em; color: #202827; }
.candidate-line { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 22px; margin-top: 18px; padding: 12px 0; border-top: 1px solid var(--ta-line-strong); border-bottom: 1px solid var(--ta-line); color: var(--ta-muted); font-size: 13px; }
.candidate-line strong { color: var(--ta-ink); font-weight: 600; }
.candidate-line .ta-badge { min-height: 22px; }
.score-notice, .snapshot-warning { margin: 14px 0 0; }
.answer-layout { display: grid; grid-template-columns: minmax(0, 1fr) 282px; gap: 34px; align-items: start; padding-top: 4px; }
.paper-column { min-width: 0; }
.basis-column { display: grid; gap: 0; padding-left: 26px; border-left: 1px solid var(--ta-line); }
.basis-card { padding: 20px 0; border-bottom: 1px solid var(--ta-line); }
.basis-card:first-child { padding-top: 14px; }
.basis-card:last-child { border-bottom: 0; }
.basis-card h2 { margin: 0 0 12px; font: 600 20px/1.3 var(--ta-title-font); color: #202827; }
.basis-list { display: grid; gap: 0; margin: 0 0 12px; }
.basis-list > div { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--ta-line); }
.basis-list dt { color: var(--ta-muted); font-size: 13px; }
.basis-list dd { margin: 0; color: var(--ta-ink); font-size: 13px; text-align: right; overflow-wrap: anywhere; }
.edit-mode-badge { display: inline-block; margin: 0; padding: 4px 8px; border-radius: 3px; background: var(--ta-selected); color: var(--ta-green); font-size: 12px; }
.edit-mode-badge.review { background: #fcf1df; color: #8a5417; }
.analysis-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 16px; margin-bottom: 10px; }
.analysis-grid > span { display: grid; gap: 2px; padding: 8px 0; border-bottom: 1px solid var(--ta-line); }
.analysis-grid small { color: var(--ta-muted); font-size: 12px; }
.analysis-grid strong { color: var(--ta-ink); font-size: 15px; font-variant-numeric: tabular-nums; }
.analysis-grid em { color: var(--ta-muted); font-size: 11px; font-style: normal; }
.basis-copy { margin: 0 0 8px; color: var(--ta-muted); font-size: 13px; line-height: 1.75; }
.policy-card .ta-link { font-size: 13px; }
.action-footer { display: none; }
.score-dialog { display: grid; gap: 12px; color: #222a29; }
.score-dialog__summary { margin: 0; color: #4a5753; font-size: 14px; line-height: 1.75; }
.score-dialog__summary strong { color: #222a29; font-variant-numeric: tabular-nums; }
.score-dialog__reason { display: grid; gap: 6px; }
.score-dialog__reason span { color: #37433f; font-size: 13px; font-weight: 500; }
.score-dialog__reason textarea { min-height: 96px; padding: 9px 11px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: 14px/1.6 "Noto Sans SC", "Microsoft YaHei", sans-serif; resize: vertical; }
.score-dialog__reason textarea:focus { border-color: #136548; outline: none; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.score-dialog__error { margin: 0; color: #a23e33; font-size: 12px; }
.score-dialog__actions { display: flex; justify-content: flex-end; gap: 10px; width: 100%; }
@media (max-width: 1100px) {
  .detail-shell { grid-template-columns: 190px minmax(0, 1fr); }
  .detail-content { padding-left: 24px; }
  .answer-layout { grid-template-columns: 1fr; gap: 20px; }
  .basis-column { padding-left: 0; border-left: 0; border-top: 1px solid var(--ta-line); grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 24px; }
}
@media (max-width: 760px) {
  .detail-shell { grid-template-columns: minmax(0, 1fr); }
  .answer-nav { position: static; padding: 0 0 12px; border-right: 0; border-bottom: 1px solid var(--ta-line); min-height: 0; }
  .answer-nav-scroll { display: grid; gap: 8px; min-width: 0; }
  .nav-group { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-width: 0; }
  .nav-group-title { margin: 0; white-space: nowrap; }
  .nav-question { width: auto; min-height: 44px; max-width: 100%; white-space: nowrap; }
  .nav-foot { display: none; }
  .detail-content { padding-left: 0; }
  .detail-head { flex-direction: column; gap: 12px; }
  .detail-head h1 { font-size: 26px; }
  .basis-column { grid-template-columns: 1fr; }
  .action-footer { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--ta-line); }
}
@media print {
  .answer-nav, .detail-head .ta-page-actions, .action-footer, .score-notice, .policy-card { display: none !important; }
  .detail-shell { display: block; margin: 0; }
  .detail-content { padding: 0; }
  .answer-layout { grid-template-columns: 1fr; }
  .basis-column { border: 0; padding: 0; }
}
</style>
