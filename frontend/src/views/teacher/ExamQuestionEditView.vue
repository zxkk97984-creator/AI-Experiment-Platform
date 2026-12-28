<script setup>
// E03 / E04 试卷编辑与发布检查：
// 编辑目录侧栏 + 主试卷区 + 考试设置/发布检查；保存草稿与确认发布分开；
// 选择题/判断题/填空题使用单层 TeacherDialog 编辑，编程题与长测试配置使用整页编辑。
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import AIQuestionConfig from '../../components/ai/AIQuestionConfig.vue'
import AISetupDialog from '../../components/ai/AISetupDialog.vue'
import TeacherDialog from '../../components/teacher/ui/TeacherDialog.vue'
import TeacherDateTimeField from '../../components/teacher/ui/TeacherDateTimeField.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import ExamCodeQuestionForm from '../../components/teacher/exam/ExamCodeQuestionForm.vue'
import ChoiceOptionsEditor from '../../components/teacher/exam/ChoiceOptionsEditor.vue'
import FillBlankEditor from '../../components/teacher/exam/FillBlankEditor.vue'
import TaskAudiencePicker from '../../components/teacher/TaskAudiencePicker.vue'
import GradebookBindingField from '../../components/gradebook/GradebookBindingField.vue'
import { useTaskAudienceImport } from '../../composables/useTaskAudienceImport.js'
import { isNavigationApproved, registerDraftSource, requestTeacherNavigation } from '../../composables/useTeacherLeaveGuard.js'
import { gradebookAPI } from '../../api/gradebook.js'
import { examsAPI } from '../../api/exams.js'
import { useAppStore } from '../../stores/app.js'
import { taskEditorReturn } from '../../utils/taskEditorNavigation.js'
import { formatTeachingDateTime, parseStoredTime } from '../../utils/teacherTime.js'
import {
  EXAM_KIND_OPTIONS, analyzeExamTiming, endFieldLabel, formatExamTime, formatScore, timingShortLabel,
} from '../../components/teacher/exam/examMeta.js'
import '../../components/teacher/exam/examA01.css'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const examId = route.params.id
const exam = ref(null)
const questions = ref([])
const loading = ref(true)
const loadError = ref(false)
const isAdmin = computed(() => route.meta?.role === 'admin' || String(route.path || '').startsWith('/admin'))
const effectiveRole = computed(() => (isAdmin.value ? 'admin' : route.meta?.role))
const initialHistoryBack = typeof window !== 'undefined' ? (window.history?.state?.back || '') : ''
const editorReturn = computed(() => taskEditorReturn({
  role: effectiveRole.value,
  kind: 'exam',
  task: exam.value,
  query: route.query,
  historyBack: initialHistoryBack,
}))

const settings = ref({
  title: '', duration_minutes: 60, start_at: null, end_at: null,
  show_score_after_grading: false, show_questions_after_review: false, show_answers_after_review: false,
  exam_kind: 'quiz', timing_mode: 'unified', shuffle_questions: false, shuffle_options: false,
})
const settingsReady = ref(false)
const settingsSaving = ref(false)
const baseline = ref('')
const shortAck = ref(false)
const publishOpen = ref(false)
const publishError = ref('')
const previewOpen = ref(false)
const QUESTION_TYPE_OPTIONS = [
  { value: 'single_choice', label: '单选题' },
  { value: 'multi_choice', label: '多选题' },
  { value: 'true_false', label: '判断题' },
  { value: 'fill_blank', label: '填空题' },
  { value: 'code', label: '编程题' },
]
const QUESTION_TYPE_LABELS = Object.fromEntries(QUESTION_TYPE_OPTIONS.map(option => [option.value, option.label]))

// 发布考试默认计入课程总评：分类按考试类型预选（测验→平时、期中→期中、期末→期末、其他由教师选择）。
const EXAM_CATEGORY_BY_KIND = { quiz: 'regular', midterm: 'midterm', final: 'final' }
const originals = ref([])
const makeupFor = ref(null)
const loadingCandidates = ref(false)
const makeupRule = ref('highest')
const gradebookBinding = ref({ enabled: true, category_key: 'regular' })
const bindingDefaultKey = computed(() => EXAM_CATEGORY_BY_KIND[settings.value.exam_kind] || '')
const bindingRequiresChoice = computed(() => settings.value.exam_kind === 'other')
// 发布后锁定时间模式 / 乱序 / 时长：与后端 422 EXAM_SETTING_LOCKED 保持一致
const isPublishedLocked = computed(() => exam.value?.status === 'published')
const audienceMode = ref('all_enrolled')
const audienceClassIds = ref([])
const audienceWhitelistIds = ref([])
const audienceExcludedIds = ref([])
const csv = useTaskAudienceImport(exam, examsAPI, audienceWhitelistIds, audienceExcludedIds)

const showForm = ref(false)
const editingQ = ref(null)
const questionSaving = ref(false)
const questionSubmitError = ref('')
const questionFieldErrors = ref({})
const questionSubmitted = ref(false)
const QUESTION_FIELD_ORDER = ['prompt', 'points', 'choice', 'fill_blanks']
const questionError = computed(() => {
  if (questionSubmitError.value) return questionSubmitError.value
  for (const field of QUESTION_FIELD_ORDER) {
    if (questionFieldErrors.value[field]) return questionFieldErrors.value[field]
  }
  return ''
})
const creationCheck = ref(null)
const aiConfigQid = ref(null)
const choiceEditor = ref(null)
const testCasesKey = ref(0)
const modalAiExpanded = ref(true)
const formSnapshot = ref('')
const discardHint = ref(false)
const deleteTarget = ref(null)
const deleteBusy = ref(false)
const deleteError = ref('')
const activeNav = ref('questions')

function canonicalIso(value) {
  if (!value) return null
  const date = parseStoredTime(value)
  return date && !Number.isNaN(date.getTime()) ? date.toISOString() : null
}
async function suggestCandidates() {
  const original = makeupFor.value
  if (!original) return
  audienceMode.value = 'whitelist_only'
  audienceClassIds.value = []
  audienceExcludedIds.value = []
  audienceWhitelistIds.value = []
  loadingCandidates.value = true
  try {
    const { data } = await examsAPI.makeupCandidates(original)
    if (makeupFor.value === original) audienceWhitelistIds.value = data.student_ids
    app.showToast(`已选 ${data.student_ids.length} 名未及格或缺考学生，请核对考生范围`, 'info')
  } catch {
    app.showToast('无法读取正考名单，请手动选择补考学生', 'error')
  } finally {
    loadingCandidates.value = false
  }
}

function blankChoice() {
  return { options: [{ key: 'A', text: '', correct: false }, { key: 'B', text: '', correct: false }], scoring_mode: 'all_or_nothing' }
}
function blankForm(type = 'single_choice') {
  return {
    question_type: type, prompt: '', points: 1, choice: blankChoice(), fill_blanks: [], true_false_answer: 'T',
    starter_code: '', public_cases: [], hidden_tests: '', time_limit_ms: 10000,
    memory_limit_mb: 256, grading_mode: type === 'code' ? 'active' : 'legacy',
  }
}
const form = ref(blankForm())
const questionDirty = computed(() => showForm.value && JSON.stringify(form.value) !== formSnapshot.value)
const isCodeEditing = computed(() => showForm.value && form.value.question_type === 'code')
const editingIndex = computed(() => {
  if (!editingQ.value) return 0
  const index = questions.value.findIndex(question => question.id === editingQ.value)
  return index >= 0 ? index + 1 : questions.value.length + 1
})

const FALLBACK_GRADEBOOK_CATEGORY_KEYS = ['regular', 'labs', 'midterm', 'final']

function normalizeIdList(values) {
  return [...(values || [])]
    .map(value => Number(value))
    .filter(Number.isFinite)
    .sort((a, b) => a - b)
}

function normalizeDurationValue(value) {
  if (value === '' || value === null || value === undefined) return ''
  const num = Number(value)
  return Number.isFinite(num) ? num : value
}

function normalizeGradebookBinding(binding) {
  const enabled = binding?.enabled !== false
  return {
    enabled,
    category_key: enabled ? (binding?.category_key || null) : null,
  }
}

function resolveInitialGradebookBinding(examData, bindingOptionsData) {
  const defaultKey = EXAM_CATEGORY_BY_KIND[examData.exam_kind || 'quiz'] || ''
  const requireChoice = (examData.exam_kind || 'quiz') === 'other'
  const rawCategories = Array.isArray(bindingOptionsData?.categories) && bindingOptionsData.categories.length
    ? bindingOptionsData.categories.map(item => item.key)
    : FALLBACK_GRADEBOOK_CATEGORY_KEYS
  const bindings = Array.isArray(bindingOptionsData?.bindings) ? bindingOptionsData.bindings : []
  const bound = bindings.find(item => item.kind === 'exam' && Number(item.id) === Number(examId))
  if (bound || examData.status === 'published') {
    const category = bound?.category_key || (requireChoice ? null : defaultKey) || null
    return { enabled: Boolean(bound?.enabled), category_key: category }
  }
  if (requireChoice && !rawCategories.includes(defaultKey)) {
    return { enabled: true, category_key: null }
  }
  const preferred = rawCategories.includes(defaultKey) ? defaultKey : (rawCategories[0] || null)
  return { enabled: true, category_key: preferred }
}

function onDateSettingUpdate(field, nextValue) {
  const normalizedNext = canonicalIso(nextValue)
  const original = exam.value?.[field]
  if (normalizedNext && original) {
    const nextMinute = formatTeachingDateTime(normalizedNext)
    const origMinute = formatTeachingDateTime(original)
    if (nextMinute && nextMinute === origMinute) {
      settings.value[field] = canonicalIso(original)
      return
    }
  }
  settings.value[field] = normalizedNext
}

function onAudienceModeUpdate(value) {
  // 已发布试卷的名单只读。选择器异步加载时的默认值不能改写考生范围。
  if (exam.value?.status === 'draft') audienceMode.value = value
}

