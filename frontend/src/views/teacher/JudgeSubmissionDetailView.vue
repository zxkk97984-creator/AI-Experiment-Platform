<script setup>
// F05 作业提交详情（教师 A01 全宽）。展示实际绑定的运行语言/环境与可信评分来源，
// 区分协议日志（结构化结果）、stdout、stderr；保留正式改分、原因、历史与只读边界。
// 不解析学生 stdout/stderr 决定分数，不展示私有用例给学生的任何边界变更。
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import CodeBlock from '../../components/common/CodeBlock.vue'
import { submissionsAPI } from '../../api/submissions.js'
import { judgeAPI } from '../../api/judge.js'
import { formatSubmissionScore } from '../../utils/submissionScore.js'
import { useAppStore } from '../../stores/app.js'
import { formatDateTime } from '../../utils/format.js'
import { readString, rolePrefix, safeReturnTo } from '../../components/submission/queryState.js'
import { parseApiError } from '../../components/submission/experimentReview.js'
import { useSubmissionContext } from '../../components/submission/useSubmissionContext.js'
import { gradingSourceInfo, manualHistory, protocolLog, resultSummary, runtimeInfo } from '../../components/submission/judgeDetail.js'

const route = useRoute()
const router = useRouter()
const context = useSubmissionContext()
let appStore = null
const notice = ref('')

const detail = ref(null)
const loading = ref(true)
const loadError = ref('')
const forbidden = ref(false)
const notFound = ref(false)

const area = computed(() => (String(route.path || '').startsWith('/admin') ? 'admin' : 'teacher'))
const isAdmin = computed(() => area.value === 'admin')
const prefix = computed(() => rolePrefix(area.value))
const defaultReturn = computed(() => `${prefix.value}/submissions/unified`)
const returnTo = computed(() => {
  const candidate = safeReturnTo(readString(route.query?.return_to, ''))
  return candidate && (candidate === prefix.value || candidate.startsWith(`${prefix.value}/`) || candidate.startsWith(`${prefix.value}?`))
    ? candidate
    : defaultReturn.value
})

// 人工评分（A06）：分数 + 理由 + 乐观并发修订号
const manualOpen = ref(false)
const manualScore = ref(null)
const manualReason = ref('')
const manualSubmitting = ref(false)
const manualError = ref('')

const sourceInfo = computed(() => gradingSourceInfo(detail.value))
const runtime = computed(() => runtimeInfo(detail.value))
const summary = computed(() => resultSummary(detail.value))
const protocol = computed(() => protocolLog(detail.value))
const historyRows = computed(() => manualHistory(detail.value))
const headerTitle = computed(() => {
  const d = detail.value || {}
  return [d.assignment_title, d.question_title].filter(Boolean).join(' · ') || '作业提交详情'
})
const headingContext = computed(() => {
  const d = detail.value || {}
  const offering = isAdmin.value ? null : context.currentOffering.value
  const course = d.course_title || d.course_name || offering?.course_title || offering?.course_name || ''
  const className = d.class_name || d.offering_name || offering?.class_name || offering?.name || ''
  return { course, className }
})
const overrideDisabledReason = computed(() => {
  const d = detail.value || {}
  if (d.readonly || d.read_only) return '当前成绩为只读，不能修改最终分。'
  if (d.can_override === false) return '当前账号无权修改最终分。'
  return ''
})
const hasStdout = computed(() => typeof detail.value?.stdout === 'string' && detail.value.stdout.length > 0)
const hasStderr = computed(() => typeof detail.value?.stderr === 'string' && detail.value.stderr.length > 0)
const lastError = computed(() => detail.value?.last_error || detail.value?.error || '')

function toast(message, type = 'info') {
  try {
    if (!appStore) appStore = useAppStore()
    appStore.showToast(message, type)
  } catch {
    notice.value = message
  }
}

function openManual() {
  if (overrideDisabledReason.value) return
  manualOpen.value = true
  manualError.value = ''
  manualScore.value = detail.value?.score ?? null
  manualReason.value = ''
}

