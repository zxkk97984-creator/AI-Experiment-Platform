<script setup>
/**
 * E02 创建考试：单层 TeacherDialog + TeacherSelect + TeacherDateTimeField。
 * 不再嵌套课程弹窗或手输课程 ID；课程与教学班用两行识别信息。
 * 短窗口提醒按模式动态计算，允许教师改短时长、延后收卷或明确保留短窗口。
 */
import { computed, nextTick, reactive, ref, watch } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import TeacherDialog from '../ui/TeacherDialog.vue'
import TeacherSelect from '../ui/TeacherSelect.vue'
import TeacherDateTimeField from '../ui/TeacherDateTimeField.vue'
import { EXAM_KIND_OPTIONS, TIMING_MODE_OPTIONS, analyzeExamTiming, endFieldLabel, formatExamTime } from './examMeta.js'
import './examA01.css'

const props = defineProps({
  open: { type: Boolean, required: true },
  courses: { type: Array, required: true },
  offerings: { type: Array, default: () => [] },
  saving: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['save', 'close'])

function blankForm() {
  return {
    title: '',
    courseKey: '',
    duration_minutes: 60,
    start_at: null,
    end_at: null,
    exam_kind: 'quiz',
    timing_mode: 'unified',
    shuffle_questions: false,
    shuffle_options: false,
    acknowledgedShort: false,
  }
}
const form = ref(blankForm())
const formEl = ref(null)
const touched = reactive({ title: false, course: false, duration: false, start: false, end: false })
const submitted = ref(false)

function resetTouched() {
  for (const key of Object.keys(touched)) touched[key] = false
  submitted.value = false
}
function resetForm() {
  form.value = blankForm()
  resetTouched()
}
watch(() => props.open, open => { if (open) resetForm() })

const courseOptions = computed(() => {
  const options = []
  for (const offering of props.offerings || []) {
    if (!offering?.id || !offering.course_id) continue
    const course = (props.courses || []).find(item => String(item.id) === String(offering.course_id))
    const courseTitle = course?.title || offering.course_title || offering.title || `课程 ${offering.course_id}`
    const classLabel = [offering.class_name || offering.students_class_name, offering.code || offering.offering_code].filter(Boolean).join(' · ')
    const closed = offering.term_status === 'closed'
    const archived = offering.status && offering.status !== 'active'
    const disabled = Boolean(closed || archived || offering.read_only || offering.can_write === false)
    const scopeNote = closed ? '学期已关闭 · 只读' : archived ? '非活动教学班 · 只读' : disabled ? '只读 · 无创建权限' : '教学班'
    options.push({
      value: `offering:${offering.id}`,
      label: `${courseTitle} / ${classLabel || '教学班'}`,
      description: [
        disabled && scopeNote,
        `课程 ${course?.code || offering.course_code || offering.course_id}`,
        offering.term_name,
        !disabled && scopeNote,
        offering.teacher_name && `授课 ${offering.teacher_name}`,
        offering.student_count != null && `${offering.student_count} 人`,
      ].filter(Boolean).join(' · '),
      disabled,
    })
  }
  for (const course of props.courses || []) {
    if (!course?.id) continue
    options.push({
      value: `course:${course.id}`,
      label: course.title || `课程 ${course.id}`,
      description: [
        course.code ? `课程编号 ${course.code}` : `课程 ${course.id}`,
        course.can_write_template === false ? '共享课程模板 · 仅课程负责人可编辑' : '共享课程模板',
      ].join(' · '),
      disabled: course.can_write_template === false,
    })
  }
  return options
})
const selectedOption = computed(() => {
  const match = courseOptions.value.find(option => option.value === form.value.courseKey)
  if (!match || match.disabled) return null
  if (match.value.startsWith('offering:')) {
    const offeringId = Number(match.value.split(':')[1])
    const offering = props.offerings.find(item => Number(item.id) === offeringId)
    return { courseId: Number(offering?.course_id), offeringId }
  }
  return { courseId: Number(match.value.split(':')[1]), offeringId: null }
})
const timing = computed(() => analyzeExamTiming({
  timingMode: form.value.timing_mode,
  durationMinutes: form.value.duration_minutes,
  startAt: form.value.start_at,
  endAt: form.value.end_at,
}))

const fieldErrors = computed(() => {
  const errors = {}
  if (!form.value.title.trim()) errors.title = '请输入考试名称。'
  if (!selectedOption.value) errors.course = '请选择课程与教学班。'
  const duration = Number(form.value.duration_minutes)
  if (!Number.isFinite(duration) || duration <= 0 || !Number.isInteger(duration)) errors.duration = '最长答题时长必须为正整数分钟。'
  if (!timing.value.valid) errors.end = timing.value.error
  return errors
})
const canSave = computed(() => Object.keys(fieldErrors.value).length === 0)
const FIELD_ORDER = ['title', 'course', 'end', 'duration']
const firstVisibleError = computed(() => {
  for (const field of FIELD_ORDER) {
    const message = showError(field)
    if (message) return { field, message }
  }
  return null
})

function showError(field) {
  // 只在真正提交后展示字段错误：失焦即插入错误文本会挤动下方“课程与教学班”，吞掉首次点击。
  if (!fieldErrors.value[field]) return ''
  // 收卷/入场时间顺序错误只在教师实际改过日期后即时提示（不改动标题/课程区域的布局）；
  // 其余字段延迟到真正提交后再显示。
  if (field === 'end') return touched.start || touched.end || submitted.value ? fieldErrors.value[field] : ''
  return submitted.value ? fieldErrors.value[field] : ''
}

function focusAndScrollField(field, { focus = false } = {}) {
  const root = formEl.value
  if (!root) return
  const errorSelector = field === 'end' ? '[data-testid="exam-time-error"]' : `[data-field="${field}"] .ta-error`
  const fieldContainer = root.querySelector(`[data-field="${field}"]`)
  const errorNode = root.querySelector(errorSelector)
  const targetScroll = fieldContainer || errorNode
  targetScroll?.scrollIntoView?.({ block: 'center', behavior: 'instant' })
  if (!focus) return
  const focusSelectors = {
    title: '#exam-create-title',
    course: '[data-testid="exam-course"] button.ta-input',
    end: '#exam-create-end',
    duration: '#exam-create-duration',
  }
  root.querySelector(focusSelectors[field])?.focus?.({ preventScroll: true })
}

// 时间范围错误出现时立即滚入视口，避免在 1024x576 等紧凑视口中被折叠在弹窗底部。
watch(() => showError('end'), (next, prev) => {
  if (next && next !== prev) {
    nextTick(() => focusAndScrollField('end', { focus: false }))
  }
})

// Any change to timing inputs invalidates a previous "保留短窗口" acknowledgement.
watch(
  () => [form.value.timing_mode, form.value.duration_minutes, form.value.start_at, form.value.end_at],
  () => { form.value.acknowledgedShort = false },
)

const durationHelp = computed(() => {
  const duration = Number(form.value.duration_minutes) || 0
  if (form.value.timing_mode === 'per_student') {
    return `入场计时：学生在最晚入场时间前入场，均可获得完整 ${duration} 分钟，交卷时间不会被最晚入场时间提前。`
  }
  return `统一收卷：个人交卷时间 = min（入场时间 + ${duration} 分钟，统一收卷时间）；到统一收卷时间全部收卷。`
})
const exampleText = computed(() => {
  const duration = Number(form.value.duration_minutes) || 0
  const result = timing.value
  if (!result.valid) return ''
  if (form.value.timing_mode === 'per_student') {
    if (form.value.end_at) {
      const endMs = new Date(form.value.end_at).getTime()
      const lastEntry = new Date(endMs - 60_000)
      const expires = new Date(endMs - 60_000 + duration * 60_000)
      return `示例：${formatExamTime(lastEntry.toISOString())} 入场，仍可完整作答 ${duration} 分钟，至 ${formatExamTime(expires.toISOString())} 交卷。`
    }
    return `示例：只要在最晚入场时间前开始，进入后都获得完整的 ${duration} 分钟。`
  }
  if (result.windowMinutes != null) {
    const entryMs = new Date(form.value.start_at).getTime() + Math.min(5, Math.max(0, result.windowMinutes - 1)) * 60_000
    const remaining = Math.max(1, Math.min(duration, result.windowMinutes - Math.min(5, Math.max(0, result.windowMinutes - 1))))
    return `示例：${formatExamTime(new Date(entryMs).toISOString())} 入场，最多可用 ${remaining} 分钟，${formatExamTime(form.value.end_at)} 统一收卷。`
  }
  return `示例：09:45 入场、时长 ${duration} 分钟、统一收卷 10:00，则实际可用 15 分钟（晚入场会占用可用时长）。`
})
const exampleEntryLabel = computed(() => {
  const example = timing.value.example
  if (!example) return ''
  return formatExamTime(new Date(example.entryMs).toISOString())
})
const extendedEndLabel = computed(() => {
  if (!form.value.start_at || !Number(form.value.duration_minutes)) return ''
  const startMs = new Date(form.value.start_at).getTime()
  return formatExamTime(new Date(startMs + Number(form.value.duration_minutes) * 60_000).toISOString())
})

function applyKeepDuration() {
  form.value.duration_minutes = timing.value.windowMinutes
}
function applyExtendWindow() {
  const startMs = new Date(form.value.start_at).getTime()
  form.value.end_at = new Date(startMs + Number(form.value.duration_minutes) * 60_000).toISOString()
}
function keepShortWindow() {
  form.value.acknowledgedShort = true
}
function reopenShortWindow() {
  form.value.acknowledgedShort = false
}

function save() {
  if (props.saving) return
  submitted.value = true
  for (const key of Object.keys(touched)) touched[key] = true
  if (!canSave.value) {
    const firstInvalid = FIELD_ORDER.find(field => fieldErrors.value[field])
    if (firstInvalid) nextTick(() => focusAndScrollField(firstInvalid, { focus: true }))
    return
  }
  const selected = selectedOption.value
  emit('save', {
    ...(selected.offeringId ? { offering_id: selected.offeringId } : {}),
    title: form.value.title.trim(),
    course_id: selected.courseId,
    duration_minutes: Number(form.value.duration_minutes),
    start_at: form.value.start_at || null,
    end_at: form.value.end_at || null,
    exam_kind: form.value.exam_kind,
    timing_mode: form.value.timing_mode,
    shuffle_questions: Boolean(form.value.shuffle_questions),
    shuffle_options: Boolean(form.value.shuffle_options),
  })
}
function onDialogToggle(value) {
  if (!value && !props.saving) emit('close')
}
</script>

<template>
  <TeacherDialog
    :model-value="open"
    title="创建考试"
    size="form"
    :busy="saving"
    busy-message="正在创建考试草稿…"
    @update:model-value="onDialogToggle"
  >
    <form ref="formEl" id="exam-create-form" class="exam-a01 create-form" novalidate @submit.prevent="save">
      <p v-if="error" class="ta-alert is-danger create-server-error" role="alert">{{ error }}</p>
      <div class="exam-field" data-field="title">
        <label for="exam-create-title">考试名称<span class="exam-required" aria-hidden="true">*</span></label>
        <input
          id="exam-create-title"
          v-model="form.title"
          name="title"
          class="ta-input"
          type="text"
          placeholder="输入考试名称"
          autocomplete="off"
          data-autofocus
          :aria-invalid="showError('title') ? 'true' : undefined"
          :disabled="saving"
        />
        <p v-if="showError('title')" class="ta-error" role="alert">{{ showError('title') }}</p>
      </div>

      <div class="exam-field" data-field="course">
        <span id="exam-create-course-label" class="exam-field-label">课程与教学班<span class="exam-required" aria-hidden="true">*</span></span>
        <TeacherSelect
          :model-value="form.courseKey"
          :options="courseOptions"
          placeholder="选择课程与教学班"
          aria-label="课程与教学班"
          filterable
          :disabled="saving || !courseOptions.length"
          :invalid="Boolean(showError('course'))"
          data-testid="exam-course"
          @update:model-value="value => { form.courseKey = value; touched.course = true }"
        />
        <p v-if="!courseOptions.length" class="ta-help">暂无可用的课程或教学班。请先在课程管理中创建课程/开班，再回来创建考试。</p>
        <p v-else-if="showError('course')" class="ta-error" role="alert">{{ showError('course') }}</p>
        <p v-else class="ta-help">教学班选项会在学生端生成班级考试；共享课程模板仅内容负责人可创建。</p>
      </div>

      <div class="exam-grid-2">
        <div class="exam-field">
          <label for="exam-create-kind">考试类型</label>
          <select id="exam-create-kind" v-model="form.exam_kind" class="ta-select" data-testid="exam-kind" :disabled="saving">
            <option v-for="option in EXAM_KIND_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}（{{ option.description }}）</option>
          </select>
        </div>
        <div class="exam-field">
          <label for="exam-create-timing">时间模式</label>
          <select id="exam-create-timing" v-model="form.timing_mode" class="ta-select" data-testid="exam-timing" :disabled="saving">
            <option v-for="option in TIMING_MODE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}（{{ option.description }}）</option>
          </select>
        </div>
      </div>

      <div class="exam-grid-2">
        <div class="exam-field">
          <label for="exam-create-start">开始时间</label>
          <TeacherDateTimeField
            id="exam-create-start"
            data-testid="exam-create-start-field"
            :model-value="form.start_at"
            aria-label="开始时间"
            placeholder="例如 2026-12-18 09:00"
            :disabled="saving"
            @update:model-value="value => { form.start_at = value; touched.start = true }"
          />
        </div>
        <div class="exam-field" data-field="end">
          <label for="exam-create-end">{{ endFieldLabel(form.timing_mode) }}</label>
          <p v-if="showError('end')" id="exam-create-end-error" class="ta-error time-error-inline" role="alert" data-testid="exam-time-error">{{ showError('end') }}</p>
          <TeacherDateTimeField
            id="exam-create-end"
            data-testid="exam-create-end-field"
            :model-value="form.end_at"
            :aria-label="endFieldLabel(form.timing_mode)"
            :placeholder="form.timing_mode === 'per_student' ? '例如 2026-12-18 10:00' : '例如 2026-12-18 10:00'"
            :invalid="Boolean(showError('end'))"
            :disabled="saving"
            @update:model-value="value => { form.end_at = value; touched.end = true }"
          />
        </div>
      </div>

      <div class="exam-field" data-field="duration">
        <label for="exam-create-duration">最长答题时长<span class="exam-required" aria-hidden="true">*</span></label>
        <div class="duration-row">
          <input
            id="exam-create-duration"
            v-model.number="form.duration_minutes"
            name="duration-minutes"
            class="ta-input"
            type="number"
            min="1"
            step="1"
            :disabled="saving"
            :aria-invalid="showError('duration') ? 'true' : undefined"
          />
          <span class="duration-unit">分钟</span>
        </div>
        <p v-if="showError('duration')" class="ta-error" role="alert">{{ showError('duration') }}</p>
        <p class="ta-help">{{ durationHelp }}</p>
        <p v-if="exampleText" class="ta-help example-line">{{ exampleText }}</p>
      </div>

      <div v-if="timing.valid && timing.shortWindow && !form.acknowledgedShort" class="short-window" role="status" data-testid="short-window-warning">
        <strong>考试窗口只有 {{ timing.windowMinutes }} 分钟。</strong>
        <p>
          {{ exampleEntryLabel }} 入场的学生仅剩 {{ timing.example?.remainingMinutes }} 分钟；准时入场最多可用 {{ timing.availableMinutes }} 分钟（设定时长 {{ Number(form.duration_minutes) }} 分钟）。
        </p>
        <div class="short-window-actions">
          <button type="button" class="ta-link" data-testid="shorten-duration" @click="applyKeepDuration">改为 {{ timing.windowMinutes }} 分钟</button>
          <button type="button" class="ta-link" data-testid="extend-window" @click="applyExtendWindow">将收卷延至 {{ extendedEndLabel }}</button>
          <button type="button" class="ta-link short-keep" data-testid="keep-short" @click="keepShortWindow">保留短窗口</button>
        </div>
      </div>
      <div v-else-if="timing.valid && timing.shortWindow && form.acknowledgedShort" class="ta-alert is-warning short-kept" role="status" data-testid="short-window-kept">
        <span>已确认保留短窗口：最早入场的考生最多可用 {{ timing.availableMinutes }} 分钟，晚入场者可用时间更短。</span>
        <button type="button" class="ta-link" @click="reopenShortWindow">重新调整</button>
      </div>

      <fieldset class="order-group">
        <legend>考试秩序</legend>
        <label class="order-toggle"><input v-model="form.shuffle_questions" type="checkbox" data-testid="shuffle-questions" :disabled="saving" /><span>题目乱序</span></label>
        <label class="order-toggle"><input v-model="form.shuffle_options" type="checkbox" data-testid="shuffle-options" :disabled="saving" /><span>选项乱序</span></label>
      </fieldset>
      <p class="ta-help">乱序默认关闭，开启后在学生开考时固定顺序，刷新不变。新考试先保存为草稿，成绩、题目和答案默认不公开。</p>
    </form>

    <template #footer>
      <div class="exam-a01 overlay-actions">
        <button
          v-if="firstVisibleError"
          type="button"
          class="create-footer-error is-leading"
          data-testid="create-footer-error"
          @click="focusAndScrollField(firstVisibleError.field, { focus: true })"
        >
          <AppIcon name="warning" :size="14" />
          <span>{{ firstVisibleError.message }}</span>
        </button>
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="saving" @click="emit('close')">取消</button>
        <button type="button" class="ta-btn ta-btn-primary" data-action="save-exam" :disabled="!canSave || saving" :aria-busy="saving" @click="save">
          <AppIcon v-if="!saving" name="plus" :size="16" />
          {{ saving ? '正在创建…' : '创建草稿并编题' }}
        </button>
      </div>
    </template>
  </TeacherDialog>
</template>

<style scoped>
.create-form { display: grid; gap: 16px; }
.create-form .ta-help { margin-top: 5px; }
.create-server-error { margin: 0; }
.time-error-inline { padding: 5px 8px; border-left: 3px solid var(--ta-danger); background: var(--ta-danger-bg); font-weight: 500; }
.create-footer-error { display: inline-flex; align-items: center; gap: 6px; padding: 4px 8px; border: 0; border-radius: 3px; background: var(--ta-danger-bg); color: var(--ta-danger); font-size: 12px; font-weight: 500; text-align: left; }
.create-footer-error:hover { text-decoration: underline; }
@media (max-height: 680px) {
  .create-form { gap: 11px; }
}
.duration-row { display: flex; align-items: center; gap: 8px; }
.duration-row .ta-input { max-width: 150px; }
.duration-unit { color: var(--ta-muted); font-size: 13px; }
.example-line { color: #4f615a; }
.short-window { padding: 14px 16px; border-left: 3px solid #b67b25; background: var(--ta-warm); color: #694817; font-size: 13px; line-height: 1.65; }
.short-window strong { display: block; color: #7b4a12; font-weight: 600; }
.short-window p { margin: 4px 0 8px; }
.short-window-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 18px; }
.short-window-actions .ta-link { font-weight: 500; }
.short-kept { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; margin: 0; }
.order-group { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 22px; margin: 0; padding: 0; border: 0; }
.order-group legend { float: left; margin-right: 8px; padding: 0; color: var(--ta-ink); font-size: 13px; font-weight: 500; }
.order-toggle { display: inline-flex; align-items: center; gap: 7px; white-space: nowrap; font-size: 14px; cursor: pointer; }
.order-toggle input { width: 16px; height: 16px; accent-color: var(--ta-green); }
@media (max-width: 720px) {
  .create-form .exam-grid-2 { grid-template-columns: 1fr; }
  .duration-row .ta-input { max-width: none; flex: 1; }
}
</style>