function applyExamToSettings(data, bindingOptionsData = null) {
  settings.value = {
    title: data.title || '', duration_minutes: Number(data.duration_minutes ?? 60) || 60,
    start_at: canonicalIso(data.start_at), end_at: canonicalIso(data.end_at),
    exam_kind: data.exam_kind || 'quiz', timing_mode: data.timing_mode || 'unified',
    shuffle_questions: Boolean(data.shuffle_questions), shuffle_options: Boolean(data.shuffle_options),
    show_score_after_grading: Boolean(data.show_score_after_grading),
    show_questions_after_review: Boolean(data.show_questions_after_review || data.show_answers_after_review),
    show_answers_after_review: Boolean(data.show_answers_after_review),
  }
  gradebookBinding.value = resolveInitialGradebookBinding(data, bindingOptionsData)
  makeupFor.value = data.makeup_for_id ? Number(data.makeup_for_id) : null
  makeupRule.value = data.makeup_rule || 'highest'
  audienceMode.value = data.audience_mode || 'all_enrolled'
  audienceClassIds.value = [...(data.audience_class_ids || [])]
  audienceWhitelistIds.value = [...(data.whitelist_student_ids || [])]
  audienceExcludedIds.value = [...(data.excluded_student_ids || [])]
}
function snapshotSettings(status = exam.value?.status) {
  const s = settings.value
  const snap = {
    settings: {
      title: String(s.title ?? ''),
      duration_minutes: normalizeDurationValue(s.duration_minutes),
      start_at: canonicalIso(s.start_at),
      end_at: canonicalIso(s.end_at),
      exam_kind: s.exam_kind || 'quiz',
      timing_mode: s.timing_mode || 'unified',
      shuffle_questions: Boolean(s.shuffle_questions),
      shuffle_options: Boolean(s.shuffle_options),
      show_score_after_grading: Boolean(s.show_score_after_grading),
      show_questions_after_review: Boolean(s.show_questions_after_review),
      show_answers_after_review: Boolean(s.show_answers_after_review),
    },
    audienceMode: audienceMode.value || 'all_enrolled',
    audienceClassIds: normalizeIdList(audienceClassIds.value),
    makeupFor: makeupFor.value == null || makeupFor.value === '' ? null : Number(makeupFor.value),
    makeupRule: makeupFor.value ? (makeupRule.value || 'highest') : 'highest',
  }
  // 只有未发布且非补考的草稿会在本页保存/发布时提交 gradebook_binding；
  // 已发布考试的计分归属由 GradebookBindingField 独立保存，不污染考试设置脏状态。
  if (status === 'draft' && !snap.makeupFor) {
    snap.gradebookBinding = normalizeGradebookBinding(gradebookBinding.value)
  }
  return JSON.stringify(snap)
}
// CSV 导入会直接写入并回读名单；白名单和排除名单以最新回读结果为准。
const settingsDirty = computed(() => settingsReady.value && (csv.dirty || snapshotSettings() !== baseline.value))

async function load() {
  loading.value = true
  loadError.value = false
  try {
    const [eR, qR] = await Promise.all([examsAPI.get(examId), examsAPI.getQuestions(examId)])
    const examData = eR.data
    const questionItems = qR.data.items || []
    if (!settingsReady.value) {
      let bindingOptionsData = null
      if (examData?.offering_id) {
        try {
          const { data } = await gradebookAPI.bindingOptions(examData.offering_id)
          bindingOptionsData = data || null
          originals.value = (data?.exams || []).filter(e =>
            e.id !== Number(examId) && (!e.has_makeup || e.id === examData.makeup_for_id),
          )
        } catch {
          originals.value = []
        }
      }
      exam.value = examData
      questions.value = questionItems
      applyExamToSettings(examData, bindingOptionsData)
      settingsReady.value = true
      baseline.value = snapshotSettings()
    } else {
      exam.value = examData
      questions.value = questionItems
    }
  } catch {
    if (!exam.value) loadError.value = true
    app.showToast('加载失败', 'error')
  } finally {
    loading.value = false
  }
}

const timingCheck = computed(() => analyzeExamTiming({
  timingMode: settings.value.timing_mode,
  durationMinutes: settings.value.duration_minutes,
  startAt: settings.value.start_at,
  endAt: settings.value.end_at,
}))
const shortWindowOpen = computed(() => Boolean(timingCheck.value.valid && timingCheck.value.shortWindow && !shortAck.value))
const extendedEndLabel = computed(() => {
  if (!settings.value.start_at || !Number(settings.value.duration_minutes)) return ''
  const startMs = parseStoredTime(settings.value.start_at).getTime()
  return formatExamTime(new Date(startMs + Number(settings.value.duration_minutes) * 60000).toISOString())
})
watch(
  () => [settings.value.timing_mode, settings.value.duration_minutes, settings.value.start_at, settings.value.end_at],
  () => { shortAck.value = false },
)
const timingHelp = computed(() => settings.value.timing_mode === 'per_student'
  ? `学生在最晚入场时间前开始，即可获得完整的 ${settings.value.duration_minutes || 0} 分钟；交卷时间不会被它提前。`
  : `统一收卷：个人交卷时间 = min（开始 + ${settings.value.duration_minutes || 0} 分钟，统一收卷时间），到点统一收卷。`)
function shortenToWindow() { settings.value.duration_minutes = timingCheck.value.windowMinutes }
function extendEndToDuration() {
  const startMs = parseStoredTime(settings.value.start_at).getTime()
  settings.value.end_at = new Date(startMs + Number(settings.value.duration_minutes) * 60000).toISOString()
}
function keepShortWindow() { shortAck.value = true }

function blankFormOrExisting(q) {
  const correct = new Set(q.correct_answer?.correct || [])
  return {
    ...blankForm(q.question_type), question_type: q.question_type, prompt: q.prompt || '', points: q.points || 1,
    choice: {
      options: Object.entries(q.options || {}).map(([key, text]) => ({ key, text, correct: correct.has(key) })),
      scoring_mode: q.correct_answer?.scoring_mode || 'all_or_nothing',
    },
    fill_blanks: (q.correct_answer?.blanks || []).map(blank => ({
      ...blank, accepted_answers: (blank.accepted_answers || []).map(value => String(value ?? '')),
    })),
    true_false_answer: q.question_type === 'true_false' ? String(q.correct_answer?.correct?.[0] || 'T') : 'T',
    starter_code: q.starter_code || '', public_cases: q.public_cases || [], hidden_tests: q.hidden_tests || '',
    time_limit_ms: q.time_limit_ms || 10000, memory_limit_mb: q.memory_limit_mb || 256,
    grading_mode: q.grading_mode || (q.question_type === 'code' ? 'active' : 'legacy'),
  }
}
function resetQuestionValidation() {
  questionSubmitError.value = ''
  questionFieldErrors.value = {}
  questionSubmitted.value = false
}

function validateChoiceOptions(choice, questionType) {
  const options = choice?.options || []
  if (options.length < 2) return '至少需要两个选项'
  const keys = options.map(row => String(row.key || '').trim())
  if (keys.some(key => !key)) return '选项标识不能为空'
  if (new Set(keys).size !== keys.length) return '选项标识不能重复'
  if (options.some(row => !String(row.text || '').trim())) return '选项内容不能为空'
  const correctCount = options.filter(row => row.correct).length
  if (questionType === 'single_choice' && correctCount !== 1) return '单选题必须设置一个正确答案'
  if (questionType === 'multi_choice' && correctCount < 1) return '多选题至少需要一个正确答案'
  return ''
}

function pointsError(value) {
  const points = Number(value)
  if (!Number.isFinite(points) || points <= 0) return '分值必须大于 0'
  if (!Number.isInteger(points * 10)) return '分值最多保留一位小数，最小为 0.1 分'
  return ''
}

function validateQuestionFields(current = form.value) {
  const errors = {}
  if (!String(current.prompt || '').trim()) errors.prompt = '请输入题目内容'
  const invalidPoints = pointsError(current.points)
  if (invalidPoints) errors.points = invalidPoints
  if (['single_choice', 'multi_choice'].includes(current.question_type)) {
    const choiceErr = validateChoiceOptions(current.choice, current.question_type)
    if (choiceErr) errors.choice = choiceErr
  } else if (current.question_type === 'fill_blank') {
    if (!current.fill_blanks?.length) {
      errors.fill_blanks = '请至少插入一个空格'
    } else if (current.fill_blanks.some(blank => !blank.accepted_answers?.length || blank.accepted_answers.some(answer => !String(answer || '').trim()))) {
      errors.fill_blanks = '每个空格都必须填写至少一个标准答案'
    }
  }
  return errors
}

function revalidateQuestionField(field) {
  const all = validateQuestionFields()
  const next = { ...questionFieldErrors.value }
  if (all[field]) next[field] = all[field]
  else delete next[field]
  questionFieldErrors.value = next
}

function onQuestionFieldBlur(field) {
  revalidateQuestionField(field)
}

function focusInvalidQuestionField(field) {
  if (typeof document === 'undefined' || !field) return
  const selectors = isCodeEditing.value
    ? { prompt: '#exam-question-prompt-page', points: '#exam-question-points-page' }
    : {
      prompt: form.value.question_type === 'fill_blank' ? '.fill-editor textarea' : '#exam-question-prompt',
      points: '#exam-question-points',
      choice: '.choice-editor input',
      fill_blanks: '.fill-editor input, .fill-editor button',
    }
  const target = document.querySelector(selectors[field])
  target?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  target?.focus?.()
}

function openAdd() {
  if (questionSaving.value) return
  creationCheck.value = null
  resetQuestionValidation()
  discardHint.value = false
  editingQ.value = null
  form.value = blankForm()
  formSnapshot.value = JSON.stringify(form.value)
  modalAiExpanded.value = true
  testCasesKey.value += 1
  showForm.value = true
}
function openEdit(q) {
  if (questionSaving.value) return
  creationCheck.value = null
  resetQuestionValidation()
  discardHint.value = false
  editingQ.value = q.id
  form.value = blankFormOrExisting(q)
  if (['single_choice', 'multi_choice'].includes(q.question_type) && form.value.choice.options.length < 2) form.value.choice = blankChoice()
  formSnapshot.value = JSON.stringify(form.value)
  modalAiExpanded.value = true
  testCasesKey.value += 1
  showForm.value = true
}
function onQuestionTypeChange() {
  form.value.grading_mode = form.value.question_type === 'code' ? 'active' : 'legacy'
  questionSubmitError.value = ''
  if (questionSubmitted.value) {
    questionFieldErrors.value = validateQuestionFields()
  } else {
    const next = { ...questionFieldErrors.value }
    delete next.choice
    delete next.fill_blanks
    questionFieldErrors.value = next
  }
}
function discardQuestion() {
  if (questionSaving.value) return
  discardHint.value = false
  showForm.value = false
  creationCheck.value = null
  editingQ.value = null
  resetQuestionValidation()
}
function requestCloseQuestion() {
  if (questionSaving.value) return
  if (questionDirty.value) {
    discardHint.value = true
    return
  }
  discardQuestion()
}
function finishEditing() {
  requestCloseQuestion()
}
watch(form, () => { if (discardHint.value) discardHint.value = false }, { deep: true })
watch(() => form.value.prompt, () => {
  questionSubmitError.value = ''
  if (questionSubmitted.value || questionFieldErrors.value.prompt) revalidateQuestionField('prompt')
})
watch(() => form.value.points, () => {
  questionSubmitError.value = ''
  if (questionSubmitted.value || questionFieldErrors.value.points) revalidateQuestionField('points')
})
watch(() => form.value.choice, () => {
  questionSubmitError.value = ''
  if (questionSubmitted.value || questionFieldErrors.value.choice) revalidateQuestionField('choice')
}, { deep: true })
watch(() => form.value.fill_blanks, () => {
  questionSubmitError.value = ''
  if (questionSubmitted.value || questionFieldErrors.value.fill_blanks) revalidateQuestionField('fill_blanks')
}, { deep: true })

