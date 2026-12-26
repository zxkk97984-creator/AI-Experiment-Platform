<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import WsDrawer from '../../workspace/WsDrawer.vue'
import ExamPromptContent from './ExamPromptContent.vue'
import {
  QUESTION_TYPE_LABELS,
  SUBMISSION_REASON_LABELS,
  firstPromptLine,
  formatBeijingDisplay,
  formatBeijingFull,
  formatStudentAnswerSummary,
} from './examFormat.js'

const props = defineProps({
  exam: { type: Object, required: true },
  submission: { type: Object, required: true },
  questions: { type: Array, default: () => [] },
  savedAnswerMap: { type: Object, required: true },
  visibility: { type: Object, default: () => ({}) },
  scoreVisible: { type: Boolean, default: false },
  resultTitle: { type: String, required: true },
  resultMessage: { type: String, required: true },
  contextMeta: { type: String, default: '' },
  trueFalseOptions: { type: Array, required: true },
})

const emit = defineEmits(['back'])

const activeQuestionId = ref(props.questions[0]?.id ?? null)
const tocOpen = ref(false)
const copiedQuestionId = ref(null)
let copyTimer = null
let jumpCancel = null

const serverNow = computed(() => props.exam?.server_now || null)

// Keep exact frozen server question order; only group consecutive same-type questions under a heading.
const tocGroups = computed(() => {
  const groups = []
  props.questions.forEach((question, index) => {
    const type = question.question_type || 'other'
    const label = QUESTION_TYPE_LABELS[type] || type
    const item = {
      id: question.id,
      index,
      num: String(index + 1).padStart(2, '0'),
      label: firstPromptLine(question.prompt, `第 ${index + 1} 题`),
    }
    const last = groups[groups.length - 1]
    if (last && last.type === type) {
      last.items.push(item)
    } else {
      groups.push({ key: `${type}-${index}`, type, label, items: [item] })
    }
  })
  return groups
})

const reviewStatusLabel = computed(() => {
  if (!props.visibility.review_released) return '讲评未发布'
  return props.visibility.answers ? '题目与答案已开放' : '仅题目已开放'
})

const submissionReasonLabel = computed(() => (
  SUBMISSION_REASON_LABELS[props.submission?.submission_reason] || '主动交卷'
))

const correctCount = computed(() => {
  if (!props.visibility.score) return null
  let count = 0
  let evaluated = 0
  for (const question of props.questions) {
    const saved = props.savedAnswerMap.get(question.id)
    if (saved?.score != null && question.points != null && Number(question.points) > 0) {
      evaluated += 1
      if (Number(saved.score) >= Number(question.points)) count += 1
    }
  }
  return evaluated > 0 ? count : null
})

function typeLabel(type) {
  return QUESTION_TYPE_LABELS[type] || type
}

function savedFor(questionId) {
  return props.savedAnswerMap.get(questionId)
}

function correctKeys(question) {
  return (question.correct_answer?.correct || []).map(String)
}

function correctOptionLabels(question) {
  return correctKeys(question).map(key => `${key}：${question.options?.[key] ?? ''}`)
}

function trueFalseLabel(question) {
  const key = correctKeys(question)[0]
  return { T: '正确（T）', F: '错误（F）' }[key] || '未配置'
}

function blankAnswers(question) {
  return (question.correct_answer?.blanks || []).map((blank, index) => ({
    id: blank.id || `blank${index + 1}`,
    accepted: blank.accepted_answers || [],
  }))
}

function codeReferenceSolution(question) {
  return question.reference_solution || ''
}

