<script setup>
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherExamPaper from '../../components/teacher/exam/TeacherExamPaper.vue'
import { examsAPI } from '../../api/exams.js'
import { useAppStore } from '../../stores/app.js'
import { EXAM_GRADE_STATUS_MAP, statusBadge } from '../../utils/status.js'
import { formatDateTime } from '../../utils/format.js'
import { areaPathForRole } from '../../router/roleHome.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const area = (suffix) => areaPathForRole((route.path || '').startsWith('/admin') ? 'admin' : 'teacher', suffix)
const loading = ref(true)
const loadFailed = ref(false)
const scoreNotice = ref('')
const savingKey = ref(null)
const revertKey = ref(0)
const scoreErrors = reactive({})
const scoreDialog = ref(null)
const scoreReason = ref('')
const scoreReasonError = ref('')
const payload = ref({ exam: {}, student: {}, submission: {}, analysis: {}, answers: [], questions: [] })

const pointsSnapshotMissing = computed(() => payload.value.submission.points_snapshot_complete === false
  || (payload.value.questions || []).some(question => question.points == null))
const statusLabel = computed(() => payload.value.submission.status === 'graded'
  ? '已完成'
  : statusBadge(EXAM_GRADE_STATUS_MAP, payload.value.submission.status).label)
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
const canEditScores = computed(() => !pointsSnapshotMissing.value
  && ['graded', 'review_required'].includes(payload.value.submission.status))
const editModeLabel = computed(() => pointsSnapshotMissing.value
  ? '缺少可信分值基线' : payload.value.submission.status === 'review_required'
    ? '待复核 · 可逐题改分' : '已完成 · 可逐题改分')

function printReport() { window.print() }

async function load() {
  loading.value = true
  loadFailed.value = false
  try {
    const res = await examsAPI.getGradeDetail(route.params.id, route.params.submissionId)
    payload.value = res.data
    for (const key of Object.keys(scoreErrors)) delete scoreErrors[key]
  } catch {
    loadFailed.value = true
  } finally {
    loading.value = false
  }
}

function findQuestion(questionId) {
  return (payload.value.questions || []).find((question) => Number(question.id) === Number(questionId))
}

function openScoreDialog({ answerId, questionId, questionNumber, score }) {
  if (!canEditScores.value || savingKey.value != null || loadFailed.value || loading.value) return
  const question = findQuestion(questionId) || {}
  const answer = (payload.value.answers || []).find((item) => Number(item.question_id) === Number(questionId))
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
  scoreDialog.value = null
  scoreReason.value = ''
  scoreReasonError.value = ''
  revertKey.value += 1
}