const functionName = computed(() => {
  const match = /^\s*def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(/m.exec(form.value.starter_code || '')
  return match?.[1] || 'solution'
})

// 一键 AI 判题（批次 2）：考试编程题与作业题同一流程，启用后刷新题目列表
async function onAiSetupEnabled() {
  await load()
  app.showToast('AI 判题已启用，题目已切换为正式评分', 'success')
}
function constraintsTextOf(q) {
  const constraints = q.teacher_constraints
  return constraints && typeof constraints === 'object' && typeof constraints.requirements_text === 'string'
    ? constraints.requirements_text
    : ''
}
function configStatus(q) {
  if (q.question_type !== 'code') return { ok: true, text: '' }
  if (q.grading_mode === 'legacy') return { ok: Boolean(q.hidden_tests?.trim()), text: '传统判题' }
  const testsOk = Array.isArray(q.test_groups) && q.test_groups.length > 0
  const hiddenOk = q.grading_mode !== 'shadow' || Boolean(q.hidden_tests?.trim())
  const ok = testsOk && hiddenOk && q.has_locked_rubric
  return { ok, text: q.grading_mode === 'active' ? 'AI 正式评分' : 'AI 影子评分' }
}

// A failed POST response does not tell us whether the server committed.
// Matching text is a hint for the teacher, never an identifier for an update.
async function reviewCreate() {
  const check = creationCheck.value
  if (!check || check.loading) return
  check.loading = true
  try {
    const { data } = await examsAPI.getQuestions(examId)
    if (creationCheck.value !== check || !Array.isArray(data?.items)) return
    questions.value = data.items
    check.count = data.items.filter(q => q.prompt?.trim() === check.prompt).length
  } catch {
    check.count = null
  } finally {
    check.loading = false
  }
}

async function save() {
  if (questionSaving.value || creationCheck.value || !showForm.value) return
  questionSubmitError.value = ''
  questionSubmitted.value = true
  const fieldErrors = validateQuestionFields()
  questionFieldErrors.value = fieldErrors
  if (Object.keys(fieldErrors).length > 0) {
    const firstField = QUESTION_FIELD_ORDER.find(field => fieldErrors[field])
    const firstMessage = fieldErrors[firstField] || Object.values(fieldErrors)[0]
    app.showToast(firstMessage, 'error')
    nextTick(() => focusInvalidQuestionField(firstField))
    return
  }
  questionSaving.value = true
  let pendingCreate = null
  const questionTypeAtSave = form.value.question_type
  try {
    const p = { question_type: form.value.question_type, prompt: form.value.prompt.trim(), points: form.value.points, order_index: editingQ.value ? undefined : questions.value.length }
    if (['single_choice', 'multi_choice'].includes(form.value.question_type)) {
      p.options = Object.fromEntries(form.value.choice.options.map(row => [row.key.trim(), row.text.trim()]))
      p.correct_answer = {
        correct: form.value.choice.options.filter(row => row.correct).map(row => row.key.trim()),
        scoring_mode: form.value.question_type === 'multi_choice' ? form.value.choice.scoring_mode : 'all_or_nothing',
      }
      p.grading_mode = 'legacy'
    } else if (form.value.question_type === 'true_false') {
      // 判断题不配置选项：correct_answer 形如 {"correct": ["T"]}，答案沿用 selected_options
      p.options = null
      p.correct_answer = { correct: [form.value.true_false_answer === 'F' ? 'F' : 'T'] }
      p.grading_mode = 'legacy'
    } else if (form.value.question_type === 'fill_blank') {
      p.options = null
      p.correct_answer = {
        blanks: form.value.fill_blanks.map(blank => ({
          id: blank.id,
          accepted_answers: blank.accepted_answers.map(answer => answer.trim()),
          case_sensitive: Boolean(blank.case_sensitive),
        })),
      }
      p.grading_mode = 'legacy'
    } else {
      Object.assign(p, {
        starter_code: form.value.starter_code || '', public_cases: form.value.public_cases,
        hidden_tests: form.value.hidden_tests || '', time_limit_ms: form.value.time_limit_ms,
        memory_limit_mb: form.value.memory_limit_mb, correct_answer: {}, grading_mode: form.value.grading_mode || 'active',
      })
    }
    if (editingQ.value) {
      await examsAPI.updateQuestion(examId, editingQ.value, p)
    } else {
      pendingCreate = p.prompt
      const response = await examsAPI.createQuestion(examId, p)
      if (!response.data?.id) throw new Error('未收到题目编号')
      editingQ.value = response.data.id
      pendingCreate = null
    }
    creationCheck.value = null
    resetQuestionValidation()
    await load()
    formSnapshot.value = JSON.stringify(form.value)
    app.showToast(questionTypeAtSave === 'code' ? '基础信息已保存，可继续配置测试与 AI 评分' : '题目已保存', 'success')
    if (questionTypeAtSave !== 'code') {
      showForm.value = false
      discardHint.value = false
      editingQ.value = null
    }
  } catch (e) {
    const status = e.response?.status
    if (pendingCreate && (!status || status >= 500 || status === 408)) {
      creationCheck.value = { prompt: pendingCreate, count: null, loading: false }
      await reviewCreate()
    } else {
      const message = e.response?.data?.detail?.message || e.message || '保存失败'
      questionSubmitError.value = message
      app.showToast(message, 'error')
    }
  } finally {
    questionSaving.value = false
  }
}

function askRemove(q) {
  if (questionSaving.value || deleteBusy.value) return
  deleteError.value = ''
  deleteTarget.value = q
}
function closeDelete() {
  if (deleteBusy.value) return
  deleteTarget.value = null
  deleteError.value = ''
}
async function confirmDelete() {
  const q = deleteTarget.value
  if (!q || deleteBusy.value) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    await examsAPI.deleteQuestion(examId, q.id)
    deleteTarget.value = null
    app.showToast('题目已删除', 'success')
    await load()
  } catch (error) {
    deleteError.value = error?.response?.data?.detail?.message || error?.message || '删除失败，请稍后重试。'
  } finally {
    deleteBusy.value = false
  }
}
function questionMenu() {
  return [
    { key: 'edit', label: '编辑题目', disabled: exam.value?.status !== 'draft' },
    { key: 'delete', label: '删除题目', danger: true, dividerBefore: true, disabled: exam.value?.status !== 'draft' },
  ]
}
function onQuestionMenu(item, q) {
  if (item.key === 'edit') openEdit(q)
  else if (item.key === 'delete') askRemove(q)
}

function questionPublishOk(q) {
  if (!q || !q.prompt?.trim() || pointsError(q.points)) return false
  if (q.question_type === 'code') return Boolean(configStatus(q).ok)
  if (q.question_type === 'single_choice') {
    return Object.keys(q.options || {}).length >= 2 && (q.correct_answer?.correct || []).length === 1
  }
  if (q.question_type === 'multi_choice') {
    return Object.keys(q.options || {}).length >= 2 && (q.correct_answer?.correct || []).length >= 1
  }
  if (q.question_type === 'fill_blank') return (q.correct_answer?.blanks || []).length > 0
  if (q.question_type === 'true_false') return ['T', 'F'].includes(String(q.correct_answer?.correct?.[0] || ''))
  return false
}
const totalPoints = computed(() => questions.value.reduce((sum, item) => sum + Number(item.points || 0), 0))
const questionChecks = computed(() => questions.value.map((q, index) => ({
  label: `第 ${String(index + 1).padStart(2, '0')} 题 · ${QUESTION_TYPE_LABELS[q.question_type] || q.question_type}`,
  ok: questionPublishOk(q),
  hint: pointsError(q.points) || (q.question_type === 'code' && !questionPublishOk(q) ? 'AI 配置未完成' : ''),
  questionId: q.id,
})))
const timesValid = computed(() => {
  if (!settings.value.start_at || !settings.value.end_at) return false
  const start = parseStoredTime(settings.value.start_at).getTime()
  const end = parseStoredTime(settings.value.end_at).getTime()
  return Number.isFinite(start) && Number.isFinite(end) && start < end
})
const publishChecks = computed(() => [
  { label: '已设置考试名称', ok: Boolean(settings.value.title.trim()) },
  { label: '开始时间早于统一收卷 / 最晚入场时间', ok: timesValid.value },
  { label: '考试时长有效', ok: Number(settings.value.duration_minutes) > 0 },
  { label: '至少一道题且满分大于零', ok: questions.value.length > 0 && totalPoints.value > 0 },
  ...questionChecks.value,
  { label: '已设置有效考生范围', ok: audienceMode.value === 'all_enrolled' || (audienceMode.value === 'selected_classes' && audienceClassIds.value.length > 0) || (audienceMode.value === 'whitelist_only' && audienceWhitelistIds.value.length > 0) },
  // 「其他」类型考试必须选择计入总评的分类，否则后端 422 GRADEBOOK_CATEGORY_REQUIRED。
  ...(!makeupFor.value && bindingRequiresChoice.value ? [{ label: '已为其他类型考试选择总评分类', ok: !gradebookBinding.value.enabled || Boolean(gradebookBinding.value.category_key) }] : []),
])
const failedChecks = computed(() => publishChecks.value.filter(check => !check.ok))
const readyToPublish = computed(() => !loadingCandidates.value && failedChecks.value.length === 0)
const scoreVisibility = computed({
  get: () => settings.value.show_score_after_grading ? 'after_grading' : 'hidden',
  set: value => { settings.value.show_score_after_grading = value === 'after_grading' },
})
const reviewVisibility = computed({
  get: () => settings.value.show_answers_after_review
    ? 'questions_and_answers'
    : settings.value.show_questions_after_review ? 'questions_only' : 'hidden',
  set: value => {
    settings.value.show_questions_after_review = ['questions_only', 'questions_and_answers'].includes(value)
    settings.value.show_answers_after_review = value === 'questions_and_answers'
  },
})
const saveLabel = computed(() => {
  if (settingsSaving.value) return '正在保存…'
  return exam.value?.status === 'published' ? '保存设置' : '保存草稿'
})
const saveAnnouncement = computed(() => {
  if (settingsSaving.value) return '正在保存考试设置'
  if (settingsDirty.value) return '考试设置尚未保存'
  return settingsReady.value ? '考试设置已保存' : ''
})