async function submitManual() {
  if (manualSubmitting.value) return
  manualError.value = ''
  const input = String(manualScore.value ?? '').trim()
  const score = Number(input)
  if (!input || !Number.isFinite(score) || score < 0 || score > 100) {
    manualError.value = '请填写 0 到 100 之间的分数'
    return
  }
  if (!manualReason.value.trim()) {
    manualError.value = '请填写评分理由（将写入审计记录）'
    return
  }
  const revision = detail.value?.result_revision
  if (!Number.isInteger(revision) || revision < 0) {
    manualError.value = '当前结果缺少修订号，请刷新详情后重试'
    return
  }
  manualSubmitting.value = true
  try {
    const { data } = await judgeAPI.manualScore(route.params.id, {
      score,
      reason: manualReason.value.trim(),
      // 乐观并发：带上当前结果修订号，别人改过就 409 而不是静默覆盖。
      expectedResultRevision: revision,
    })
    detail.value = { ...detail.value, ...(data && typeof data === 'object' ? data : {}) }
    manualOpen.value = false
    toast('人工评分已保存', 'success')
  } catch (error) {
    const parsed = parseApiError(error)
    const currentRevision = parsed.fields?.current_revision ?? parsed.fields?.current_result_revision
    if (parsed.code === 'GRADING_IN_PROGRESS' || parsed.code === 'AI_GRADING_IN_PROGRESS') {
      manualError.value = '判题或 AI 评分仍在进行，请稍后重试'
    } else if (parsed.code === 'RESULT_REVISION_CONFLICT') {
      manualError.value = `结果已被其他人更新${currentRevision != null ? `（当前修订号 ${currentRevision}）` : ''}，请刷新后重试`
    } else {
      manualError.value = parsed.message || '人工评分失败，请稍后重试'
    }
  } finally {
    manualSubmitting.value = false
  }
}

async function load() {
  loading.value = true
  loadError.value = ''
  forbidden.value = false
  notFound.value = false
  try {
    const { data } = await submissionsAPI.getTeacherJudgeDetail(route.params.id)
    detail.value = data
  } catch (error) {
    const parsed = parseApiError(error)
    if (parsed.status === 403 || parsed.code === 'FORBIDDEN') forbidden.value = true
    else if (parsed.status === 404 || parsed.code === 'NOT_FOUND') notFound.value = true
    else loadError.value = parsed.message || '加载提交详情失败，请稍后重试。'
  } finally {
    loading.value = false
  }
}

function goBack() {
  router.push(returnTo.value)
}
function openAiDetail() {
  if (!detail.value?.ai_grade_id) return
  router.push({ path: `${prefix.value}/ai-grading/${detail.value.ai_grade_id}`, query: { return_to: returnTo.value, status: detail.value.ai_needs_review ? 'review_required' : 'all' } })
}

onMounted(() => {
  if (!isAdmin.value) context.load()
  load()
})
</script>