async function confirmScoreChange() {
  const pending = scoreDialog.value
  if (!pending) return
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
    <section v-if="loadFailed" class="detail-error" role="alert">
      <h2>成绩详情加载失败</h2>
      <p>{{ scoreNotice || '暂时无法读取试卷，请稍后重试。' }}</p>
      <button type="button" class="btn-primary retry-btn" @click="load">重试</button>
      <button type="button" class="btn-ghost" @click="router.push(area(`/exams/${route.params.id}/grades`))">返回成绩总览</button>
    </section>
    <section v-else-if="!loading" class="detail-page">
      <button class="back-link" @click="router.push(area(`/exams/${route.params.id}/grades`))"><AppIcon name="back" :size="17" />返回成绩总览</button>
      <header class="page-head"><div><h1>学生成绩详情</h1><p>考试名称：{{ payload.exam.title }}</p></div></header>

      <section class="identity-card">
        <div class="identity-item student"><span class="avatar">{{ payload.student.name?.slice(0, 1) || '学' }}</span><span><small>学生姓名</small><strong>{{ payload.student.name }}</strong></span></div>
        <div class="identity-item"><span class="identity-icon blue"><AppIcon name="user" :size="21" /></span><span><small>学号</small><strong>{{ payload.student.number }}</strong></span></div>
        <div class="identity-item"><span class="identity-icon purple"><AppIcon name="exam" :size="21" /></span><span><small>考试名称</small><strong>{{ payload.exam.title }}</strong></span></div>
        <div class="identity-item"><span class="identity-icon green"><AppIcon name="course" :size="21" /></span><span><small>所属课程</small><strong>{{ payload.exam.course_title }}</strong></span></div>
        <div class="identity-item"><span class="identity-icon orange"><AppIcon name="clock" :size="21" /></span><span><small>提交时间</small><strong>{{ formatDateTime(payload.submission.submitted_at) }}</strong></span></div>
        <div class="final-score"><small>总分</small><strong>{{ payload.submission.score ?? '—' }}<em> 分</em></strong><span class="complete-pill">{{ statusLabel }}</span></div>
      </section>
      <p v-if="scoreNotice" class="snapshot-warning score-notice" role="alert">{{ scoreNotice }}</p>
      <p v-if="pointsSnapshotMissing" class="snapshot-warning" role="alert">
        该提交缺少考试开始时的分值快照，系统不会使用当前题目分值代替；请先修复历史基线后再修改正式成绩。
      </p>

      <section class="content-grid">
        <article class="question-panel">
          <header class="paper-panel-head">
            <div>
              <p class="eyebrow">TEACHER REVIEW</p>
              <h2>题目得分明细 · 试卷讲评</h2>
              <p class="panel-subtitle">按学生端试卷版式展示学生作答与标准答案，可编辑题目可在核对后逐题改分。</p>
            </div>
            <span class="edit-mode-badge" :class="{ review: payload.submission.status === 'review_required' }">{{ canEditScores ? editModeLabel : '当前状态不可改分' }}</span>
          </header>

          <TeacherExamPaper
            :questions="payload.questions || []"
            :answers="payload.answers || []"
            :editable="canEditScores"
            :saving-key="savingKey"
            :revert-key="revertKey"
            :score-errors="scoreErrors"
            @save-score="openScoreDialog"
          />
        </article>

        <aside class="analysis-column">
          <article v-if="scorePercent != null" class="analysis-card"><h2>成绩分析</h2><div class="analysis-grid"><span><i class="analysis-icon blue"><AppIcon name="clipboard" :size="20" /></i><small>客观题得分</small><strong>{{ payload.analysis.objective_score }} <em>/ {{ payload.analysis.objective_total }}</em></strong></span><span><i class="analysis-icon green"><AppIcon name="code" :size="20" /></i><small>编程题得分</small><strong>{{ payload.analysis.code_score }} <em>/ {{ payload.analysis.code_total }}</em></strong></span><span><i class="analysis-icon purple"><AppIcon name="pie" :size="20" /></i><small>正确率</small><strong>{{ accuracy == null ? '—' : `${accuracy}%` }}</strong></span><span><i class="analysis-icon slate"><AppIcon name="clock" :size="20" /></i><small>用时</small><strong>{{ payload.submission.elapsed_minutes ?? '—' }} <em>分钟</em></strong></span><span><i class="analysis-icon purple"><AppIcon name="user" :size="20" /></i><small>成绩水平</small><strong>{{ scoreRate >= 90 ? '优秀' : scoreRate >= 60 ? '合格' : '待提升' }}</strong></span><span><i class="analysis-icon blue"><AppIcon name="trophy" :size="20" /></i><small>得分率</small><strong>{{ scorePercent }}%</strong></span></div></article>

          <article class="teacher-card">
            <h2>评阅说明</h2>
            <p v-if="payload.submission.review_reason">{{ payload.submission.review_reason }}</p>
            <p v-else-if="pointsSnapshotMissing">分值基线缺失，暂不展示成绩分析。</p>
            <p v-else-if="payload.submission.status === 'review_required'">本次考试待复核，请核对试卷中的作答和逐题得分。</p>
            <p v-else-if="scorePercent == null">当前状态：{{ statusLabel }}。总分和满分确认后再展示成绩分析。</p>
            <p v-else>系统已完成本次考试评分。请对照标准答案与学生作答核对分数。</p>
          </article>

          <article v-if="scorePercent != null" class="ability-card"><h2>能力维度分析</h2><div class="score-ring" :style="{ background: `conic-gradient(var(--accent) 0 ${scorePercent}%, var(--surface-subtle) ${scorePercent}% 100%)` }"><span><strong>{{ payload.submission.score ?? '—' }}</strong><small>总分</small></span></div><div class="dimension-list"><span><small>基础知识</small><strong>{{ payload.analysis.objective_score }} / {{ payload.analysis.objective_total }}</strong><i><b :style="{ width: `${payload.analysis.objective_total ? payload.analysis.objective_score / payload.analysis.objective_total * 100 : 0}%` }"></b></i></span><span><small>程序设计能力</small><strong>{{ payload.analysis.code_score }} / {{ payload.analysis.code_total }}</strong><i><b :style="{ width: `${payload.analysis.code_total ? payload.analysis.code_score / payload.analysis.code_total * 100 : 0}%` }"></b></i></span><span><small>总得分率</small><strong>{{ scorePercent }}%</strong><i><b :style="{ width: `${scorePercent}%` }"></b></i></span></div></article>
        </aside>
      </section>

      <div v-if="scoreDialog" class="modal-backdrop" @click.self="cancelScoreChange">
        <div class="score-dialog" v-dialog-focus role="dialog" aria-modal="true" aria-label="确认修改分数">
          <h2>确认修改分数</h2>
          <p class="score-dialog__summary">
            第 {{ scoreDialog.number }} 题：将得分从
            <strong>{{ scoreDialog.originalScore ?? '未作答' }}</strong>
            修改为 <strong>{{ scoreDialog.score }}</strong> / {{ scoreDialog.points }} 分
          </p>
          <label class="score-dialog__reason">
            <span>改分理由</span>
            <textarea v-model="scoreReason" maxlength="1000" rows="4" placeholder="请填写修改分数的理由（至少 3 个字）"></textarea>
          </label>
          <p v-if="scoreReasonError" class="score-dialog__error">{{ scoreReasonError }}</p>
          <div class="score-dialog__actions">
            <button type="button" class="btn-ghost" @click="cancelScoreChange">取消</button>
            <button type="button" class="btn-primary" @click="confirmScoreChange">确认修改</button>
          </div>
        </div>
      </div>

      <footer class="action-footer"><button @click="printReport"><AppIcon name="clipboard" :size="18" />打印 / 保存 PDF</button><button class="btn-primary" @click="router.push(area(`/exams/${route.params.id}/grades`))">返回成绩总览</button></footer>
    </section>
    <section v-else class="detail-loading"><span v-for="i in 6" :key="i" class="skeleton"></span></section>
  </AppLayout>
</template>

<style scoped>
.detail-error { max-width: 560px; margin: 48px auto; text-align: center; }
.detail-error p { margin: 12px 0; color: var(--muted); }
.detail-error .retry-btn { margin-right: 8px; }
.snapshot-warning{margin:0 0 14px;padding:12px 14px;border:1px solid var(--warning);border-radius:var(--radius-md);background:var(--warning-bg);color:var(--warning);font-size:13px;line-height:1.6}
.detail-page{display:flex;flex-direction:column;gap:15px;padding-bottom:78px}.back-link{align-self:flex-start;padding:0;border:0;color:var(--accent);background:transparent}.page-head h1{margin:0 0 4px;color:var(--fg);font-size:28px;letter-spacing:-.025em}.page-head p{margin:0;color:var(--muted);font-size:14px}
.identity-card{display:grid;grid-template-columns:1.1fr repeat(4,1fr) 1.05fr;align-items:center;min-height:88px;padding:13px 17px;border:1px solid var(--border);border-radius: var(--radius-lg);background:var(--surface)}.identity-item{display:flex;align-items:center;gap:10px;min-width:0;padding:0 12px}.identity-item.student{padding-left:0}.avatar,.identity-icon{display:grid;place-items:center;flex:none;width:42px;height:42px;border-radius:50%}.avatar{color:var(--surface);background:linear-gradient(135deg,var(--info),var(--info))}.identity-icon{border-radius: var(--radius-lg)}.identity-icon.blue{color:var(--accent);background:var(--accent-soft)}.identity-icon.purple{color:var(--info);background:var(--info-bg)}.identity-icon.green{color:var(--success);background:var(--success-bg)}.identity-icon.orange{color:var(--warning);background:var(--warning-bg)}.identity-item span:last-child{min-width:0}.identity-item small,.identity-item strong{display:block}.identity-item small{color:var(--muted);font-size:12px}.identity-item strong{overflow:hidden;margin-top:3px;color:var(--fg);font-size:13px;text-overflow:ellipsis;white-space:nowrap}.final-score{display:grid;grid-template-columns:1fr auto;gap:2px 10px;padding-left:18px;border-left:1px solid var(--border)}.final-score small{color:var(--muted);font-size:12px}.final-score strong{color:var(--accent);font-size:26px;line-height:1}.final-score em{font-size:12px;font-style:normal}.complete-pill{grid-column:2;grid-row:1/3;align-self:center;padding:4px 9px;border-radius: var(--radius-full);color:var(--success);background:var(--success-bg);font-size:11px}
.content-grid{display:grid;grid-template-columns:1.12fr .88fr;gap:15px}.question-panel,.analysis-card,.teacher-card,.ability-card{border:1px solid var(--border);border-radius: var(--radius-lg);background:var(--surface);box-shadow:none}
.question-panel{overflow:hidden;min-width:0}
.paper-panel-head{display:flex;align-items:flex-start;justify-content:space-between;gap:14px;padding:16px 18px;border-bottom:1px solid var(--border)}
.paper-panel-head h2{margin:0;color:var(--fg);font-size:15px}.eyebrow{margin:0 0 5px;color:var(--accent);font:700 10px/1 var(--font-mono);letter-spacing:.14em}.panel-subtitle{margin:6px 0 0;color:var(--muted);font-size:12px;line-height:1.6}
.edit-mode-badge{flex:none;padding:5px 9px;border-radius: var(--radius-full);color:var(--success);background:var(--success-bg);font-size:11px}.edit-mode-badge.review{color:var(--warning);background:var(--warning-bg)}
.analysis-column{display:flex;flex-direction:column;gap:12px}.analysis-card,.teacher-card,.ability-card{padding:16px}.analysis-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:13px}.analysis-grid>span{display:grid;grid-template-columns:34px 1fr;align-items:center;padding:10px;border:1px solid var(--border);border-radius: var(--radius-md)}.analysis-icon{grid-row:1/3;display:grid;place-items:center;width:30px;height:30px;border-radius: var(--radius-md);font-style:normal}.analysis-icon.blue{color:var(--accent);background:var(--accent-soft)}.analysis-icon.green{color:var(--success);background:var(--success-bg)}.analysis-icon.purple{color:var(--info);background:var(--info-bg)}.analysis-icon.slate{color:var(--muted);background:var(--surface-subtle)}.analysis-grid small{color:var(--muted);font-size:11px}.analysis-grid strong{color:var(--fg);font-size:17px}.analysis-grid em{color:var(--muted);font-size:11px;font-style:normal}.teacher-card p{margin:9px 0 0;color:var(--muted);font-size:13px;line-height:1.7}.ability-card{display:grid;grid-template-columns:126px 1fr;gap:8px 20px}.ability-card h2{grid-column:1/-1}.analysis-card h2,.teacher-card h2,.ability-card h2{margin:0;color:var(--fg);font-size:15px}.score-ring{display:grid;place-items:center;width:116px;height:116px;margin-top:10px;border-radius:50%;position:relative}.score-ring::after{content:'';position:absolute;width:82px;height:82px;border-radius:50%;background:var(--surface)}.score-ring span{z-index:1;display:grid;text-align:center}.score-ring strong{color:var(--fg);font-size:24px}.score-ring small{color:var(--muted);font-size:11px}.dimension-list{display:grid;align-content:center;gap:11px}.dimension-list span{display:grid;grid-template-columns:1fr auto;gap:5px}.dimension-list small{color:var(--muted)}.dimension-list strong{color:var(--fg);font-size:12px}.dimension-list i{grid-column:1/-1;height:5px;overflow:hidden;border-radius: var(--radius-full);background:var(--surface-subtle)}.dimension-list b{display:block;height:100%;border-radius:inherit;background:var(--accent)}
.action-footer{position:fixed;z-index:5;right:0;bottom:0;left:var(--sidebar-width,260px);display:flex;justify-content:center;gap:12px;padding:12px;border-top:1px solid var(--border);background:oklch(0.99 0.001 95 / 0.96);backdrop-filter:blur(8px)}.action-footer button{min-width:145px}.detail-loading{display:grid;gap:14px}.detail-loading .skeleton{height:90px}
.modal-backdrop{position:fixed;inset:0;z-index:300;display:grid;place-items:center;padding:20px;background:oklch(0.2 0.01 150 / 0.35)}
.score-dialog{display:grid;gap:14px;width:min(440px,calc(100vw - 32px));padding:20px;border:1px solid var(--border);border-radius: var(--radius-lg);background:var(--surface);box-shadow:var(--shadow-lg)}
.score-dialog h2{margin:0;color:var(--fg);font-size:18px}
.score-dialog__summary{margin:0;color:var(--muted);font-size:13px;line-height:1.7}
.score-dialog__summary strong{color:var(--fg);font-variant-numeric:tabular-nums}
.score-dialog__reason{display:grid;gap:6px}
.score-dialog__reason span{color:var(--muted);font-size:12px}
.score-dialog__reason textarea{min-height:88px;padding:9px 11px;border:1px solid var(--border);border-radius: var(--radius-md);background:var(--surface);color:var(--fg);font:13px/1.6 var(--font-sans);resize:vertical}
.score-dialog__reason textarea:focus{border-color:var(--accent);outline:none;box-shadow:0 0 0 3px var(--accent-soft)}
.score-dialog__error{margin:0;color:var(--danger);font-size:12px}
.score-dialog__actions{display:flex;justify-content:flex-end;gap:10px}
.score-dialog__actions button{min-width:110px}
@media(max-width:1250px){.identity-card{grid-template-columns:repeat(3,1fr);gap:14px}.final-score{border-left:0}.content-grid{grid-template-columns:1fr}.analysis-grid{grid-template-columns:repeat(3,1fr)}}@media(max-width:760px){.identity-card{grid-template-columns:1fr 1fr}.analysis-grid{grid-template-columns:1fr 1fr}.ability-card{grid-template-columns:1fr}.ability-card h2{grid-column:auto}.score-ring{justify-self:center}.action-footer{left:0;overflow:auto;justify-content:flex-start}.action-footer button{min-width:130px}}@media print{.back-link,.action-footer{display:none}.detail-page{padding:0}.content-grid{grid-template-columns:1fr}}
</style>