async function saveSettings({ publish = false, unpublish = false } = {}) {
  if (csv.blocked || settingsSaving.value || loadingCandidates.value) return false
  settingsSaving.value = true
  publishError.value = ''
  try {
    const s = settings.value
    const payload = {
      show_score_after_grading: s.show_score_after_grading,
      show_questions_after_review: s.show_questions_after_review || s.show_answers_after_review,
      show_answers_after_review: s.show_answers_after_review,
    }
    if (exam.value?.status === 'draft') {
      Object.assign(payload, {
        title: s.title.trim(), duration_minutes: Number(s.duration_minutes),
        exam_kind: s.exam_kind, timing_mode: s.timing_mode,
        shuffle_questions: Boolean(s.shuffle_questions),
        shuffle_options: Boolean(s.shuffle_options),
        audience_mode: audienceMode.value,
        audience_class_ids: [...audienceClassIds.value],
        whitelist_student_ids: [...audienceWhitelistIds.value],
        excluded_student_ids: [...audienceExcludedIds.value],
      })
      // 日期只在语义上真正变化时回写，避免显示精度和时区差异误提交旧时间。
      if (canonicalIso(s.start_at) !== canonicalIso(exam.value?.start_at)) payload.start_at = s.start_at || null
      if (canonicalIso(s.end_at) !== canonicalIso(exam.value?.end_at)) payload.end_at = s.end_at || null
      if (makeupFor.value || exam.value?.makeup_for_id) {
        payload.makeup_for_id = makeupFor.value
        payload.makeup_rule = makeupFor.value ? makeupRule.value : null
      }
    }
    if (publish) {
      payload.status = 'published'
      // 草稿发布同步总评归属，已发布的试卷使用单独的保存归属操作。
      if (!makeupFor.value && exam.value?.status !== 'published') payload.gradebook_binding = gradebookBinding.value
    }
    if (unpublish) payload.status = 'draft'
    // 只确认本次发出的设置，更新或回读请求在途时教师仍可继续编辑。
    const submitted = snapshotSettings(payload.status)
    const response = await examsAPI.update(examId, payload)
    const updated = response?.data
    if (updated) {
      exam.value = { ...(exam.value || {}), ...updated }
    }
    if (publish && updated?.status !== 'published') {
      publishError.value = '服务端尚未确认发布，已重新读取当前生效版本，请核对发布检查后重试。'
      await load()
      return false
    }
    baseline.value = submitted
    await load()
    if (publish) {
      app.showToast('考试已发布，学生将按服务器时间看到考试', 'success')
    } else if (unpublish) {
      app.showToast('已取消发布，可以继续编辑试题', 'success')
    } else {
      app.showToast(settingsDirty.value ? '已保存提交时的设置，后续修改仍需保存' : '考试设置已保存', 'success')
    }
    return true
  } catch (error) {
    const message = error?.response?.data?.detail?.message || '保存考试设置失败'
    if (publish) {
      publishError.value = message
      // 保存失败停止发布；重新读取当前生效版本，同时保留未保存的本地输入供教师修正。
      await load()
    } else {
      app.showToast(message, 'error')
    }
    return false
  } finally {
    settingsSaving.value = false
  }
}
function openPublishDialog() {
  if (settingsSaving.value || csv.blocked || loadingCandidates.value) return
  publishError.value = ''
  publishOpen.value = true
}
function closePublishDialog() {
  if (settingsSaving.value) return
  publishOpen.value = false
  publishError.value = ''
}
async function confirmPublish() {
  if (settingsSaving.value || !readyToPublish.value) return
  publishError.value = ''
  const ok = await saveSettings({ publish: true })
  if (ok) {
    publishOpen.value = false
  } else if (!publishError.value) {
    publishError.value = '发布未完成，请核对阻塞项并重试。'
  }
}
function focusSection(id) {
  activeNav.value = id
  if (typeof document === 'undefined') return
  document.getElementById(id)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
}
function focusQuestion(q) {
  activeNav.value = `question-${q.id}`
  if (exam.value?.status === 'draft') { openEdit(q); return }
  if (typeof document === 'undefined') return
  document.getElementById(`exam-question-row-${q.id}`)?.scrollIntoView?.({ behavior: 'smooth', block: 'center' })
}

let unregisterDraft = null
watch([settingsDirty, questionDirty], ([settingsChanged, questionChanged]) => {
  const dirty = Boolean(settingsChanged || questionChanged)
  try {
    if (dirty) sessionStorage.setItem('dai.teacher.dirty.count', '1')
    else sessionStorage.removeItem('dai.teacher.dirty.count')
  } catch { /* storage may be unavailable */ }
  if (typeof window !== 'undefined') window.__daiTeacherDirty = dirty
}, { immediate: true })

function goBack() {
  requestTeacherNavigation(() => router.push(editorReturn.value.destination), { actionLabel: '离开考试编辑页' })
}

onBeforeRouteLeave((to) => {
  if (isNavigationApproved()) return true
  if (!settingsDirty.value && !questionDirty.value) return true
  requestTeacherNavigation(() => router.push(to.fullPath), { actionLabel: '离开考试编辑页' })
  return false
})

onMounted(() => {
  load()
  unregisterDraft = registerDraftSource(`exam-editor-${examId}`, {
    label: '考试设置或试题草稿',
    isDirty: () => Boolean(settingsDirty.value || questionDirty.value),
    save: async () => {
      if (questionDirty.value) {
        await save()
        if (questionDirty.value) throw new Error('试题草稿尚未保存，请先在题目编辑中保存或放弃。')
      }
      if (settingsDirty.value) {
        const ok = await saveSettings()
        if (!ok || settingsDirty.value) throw new Error('考试设置保存失败，草稿已保留，请修正后重试。')
      }
    },
  })
})
onBeforeUnmount(() => {
  if (typeof unregisterDraft === 'function') unregisterDraft()
  try { sessionStorage.removeItem('dai.teacher.dirty.count') } catch { /* optional */ }
  if (typeof window !== 'undefined') window.__daiTeacherDirty = false
})
</script>