<template>
  <AppLayout content-mode="workspace">
    <div class="ta-page judge-page">
      <div v-if="loading" class="judge-loading" aria-label="正在加载作业提交详情" aria-busy="true">
        <div class="sk-title"></div>
        <div class="sk-line"></div>
        <div class="sk-grid"><div class="sk-block"></div><div class="sk-block"></div></div>
      </div>

      <template v-else-if="forbidden">
        <div class="judge-state" role="alert">
          <AppIcon name="warning" :size="26" />
          <h2>无权查看这份作业提交</h2>
          <p>你已不在此课程或教学班的权限范围内，无法查看学生代码、运行输出或评分依据。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">返回提交与评分</button>
        </div>
      </template>

      <template v-else-if="notFound">
        <div class="judge-state">
          <AppIcon name="assignment" :size="26" />
          <h2>提交记录不存在或已不可见</h2>
          <p>该作业提交可能已被删除，或不在当前账号可见的课程范围内。</p>
          <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">返回提交与评分</button>
        </div>
      </template>

      <template v-else-if="loadError">
        <div class="judge-state" role="alert">
          <AppIcon name="warning" :size="26" />
          <h2>提交详情暂时无法加载</h2>
          <p>{{ loadError }}</p>
          <div class="judge-state-actions">
            <button type="button" class="ta-btn ta-btn-ghost" @click="load">重新加载</button>
            <button type="button" class="ta-btn ta-btn-ghost" @click="goBack">返回提交与评分</button>
          </div>
        </div>
      </template>

      <template v-else-if="detail">
        <header class="judge-head">
          <div class="judge-title-wrap">
            <h1 class="judge-title">{{ headerTitle }}</h1>
            <p class="judge-sub">
              <button type="button" class="ta-link judge-back" @click="goBack">← 提交与评分</button>
              <span v-if="headingContext.course || headingContext.className" class="judge-context">
                <span>{{ headingContext.course || '课程未记录' }}</span>
                <template v-if="headingContext.className"><span class="judge-slash">/</span><span>{{ headingContext.className }}</span></template>
              </span>
            </p>
          </div>
        </header>

        <section class="judge-student-strip" aria-label="提交摘要">
          <span>学生 <strong>{{ detail.student_name || '未命名学生' }}</strong></span>
          <span class="judge-mono">{{ detail.student_no || '—' }}</span>
          <span>提交时间 {{ formatDateTime(detail.finished_at || detail.created_at) }}</span>
          <span>{{ summary.passed ?? '—' }} / {{ summary.total ?? '—' }}</span>
          <span class="ta-badge" :class="sourceInfo.tone">{{ sourceInfo.headerLabel }}</span>
        </section>
        <p v-if="notice" class="ta-help" role="status">{{ notice }}</p>

        <div class="judge-grid">
          <div class="judge-main">
            <section class="judge-section">
              <h2 class="judge-h2">学生代码</h2>
              <CodeBlock
                :code="detail.code || ''"
                :language="runtime.language"
                :language-label="runtime.runtimeLabel"
                filename=""
                role="本次运行环境"
              />
            </section>

            <section class="judge-section">
              <div class="judge-section-head">
                <h2 class="judge-h2">测试结果</h2>
                <span class="judge-badge-soft" :class="sourceInfo.tone">{{ sourceInfo.sourceLabel }}</span>
              </div>
              <div class="judge-summary-grid">
                <div class="judge-summary-item">
                  <span class="judge-summary-label">通过数</span>
                  <strong>{{ summary.passed ?? '—' }} / {{ summary.total ?? '—' }}</strong>
                </div>
                <div class="judge-summary-item">
                  <span class="judge-summary-label">执行耗时</span>
                  <strong>{{ summary.elapsedMs != null ? `${summary.elapsedMs} ms` : '—' }}</strong>
                </div>
                <div class="judge-summary-item">
                  <span class="judge-summary-label">失败阶段</span>
                  <strong>{{ summary.failureStage || '—' }}</strong>
                </div>
                <div class="judge-summary-item judge-summary-source">
                  <span class="judge-summary-label">评分来源</span>
                  <strong>{{ sourceInfo.sourceLabel }}</strong>
                </div>
              </div>
              <p class="judge-source-desc">{{ sourceInfo.description }}</p>
              <ul v-if="summary.suggestions.length" class="judge-suggestions" aria-label="处理建议">
                <li v-for="(suggestion, index) in summary.suggestions" :key="index">{{ suggestion }}</li>
              </ul>
              <div v-if="summary.systemErrors.length || summary.diagnostic" class="judge-diagnostic">
                <div v-if="summary.diagnostic" class="judge-diagnostic-row">
                  <span>结构化诊断</span>
                  <span>{{ summary.diagnostic.code ? `${summary.diagnostic.code} · ` : '' }}{{ summary.diagnostic.message || '' }}</span>
                </div>
                <div v-for="(error, index) in summary.systemErrors" :key="index" class="judge-diagnostic-row">
                  <span>系统错误 {{ index + 1 }}</span>
                  <span>{{ error }}</span>
                </div>
              </div>

              <div v-if="summary.groups.length" class="ta-table-wrap judge-group-wrap">
                <table class="ta-table judge-group-table">
                  <thead>
                    <tr><th scope="col">测试分组</th><th scope="col">通过</th><th scope="col">失败</th><th scope="col">错误</th><th scope="col" class="is-numeric">得分</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="(group, index) in summary.groups" :key="group.id || index">
                      <td>{{ group.name || group.id || `分组 ${index + 1}` }}</td>
                      <td>{{ group.counts?.passed ?? '—' }}</td>
                      <td>{{ group.counts?.failed ?? '—' }}</td>
                      <td>{{ group.counts?.errors ?? '—' }}</td>
                      <td class="is-numeric">{{ group.score ?? '—' }} / {{ group.max_score ?? '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p v-else class="ta-help">结构化结果未返回测试分组明细；通过数以服务端汇总字段为准。</p>
            </section>

            <section class="judge-section">
              <h2 class="judge-h2">运行输出</h2>
              <div class="judge-output-block">
                <h3>标准输出（stdout）</h3>
                <pre v-if="hasStdout" class="judge-terminal" data-testid="stdout-block"><code>{{ detail.stdout }}</code></pre>
                <p v-else class="judge-muted">本次运行没有标准输出。</p>
              </div>
              <div class="judge-output-block">
                <h3>标准错误（stderr）</h3>
                <pre v-if="hasStderr" class="judge-terminal is-error" data-testid="stderr-block"><code>{{ detail.stderr }}</code></pre>
                <p v-else class="judge-muted">本次运行没有标准错误输出。</p>
              </div>
              <div v-if="lastError" class="ta-alert is-danger judge-last-error" role="alert">
                判题异常：{{ lastError }}
              </div>
              <details class="judge-protocol" data-testid="protocol-log">
                <summary>查看技术日志（协议日志 / 结构化判题结果）</summary>
                <pre v-if="protocol.has" class="judge-terminal judge-protocol-body"><code>{{ protocol.text }}</code></pre>
                <p v-else class="judge-muted">本次详情未返回协议日志。</p>
              </details>
              <p class="ta-help">判定以判题服务的结构化结果为准；不会读取或解析学生 stdout/stderr 作为分数依据。</p>
            </section>
          </div>

          <aside class="judge-side">
            <section class="judge-side-card judge-score-card" aria-label="正式成绩">
              <h2 class="judge-h2">正式成绩</h2>
              <div class="metric em judge-score-metric">
                <span class="m-label">最终分</span>
                <div class="judge-score-line">
                  <span class="m-value">{{ formatSubmissionScore(detail.score) }}</span>
                  <small class="judge-score-denom">/ 100</small>
                </div>
              </div>
              <p class="judge-score-note">{{ sourceInfo.description }}</p>
              <dl class="judge-facts">
                <div><dt>评分来源</dt><dd>{{ sourceInfo.sourceLabel }}</dd></div>
                <div><dt>修订号</dt><dd> {{ detail.result_revision ?? '—' }}</dd></div>
                <div><dt>环境</dt><dd>{{ runtime.environmentLabel }}</dd></div>
                <div><dt>运行语言</dt><dd>{{ runtime.runtimeLabel }}</dd></div>
                <div v-if="detail.grading_version_number != null"><dt>判题规则</dt><dd>第 {{ detail.grading_version_number }} 版{{ detail.grading_version_status ? ` · ${detail.grading_version_status}` : '' }}</dd></div>
                <div v-if="detail.ai_grade_id" class="judge-ai-row">
                  <dt>AI 评分</dt>
                  <dd>
                    <span v-if="detail.ai_score != null">{{ formatSubmissionScore(detail.ai_score) }}</span>
                    <span class="ta-badge" :class="detail.ai_needs_review ? 'is-warn' : 'is-green'">{{ detail.ai_needs_review ? '需复核' : '已记录' }}</span>
                    <button type="button" class="ta-link judge-ai-link" @click="openAiDetail">查看 AI 评分详情</button>
                  </dd>
                </div>
              </dl>
              <button
                type="button"
                class="ta-btn ta-btn-ghost judge-manual-open"
                data-testid="manual-score-open"
                :disabled="Boolean(overrideDisabledReason)"
                :title="overrideDisabledReason || undefined"
                @click="openManual"
              >{{ detail.score != null ? '修改最终分' : '人工给分' }}</button>
              <p v-if="overrideDisabledReason" class="ta-help">{{ overrideDisabledReason }}</p>
            </section>

            <section v-if="manualOpen" class="judge-side-card" data-testid="manual-score-form">
              <h3>人工评分</h3>
              <p class="ta-help">人工分独立于自动判题与 AI：会写入新的结果版本与 append-only 审计记录；判题或 AI 在途时将被拒绝。</p>
              <label class="judge-field" for="manual-score-input">最终分
                <input id="manual-score-input" v-model="manualScore" class="ta-input" type="number" min="0" max="100" step="0.01" data-testid="manual-score-input" />
              </label>
              <label class="judge-field" for="manual-score-reason">评分理由（必填）
                <textarea id="manual-score-reason" v-model="manualReason" class="ta-textarea" rows="3" data-testid="manual-score-reason" placeholder="说明改分依据，将写入审计记录。"></textarea>
              </label>
              <p v-if="manualError" class="ta-error" role="alert" data-testid="manual-score-error">{{ manualError }}</p>
              <div class="judge-manual-actions">
                <button type="button" class="ta-btn ta-btn-primary" :disabled="manualSubmitting" data-testid="manual-score-submit" @click="submitManual">
                  {{ manualSubmitting ? '保存中…' : '保存人工分' }}
                </button>
                <button type="button" class="ta-btn ta-btn-ghost" :disabled="manualSubmitting" @click="manualOpen = false">取消</button>
              </div>
            </section>

            <section class="judge-side-card">
              <h3>人工调整</h3>
              <p class="ta-help">改分必须填写原因，保留原始结果和全部修订记录。</p>
              <div v-if="historyRows.length" class="judge-history">
                <h4>改分历史</h4>
                <ol class="judge-history-list">
                  <li v-for="item in historyRows" :key="item.key" class="judge-history-item">
                    <div class="judge-history-line">
                      <strong>{{ formatSubmissionScore(item.score) }} 分</strong>
                      <span>{{ item.reviewer }}<template v-if="item.createdAt"> · {{ formatDateTime(item.createdAt) }}</template></span>
                    </div>
                    <p v-if="item.reason">{{ item.reason }}</p>
                  </li>
                </ol>
              </div>
              <p v-else class="judge-muted">暂无人工改分历史。</p>
            </section>
          </aside>
        </div>
      </template>
    </div>
  </AppLayout>
</template>

<style scoped>
.judge-page { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.judge-title { margin: 0; font: 600 31px/1.2 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); letter-spacing: -.01em; color: #202827; overflow-wrap: anywhere; }
.judge-sub { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 18px; margin: 10px 0 0; color: var(--ta-muted, #66706c); font-size: 13px; }
.judge-back { font-size: 13px; }
.judge-context { display: inline-flex; flex-wrap: wrap; gap: 6px 8px; }
.judge-slash { color: #a0a8a3; }
.judge-student-strip { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 26px; padding: 13px 0; border-top: 1px solid var(--ta-line, #e1e4df); border-bottom: 1px solid var(--ta-line, #e1e4df); color: #37433f; font-size: 13px; }
.judge-student-strip strong { color: #1f2825; font-weight: 600; }
.judge-mono { font-family: var(--ta-mono, Consolas, monospace); font-weight: 500; letter-spacing: .02em; }
.judge-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(300px, 340px); gap: 42px; align-items: start; }
.judge-main { min-width: 0; display: flex; flex-direction: column; gap: 24px; }
.judge-section { min-width: 0; }
.judge-section-head { display: flex; align-items: center; justify-content: space-between; gap: 14px; }
.judge-h2 { margin: 0 0 12px; font: 600 20px/1.35 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.judge-section-head .judge-h2 { margin-bottom: 0; }
.judge-section .judge-h2 + :deep(.code-block) { margin-top: 4px; }
.judge-badge-soft { display: inline-flex; align-items: center; min-height: 25px; padding: 2px 9px; border-radius: 4px; background: #eef4ef; color: #136548; font-size: 12px; }
.judge-badge-soft.is-warn { background: #fcf1df; color: #8a5417; }
.judge-badge-soft.is-danger { background: #faeae6; color: #8d352b; }
.judge-badge-soft.is-info { background: #edf3f8; color: #2e5f8f; }
.judge-summary-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-top: 14px; }
.judge-summary-item { display: flex; flex-direction: column; gap: 5px; min-width: 0; padding: 12px 14px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.judge-summary-label { color: var(--ta-muted, #66706c); font-size: 12px; }
.judge-summary-item strong { color: #222a29; font-size: 15px; font-weight: 600; overflow-wrap: anywhere; }
.judge-source-desc { margin: 10px 0 0; color: var(--ta-muted, #66706c); font-size: 12px; line-height: 1.65; }
.judge-suggestions { margin: 12px 0 0; padding: 11px 14px 11px 30px; border-left: 3px solid var(--ta-green, #136548); background: #f1f6f2; color: #2d4b3e; font-size: 13px; line-height: 1.75; border-radius: 3px; }
.judge-diagnostic { margin-top: 12px; display: grid; gap: 6px; }
.judge-diagnostic-row { display: flex; flex-wrap: wrap; gap: 6px 12px; padding: 9px 12px; border-radius: 4px; background: #fcf1df; color: #6d4a17; font-size: 12px; line-height: 1.65; }
.judge-diagnostic-row > span:first-child { font-weight: 600; white-space: nowrap; }
.judge-group-wrap { margin-top: 16px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; overflow: auto; }
.judge-group-table { min-width: 520px; }
.judge-group-table th, .judge-group-table td { padding: 10px 14px; height: auto; }
.judge-output-block { margin-top: 10px; }
.judge-output-block h3 { margin: 0 0 6px; color: #2e3835; font-size: 13px; font-weight: 600; }
.judge-terminal { margin: 0; padding: 14px 16px; max-height: 280px; overflow: auto; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; color: #22302b; font-family: var(--ta-mono, Consolas, monospace); font-size: 12.5px; line-height: 1.7; white-space: pre-wrap; word-break: break-word; }
.judge-terminal.is-error { border-color: #ecc9c2; background: #fdf5f3; color: #7a3028; }
.judge-terminal code { padding: 0; border: 0; background: none; color: inherit; font: inherit; }
.judge-muted { margin: 0; color: var(--ta-muted, #66706c); font-size: 13px; line-height: 1.7; }
.judge-last-error { margin-top: 12px; }
.judge-protocol { margin-top: 14px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fff; }
.judge-protocol summary { min-height: 42px; padding: 10px 14px; cursor: pointer; color: #3e5a4d; font-size: 13px; font-weight: 500; }
.judge-protocol-body { border: 0; border-top: 1px solid var(--ta-line, #e1e4df); border-radius: 0 0 4px 4px; max-height: 340px; }
.judge-side { display: flex; flex-direction: column; gap: 16px; min-width: 0; }
.judge-side-card { padding: 0 0 0 26px; border-left: 1px solid var(--ta-line, #e1e4df); }
.judge-side-card h3 { margin: 0 0 8px; font: 600 17px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); color: #202827; }
.judge-side-card h4 { margin: 14px 0 8px; color: #2e3835; font-size: 13px; }
.judge-score-card .judge-h2 { margin-bottom: 8px; }
.judge-score-metric { display: flex; flex-direction: column; gap: 2px; margin-bottom: 6px; }
.judge-score-metric .m-label { color: var(--ta-muted, #66706c); font-size: 12px; font-weight: 400; }
.judge-score-metric .m-value { color: #202827; font: 600 27px/1.25 var(--ta-mono, Consolas, monospace); font-variant-numeric: tabular-nums; }
.judge-score-line { display: flex; align-items: baseline; gap: 6px; }
.judge-score-denom { color: var(--ta-muted, #66706c); font: 400 13px/1.4 var(--ta-body-font, "Noto Sans SC", "Microsoft YaHei", sans-serif); }
.judge-score-note { margin: 0 0 10px; color: var(--ta-muted, #66706c); font-size: 12px; line-height: 1.65; }
.judge-facts { margin: 0; padding: 4px 0; border-top: 1px solid var(--ta-line, #e1e4df); }
.judge-facts > div { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; padding: 9px 0; border-bottom: 1px solid #eef0ec; font-size: 13px; }
.judge-facts dt { color: var(--ta-muted, #66706c); white-space: nowrap; }
.judge-facts dd { margin: 0; color: #26322e; text-align: right; overflow-wrap: anywhere; }
.judge-ai-row dd { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 6px; }
.judge-ai-link { font-size: 12px; }
.judge-manual-open { margin-top: 12px; }
.judge-field { display: flex; flex-direction: column; gap: 6px; margin-top: 10px; color: #2e3835; font-size: 13px; font-weight: 500; }
.judge-field input, .judge-field textarea { font-weight: 400; }
.judge-manual-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; margin-top: 12px; }
.judge-history-list { margin: 0; padding: 0; list-style: none; display: grid; gap: 8px; }
.judge-history-item { padding: 10px 12px; border: 1px solid var(--ta-line, #e1e4df); border-radius: 4px; background: #fafaf7; }
.judge-history-line { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 4px 10px; font-size: 12px; color: var(--ta-muted, #66706c); }
.judge-history-line strong { color: #26322e; }
.judge-history-item p { margin: 6px 0 0; color: #3f4d48; font-size: 12.5px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.judge-state { display: grid; place-items: center; gap: 9px; min-height: 430px; padding: 38px 20px; color: var(--ta-muted, #66706c); text-align: center; }
.judge-state h2 { margin: 4px 0 0; color: #202827; font: 600 23px/1.4 var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif); }
.judge-state p { margin: 0; max-width: 560px; font-size: 13px; line-height: 1.75; }
.judge-state-actions { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; margin-top: 6px; }
.judge-loading { display: flex; flex-direction: column; gap: 16px; }
.judge-loading .sk-title { width: 360px; max-width: 85%; height: 34px; border-radius: 4px; background: #eef0eb; }
.judge-loading .sk-line { width: 460px; max-width: 92%; height: 16px; border-radius: 4px; background: #f0f2ed; }
.judge-loading .sk-grid { display: grid; grid-template-columns: minmax(0, 1fr) 340px; gap: 42px; }
.judge-loading .sk-block { height: 360px; border-radius: 4px; background: linear-gradient(90deg, #eef0eb, #f6f7f4, #eef0eb); background-size: 200% 100%; animation: judge-shimmer 1.4s linear infinite; }
@keyframes judge-shimmer { to { background-position: -200% 0; } }
@media (max-width: 1100px) {
  .judge-grid { grid-template-columns: minmax(0, 1fr) 300px; gap: 28px; }
  .judge-summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 900px) {
  .judge-grid { grid-template-columns: 1fr; }
  .judge-side-card { padding: 16px 0 0; border-left: 0; border-top: 1px solid var(--ta-line, #e1e4df); }
  .judge-loading .sk-grid { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .judge-title { font-size: 25px; }
  .judge-summary-grid { grid-template-columns: 1fr 1fr; }
  .judge-student-strip { gap: 6px 16px; }
  .judge-terminal { max-height: 220px; }
}
@media (prefers-reduced-motion: reduce) {
  .judge-loading .sk-block { animation: none; }
}
</style>
