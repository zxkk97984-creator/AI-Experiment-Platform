<script setup>
/**
 * 教师成绩详情 - 试卷讲评视图。
 * 复用学生端考试试卷的版式（题卡、选项、填空、代码），教师端额外展示
 * 标准答案/参考答案，并允许在 0 ~ 本题满分 之间逐题修改得分。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { areaPathForRole } from '../../../router/roleHome.js'

const router = useRouter()
const route = useRoute()

const props = defineProps({
  questions: { type: Array, default: () => [] },
  answers: { type: Array, default: () => [] },
  editable: { type: Boolean, default: false },
  savingKey: { type: [Number, String], default: null },
  revertKey: { type: Number, default: 0 },
  scoreErrors: { type: Object, default: () => ({}) },
  // E08 answer-sheet layout renders a flat question stream (no per-type group headings).
  flat: { type: Boolean, default: false },
})
const emit = defineEmits(['save-score'])

const TYPE_META = {
  single_choice: { label: '单选题', order: 1 },
  multi_choice: { label: '多选题', order: 2 },
  true_false: { label: '判断题', order: 3 },
  code: { label: '编程题', order: 4 },
  fill_blank: { label: '填空题', order: 5 },
}
// 判断题不配置选项：按 T/F 原键展示对照与讲评
const TRUE_FALSE_OPTIONS = Object.freeze([{ key: 'T', label: '正确' }, { key: 'F', label: '错误' }])
function trueFalseText(key) {
  return { T: '正确（T）', F: '错误（F）' }[String(key)] || '未配置'
}
const CHINESE_NUMBERS = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十']

const savingActive = computed(() => props.savingKey !== null && props.savingKey !== undefined)

const answerByQuestion = computed(() => new Map(
  (props.answers || []).map((answer) => [String(answer.question_id), answer]),
))

const rows = computed(() => {
  const source = (props.questions || []).length
    ? (props.questions || []).map((question) => ({
        question,
        answer: answerByQuestion.value.get(String(question.id)) || null,
      }))
    : (props.answers || []).map((answer, index) => ({
        question: {
          id: answer.question_id,
          question_type: answer.question_type,
          prompt: answer.prompt,
          points: answer.points,
          order_index: answer.order_index ?? index,
          options: null,
          correct_answer: null,
        },
        answer,
      }))
  return source
    .slice()
    .sort((a, b) => Number(a.question.order_index ?? 0) - Number(b.question.order_index ?? 0))
    .map((row, index) => ({ ...row, number: index + 1 }))
})

const groups = computed(() => {
  const map = new Map()
  for (const row of rows.value) {
    const type = row.question.question_type || 'other'
    if (!map.has(type)) {
      map.set(type, {
        type,
        label: TYPE_META[type]?.label || '其他题型',
        order: TYPE_META[type]?.order || 9,
        rows: [],
      })
    }
    map.get(type).rows.push(row)
  }
  return [...map.values()].sort((a, b) => a.order - b.order).map((group, index) => ({
    ...group,
    number: CHINESE_NUMBERS[index] || index + 1,
    score: group.rows.reduce((sum, row) => sum + Number(row.answer?.score || 0), 0),
    total: group.rows.some(row => row.question.points == null)
      ? null
      : group.rows.reduce((sum, row) => sum + Number(row.question.points), 0),
  }))
})
const displayGroups = computed(() => props.flat
  ? [{ type: '__flat', label: '', order: 0, rows: rows.value, number: '', score: 0, total: null }]
  : groups.value)

function typeLabel(type) {
  return TYPE_META[type]?.label || '其他题型'
}

function fmtScore(value) {
  if (value == null) return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return String(Number(number.toFixed(2)))
}

function currentScore(row) {
  if (!row.answer || row.answer.score == null) return ''
  return fmtScore(row.answer.score)
}

function canEdit(row) {
  const inProgress = ['pending', 'queued', 'running']
  return props.editable && !savingActive.value && row.question.points != null
    && !inProgress.includes(row.answer?.grading_status)
    && !inProgress.includes(row.answer?.ai_grading?.status)
}

function answerState(row) {
  if (row.question.points == null) return { label: '待核对', tone: 'pending' }
  if (!row.answer || row.answer.score == null) return { label: '待评分', tone: 'pending' }
  const score = Number(row.answer.score)
  const points = Number(row.question.points)
  if (score >= points) return { label: '正确', tone: 'correct' }
  if (score <= 0) return { label: '错误', tone: 'wrong' }
  return { label: '部分正确', tone: 'partial' }
}

function correctKeys(question) {
  return (question?.correct_answer?.correct || []).map(String)
}

function isCorrectKey(question, key) {
  return correctKeys(question).includes(String(key))
}

function isSelected(row, key) {
  return (row.answer?.selected_options || []).map(String).includes(String(key))
}

function optionTone(row, key) {
  const correct = isCorrectKey(row.question, key)
  const selected = isSelected(row, key)
  return {
    selected,
    correct,
    wrong: selected && !correct,
    missed: !selected && correct,
  }
}

function optionVerdict(row, key) {
  if (isCorrectKey(row.question, key)) return { text: '正确答案', tone: 'correct' }
  if (isSelected(row, key)) return { text: '学生误选', tone: 'wrong' }
  return null
}

function selectedSummary(row) {
  if (row.question.question_type === 'code') {
    return String(row.answer?.code_answer || '').trim() || '未作答'
  }
  if (row.question.question_type === 'fill_blank') {
    const ids = blankIds(row.question)
    if (!ids.length || !row.answer?.text_answers) return '未作答'
    const parts = ids.map((id, index) => {
      const value = String(row.answer.text_answers[id] || '').trim()
      return `第${index + 1}空：${value || '未作答'}`
    })
    return parts.join('；')
  }
  const selected = (row.answer?.selected_options || []).map(String)
  if (!selected.length) return '未作答'
  if (row.question.question_type === 'true_false') return selected.map(trueFalseText).join('、')
  return selected.join('、')
}

function blankIds(question) {
  return [...String(question?.prompt || '').matchAll(/\[\[blank:([A-Za-z0-9_-]+)\]\]/g)].map((match) => match[1])
}

function promptSegments(question) {
  const text = String(question?.prompt || '')
  const segments = []
  let lastIndex = 0
  for (const match of text.matchAll(/\[\[blank:([A-Za-z0-9_-]+)\]\]/g)) {
    if (match.index > lastIndex) segments.push({ type: 'text', text: text.slice(lastIndex, match.index) })
    segments.push({ type: 'blank', id: match[1] })
    lastIndex = match.index + match[0].length
  }
  if (lastIndex < text.length) segments.push({ type: 'text', text: text.slice(lastIndex) })
  return segments
}

function blankValue(row, blankId) {
  const value = String(row.answer?.text_answers?.[blankId] || '').trim()
  return value || '未作答'
}

function blankAnswers(question) {
  return (question?.correct_answer?.blanks || []).map((blank, index) => ({
    id: blank.id || `blank${index + 1}`,
    accepted: blank.accepted_answers || [],
  }))
}

function gradingModeLabel(mode) {
  return { legacy: '传统判题', shadow: 'AI 影子评分', active: 'AI 正式评分' }[mode] || mode || '未配置'
}

function judgeCounts(row) {
  const passed = row.answer?.ai_grading?.tests_passed ?? row.answer?.tests_passed
  const total = row.answer?.ai_grading?.tests_total ?? row.answer?.tests_total
  if (passed == null && total == null) return null
  return { passed: Number(passed ?? 0), total: Number(total ?? 0) }
}

function deterministicSummary(row) {
  const ai = row.answer?.ai_grading
  if (!ai) return ''
  const parts = []
  if (ai.functional_score != null) parts.push(`功能 ${fmtScore(ai.functional_score)}`)
  if (ai.robustness_score != null) parts.push(`健壮性 ${fmtScore(ai.robustness_score)}`)
  return parts.join(' · ')
}

const AI_STATUS_LABELS = { pending: '排队中', queued: '排队中', running: '评分中', completed: '已完成', review_required: '需人工复核' }

function aiState(row) {
  const ai = row.answer?.ai_grading
  if (!ai) return null
  if (ai.status === 'review_required' || (ai.needs_teacher_review && !['pending', 'queued', 'running'].includes(ai.status))) {
    return {
      tone: 'review',
      label: AI_STATUS_LABELS[ai.status] || ai.status,
      detail: ai.scaled_score != null
        ? `AI 折算分 ${fmtScore(ai.scaled_score)} / 100（待教师确认）`
        : 'AI 自动评分终止，本题暂无得分',
      reason: ai.review_reason || ai.last_error || '',
      gradeId: ai.id,
    }
  }
  if (['pending', 'queued', 'running'].includes(ai.status)) {
    return {
      tone: 'running',
      label: AI_STATUS_LABELS[ai.status] || ai.status,
      detail: `已尝试 ${ai.attempt_count ?? 0} 次`,
      reason: '',
      gradeId: ai.id,
    }
  }
  return {
    tone: 'done',
    label: AI_STATUS_LABELS.completed,
    detail: ai.scaled_score != null ? `折算分 ${fmtScore(ai.scaled_score)} / ${fmtScore(row.question.points)}` : '',
    reason: '',
    gradeId: ai.id,
  }
}

function goAiReview(gradeId) {
  // 共享页面：管理员必须在 /admin 前缀下打开，否则会被角色守卫重定向
  router.push(areaPathForRole((route.path || '').startsWith('/admin') ? 'admin' : 'teacher',
                              `/ai-grading/${gradeId}`))
}

function scoreKey(row) {
  return row.answer ? row.answer.id : `question-${row.question.id}`
}

function commitScore(row, event) {
  const input = event.target
  const original = currentScore(row)
  if (!canEdit(row)) {
    input.value = original
    return
  }
  const raw = input.value.trim()
  if (raw === '') {
    input.value = original
    return
  }
  const score = Number(raw)
  const maxPoints = Number(row.question.points)
  if (!Number.isFinite(score) || score < 0 || score > maxPoints) {
    input.value = original
    return
  }
  if (original !== '' && score === Number(original)) {
    input.value = original
    return
  }
  emit('save-score', { answerId: row.answer?.id ?? null, questionId: row.question.id, questionNumber: row.number, score })
}
</script>

<template>
  <div v-if="!rows.length" class="paper-empty">暂无题目与答题明细</div>

  <div v-else class="teacher-paper">
    <section v-for="group in displayGroups" :key="group.type" class="paper-group">
      <header v-if="!flat" class="paper-group__head">
        <strong>{{ group.number }}、{{ group.label }}（共 {{ group.rows.length }} 题，{{ fmtScore(group.total) }} 分）</strong>
        <span>得分：{{ fmtScore(group.score) }} / {{ fmtScore(group.total) }}</span>
      </header>

      <article v-for="row in group.rows" :id="`exam-question-${row.question.id}`" :key="`${row.question.id}-${row.answer?.id || 'none'}`" class="question-card" :data-question-id="row.question.id">
        <header class="question-head">
          <div class="question-meta">
            <span class="question-index">{{ String(row.number).padStart(2, '0') }}</span>
            <span class="type-chip">{{ typeLabel(row.question.question_type) }}</span>
            <span class="question-points">满分 {{ fmtScore(row.question.points) }} 分</span>
          </div>

          <div class="score-edit">
            <label>
              <span>本题得分</span>
              <span v-if="savingKey === scoreKey(row)" class="saving-label">保存中…</span>
              <input
                :key="`score-input-${scoreKey(row)}-${revertKey}`"
                :value="currentScore(row)"
                type="text"
                inputmode="decimal"
                autocomplete="off"
                :disabled="!canEdit(row)"
                :aria-label="`第 ${row.number} 题得分（满分 ${fmtScore(row.question.points)} 分）`"
                @change="commitScore(row, $event)"
                @keydown.enter.prevent="$event.target.blur()"
              >
              <em>/ {{ fmtScore(row.question.points) }} 分</em>
            </label>
            <span class="answer-state" :class="answerState(row).tone">{{ answerState(row).label }}</span>
            <p v-if="row.answer?.manual_score_reason" class="manual-score-note">改分理由：{{ row.answer.manual_score_reason }}</p>
            <p v-if="scoreErrors[scoreKey(row)]" class="score-error">{{ scoreErrors[scoreKey(row)] }}</p>
          </div>
        </header>

        <p v-if="row.question.question_type !== 'fill_blank'" class="prompt">{{ row.question.prompt }}</p>
        <div v-else class="fill-prompt">
          <template v-for="(segment, segmentIndex) in promptSegments(row.question)" :key="`${segment.type}-${segmentIndex}`">
            <span v-if="segment.type === 'text'">{{ segment.text }}</span>
            <span v-else class="blank-value" :class="{ empty: blankValue(row, segment.id) === '未作答' }">{{ blankValue(row, segment.id) }}</span>
          </template>
        </div>

        <div v-if="['single_choice', 'multi_choice', 'true_false'].includes(row.question.question_type)" class="options" aria-label="题目选项与作答对照">
          <template v-if="row.question.question_type === 'true_false'">
            <div
              v-for="option in TRUE_FALSE_OPTIONS"
              :key="option.key"
              class="option-row"
              :class="optionTone(row, option.key)"
            >
              <b>{{ option.key }}</b>
              <span>{{ option.label }}</span>
              <i v-if="optionVerdict(row, option.key)" :class="optionVerdict(row, option.key).tone">{{ optionVerdict(row, option.key).text }}</i>
            </div>
          </template>
          <template v-if="row.question.question_type !== 'true_false'">
            <div
              v-for="(option, key) in row.question.options || {}"
              :key="key"
              class="option-row"
              :class="optionTone(row, key)"
            >
              <b>{{ key }}</b>
              <span>{{ option }}</span>
              <i v-if="optionVerdict(row, key)" :class="optionVerdict(row, key).tone">{{ optionVerdict(row, key).text }}</i>
            </div>
          </template>
        </div>

        <template v-else-if="row.question.question_type === 'code'">
          <div class="student-answer code-answer" :class="answerState(row).tone">
            <span>学生代码</span>
            <pre>{{ row.answer?.code_answer || '未作答' }}</pre>
          </div>
          <div class="code-meta">
            <span>评分方式：{{ gradingModeLabel(row.question.grading_mode) }}</span>
            <span v-if="judgeCounts(row)">判题样例 {{ judgeCounts(row).passed }} / {{ judgeCounts(row).total }}</span>
            <span v-if="deterministicSummary(row)">确定性得分：{{ deterministicSummary(row) }}</span>
            <span v-if="(row.question.public_cases || []).length">公开样例 {{ row.question.public_cases.length }} 个</span>
            <span v-if="(row.question.test_groups || []).length">测试组 {{ row.question.test_groups.length }} 个</span>
            <span v-if="row.question.has_locked_rubric">Rubric 已锁定</span>
          </div>
          <div v-if="aiState(row)" class="ai-state" :class="aiState(row).tone" role="status">
            <b>AI 评分 · {{ aiState(row).label }}</b>
            <strong>{{ aiState(row).detail }}</strong>
            <p v-if="aiState(row).reason">{{ aiState(row).reason }}</p>
            <button
              v-if="aiState(row).tone === 'review'"
              type="button"
              class="ai-review-link"
              @click="goAiReview(aiState(row).gradeId)"
            >前往 AI 评分复核处理 →</button>
          </div>
        </template>

        <div class="standard-answer" :class="answerState(row).tone">
          <span>{{ row.question.question_type === 'code' ? '参考答案' : '标准答案' }}</span>
          <code v-if="row.question.question_type === 'true_false'">
            {{ correctKeys(row.question).length ? trueFalseText(correctKeys(row.question)[0]) : '未配置' }}
          </code>
          <code v-else-if="['single_choice', 'multi_choice'].includes(row.question.question_type)">
            {{ correctKeys(row.question).join('、') || '未配置' }}
          </code>
          <ul v-else-if="row.question.question_type === 'fill_blank'">
            <li v-for="blank in blankAnswers(row.question)" :key="blank.id">
              <code>{{ blank.id }}</code>
              <span>{{ blank.accepted.join(' / ') || '未配置' }}</span>
            </li>
          </ul>
          <pre v-else-if="row.question.question_type === 'code' && row.question.reference_solution">{{ row.question.reference_solution }}</pre>
          <code v-else-if="row.question.question_type === 'code'">暂未配置参考答案</code>
        </div>

        <div v-if="row.question.question_type !== 'code'" class="student-answer" :class="answerState(row).tone">
          <span>学生作答</span>
          <strong>{{ selectedSummary(row) }}</strong>
        </div>

        <p v-if="row.answer?.system_error" class="system-error">评分异常：{{ row.answer.system_error }}</p>
      </article>
    </section>
  </div>
</template>

<style scoped>
.teacher-paper { display: grid; gap: 12px; }
.paper-empty { padding: 42px 20px; color: var(--muted); text-align: center; }
.paper-group { overflow: hidden; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); }
.paper-group__head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--fg);
  font-size: 13px;
}
.paper-group__head span { font-weight: 650; font-variant-numeric: tabular-nums; }

.question-card {
  padding: 22px 24px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
}
.question-card:last-child { border-bottom: 0; }
.question-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 16px; }
.question-meta { display: flex; align-items: center; gap: 9px; min-width: 0; }
.question-index { font: 750 18px/1 var(--font-mono); color: var(--fg); }
.type-chip {
  padding: 4px 8px;
  border-radius: var(--radius-full);
  background: var(--accent-soft);
  color: var(--accent-hover);
  font-size: 10px;
  font-weight: 700;
  white-space: nowrap;
}
.question-points { color: var(--muted); font-size: 12px; }

.score-edit { display: grid; justify-items: end; gap: 5px; flex: none; }
.score-edit label { display: flex; align-items: center; gap: 7px; }
.score-edit label > span { color: var(--muted); font-size: 11px; }
.score-edit label > span.saving-label { color: var(--warning); }
.score-edit input {
  width: 84px;
  height: 34px;
  padding: 0 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  color: var(--fg);
  font: 650 13px/1 var(--font-mono);
  font-variant-numeric: tabular-nums;
  text-align: right;
}
.score-edit input:focus { border-color: var(--accent); outline: none; box-shadow: 0 0 0 3px var(--accent-soft); }
.score-edit input:disabled { color: var(--muted); background: var(--surface-subtle); cursor: not-allowed; opacity: 1; }
.score-edit em { color: var(--muted); font-size: 11px; font-style: normal; }
.answer-state { font-size: 11px; text-align: center; }
.answer-state.correct { color: var(--success); }
.answer-state.partial { color: var(--warning); }
.answer-state.wrong { color: var(--danger); }
.answer-state.pending { color: var(--muted); }
.score-error { grid-column: 1 / -1; max-width: 260px; margin: 0; color: var(--danger); font-size: 11px; line-height: 1.5; text-align: right; }
.manual-score-note { grid-column: 1 / -1; max-width: 260px; margin: 0; color: var(--warning); font-size: 11px; line-height: 1.5; text-align: right; }

.prompt, .fill-prompt { margin: 0 0 18px; color: var(--fg); font-size: 14px; line-height: 1.9; white-space: pre-wrap; }
.fill-prompt .blank-value {
  display: inline-block;
  min-width: 120px;
  margin: 3px 7px;
  padding: 5px 10px;
  border: 0;
  border-bottom: 2px solid var(--info-bg);
  border-radius: 3px;
  background: var(--accent-soft);
  color: var(--fg);
  font: 600 13px/1.6 var(--font-sans);
}
.fill-prompt .blank-value.empty { color: var(--muted); }

.options { display: grid; gap: 8px; margin-bottom: 16px; }
.option-row {
  display: grid;
  grid-template-columns: 30px 1fr auto;
  align-items: center;
  gap: 9px;
  padding: 11px 13px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  color: var(--fg);
  font-size: 13px;
}
.option-row b { color: var(--muted); font-size: 12px; }
.option-row i { font-size: 11px; font-style: normal; }
.option-row i.correct { color: var(--success); }
.option-row i.wrong { color: var(--danger); }
.option-row.correct { border-color: var(--success-bg); background: var(--success-bg); }
.option-row.wrong { border-color: var(--danger-bg); background: var(--danger-bg); }
.option-row.missed { border-color: var(--warning-bg); background: var(--warning-bg); }
.option-row.selected { border-style: solid; }

.student-answer {
  display: flex;
  align-items: baseline;
  gap: 12px;
  margin: 12px 0 0;
  padding: 11px 13px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-subtle);
  font-size: 13px;
}
.student-answer > span { flex: none; color: var(--muted); font-size: 11px; }
.student-answer strong { color: var(--fg); word-break: break-word; }
.student-answer.correct { border-color: var(--success-bg); background: var(--success-bg); }
.student-answer.partial { border-color: var(--warning-bg); background: var(--warning-bg); }
.student-answer.wrong { border-color: var(--danger-bg); background: var(--danger-bg); }
.student-answer.code-answer { display: block; }
.student-answer.code-answer pre {
  max-height: 260px;
  margin: 9px 0 0;
  overflow: auto;
  padding: 13px;
  border-radius: var(--radius-md);
  color: var(--border);
  background: var(--fg);
  font: 12px/1.65 var(--font-mono);
  white-space: pre-wrap;
  word-break: break-word;
}

.code-meta { display: flex; flex-wrap: wrap; gap: 6px 14px; margin-top: 10px; color: var(--muted); font-size: 11px; }

.ai-state {
  display: grid;
  gap: 4px;
  margin-top: 10px;
  padding: 11px 13px;
  border: 1px solid var(--border);
  border-left-width: 3px;
  border-radius: var(--radius-md);
  background: var(--surface-subtle);
  font-size: 12px;
}
.ai-state b { color: var(--muted); font-size: 11px; }
.ai-state strong { color: var(--fg); }
.ai-state p { margin: 0; color: var(--muted); line-height: 1.6; word-break: break-word; }
.ai-state.review { border-color: var(--warning-bg); background: var(--warning-bg); }
.ai-state.review b, .ai-state.review strong { color: var(--warning); }
.ai-state.running { border-color: var(--info-bg); }
.ai-state.done { border-color: var(--success-bg); background: var(--success-bg); }
.ai-state.done b, .ai-state.done strong { color: var(--success); }
.ai-review-link {
  justify-self: start;
  margin-top: 3px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-size: 12px;
  cursor: pointer;
}
.ai-review-link:hover { text-decoration: underline; }

.standard-answer {
  margin-top: 12px;
  padding: 11px 13px;
  border: 1px dashed var(--success-bg);
  border-radius: var(--radius-md);
  background: var(--surface);
  font-size: 13px;
}
.standard-answer > span { display: block; margin-bottom: 6px; color: var(--success); font-size: 11px; }
.standard-answer code { color: var(--success); white-space: pre-wrap; word-break: break-all; }
.standard-answer ul { display: grid; gap: 4px; margin: 0; padding-left: 18px; }
.standard-answer li { color: var(--success); }
.standard-answer li code { margin-right: 8px; color: var(--fg); }
.standard-answer pre {
  max-height: 260px;
  margin: 0;
  overflow: auto;
  padding: 12px;
  border-radius: var(--radius-md);
  color: var(--success);
  background: var(--success-bg);
  font: 12px/1.65 var(--font-mono);
  white-space: pre-wrap;
  word-break: break-word;
}

.system-error { margin: 10px 0 0; color: var(--danger); font-size: 12px; line-height: 1.6; }

@media (max-width: 760px) {
  .question-card { padding: 16px; }
  .question-head { flex-direction: column; gap: 12px; }
  .score-edit { justify-items: start; }
  .score-error { text-align: left; }
  .option-row { grid-template-columns: 26px 1fr; }
  .option-row i { grid-column: 2; }
}
@media print {
  .score-edit input { border: 0; padding: 0; background: transparent; width: 52px; }
  .score-error { display: none; }
}

/* E08/A01 answer-sheet skin: flat, thin rules, serif question numbers, no card shadows. */
.teacher-paper { gap: 0; }
.paper-group { border: 0; border-radius: 0; overflow: visible; }
.question-card { padding: 22px 0; border-bottom: 1px solid #e1e4df; }
.question-card:last-child { border-bottom: 1px solid #e1e4df; }
.question-head { margin-bottom: 10px; }
.question-index { font: 600 17px/1.2 Georgia, "Noto Serif SC", SimSun, serif; color: #136548; }
.type-chip { padding: 0; border-radius: 0; background: transparent; color: #66706c; font-size: 12px; font-weight: 500; }
.question-points { color: #66706c; font-size: 12px; }
.score-edit label > span { color: #66706c; }
.score-edit input { border-color: #cfd5cf; border-radius: 4px; color: #222a29; }
.score-edit input:focus { border-color: #136548; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.prompt, .fill-prompt { margin-bottom: 12px; color: #222a29; font-size: 15px; line-height: 1.8; font-weight: 600; }
.fill-prompt .blank-value { border-bottom: 1px solid #136548; border-radius: 2px; background: #eef4ef; }
.options { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 28px; margin-bottom: 12px; }
.option-row { grid-template-columns: 24px 1fr auto; gap: 8px; padding: 5px 0; border: 0; border-radius: 0; background: transparent; color: #222a29; font-size: 14px; }
.option-row.correct, .option-row.wrong, .option-row.missed, .option-row.selected { border: 0; background: transparent; }
.option-row.correct b, .option-row.correct i { color: #136548; }
.option-row.wrong b, .option-row.wrong i { color: #a23e33; }
.option-row.missed i { color: #136548; }
.student-answer { margin-top: 12px; padding: 11px 14px; border: 0; border-left: 3px solid #136548; border-radius: 0; background: #eef4ef; color: #28483c; font-size: 13px; }
.student-answer > span { color: #5c6f67; }
.student-answer strong { color: #28483c; }
.student-answer.correct, .student-answer.partial, .student-answer.wrong { border-color: #136548; background: #eef4ef; }
.student-answer.code-answer { display: block; background: #f7f7f3; border-left-color: #cfd5cf; }
.student-answer.code-answer pre { background: #222a29; color: #eef0ec; }
.standard-answer { margin-top: 10px; padding: 0; border: 0; background: transparent; }
.standard-answer > span { margin-bottom: 4px; color: #66706c; }
.standard-answer code { color: #136548; }
.standard-answer pre { padding: 12px 14px; background: #f7f7f3; color: #28483c; }
.standard-answer li { color: #136548; }
.student-answer strong, .standard-answer code, .standard-answer pre { overflow-wrap: anywhere; }
.ai-state { border-radius: 0; border-width: 1px 1px 1px 3px; }
.code-meta { color: #66706c; }
@media (max-width: 760px) {
  .options { grid-template-columns: 1fr; }
  .question-card { padding: 18px 0; }
}
</style>