<template>
  <AppLayout content-mode="workspace" hide-sidebar>
    <section class="exam-a01 exam-editor-page">
      <header class="editor-top">
        <div class="editor-top-copy">
          <button type="button" class="ta-link back-btn" @click="goBack">
            <AppIcon name="back" :size="15" />{{ editorReturn.label }}
          </button>
          <div class="title-line">
            <h1>{{ exam?.title || '考试题目管理' }}</h1>
            <span v-if="exam" class="ta-badge" :class="exam.status === 'draft' ? '' : 'is-green'">{{ exam.status === 'draft' ? '草稿' : '已发布' }}</span>
          </div>
          <div class="exam-crumbs">
            <template v-if="loading && !exam">
              <span>正在加载试卷信息…</span>
            </template>
            <template v-else-if="exam">
              <template v-if="exam.course_title"><span>{{ exam.course_title }}</span><span class="exam-crumb-sep">/</span></template>
              <span>{{ exam.offering_id ? '本班考试' : '课程考试' }}</span>
              <span class="exam-crumb-sep">/</span>
              <span>{{ questions.length }} 道题，满分 {{ formatScore(totalPoints) }} 分</span>
            </template>
          </div>
        </div>
        <div class="ta-page-actions">
          <button type="button" class="ta-btn ta-btn-ghost preview-button" :disabled="!questions.length || loading" @click="previewOpen = true">学生预览</button>
          <button
            type="button"
            class="ta-btn ta-btn-primary save-settings"
            data-testid="save-draft"
            :disabled="settingsSaving || loadingCandidates || csv.blocked || !settingsReady"
            :aria-busy="settingsSaving"
            @click="saveSettings()"
          >{{ saveLabel }}</button>
        </div>
      </header>
      <p v-if="settingsDirty" class="unsaved-hint" role="status">有尚未保存的考试设置更改。保存草稿只保存设置，不会发布；发布需在「发布检查」中核对并确认。</p>
      <p class="sr-only" aria-live="polite">{{ saveAnnouncement }}</p>

      <div v-if="loading && !exam" class="editor-loading exam-skeleton" aria-label="正在加载试卷"><span v-for="i in 5" :key="i"></span></div>
      <div v-else-if="loadError && !exam" class="editor-load-error ta-alert is-danger" role="alert">
        <strong>试卷加载失败</strong>，请检查网络后重试。
        <button type="button" class="ta-btn ta-btn-sm" @click="load">重试</button>
      </div>
      <div v-else-if="exam" class="editor-frame" :class="{ 'is-code': isCodeEditing }">
        <aside v-if="!isCodeEditing" class="exam-editor-nav" aria-label="试卷编辑目录">
          <p class="nav-context">当前教学班</p>
          <p class="nav-context-name">{{ exam.offering_id ? `教学班 #${exam.offering_id}` : '课程考试' }}</p>
          <p class="nav-heading">本场考试</p>
          <button type="button" class="editor-nav-item" :class="{ 'is-active': activeNav === 'question-workspace' || activeNav === 'questions' }" @click="focusSection('question-workspace')">试卷内容<span>{{ questions.length }}</span></button>
          <button type="button" class="editor-nav-item" :class="{ 'is-active': activeNav === 'exam-settings' }" @click="focusSection('exam-settings')">考试设置</button>
          <button type="button" class="editor-nav-item" :class="{ 'is-active': activeNav === 'audience-section' }" @click="focusSection('audience-section')">考生范围</button>
          <button type="button" class="editor-nav-item" :class="{ 'is-active': activeNav === 'strategy-section' }" @click="focusSection('strategy-section')">公开策略</button>
          <button type="button" class="editor-nav-item" :class="{ 'is-active': activeNav === 'gradebook-binding' }" @click="focusSection('gradebook-binding')">计入总评</button>
          <button type="button" class="editor-nav-item" :class="{ 'is-active': activeNav === 'publish-panel' }" @click="focusSection('publish-panel')">
            发布检查<span class="nav-check" :class="{ 'is-ok': readyToPublish, 'is-bad': !readyToPublish }">{{ readyToPublish ? '通过' : `${failedChecks.length} 项待完善` }}</span>
          </button>
          <p class="nav-heading">题目导航</p>
          <p v-if="!questions.length" class="ta-help nav-empty">暂无题目，添加题目后会显示在这里。</p>
          <button
            v-for="(q, index) in questions"
            :key="q.id"
            type="button"
            class="editor-nav-question"
            :class="{ 'is-active': activeNav === `question-${q.id}` }"
            @click="focusQuestion(q)"
          >
            <span class="nav-q-number">{{ String(index + 1).padStart(2, '0') }}</span>
            <span class="nav-q-label">{{ QUESTION_TYPE_LABELS[q.question_type] }} · {{ String(q.prompt || '').slice(0, 14) }}{{ String(q.prompt || '').length > 14 ? '…' : '' }}</span>
            <span v-if="!questionPublishOk(q)" class="nav-q-warn" aria-label="待完善">!</span>
          </button>
        </aside>

        <div class="editor-main">
          <!-- E04：编程题 / 长测试配置整页编辑 -->
          <section v-if="isCodeEditing" class="code-editor-page" aria-label="编程题整页编辑">
            <div class="code-editor-head">
              <div>
                <p class="kicker">编程题 · 整页编辑</p>
                <h2>{{ editingQ ? `编辑第 ${editingIndex} 题` : '新增编程题' }}</h2>
                <p class="ta-help">代码模板、公开样例/私有测试与 AI 评分统一在此整页配置；保存基础信息后可继续配置测试组并锁定 Rubric。</p>
              </div>
              <button type="button" class="ta-btn ta-btn-ghost" :disabled="questionSaving" @click="requestCloseQuestion">返回题目列表</button>
            </div>
            <div class="code-base-grid">
              <div class="ta-field">
                <label for="exam-question-type-page">题目类型</label>
                <select id="exam-question-type-page" v-model="form.question_type" class="ta-select question-type-select" :disabled="questionSaving" @change="onQuestionTypeChange">
                  <option v-for="option in QUESTION_TYPE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
                </select>
              </div>
              <div class="ta-field">
                <label for="exam-question-points-page">分值</label>
                <input id="exam-question-points-page" v-model.number="form.points" class="ta-input" type="number" min="0.1" step="0.1" :aria-invalid="questionFieldErrors.points ? 'true' : undefined" :disabled="questionSaving" @blur="onQuestionFieldBlur('points')" />
                <p v-if="questionFieldErrors.points" class="ta-error" role="alert" data-testid="question-points-error">{{ questionFieldErrors.points }}</p>
              </div>
            </div>
            <div class="ta-field">
              <label for="exam-question-prompt-page">题目内容</label>
              <textarea id="exam-question-prompt-page" v-model="form.prompt" class="ta-textarea" rows="3" placeholder="输入题目内容" :aria-invalid="questionFieldErrors.prompt ? 'true' : undefined" :disabled="questionSaving" @blur="onQuestionFieldBlur('prompt')"></textarea>
              <p v-if="questionFieldErrors.prompt" class="ta-error" role="alert" data-testid="question-prompt-error">{{ questionFieldErrors.prompt }}</p>
            </div>
            <ExamCodeQuestionForm
              :form="form"
              :editing-id="editingQ"
              :function-name="functionName"
              :test-cases-key="testCasesKey"
              :ai-expanded="modalAiExpanded"
              :disabled="questionSaving"
              @update:starter="form.starter_code = $event"
              @update:time-limit="form.time_limit_ms = $event"
              @update:memory-limit="form.memory_limit_mb = $event"
              @update:public-cases="form.public_cases = $event"
              @update:hidden-tests="form.hidden_tests = $event"
              @update:ai-expanded="modalAiExpanded = $event"
              @parse-failed="app.showToast('复杂 pytest 无法转为可视化用例，已保留高级模式内容', 'error')"
            />
            <div v-if="creationCheck" class="creation-check ta-alert is-warning" role="alert">
              <span v-if="creationCheck.loading">未收到新增确认，正在核对试题列表…</span>
              <template v-else-if="creationCheck.count === null">
                新增结果不确定，暂时无法读取试题列表。请先核对，避免重复出题。
                <button type="button" class="ta-btn ta-btn-sm" @click="reviewCreate">重新核对列表</button>
              </template>
              <template v-else>
                新增结果不确定。列表中有 {{ creationCheck.count }} 道相同题干的题目，请先核对，避免重复出题。
                <button type="button" class="ta-btn ta-btn-sm" @click="creationCheck = null">已核对，允许再次新增</button>
              </template>
            </div>
            <p v-if="questionError" class="ta-alert is-danger question-error" role="alert">{{ questionError }}</p>
            <div v-if="discardHint" class="discard-hint ta-alert is-warning" role="status">
              <span>有未保存的修改。继续编辑不会丢失内容；放弃修改后将返回题目列表。</span>
              <span class="discard-actions">
                <button type="button" class="ta-btn ta-btn-sm ta-btn-ghost" @click="discardHint = false">继续编辑</button>
                <button type="button" class="ta-btn ta-btn-sm" data-testid="discard-question" @click="discardQuestion">放弃修改</button>
              </span>
            </div>
            <div class="code-editor-foot">
              <button type="button" class="ta-btn ta-btn-ghost" :disabled="questionSaving" @click="requestCloseQuestion">取消</button>
              <button v-if="editingQ" type="button" class="ta-btn ta-btn-ghost" :disabled="questionSaving" @click="finishEditing">完成</button>
              <button type="button" class="ta-btn ta-btn-primary save-question" :disabled="questionSaving || !!creationCheck" :aria-busy="questionSaving" @click="save">
                {{ questionSaving ? '正在保存…' : (editingQ ? '保存基础信息' : '保存并继续配置') }}
              </button>
            </div>
          </section>

          <!-- E03：试卷内容主区 -->
          <template v-else>
            <section id="question-workspace" class="question-workspace question-section" aria-labelledby="question-section-title">
              <div class="section-toolbar">
                <div>
                  <h2 id="question-section-title" class="exam-section-title">试题内容</h2>
                  <p class="section-meta">{{ questions.length }} 道题，满分 {{ formatScore(totalPoints) }} 分</p>
                </div>
                <button type="button" class="ta-btn add-question" :disabled="exam?.status !== 'draft'" :title="exam?.status !== 'draft' ? '已发布考试不可修改题目' : ''" @click="openAdd">
                  <AppIcon name="plus" :size="16" />添加题目
                </button>
              </div>

              <div v-if="questions.length === 0" class="exam-empty question-empty">
                <AppIcon name="exam" :size="30" />
                <strong>还没有试题</strong>
                <p>添加第一道题目后，可在右侧完成发布前检查。</p>
                <button type="button" class="ta-btn ta-btn-primary" :disabled="exam?.status !== 'draft'" @click="openAdd"><AppIcon name="plus" :size="16" />添加题目</button>
              </div>
              <div v-else class="question-list">
                <article v-for="(q, i) in questions" :id="`exam-question-row-${q.id}`" :key="q.id" class="question-row">
                  <div class="question-row-main">
                    <div class="question-meta">
                      <strong class="question-index">{{ String(i + 1).padStart(2, '0') }}</strong>
                      <span class="qtype">{{ QUESTION_TYPE_LABELS[q.question_type] || q.question_type }}</span>
                      <span class="qp">{{ q.points }} 分</span>
                      <span v-if="q.question_type === 'code'" class="badge-mode" :class="{ incomplete: !configStatus(q).ok }">{{ configStatus(q).text }}{{ configStatus(q).ok ? '' : ' · 配置未完成' }}</span>
                    </div>
                    <p class="question-prompt">{{ q.prompt }}</p>
                    <div v-if="['single_choice', 'multi_choice'].includes(q.question_type)" class="question-options-preview">
                      <span v-for="(text, key) in (q.options || {})" :key="key"><b>{{ key }}</b>{{ text }}</span>
                    </div>
                  </div>
                  <div class="question-actions">
                    <button v-if="q.question_type === 'code'" type="button" class="exam-row-action btn-ai" @click="aiConfigQid = aiConfigQid === q.id ? null : q.id">
                      <AppIcon name="brain" :size="14" />{{ aiConfigQid === q.id ? '收起配置' : 'AI 配置' }}
                    </button>
                    <AISetupDialog
                      v-if="q.question_type === 'code'"
                      kind="exam"
                      :question-id="q.id"
                      :default-reference-solution="q.reference_solution || ''"
                      :default-constraints-text="constraintsTextOf(q)"
                      :default-grading-mode="q.grading_mode || 'active'"
                      :disabled="exam?.status !== 'draft'"
                      @enabled="onAiSetupEnabled"
                    />
                    <button type="button" class="exam-row-action" :disabled="exam?.status !== 'draft'" aria-label="编辑题目" @click="openEdit(q)">编辑</button>
                    <TeacherActionMenu :items="questionMenu(q)" :label="`第 ${i + 1} 题更多操作`" @select="item => onQuestionMenu(item, q)" />
                  </div>
                  <AIQuestionConfig v-if="aiConfigQid === q.id && q.question_type === 'code'" class="question-ai-config" kind="exam" :question-id="q.id" :expanded="true" @close="aiConfigQid = null" />
                </article>
              </div>
              <button v-if="questions.length && exam?.status === 'draft'" type="button" class="ta-link add-more" @click="openAdd"><AppIcon name="plus" :size="14" />继续添加题目</button>
            </section>
          </template>
        </div>

        <aside v-if="!isCodeEditing" class="control-rail" aria-label="考试设置与发布检查">
          <section id="exam-settings" class="rail-section settings-panel" aria-labelledby="exam-settings-title">
            <div class="rail-heading">
              <h2 id="exam-settings-title">考试设置</h2>
              <AppIcon name="settings" :size="18" />
            </div>
            <div class="rail-form">
              <div class="form-group">
                <label for="exam-title">考试名称</label>
                <input id="exam-title" v-model="settings.title" class="ta-input" :disabled="exam?.status !== 'draft'">
              </div>
              <div class="form-group">
                <label for="exam-duration">考试时长（分钟）</label>
                <input id="exam-duration" v-model.number="settings.duration_minutes" class="ta-input" type="number" min="1" :disabled="exam?.status !== 'draft'">
              </div>
              <div class="form-group">
                <label for="exam-start">开始时间</label>
                <TeacherDateTimeField id="exam-start" :model-value="settings.start_at" aria-label="开始时间" placeholder="例如 2026-12-18 09:00" :disabled="exam?.status !== 'draft' || settingsSaving" @update:model-value="onDateSettingUpdate('start_at', $event)" />
              </div>
              <div class="form-group">
                <label for="exam-end">{{ endFieldLabel(settings.timing_mode) }}</label>
                <TeacherDateTimeField id="exam-end" :model-value="settings.end_at" :aria-label="endFieldLabel(settings.timing_mode)" placeholder="例如 2026-12-18 09:15" :invalid="!timingCheck.valid" :disabled="exam?.status !== 'draft' || settingsSaving" @update:model-value="onDateSettingUpdate('end_at', $event)" />
                <p v-if="!timingCheck.valid" class="ta-error" role="alert">{{ timingCheck.error }}</p>
              </div>
              <div class="form-group">
                <label for="exam-kind">考试类型</label>
                <select id="exam-kind" v-model="settings.exam_kind" class="ta-select" :disabled="isPublishedLocked" data-testid="settings-exam-kind">
                  <option v-for="option in EXAM_KIND_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}（{{ option.description }}）</option>
                </select>
              </div>
              <div class="form-group">
                <label for="exam-timing">时间模式</label>
                <select id="exam-timing" v-model="settings.timing_mode" class="ta-select" :disabled="isPublishedLocked" data-testid="settings-timing-mode">
                  <option value="unified">统一收卷（{{ '统一收卷时间' }}）</option>
                  <option value="per_student">入场计时（{{ '最晚入场时间' }}）</option>
                </select>
              </div>
              <div class="form-group">
                <label>考试秩序（乱序）</label>
                <div class="order-toggles">
                  <label class="toggle"><input v-model="settings.shuffle_questions" type="checkbox" :disabled="isPublishedLocked" data-testid="settings-shuffle-questions" /><span>题目乱序</span></label>
                  <label class="toggle"><input v-model="settings.shuffle_options" type="checkbox" :disabled="isPublishedLocked" data-testid="settings-shuffle-options" /><span>选项乱序</span></label>
                </div>
              </div>
            </div>
            <div class="timing-note">
              <AppIcon name="info" :size="15" />
              <span>{{ timingHelp }}</span>
            </div>
            <div v-if="shortWindowOpen" class="ta-alert is-warning short-window-rail" role="status">
              <strong>考试窗口只有 {{ timingCheck.windowMinutes }} 分钟</strong>
              <p>最早入场的考生最多可用 {{ timingCheck.availableMinutes }} 分钟（设定 {{ settings.duration_minutes }} 分钟），晚入场者可用时间更短。</p>
              <div class="short-actions">
                <button type="button" class="ta-link" @click="shortenToWindow">改为 {{ timingCheck.windowMinutes }} 分钟</button>
                <button type="button" class="ta-link" @click="extendEndToDuration">将收卷延至 {{ extendedEndLabel }}</button>
                <button type="button" class="ta-link" @click="keepShortWindow">保留短窗口</button>
              </div>
            </div>
            <div v-if="isPublishedLocked" class="timing-note locked">
              <AppIcon name="info" :size="15" />
              <span>考试已发布：时间模式、乱序开关与考试时长已锁定。如需延长作答时间，请在成绩页对学生使用「延时」入口（留痕）。</span>
            </div>

            <div id="audience-section" class="audience-section">
              <div class="strategy-heading">
                <h3>考生范围</h3>
                <p>班级 + 白名单，白名单与排除名单不能重复。</p>
              </div>
              <TaskAudiencePicker
                task-kind="exam"
                :task-id="examId"
                :course-id="exam?.course_id"
                :offering-id="exam?.offering_id"
                :audience-mode="audienceMode"
                :class-ids="audienceClassIds"
                :whitelist-ids="audienceWhitelistIds"
                :excluded-ids="audienceExcludedIds"
                :disabled="exam?.status !== 'draft' || settingsSaving || loadingCandidates"
                :csv="csv"
                @update:audience-mode="onAudienceModeUpdate"
                @update:class-ids="audienceClassIds = $event"
                @update:whitelist-ids="audienceWhitelistIds = $event"
                @update:excluded-ids="audienceExcludedIds = $event"
              />
            </div>

            <div id="strategy-section" class="strategy-section">
              <div class="strategy-heading">
                <h3>公开策略</h3>
                <p>默认隐藏，避免成绩和答案提前泄露；讲评仍需手动发布。</p>
              </div>
              <div class="form-group">
                <label for="score-visibility">成绩公开方式</label>
                <select id="score-visibility" v-model="scoreVisibility" class="ta-select">
                  <option value="hidden">暂不公开</option>
                  <option value="after_grading">评分完成后公开总成绩</option>
                </select>
              </div>
              <div class="form-group">
                <label for="review-visibility">讲评公开范围</label>
                <select id="review-visibility" v-model="reviewVisibility" class="ta-select">
                  <option value="hidden">暂不公开题目与答案</option>
                  <option value="questions_only">仅公开题目</option>
                  <option value="questions_and_answers">公开题目与标准答案</option>
                </select>
              </div>
              <p class="strategy-note">讲评范围仅在教师手动发布讲评后生效。</p>
            </div>
          </section>

          <section id="publish-panel" class="rail-section publish-panel" aria-labelledby="publish-check-title">
            <div class="rail-heading compact">
              <h2 id="publish-check-title">发布检查</h2>
            </div>
            <div class="checklist">
              <div v-for="check in publishChecks" :key="check.label" class="check-row" :class="{ ok: check.ok }">
                <span class="check-icon" aria-hidden="true"><AppIcon :name="check.ok ? 'check' : 'warning'" :size="14" /></span>
                <span>{{ check.label }}<template v-if="check.hint"> · {{ check.hint }}</template></span>
                <small>{{ check.ok ? '通过' : '待完善' }}</small>
              </div>
            </div>
            <div v-if="exam?.offering_id" class="rail-form makeup-form">
              <label>关联正考
                <select v-model="makeupFor" class="ta-select" :disabled="isPublishedLocked || settingsSaving || loadingCandidates || csv.blocked" @change="suggestCandidates">
                  <option :value="null">独立考试</option>
                  <option v-for="item in originals" :key="item.id" :value="item.id">补考 · {{ item.title }}</option>
                </select>
              </label>
              <label v-if="makeupFor">全场补考计分
                <select v-model="makeupRule" class="ta-select" :disabled="isPublishedLocked || settingsSaving">
                  <option value="highest">取两次最高分</option>
                  <option value="replace">补考替代正考</option>
                  <option value="capped">及格计 60 分，未及格取高分</option>
                </select>
              </label>
              <p v-if="makeupFor" class="ta-help">仅计入正考分项，缺考保留原分。请优先选择未及格或缺考学生。</p>
            </div>
            <p v-if="makeupFor && makeupRule !== 'highest'" class="ta-alert is-warning makeup-warning" role="alert">已及格学生也会按本场规则重新计分，可能降低原分。请核对考生名单。</p>
            <div id="gradebook-binding">
              <GradebookBindingField v-if="!makeupFor && (exam?.status === 'draft' || exam?.offering_id)" kind="exam" :source="examId" :published="exam?.status === 'published'" v-model="gradebookBinding"
                                     :offering-id="exam?.offering_id" :default-key="bindingDefaultKey"
                                     :require-choice="bindingRequiresChoice" :disabled="settingsSaving" />
            </div>
            <p class="server-check-note">发布时，服务端还会校验标准答案、填空占位符、隐藏测试和 AI 评分规则。</p>
            <button v-if="exam?.status === 'draft'" type="button" class="ta-btn ta-btn-primary publish-button" :disabled="!readyToPublish || settingsSaving || csv.blocked || loadingCandidates" @click="openPublishDialog">核对发布范围</button>
            <template v-else>
              <p class="published-note">考试已发布；如有学生开始作答，关键考试内容将由服务端锁定。</p>
              <button type="button" class="ta-btn unpublish-button" :disabled="settingsSaving" @click="saveSettings({ unpublish: true })">取消发布后编辑</button>
            </template>
          </section>
        </aside>
      </div>
    </section>

    <!-- E04：非编程题的单层编辑弹窗 -->
    <TeacherDialog
      :model-value="showForm && !isCodeEditing"
      :title="editingQ ? `编辑第 ${editingIndex} 题` : '新增试题'"
      size="form"
      :busy="questionSaving"
      :close-on-backdrop="!questionDirty"
      @update:model-value="value => { if (!value) requestCloseQuestion() }"
    >
      <div class="modal-body exam-a01 question-dialog-body" :inert="questionSaving || undefined">
        <div class="exam-grid-2">
          <div class="ta-field">
            <label for="exam-question-type">题目类型</label>
            <select id="exam-question-type" v-model="form.question_type" class="ta-select modal-field" :disabled="questionSaving" @change="onQuestionTypeChange">
              <option v-for="option in QUESTION_TYPE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
            </select>
          </div>
          <div class="ta-field">
            <label for="exam-question-points">分值</label>
            <input id="exam-question-points" v-model.number="form.points" class="ta-input modal-field" type="number" min="0.1" step="0.1" :aria-invalid="questionFieldErrors.points ? 'true' : undefined" :disabled="questionSaving" @blur="onQuestionFieldBlur('points')" />
            <p v-if="questionFieldErrors.points" class="ta-error" role="alert" data-testid="question-points-error">{{ questionFieldErrors.points }}</p>
          </div>
        </div>
        <div v-if="form.question_type !== 'fill_blank'" class="ta-field">
          <label for="exam-question-prompt">题目内容</label>
          <textarea id="exam-question-prompt" v-model="form.prompt" rows="3" class="ta-textarea modal-field" placeholder="输入题目内容" :aria-invalid="questionFieldErrors.prompt ? 'true' : undefined" :disabled="questionSaving" @blur="onQuestionFieldBlur('prompt')"></textarea>
          <p v-if="questionFieldErrors.prompt" class="ta-error" role="alert" data-testid="question-prompt-error">{{ questionFieldErrors.prompt }}</p>
        </div>

        <template v-if="['single_choice', 'multi_choice'].includes(form.question_type)">
          <ChoiceOptionsEditor ref="choiceEditor" v-model="form.choice" :question-type="form.question_type" />
          <p v-if="questionFieldErrors.choice" class="ta-error" role="alert" data-testid="question-choice-error">{{ questionFieldErrors.choice }}</p>
        </template>

        <template v-else-if="form.question_type === 'true_false'">
          <!-- 判断题只有 T/F 两个答案：不配置选项，答案由 ExamAnswer.selected_options 承载 -->
          <div class="ta-field">
            <label>正确答案</label>
            <div class="order-toggles" role="radiogroup" aria-label="判断题正确答案">
              <label class="toggle"><input v-model="form.true_false_answer" type="radio" name="exam-true-false-answer" value="T" data-testid="tf-true" :disabled="questionSaving" /><span>正确（T）</span></label>
              <label class="toggle"><input v-model="form.true_false_answer" type="radio" name="exam-true-false-answer" value="F" data-testid="tf-false" :disabled="questionSaving" /><span>错误（F）</span></label>
            </div>
          </div>
        </template>

        <template v-else-if="form.question_type === 'fill_blank'">
          <FillBlankEditor v-model="form.fill_blanks" :prompt="form.prompt" @update:prompt="form.prompt = $event" />
          <p v-if="questionFieldErrors.prompt" class="ta-error" role="alert" data-testid="question-prompt-error">{{ questionFieldErrors.prompt }}</p>
          <p v-if="questionFieldErrors.fill_blanks" class="ta-error" role="alert" data-testid="question-blanks-error">{{ questionFieldErrors.fill_blanks }}</p>
        </template>

        <div v-if="creationCheck" class="creation-check ta-alert is-warning" role="alert">
          <span v-if="creationCheck.loading">未收到新增确认，正在核对试题列表…</span>
          <template v-else-if="creationCheck.count === null">
            新增结果不确定，暂时无法读取试题列表。请先核对，避免重复出题。
            <button type="button" class="ta-btn ta-btn-sm" @click="reviewCreate">重新核对列表</button>
          </template>
          <template v-else>
            新增结果不确定。列表中有 {{ creationCheck.count }} 道相同题干的题目，请先核对，避免重复出题。
            <button type="button" class="ta-btn ta-btn-sm" @click="creationCheck = null">已核对，允许再次新增</button>
          </template>
        </div>
        <p v-if="questionError" class="ta-alert is-danger question-error" role="alert">{{ questionError }}</p>
        <p v-if="discardHint" class="ta-alert is-warning discard-hint" role="status">有未保存的修改：继续编辑会留在本题；放弃修改后关闭且不保存。</p>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions">
          <template v-if="discardHint">
            <button type="button" class="ta-btn ta-btn-ghost" :disabled="questionSaving" @click="discardHint = false">继续编辑</button>
            <button type="button" class="ta-btn" data-testid="discard-question" :disabled="questionSaving" @click="discardQuestion">放弃修改</button>
          </template>
          <button v-else type="button" class="ta-btn ta-btn-ghost" :disabled="questionSaving" @click="requestCloseQuestion">取消</button>
          <button type="button" class="ta-btn ta-btn-primary save-question modal-actions-save" :disabled="questionSaving || !!creationCheck" :aria-busy="questionSaving" @click="save">
            {{ questionSaving ? '保存中…' : '保存题目' }}
          </button>
        </div>
      </template>
    </TeacherDialog>

    <!-- 发布确认：仅在发布检查全部通过后可用；确认、失败重读都在同一层弹窗内。 -->
    <TeacherDialog
      :model-value="publishOpen"
      title="核对发布范围"
      size="form"
      :busy="settingsSaving"
      :close-on-backdrop="false"
      @update:model-value="value => { if (!value) closePublishDialog() }"
    >
      <div class="modal-body exam-a01 publish-dialog">
        <p class="publish-exam-name">{{ settings.title || exam?.title || '未命名考试' }}</p>
        <p class="ta-help">发布后学生将按服务器时间和当前公开策略参加考试；发布时服务端会再次校验标准答案、填空题占位符、隐藏测试与 AI 评分规则。</p>
        <p v-if="settingsDirty" class="ta-alert is-info">将同时保存你尚未保存的考试设置更改（时间、范围、归属与策略）；保存失败时不会发布。</p>
        <div v-if="publishError" class="ta-alert is-danger publish-error" role="alert">{{ publishError }}</div>
        <div class="checklist publish-checklist">
          <div v-for="check in publishChecks" :key="check.label" class="check-row" :class="{ ok: check.ok }">
            <span class="check-icon" aria-hidden="true"><AppIcon :name="check.ok ? 'check' : 'warning'" :size="14" /></span>
            <span>{{ check.label }}<template v-if="check.hint"> · {{ check.hint }}</template></span>
            <small>{{ check.ok ? '通过' : '待完善' }}</small>
          </div>
        </div>
        <p v-if="!readyToPublish" class="ta-alert is-warning publish-blockers" role="status">仍有 {{ failedChecks.length }} 项待完善，完成后才能发布。关闭本窗口修正后重新核对。</p>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions">
          <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="settingsSaving" @click="closePublishDialog">取消</button>
          <button type="button" class="ta-btn ta-btn-primary confirm-publish" data-testid="confirm-publish" :disabled="!readyToPublish || settingsSaving" :aria-busy="settingsSaving" @click="confirmPublish">
            {{ settingsSaving ? '正在保存并发布…' : '确认发布考试' }}
          </button>
        </div>
      </template>
    </TeacherDialog>

    <!-- 删除题目确认：替代 window.confirm，默认焦点取消。 -->
    <TeacherDialog
      :model-value="Boolean(deleteTarget)"
      title="删除这道题目？"
      size="confirm"
      :busy="deleteBusy"
      :close-on-backdrop="false"
      @update:model-value="value => { if (!value) closeDelete() }"
    >
      <div v-if="deleteTarget" class="modal-body exam-a01 delete-dialog">
        <p class="delete-target"><strong>第 {{ questions.findIndex(q => q.id === deleteTarget.id) + 1 }} 题 · {{ QUESTION_TYPE_LABELS[deleteTarget.question_type] || deleteTarget.question_type }}</strong></p>
        <p class="delete-prompt">{{ deleteTarget.prompt }}</p>
        <p class="ta-alert is-danger">删除后题目与标准答案将从试卷中移除且不可恢复；已发布或已有学生作答时服务端会拒绝删除。</p>
        <p v-if="deleteError" class="ta-error delete-error" role="alert">{{ deleteError }}</p>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions">
          <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="deleteBusy" @click="closeDelete">取消</button>
          <button type="button" class="ta-btn ta-btn-danger" data-testid="confirm-delete" :disabled="deleteBusy" :aria-busy="deleteBusy" @click="confirmDelete">{{ deleteBusy ? '正在删除…' : '确认删除' }}</button>
        </div>
      </template>
    </TeacherDialog>

    <!-- 学生预览：只展示题面，不展示标准答案/私有测试。 -->
    <TeacherDialog :model-value="previewOpen" title="学生预览" size="wide" @update:model-value="value => { previewOpen = value }">
      <div class="exam-a01 preview-dialog">
        <p class="publish-exam-name">{{ settings.title || exam?.title }}</p>
        <p class="ta-help">{{ timingShortLabel(settings.timing_mode) }} · 最长答题 {{ settings.duration_minutes }} 分钟 · 共 {{ questions.length }} 题，满分 {{ formatScore(totalPoints) }} 分</p>
        <p class="ta-alert is-info">预览仅展示题面，不包含标准答案、私有测试或任何学生作答数据。</p>
        <ol class="preview-list">
          <li v-for="(q, index) in questions" :key="q.id">
            <p><strong>{{ String(index + 1).padStart(2, '0') }} · {{ QUESTION_TYPE_LABELS[q.question_type] }}（{{ q.points }} 分）</strong></p>
            <p class="preview-prompt">{{ q.question_type === 'fill_blank' ? String(q.prompt).replace(/\[\[blank:[^\]]+\]\]/g, '____') : q.prompt }}</p>
            <ul v-if="['single_choice', 'multi_choice'].includes(q.question_type)" class="preview-options">
              <li v-for="(text, key) in (q.options || {})" :key="key">{{ key }}. {{ text }}</li>
            </ul>
            <pre v-if="q.question_type === 'code' && q.starter_code" class="preview-code">{{ q.starter_code }}</pre>
          </li>
        </ol>
      </div>
      <template #footer>
        <div class="exam-a01 overlay-actions"><button type="button" class="ta-btn ta-btn-ghost" @click="previewOpen = false">关闭预览</button></div>
      </template>
    </TeacherDialog>
  </AppLayout>