function isCodeLikeText(value) {
  const text = String(value || '').trim()
  if (!text) return false
  return /[A-Za-z_][A-Za-z0-9_]*\s*\(|\.[A-Za-z_][A-Za-z0-9_]*|==|!=|<=|>=|=>|::|\[.*\]|\n/.test(text)
}

function isStudentSelected(question, key) {
  const selected = savedFor(question.id)?.selected_options
  return Array.isArray(selected) && selected.map(String).includes(String(key))
}

function isCorrectOption(question, key) {
  return Boolean(props.visibility.answers && correctKeys(question).includes(String(key)))
}

function canShowRubric(question) {
  if (props.visibility.rubric === false) return false
  if (props.visibility.rubric !== true && !props.visibility.score) return false
  const saved = savedFor(question.id)
  const items = saved?.rubric_breakdown || question.rubric_breakdown
  return Array.isArray(items) && items.length > 0
}

function rubricItems(question) {
  return savedFor(question.id)?.rubric_breakdown || question.rubric_breakdown || []
}

function canShowCommentary(question) {
  if (props.visibility.commentary === false || props.visibility.explanation === false) return false
  const explicit = props.visibility.commentary === true || props.visibility.explanation === true
  if (!explicit && !props.visibility.answers) return false
  return Boolean(String(question.explanation || question.commentary || '').trim())
}

function commentaryText(question) {
  return String(question.explanation || question.commentary || '').trim()
}

function pendingScoreLabel(saved) {
  if (saved?.grading_status === 'review_required' || props.submission?.status === 'review_required') {
    return '待教师复核'
  }
  return '待评分'
}

function clearPendingJump() {
  if (jumpCancel) {
    jumpCancel()
    jumpCancel = null
  }
}

function scrollToReviewQuestion(questionId) {
  document.getElementById(`review-question-${questionId}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}

function jumpTo(questionId, closeDrawer = false) {
  activeQuestionId.value = questionId
  clearPendingJump()
  if (!closeDrawer) {
    scrollToReviewQuestion(questionId)
    return
  }
  tocOpen.value = false
  let cancelled = false
  let raf1 = null
  let raf2 = null
  let timer = null
  jumpCancel = () => {
    cancelled = true
    if (raf1 != null) window.cancelAnimationFrame?.(raf1)
    if (raf2 != null) window.cancelAnimationFrame?.(raf2)
    if (timer != null) window.clearTimeout(timer)
  }
  nextTick(() => {
    if (cancelled) return
    if (typeof window !== 'undefined' && typeof window.requestAnimationFrame === 'function') {
      raf1 = window.requestAnimationFrame(() => {
        if (cancelled) return
        raf2 = window.requestAnimationFrame(() => {
          if (cancelled) return
          jumpCancel = null
          scrollToReviewQuestion(questionId)
        })
      })
    } else {
      timer = setTimeout(() => {
        if (cancelled) return
        jumpCancel = null
        scrollToReviewQuestion(questionId)
      }, 0)
    }
  })
}

async function copyReference(question) {
  const code = codeReferenceSolution(question)
  if (!code) return
  try {
    await navigator.clipboard.writeText(code)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = code
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
  }
  copiedQuestionId.value = question.id
  window.clearTimeout(copyTimer)
  copyTimer = window.setTimeout(() => { copiedQuestionId.value = null }, 2000)
}

onBeforeUnmount(() => {
  window.clearTimeout(copyTimer)
  clearPendingJump()
})

watch(() => props.questions, (list) => {
  if (!list?.length) { activeQuestionId.value = null; return }
  if (!list.some(q => q.id === activeQuestionId.value)) {
    activeQuestionId.value = list[0].id
  }
})
</script>

<template>
  <div class="ex-review-shell">
    <aside class="ex-review-rail" aria-label="答卷目录">
      <p class="ex-rail-title">答卷目录</p>
      <nav class="ex-rail-nav" aria-label="讲评题目目录">
        <div v-for="group in tocGroups" :key="group.key" class="ex-rail-group">
          <p class="ws-side-heading ex-rail-heading">{{ group.label }}</p>
          <button
            v-for="item in group.items"
            :key="item.id"
            type="button"
            class="ws-side-link ex-rail-item"
            :class="{ 'is-active': activeQuestionId === item.id }"
            :aria-current="activeQuestionId === item.id ? 'location' : undefined"
            @click="jumpTo(item.id)"
          >
            <span class="ex-rail-item-inner">
              <span class="ws-mono ex-rail-num">{{ item.num }}</span>
              <span class="ex-rail-label">{{ item.label }}</span>
            </span>
          </button>
        </div>
      </nav>
    </aside>

    <div class="ex-review-main">
      <header class="ex-review-head">
        <h1 class="ws-page-title">{{ exam.title }} · 试卷讲评</h1>
        <div class="ws-page-sub ex-review-sub">
          <button
            type="button"
            class="ws-link back-link"
            aria-label="返回考试中心"
            @click="emit('back')"
          >
            <AppIcon name="back" :size="15" aria-hidden="true" />
            考试中心
          </button>
          <span v-if="contextMeta" class="ex-review-ctx">{{ contextMeta }}</span>
          <button
            type="button"
            class="ws-btn ws-btn-sm ex-toc-trigger"
            @click="tocOpen = true"
          >
            答卷目录 ({{ questions.length }})
          </button>
        </div>
      </header>

      <section class="result-panel ex-review-summary" aria-label="考试结果摘要">
        <div class="ex-summary-row">
          <div class="ex-summary-item">
            <span class="ws-muted">本场成绩</span>
            <strong v-if="scoreVisible" class="ws-mono ex-summary-score">
              {{ submission.score }} / {{ exam.max_score ?? '—' }} 分
            </strong>
            <strong v-else class="ex-summary-state">{{ resultTitle }}</strong>
          </div>
          <span v-if="scoreVisible && correctCount != null" class="ex-summary-meta">
            答对 {{ correctCount }} 题
          </span>
          <span class="ex-summary-meta review-badge">{{ reviewStatusLabel }}</span>
          <span class="ex-summary-meta ws-muted">
            交卷于
            <span class="ws-mono" :title="formatBeijingFull(submission.submitted_at, { seconds: true })">
              {{ formatBeijingDisplay(submission.submitted_at, { serverNow, seconds: true }) }}
            </span>
            · {{ submissionReasonLabel }}
          </span>
        </div>
        <p v-if="!scoreVisible || !visibility.answers || submission.status === 'review_required'" class="ex-summary-note">
          {{ resultMessage }}
        </p>
      </section>

      <section class="review-section" aria-label="试题讲评">
        <article
          v-for="(question, index) in questions"
          :id="`review-question-${question.id}`"
          :key="question.id"
          class="review-card ex-review-item"
          :class="{ 'is-code-question': question.question_type === 'code' }"
          @focusin="activeQuestionId = question.id"
          @click="activeQuestionId = question.id"
        >
          <div class="ex-review-col-left">
            <header class="ex-review-qhead">
              <span class="ex-review-qnum">{{ String(index + 1).padStart(2, '0') }}</span>
              <strong class="ex-review-qtitle">第 {{ index + 1 }} 题</strong>
              <span class="ws-muted ex-review-qtype">{{ typeLabel(question.question_type) }} · {{ question.points ?? '—' }} 分</span>
            </header>

            <ExamPromptContent :prompt="question.prompt" prompt-class="review-prompt" />

            <div v-if="['single_choice', 'multi_choice'].includes(question.question_type)" class="review-options" aria-label="题目选项">
              <div
                v-for="(option, key) in question.options || {}"
                :key="key"
                class="review-option"
                :class="{
                  correct: isCorrectOption(question, key),
                  'is-mine': isStudentSelected(question, key),
                }"
              >
                <span class="ex-opt-mark" aria-hidden="true">
                  <AppIcon
                    v-if="isCorrectOption(question, key) || isStudentSelected(question, key)"
                    name="check"
                    :size="12"
                  />
                </span>
                <b>{{ key }}</b>
                <span>{{ option }}</span>
                <small v-if="isCorrectOption(question, key)">正确答案</small>
                <small v-else-if="isStudentSelected(question, key)" class="is-mine-tag">你的选择</small>
              </div>
            </div>

            <div v-else-if="question.question_type === 'true_false'" class="review-options" aria-label="判断题选项">
              <div
                v-for="option in trueFalseOptions"
                :key="option.key"
                class="review-option"
                :class="{
                  correct: isCorrectOption(question, option.key),
                  'is-mine': isStudentSelected(question, option.key),
                }"
              >
                <span class="ex-opt-mark" aria-hidden="true">
                  <AppIcon
                    v-if="isCorrectOption(question, option.key) || isStudentSelected(question, option.key)"
                    name="check"
                    :size="12"
                  />
                </span>
                <b>{{ option.key }}</b>
                <span>{{ option.label }}</span>
                <small v-if="isCorrectOption(question, option.key)">正确答案</small>
                <small v-else-if="isStudentSelected(question, option.key)" class="is-mine-tag">你的选择</small>
              </div>
            </div>

            <div v-else-if="question.question_type === 'fill_blank'" class="ex-review-submitted">
              <span class="ex-review-sublabel">我的填空作答</span>
              <p class="ex-review-subval">{{ formatStudentAnswerSummary(question, savedFor(question.id)) }}</p>
            </div>

            <div v-else-if="question.question_type === 'code' && savedFor(question.id)?.code_answer" class="ex-review-submitted">
              <span class="ex-review-sublabel">我的提交代码</span>
              <pre class="ex-student-code"><code>{{ savedFor(question.id).code_answer }}</code></pre>
            </div>
          </div>

          <aside class="ex-review-col-right" aria-label="本题结果">
            <template v-if="visibility.score">
              <div class="ex-side-block">
                <p class="ex-side-label">本题得分</p>
                <template v-if="savedFor(question.id)?.score != null">
                  <p class="ws-mono ex-side-score-big">
                    {{ savedFor(question.id).score }} / {{ question.points ?? '—' }}
                  </p>
                  <b class="question-score ws-sr-only">
                    本题得分 {{ savedFor(question.id).score }} / {{ question.points ?? '—' }} 分
                  </b>
                </template>
                <p v-else class="ex-side-pending">{{ pendingScoreLabel(savedFor(question.id)) }}</p>
              </div>
            </template>

            <dl class="ex-review-kv">
              <div class="ex-kv-row" :class="{ 'is-stacked': isCodeLikeText(formatStudentAnswerSummary(question, savedFor(question.id))) }">
                <dt>你的答案</dt>
                <dd>
                  <pre
                    v-if="isCodeLikeText(formatStudentAnswerSummary(question, savedFor(question.id)))"
                    class="ex-answer-code"
                  ><code>{{ formatStudentAnswerSummary(question, savedFor(question.id)) }}</code></pre>
                  <span v-else>{{ formatStudentAnswerSummary(question, savedFor(question.id)) }}</span>
                </dd>
              </div>
              <div v-if="visibility.answers && question.question_type !== 'code'" class="standard-answer ex-kv-row is-stacked">
                <dt>标准答案</dt>
                <dd>
                  <template v-if="['single_choice', 'multi_choice'].includes(question.question_type)">
                    <pre
                      v-if="correctOptionLabels(question).length && isCodeLikeText(correctOptionLabels(question).join('、'))"
                      class="ex-answer-code"
                    ><code>{{ correctOptionLabels(question).join('\n') }}</code></pre>
                    <strong v-else>
                      {{ correctOptionLabels(question).join('、') || '未配置' }}
                    </strong>
                  </template>
                  <strong v-else-if="question.question_type === 'true_false'">
                    {{ trueFalseLabel(question) }}
                  </strong>
                  <ul v-else-if="question.question_type === 'fill_blank'" class="ex-blank-ans-list">
                    <li v-for="blank in blankAnswers(question)" :key="blank.id">
                      <pre
                        v-if="blank.accepted.length && isCodeLikeText(blank.accepted.join(' / '))"
                        class="ex-answer-code"
                      ><code>{{ blank.accepted.join(' / ') }}</code></pre>
                      <span v-else>{{ blank.accepted.join(' / ') || '未配置' }}</span>
                    </li>
                  </ul>
                </dd>
              </div>
            </dl>

            <div v-if="visibility.answers && question.question_type === 'code'" class="standard-answer ex-ref-code-wrap">
              <div class="ex-ref-code-head">
                <span>参考答案</span>
                <button
                  v-if="codeReferenceSolution(question)"
                  type="button"
                  class="ws-link ex-copy-btn"
                  @click="copyReference(question)"
                >
                  <AppIcon :name="copiedQuestionId === question.id ? 'check' : 'copy'" :size="13" aria-hidden="true" />
                  {{ copiedQuestionId === question.id ? '已复制' : '复制' }}
                </button>
              </div>
              <pre v-if="codeReferenceSolution(question)" class="review-code"><code>{{ codeReferenceSolution(question) }}</code></pre>
              <code v-else class="ex-ref-empty">暂未配置参考答案</code>
            </div>

            <div v-if="canShowRubric(question)" class="ex-side-note-block">
              <p class="ex-side-label">评分细则</p>
              <ul class="ex-rubric-list">
                <li v-for="(item, rIdx) in rubricItems(question)" :key="rIdx">
                  <span>{{ item.label || item.name || item.criterion }}</span>
                  <span v-if="item.score != null" class="ws-mono">{{ item.score }}{{ item.max_score != null ? ` / ${item.max_score}` : '' }}</span>
                </li>
              </ul>
            </div>

            <div v-if="canShowCommentary(question)" class="ex-side-note-block">
              <p class="ex-side-label">讲评</p>
              <p class="ex-commentary">{{ commentaryText(question) }}</p>
            </div>

            <div v-if="visibility.score && savedFor(question.id)?.manual_score_reason" class="teacher-score-note ws-alert is-warning">
              <span>教师改分说明</span>
              <p>{{ savedFor(question.id).manual_score_reason }}</p>
              <small>教师改分后得分：{{ savedFor(question.id).score }} / {{ question.points ?? '—' }} 分</small>
            </div>
          </aside>
        </article>
      </section>
    </div>

    <WsDrawer v-model="tocOpen" title="答卷目录" :subtitle="`共 ${questions.length} 题`" :width="320">
      <nav class="ex-rail-nav" aria-label="讲评题目目录">
        <div v-for="group in tocGroups" :key="group.key" class="ex-rail-group">
          <p class="ws-side-heading ex-rail-heading">{{ group.label }}</p>
          <button
            v-for="item in group.items"
            :key="item.id"
            type="button"
            class="ws-side-link ex-rail-item"
            :class="{ 'is-active': activeQuestionId === item.id }"
            @click="jumpTo(item.id, true)"
          >
            <span class="ex-rail-item-inner">
              <span class="ws-mono ex-rail-num">{{ item.num }}</span>
              <span class="ex-rail-label">{{ item.label }}</span>
            </span>
          </button>
        </div>
      </nav>
    </WsDrawer>
  </div>
</template>

<style scoped>
.ex-review-shell {
  display: grid;
  grid-template-columns: var(--ws-sidebar-w, 275px) minmax(0, 1fr);
  min-height: calc(100vh - var(--ws-topbar-h, 70px));
  margin: calc(-1 * var(--ws-content-y, 33px)) calc(-1 * var(--ws-content-x, 52px)) -64px;
}

.ex-review-rail {
  position: sticky;
  top: var(--ws-topbar-h, 70px);
  height: calc(100vh - var(--ws-topbar-h, 70px));
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 28px 16px 32px 20px;
  border-right: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-sidebar, #f7f7f3);
}

.ex-rail-title {
  margin: 0 10px 18px;
  font-size: 16px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.ex-rail-nav {
  display: grid;
  gap: 14px;
}

.ex-rail-group {
  display: grid;
  gap: 2px;
}

.ex-rail-heading {
  margin: 0 10px 6px;
}

.ex-rail-item-inner {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}

.ex-rail-num {
  font-size: 12px;
  color: var(--ws-muted, #596862);
  flex-shrink: 0;
}

.ex-rail-item.is-active .ex-rail-num {
  color: var(--ws-primary, #136548);
}

.ex-rail-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ex-review-main {
  min-width: 0;
  padding: var(--ws-content-y, 33px) var(--ws-content-x, 52px) 64px;
  background: var(--ws-canvas, #ffffff);
}

.ex-review-head {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-review-sub {
  margin-top: 10px;
  gap: 10px 18px;
}

.ex-review-ctx {
  color: var(--ws-muted, #596862);
}

.ex-toc-trigger {
  display: none;
  margin-left: auto;
}

.ex-review-summary {
  padding: 16px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-summary-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 28px;
  font-size: 14px;
}

.ex-summary-item {
  display: inline-flex;
  align-items: baseline;
  gap: 12px;
}

.ex-summary-score {
  font-size: 17px;
  font-weight: 700;
  color: var(--ws-ink, #222a29);
}

.ex-summary-state {
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.ex-summary-meta {
  font-size: 14px;
  color: var(--ws-ink, #222a29);
}

.ex-summary-note {
  margin: 8px 0 0;
  color: var(--ws-muted, #596862);
  font-size: 13px;
}

.review-section {
  display: grid;
}

.ex-review-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(320px, 380px);
  gap: 28px;
  padding: 28px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  scroll-margin-top: calc(var(--ws-topbar-h, 70px) + 16px);
}

.ex-review-col-left {
  min-width: 0;
}

.ex-review-qhead {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 14px;
}

.ex-review-qnum {
  font: 700 20px/1.2 var(--ws-font-title, serif);
  color: var(--ws-ink, #222a29);
}

.ex-review-qtitle {
  font: 600 18px/1.3 var(--ws-font-title, serif);
  color: var(--ws-ink, #222a29);
}

.ex-review-qtype {
  font-size: 13px;
}

.review-prompt {
  margin: 0 0 18px;
  color: var(--ws-ink, #222a29);
  font-size: 15px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-word;
}

.review-options {
  display: grid;
  gap: 10px;
}

.review-option {
  display: grid;
  grid-template-columns: 18px 20px minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
  min-height: 48px;
  padding: 12px 14px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, #ffffff);
  color: var(--ws-ink, #222a29);
  font-size: 14px;
}

.review-option.correct {
  border-color: var(--ws-primary, #136548);
  background: var(--ws-selected, #e1ebe3);
}

.review-option.is-mine:not(.correct) {
  border-color: var(--ws-border-strong, #cfd5cf);
  background: var(--ws-surface-subtle, #f6f6f2);
}

.ex-opt-mark {
  display: inline-grid;
  place-items: center;
  width: 16px;
  height: 16px;
  border: 1.5px solid var(--ws-border-strong, #cfd5cf);
  border-radius: 50%;
  color: var(--ws-primary, #136548);
}

.review-option.correct .ex-opt-mark {
  border-color: var(--ws-primary, #136548);
  background: var(--ws-canvas, #ffffff);
}

.review-option.is-mine:not(.correct) .ex-opt-mark {
  border-color: var(--ws-ink, #222a29);
  color: var(--ws-ink, #222a29);
}

.review-option b {
  font-weight: 500;
  color: var(--ws-ink, #222a29);
}

.review-option small {
  font-size: 12px;
  font-weight: 500;
  color: var(--ws-primary, #136548);
  white-space: nowrap;
}

.review-option small.is-mine-tag {
  color: var(--ws-muted, #596862);
}

.ex-review-submitted {
  margin-top: 12px;
}

.ex-review-sublabel {
  display: block;
  margin-bottom: 6px;
  color: var(--ws-muted, #596862);
  font-size: 12px;
  font-weight: 500;
}

.ex-review-subval {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
  font-size: 14px;
  white-space: pre-wrap;
}

.ex-student-code,
.review-code,
.ex-answer-code {
  display: block;
  max-width: 100%;
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-ink, #222a29);
  font: 12.5px/1.65 var(--ws-font-mono, monospace);
  overflow-x: auto;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
  text-align: left;
}

.ex-answer-code {
  padding: 8px 10px;
  font-size: 12.5px;
  line-height: 1.55;
}

.ex-student-code code,
.review-code code,
.ex-answer-code code {
  display: block;
  width: max-content;
  min-width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  white-space: pre;
  word-break: normal;
  overflow-wrap: normal;
}

.ex-review-col-right {
  min-width: 0;
  padding-left: 24px;
  border-left: 1px solid var(--ws-border, #e1e4df);
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.ex-side-label {
  margin: 0 0 8px;
  font: 600 15px/1.3 var(--ws-font-title, serif);
  color: var(--ws-ink, #222a29);
}

.ex-side-score-big {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  color: var(--ws-ink, #222a29);
  line-height: 1.2;
}

.ex-side-pending {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-warning, #9a5a16);
}

.ex-review-kv {
  margin: 0;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.ex-review-kv > .ex-kv-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 12px 16px;
  padding: 12px 0;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 13px;
}

.ex-review-kv > .ex-kv-row.is-stacked {
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
}

.ex-review-kv dt {
  color: var(--ws-ink, #222a29);
  font-weight: 500;
  flex-shrink: 0;
}

.ex-review-kv dd {
  margin: 0;
  min-width: 0;
  color: var(--ws-muted, #596862);
  text-align: right;
  word-break: normal;
  overflow-wrap: break-word;
}

.ex-review-kv > .ex-kv-row.is-stacked dd {
  text-align: left;
  width: 100%;
}

.ex-review-kv dd strong {
  color: var(--ws-ink, #222a29);
  font-weight: 600;
}

.ex-blank-ans-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 4px;
}

.ex-ref-code-wrap {
  display: grid;
  gap: 8px;
}

.ex-ref-code-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.ex-copy-btn {
  font-size: 12px;
}

.ex-ref-empty {
  color: var(--ws-muted, #596862);
  font-size: 12px;
}

.ex-side-note-block {
  padding-top: 4px;
}

.ex-commentary {
  margin: 0;
  color: var(--ws-muted, #596862);
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
}

.ex-rubric-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 6px;
  font-size: 13px;
}

.ex-rubric-list li {
  display: flex;
  justify-content: space-between;
  gap: 10px;
}

.teacher-score-note span {
  display: block;
  font-weight: 600;
  margin-bottom: 4px;
}

.teacher-score-note p {
  margin: 0 0 6px;
  white-space: pre-wrap;
}

.teacher-score-note small {
  color: var(--ws-muted, #596862);
  font-size: 12px;
}

@media (max-width: 1280px) {
  .ex-review-item {
    grid-template-columns: minmax(0, 1fr) minmax(300px, 360px);
    gap: 24px;
  }

  .ex-review-item.is-code-question {
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }

  .ex-review-item.is-code-question .ex-review-col-right {
    padding-left: 0;
    padding-top: 16px;
    border-left: 0;
    border-top: 1px solid var(--ws-border, #e1e4df);
  }
}

@media (max-width: 1120px) {
  .ex-review-shell {
    grid-template-columns: minmax(0, 1fr);
    margin: 0;
  }

  .ex-review-rail {
    display: none;
  }

  .ex-review-main {
    padding: 0;
  }

  .ex-toc-trigger {
    display: inline-flex;
  }
}

@media (max-width: 1080px) {
  .ex-review-item {
    grid-template-columns: minmax(0, 1fr);
    gap: 20px;
  }

  .ex-review-col-right {
    padding-left: 0;
    padding-top: 16px;
    border-left: 0;
    border-top: 1px solid var(--ws-border, #e1e4df);
  }
}
</style>