</template>

<style scoped>
.exam-editor-page { display: flex; flex-direction: column; }
.editor-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 24px; }
.editor-top-copy { min-width: 0; }
.editor-top .back-btn { margin-bottom: 10px; }
.title-line { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 12px; }
.title-line h1 { margin: 0; font: 600 32px/1.22 var(--ta-title-font); letter-spacing: -.015em; color: #202827; overflow-wrap: anywhere; }
.unsaved-hint { margin: 12px 0 0; padding: 10px 14px; border-left: 3px solid var(--ta-warn); background: var(--ta-warm); color: #694817; font-size: 13px; }
.editor-loading { margin-top: 18px; }
.exam-editor-page .editor-load-error { margin-top: 18px; }
.editor-frame { display: grid; grid-template-columns: 196px minmax(0, 1fr) 308px; gap: 26px; align-items: start; margin-top: 20px; }
.editor-frame.is-code { grid-template-columns: minmax(0, 1fr); }
.exam-editor-nav { position: sticky; top: 90px; display: flex; flex-direction: column; min-width: 0; padding-right: 16px; border-right: 1px solid var(--ta-line); }
.nav-context { margin: 0; color: var(--ta-muted); font-size: 12px; }
.nav-context-name { margin: 2px 0 16px; color: var(--ta-ink); font-size: 13px; font-weight: 500; }
.nav-heading { margin: 16px 0 5px; color: var(--ta-muted); font-size: 12px; }
.editor-nav-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; padding: 8px 10px; border: 0; border-left: 3px solid transparent; border-radius: 0 3px 3px 0; background: transparent; color: #34413e; text-align: left; font-size: 13px; line-height: 1.45; }
.editor-nav-item:hover { background: #f0f2ed; }
.editor-nav-item.is-active { border-left-color: var(--ta-green); background: var(--ta-selected); color: var(--ta-green); font-weight: 600; }
.editor-nav-item > span:first-child { white-space: nowrap; }
.editor-nav-item .nav-check { font-size: 11px; font-weight: 400; white-space: nowrap; }
.nav-check.is-ok { color: var(--ta-green); }
.nav-check.is-bad { color: var(--ta-warn); }
.nav-empty { padding: 4px 8px; }
.editor-nav-question { display: flex; align-items: baseline; gap: 6px; width: 100%; padding: 6px 8px; border: 0; border-radius: 3px; background: transparent; color: #34413e; text-align: left; font-size: 12px; line-height: 1.45; }
.editor-nav-question:hover { background: #f0f2ed; }
.editor-nav-question.is-active { background: var(--ta-selected); color: var(--ta-green); }
.nav-q-number { flex: none; font-variant-numeric: tabular-nums; }
.nav-q-label { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nav-q-warn { flex: none; margin-left: auto; color: var(--ta-warn); font-weight: 700; }
.editor-main { min-width: 0; }
.code-editor-page { display: grid; gap: 16px; min-width: 0; padding: 22px 26px; border: 1px solid var(--ta-line); background: #fff; }
.code-editor-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; padding-bottom: 14px; border-bottom: 1px solid var(--ta-line); }
.code-editor-head .kicker { margin: 0 0 4px; color: var(--ta-green); font-size: 12px; font-weight: 600; letter-spacing: .04em; }
.code-editor-head h2 { margin: 0 0 5px; font: 600 24px/1.3 var(--ta-title-font); color: #202827; }
.code-base-grid { display: grid; grid-template-columns: minmax(0, 1fr) 150px; gap: 16px; }
.code-editor-foot { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 10px; padding-top: 14px; border-top: 1px solid var(--ta-line); }
.discard-hint { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; margin: 0; }
.discard-actions { display: inline-flex; flex-wrap: wrap; gap: 8px; }
.question-error, .creation-check { margin: 0; }
.question-section { min-width: 0; }
.section-toolbar { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding-bottom: 10px; border-bottom: 1px solid var(--ta-line-strong); }
.section-meta { margin: 5px 0 0; color: var(--ta-muted); font-size: 13px; }
.add-question { min-height: 34px; padding: 0 12px; font-size: 13px; }
.question-list { display: grid; gap: 0; }
.question-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px 16px; padding: 18px 0; border-bottom: 1px solid var(--ta-line); }
.question-row-main { min-width: 0; }
.question-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; }
.question-meta .question-index { color: var(--ta-green); font: 600 17px/1.2 var(--ta-title-font); }
.qtype { color: #34413e; font-size: 13px; font-weight: 600; }
.qp { color: var(--ta-muted); font-size: 13px; }
.badge-mode { padding: 1px 6px; border-radius: 3px; background: var(--ta-selected); color: var(--ta-green); font-size: 11px; }
.badge-mode.incomplete { background: #fcf1df; color: #8a5417; }
.question-prompt { margin: 9px 0 0; color: #202827; font-size: 15px; font-weight: 600; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; }
.question-options-preview { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px 24px; margin-top: 10px; color: #46534f; font-size: 13px; }
.question-options-preview b { margin-right: 8px; color: var(--ta-muted); font-weight: 500; }
.question-actions { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: flex-end; gap: 4px 8px; }
.question-actions .exam-row-action { display: inline-flex; align-items: center; gap: 4px; font-size: 13px; padding: 4px 2px; }
.question-actions .exam-row-action:disabled { color: var(--ta-faint); cursor: not-allowed; text-decoration: none; }
.question-actions .btn-ai { color: var(--ta-green); }
.question-actions :deep(.ai-setup-entry) { display: inline-flex; }
.question-actions :deep(.ai-setup-trigger) { min-height: 28px; padding: 2px 8px; border: 1px solid var(--ta-line-strong); border-radius: 3px; background: #fff; color: var(--ta-ink); font-size: 12px; }
.question-ai-config { grid-column: 1 / -1; }
.add-more { justify-self: start; margin-top: 12px; font-size: 13px; }
.control-rail { display: flex; flex-direction: column; gap: 22px; min-width: 0; }
.rail-section { min-width: 0; padding-bottom: 18px; border-bottom: 1px solid var(--ta-line); }
.rail-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.rail-heading.compact { margin-bottom: 8px; }
.rail-heading h2 { margin: 0; font: 600 21px/1.3 var(--ta-title-font); color: #202827; }
.rail-form { display: grid; gap: 13px; }
.form-group { display: grid; gap: 6px; min-width: 0; }
.form-group > label { color: var(--ta-ink); font-size: 13px; font-weight: 500; }
.form-group .ta-select, .form-group .ta-input { min-height: 38px; padding: 6px 10px; font-size: 13px; }
.timing-note { display: flex; align-items: flex-start; gap: 7px; margin-top: 12px; padding: 10px 12px; background: #f7f7f3; color: var(--ta-muted); font-size: 12px; line-height: 1.65; }
.timing-note :deep(svg) { flex: none; margin-top: 2px; color: var(--ta-muted); }
.timing-note.locked { border-left: 3px solid var(--ta-warn); background: var(--ta-warm); color: #694817; }
.short-window-rail { margin-top: 12px; padding: 11px 12px; font-size: 12px; }
.short-window-rail strong { display: block; font-size: 13px; }
.short-window-rail p { margin: 3px 0 6px; }
.short-actions { display: flex; flex-wrap: wrap; gap: 4px 14px; }
.audience-section, .strategy-section, .publish-panel { scroll-margin-top: 90px; }
.audience-section { margin-top: 18px; padding-top: 16px; border-top: 1px solid var(--ta-line); }
.strategy-section { margin-top: 16px; padding-top: 16px; border-top: 1px solid var(--ta-line); }
.strategy-heading h3 { margin: 0 0 3px; font-size: 14px; font-weight: 600; color: #202827; }
.strategy-heading p { margin: 0 0 10px; color: var(--ta-muted); font-size: 12px; line-height: 1.55; }
.strategy-note { margin: 8px 0 0; color: var(--ta-muted); font-size: 12px; }
.order-toggles { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 18px; }
.order-toggles .toggle { display: inline-flex; align-items: center; gap: 7px; color: var(--ta-ink); font-size: 14px; white-space: nowrap; cursor: pointer; }
.order-toggles input[type="checkbox"], .order-toggles input[type="radio"] { flex: none; width: 16px; height: 16px; accent-color: var(--ta-green); }
.checklist { display: grid; gap: 8px; margin-bottom: 12px; }
.check-row { display: flex; align-items: flex-start; gap: 8px; color: var(--ta-muted); font-size: 13px; line-height: 1.5; }
.check-row .check-icon { display: inline-grid; place-items: center; flex: none; width: 17px; height: 17px; margin-top: 1px; color: var(--ta-warn); }
.check-row.ok { color: #34413e; }
.check-row.ok .check-icon { color: var(--ta-green); }
.check-row > span:nth-child(2) { min-width: 0; overflow-wrap: anywhere; }
.check-row small { margin-left: auto; flex: none; color: var(--ta-faint); font-size: 11px; white-space: nowrap; }
.check-row.ok small { color: var(--ta-green); }
.makeup-form label { display: grid; gap: 4px; color: var(--ta-ink); font-size: 13px; }
.makeup-warning { margin: 10px 0 0; padding: 9px 11px; font-size: 12px; }
.server-check-note { margin: 10px 0; color: var(--ta-muted); font-size: 12px; line-height: 1.6; }
.publish-panel .ta-btn { width: 100%; }
.published-note { margin: 8px 0 10px; color: var(--ta-muted); font-size: 12px; line-height: 1.6; }
.question-dialog-body { display: grid; gap: 15px; }
.question-dialog-body :deep(.choice-editor) { margin-top: 0; }
.question-dialog-body :deep(.ta-input), .question-dialog-body :deep(.ta-select) { font-size: 14px; }
.publish-dialog { display: grid; gap: 12px; }
.publish-exam-name { margin: 0; color: #202827; font: 600 19px/1.35 var(--ta-title-font); }
.publish-dialog .ta-alert { margin: 0; }
.publish-checklist { margin: 0; }
.delete-dialog { display: grid; gap: 10px; color: #222a29; }
.delete-target { margin: 0; color: #202827; font-size: 14px; }
.delete-prompt { margin: 0; max-height: 96px; overflow: auto; color: #4a5753; font-size: 13px; line-height: 1.65; white-space: pre-wrap; }
.delete-dialog .ta-alert { margin: 0; }
.preview-dialog { display: grid; gap: 12px; }
.preview-dialog .ta-alert { margin: 0; }
.preview-list { display: grid; gap: 14px; margin: 0; padding: 0; list-style: none; }
.preview-list > li { padding-bottom: 12px; border-bottom: 1px solid #e1e4df; }
.preview-list p { margin: 0 0 5px; }
.preview-prompt { color: #222a29; line-height: 1.7; white-space: pre-wrap; }
.preview-options { display: grid; gap: 3px; margin: 4px 0 0; padding: 0; list-style: none; color: #4a5753; font-size: 13px; }
.preview-code { margin: 6px 0 0; padding: 10px 12px; overflow: auto; background: #f7f7f3; color: #222a29; font: 12px/1.6 "JetBrains Mono", Consolas, monospace; white-space: pre-wrap; }
@media (min-width: 981px) and (min-height: 560px) and (max-height: 900px) {
  /* Keep publication checks reachable while leaving the full settings list scrollable. */
  .control-rail { position: sticky; top: 84px; max-height: max(260px, calc(100dvh - 300px));
    overflow-y: auto; overscroll-behavior: contain; padding: 2px 8px 8px 2px; scrollbar-gutter: stable; }
  .control-rail > * { flex: none; }
}
@media (max-width: 1180px) {
  .editor-frame { grid-template-columns: 170px minmax(0, 1fr) 280px; gap: 18px; }
}
@media (max-width: 980px) {
  .editor-frame { grid-template-columns: minmax(0, 1fr); }
  .exam-editor-nav { position: static; padding: 0 0 12px; border-right: 0; border-bottom: 1px solid var(--ta-line); }
  .exam-editor-nav .editor-nav-question { display: none; }
  .editor-nav-item { display: inline-flex; width: auto; margin: 2px 4px 2px 0; border-left: 0; border-bottom: 2px solid transparent; }
  .editor-nav-item.is-active { border-left-color: transparent; border-bottom-color: var(--ta-green); }
  .nav-empty { display: none; }
  .nav-heading:last-of-type { display: none; }
  .editor-frame .editor-main { order: 1; }
  .editor-frame .control-rail { order: 2; }
}
@media (max-width: 720px) {
  .editor-top { flex-direction: column; gap: 14px; }
  .title-line h1 { font-size: 27px; }
  .editor-frame { gap: 18px; margin-top: 14px; }
  .question-row { grid-template-columns: 1fr; }
  .question-actions { justify-content: flex-start; }
  .question-options-preview { grid-template-columns: 1fr; }
  .code-editor-page { padding: 16px; }
  .code-editor-head { flex-direction: column; }
  .code-base-grid { grid-template-columns: 1fr; }
}
</style>
