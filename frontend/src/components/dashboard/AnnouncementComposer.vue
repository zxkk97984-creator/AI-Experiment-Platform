<script setup>
// A06 发布公告：仅展示服务端授权可发布的课程/教学班范围。表单字段校验、
// 过期时间即时提示、发布中防重入、脏数据关闭守卫与失败保留草稿。
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { announcementsAPI } from '../../api/announcements.js'
import TeacherDialog from '../teacher/ui/TeacherDialog.vue'
import TeacherSelect from '../teacher/ui/TeacherSelect.vue'
import TeacherDateTimeField from '../teacher/ui/TeacherDateTimeField.vue'
import { errorCode, errorMessage, sameId } from './dashboardUi.js'

const props = defineProps({
  courses: { type: Array, default: () => [] },
  offerings: { type: Array, default: () => [] },
  defaultCourseId: { type: [Number, String], default: null },
  defaultOfferingId: { type: [Number, String], default: null },
})

const emit = defineEmits(['close', 'published'])

const priorityOptions = [
  { value: 'normal', label: '普通' },
  { value: 'important', label: '重要' },
  { value: 'urgent', label: '紧急' },
]

const form = reactive({
  scope: null,
  course_id: null,
  offering_id: null,
  title: '',
  content: '',
  priority: 'normal',
  expires_at: null,
})

const submitting = ref(false)
const formError = ref('')
const expiresError = ref('')
const dateParseError = ref('')
const confirmDiscard = ref(false)
const titleInput = ref(null)
const discardCancel = ref(null)
let initialSnapshot = ''

function snapshot() {
  return JSON.stringify([
    form.scope, form.course_id, form.offering_id, form.title, form.content,
    form.priority, form.expires_at,
  ])
}

function pickTarget(items, preferredId) {
  if (preferredId != null) {
    const preferred = items.find((item) => sameId(item.id, preferredId))
    if (preferred) return preferred.id
  }
  return items[0]?.id ?? null
}

const scopeOptions = computed(() => {
  const options = []
  if (props.courses.length) {
    options.push({ value: 'course', label: '课程范围', description: '本课程学生可见，不限于某个教学班' })
  }
  if (props.offerings.length) {
    options.push({ value: 'offering', label: '教学班范围', description: '仅所选教学班学生可见' })
  }
  return options
})

const courseOptions = computed(() => props.courses.map((course) => {
  const code = course.code ? ` · 课程 ${course.code}` : ''
  const description = [
    course.term_name || '',
    course.teacher_name ? `负责人 ${course.teacher_name}` : '',
    '课程范围：本课程学生可见',
  ].filter(Boolean).join(' · ')
  return { value: course.id, label: `${course.title || '未命名课程'}${code}`, description }
}))

const offeringOptions = computed(() => props.offerings.map((offering) => {
  const title = offering.course_title || offering.title || '未命名课程'
  const className = offering.class_name || offering.name || '教学班'
  const code = offering.code || offering.offering_code
  const description = [
    offering.term_name || '',
    offering.course_code ? `课程编号 ${offering.course_code}` : '',
    offering.course_owner_name ? `负责人 ${offering.course_owner_name}` : '',
    offering.teacher_name ? `授课教师 ${offering.teacher_name}` : '',
    code ? `教学班编号 ${code}` : '',
    offering.class_code && offering.class_code !== code ? `行政班编号 ${offering.class_code}` : '',
    offering.student_count != null ? `${offering.student_count} 人` : '',
    '教学班范围：仅本班学生可见',
  ].filter(Boolean).join(' · ')
  return { value: offering.id, label: `${title} · ${className}`, description }
}))

const targetOptions = computed(() => (form.scope === 'offering' ? offeringOptions.value : courseOptions.value))
const targetValue = computed(() => (form.scope === 'offering' ? form.offering_id : form.course_id))
const targetLabel = computed(() => (form.scope === 'offering' ? '发布到教学班' : '发布到课程'))

const scopeSummary = computed(() => {
  if (form.scope === 'offering') {
    const offering = props.offerings.find((item) => sameId(item.id, form.offering_id))
    const title = offering ? [offering.course_title || offering.title, offering.class_name || offering.name, offering.code || offering.offering_code].filter(Boolean).join(' · ') : ''
    return `教学班范围：仅所选教学班（${title || '未选择'}）的学生可见。请核对同名课程与教学班。`
  }
  if (form.scope === 'course') {
    const course = props.courses.find((item) => sameId(item.id, form.course_id))
    return `课程范围：本课程（${course?.title || '未选择'}）的学生可见，不限于某个教学班。请核对同名课程。`
  }
  return ''
})

const dialogTitle = computed(() => (form.scope === 'offering' ? '发布教学班公告' : '发布课程公告'))

function initialize() {
  const scope = props.courses.length ? 'course' : props.offerings.length ? 'offering' : null
  form.scope = scope
  form.course_id = pickTarget(props.courses, props.defaultCourseId)
  form.offering_id = pickTarget(props.offerings, props.defaultOfferingId)
  initialSnapshot = snapshot()
}
initialize()

const dirty = computed(() => snapshot() !== initialSnapshot)

const validTarget = computed(() => {
  if (form.scope === 'course') return props.courses.some((course) => sameId(course.id, form.course_id))
  if (form.scope === 'offering') return props.offerings.some((offering) => sameId(offering.id, form.offering_id))
  return false
})

const canSubmit = computed(() => (
  !submitting.value
  && validTarget.value
  && form.title.trim().length > 0
  && form.content.trim().length > 0
  && !expiresError.value
  && !dateParseError.value
))

// Props are normally ready before the dialog opens; keep a non-destructive
// default sync for the rare case where the parent resolves targets later.
watch(() => [props.courses.length, props.offerings.length], () => {
  if (!dirty.value && !submitting.value && !validTarget.value && (props.courses.length || props.offerings.length)) {
    const previous = { title: form.title, content: form.content, priority: form.priority, expires_at: form.expires_at }
    initialize()
    Object.assign(form, previous)
    initialSnapshot = snapshot()
  }
})

watch(() => form.expires_at, (value) => {
  if (formError.value) formError.value = ''
  if (!value) {
    expiresError.value = ''
    return
  }
  const time = new Date(value).getTime()
  if (!Number.isFinite(time)) {
    expiresError.value = '过期时间无效，请重新选择或清空。'
  } else if (time <= Date.now()) {
    expiresError.value = '过期时间已过，请选择未来时间或清空。'
  } else {
    expiresError.value = ''
  }
})

function setScope(value) {
  if (submitting.value) return
  if (!scopeOptions.value.some((option) => option.value === value)) return
  form.scope = value
  formError.value = ''
}

function setTarget(value) {
  if (submitting.value) return
  if (form.scope === 'offering') form.offering_id = value
  else form.course_id = value
  formError.value = ''
}

function onDateParseError(message) {
  dateParseError.value = typeof message === 'string' ? message : ''
}

function focusExpires() {
  nextTick(() => document.getElementById('announcement-expires-at')?.focus())
}

function validate() {
  formError.value = ''
  if (!form.scope || !validTarget.value) {
    formError.value = '当前没有可发布公告的课程或教学班，请确认发布权限。'
    return false
  }
  if (!form.title.trim() || !form.content.trim()) {
    formError.value = '请填写公告标题和正文。'
    return false
  }
  if (dateParseError.value) {
    focusExpires()
    return false
  }
  if (form.expires_at) {
    const time = new Date(form.expires_at).getTime()
    if (!Number.isFinite(time) || time <= Date.now()) {
      expiresError.value = '过期时间已过，请选择未来时间或清空。'
      focusExpires()
      return false
    }
  }
  if (expiresError.value) {
    focusExpires()
    return false
  }
  return true
}

function resetForm() {
  form.title = ''
  form.content = ''
  form.priority = 'normal'
  form.expires_at = null
  form.course_id = pickTarget(props.courses, props.defaultCourseId)
  form.offering_id = pickTarget(props.offerings, props.defaultOfferingId)
  form.scope = props.courses.length ? 'course' : props.offerings.length ? 'offering' : null
  formError.value = ''
  expiresError.value = ''
  dateParseError.value = ''
  confirmDiscard.value = false
  initialSnapshot = snapshot()
}

async function submit() {
  if (submitting.value) return
  if (!validate()) return
  submitting.value = true
  formError.value = ''
  try {
    const payload = {
      title: form.title.trim(),
      content: form.content.trim(),
      priority: form.priority,
      scope: form.scope,
    }
    if (form.scope === 'course') payload.course_id = form.course_id
    else payload.offering_id = form.offering_id
    if (form.expires_at) payload.expires_at = form.expires_at
    const { data } = await announcementsAPI.create(payload)
    resetForm()
    emit('published', data)
  } catch (error) {
    const message = errorMessage(error, '发布失败，请稍后重试')
    if (errorCode(error) === 'INVALID_EXPIRES_AT' || /过期时间/.test(message)) {
      expiresError.value = message || '过期时间必须晚于当前时间'
      formError.value = ''
      focusExpires()
    } else {
      formError.value = message
    }
  } finally {
    submitting.value = false
  }
}

function requestClose() {
  if (submitting.value) return
  if (dirty.value) {
    confirmDiscard.value = true
    nextTick(() => discardCancel.value?.focus())
    return
  }
  emit('close')
}

// TeacherDialog emits `close` for its X, Esc and backdrop paths alike.
function onDialogClose() {
  if (submitting.value) return
  if (confirmDiscard.value) {
    cancelDiscard()
    return
  }
  requestClose()
}

function cancelDiscard() {
  confirmDiscard.value = false
  nextTick(() => titleInput.value?.focus())
}

function discardAndClose() {
  if (submitting.value) return
  confirmDiscard.value = false
  emit('close')
}
</script>

<template>
  <TeacherDialog
    :model-value="true"
    :title="dialogTitle"
    size="form"
    :busy="submitting"
    :close-on-backdrop="!submitting"
    @close="onDialogClose"
  >
    <div v-if="confirmDiscard" class="discard-panel" role="alert">
      <p class="discard-title">公告尚未发布，确定放弃已填写的内容？</p>
      <p class="ta-help">已填写的标题、正文与时间会丢失；选择“继续编辑”可返回表单。</p>
    </div>
    <form v-else class="composer-form announcement-form" novalidate @submit.prevent="submit">
      <div class="ta-field">
        <span class="ta-label">发布范围</span>
        <TeacherSelect
          :model-value="form.scope"
          :options="scopeOptions"
          :disabled="submitting || scopeOptions.length < 2"
          aria-label="发布范围"
          placeholder="暂无可发布范围"
          @update:model-value="setScope"
        />
        <p v-if="!scopeOptions.length" class="ta-error" role="alert">当前账号没有可发布公告的课程或教学班。</p>
      </div>

      <div class="ta-field">
        <span class="ta-label">{{ targetLabel }}</span>
        <TeacherSelect
          :model-value="targetValue"
          :options="targetOptions"
          :disabled="submitting || !targetOptions.length"
          :aria-label="targetLabel"
          placeholder="请选择发布对象"
          @update:model-value="setTarget"
        />
        <p class="ta-help">{{ scopeSummary || '只可发布到当前账号有权限的课程或教学班。' }}</p>
      </div>

      <div class="ta-field">
        <label for="announcement-title">标题</label>
        <input
          id="announcement-title"
          ref="titleInput"
          v-model="form.title"
          class="ta-input"
          type="text"
          maxlength="120"
          autocomplete="off"
          placeholder="请输入公告标题"
          data-autofocus
          :disabled="submitting"
        />
      </div>

      <div class="ta-field">
        <label for="announcement-content">正文</label>
        <textarea
          id="announcement-content"
          v-model="form.content"
          class="ta-textarea"
          rows="4"
          maxlength="2000"
          placeholder="请输入公告正文，说明对象、时间与需要完成的事项"
          :disabled="submitting"
        ></textarea>
      </div>

      <div class="ta-field">
        <span class="ta-label">优先级</span>
        <TeacherSelect
          v-model="form.priority"
          :options="priorityOptions"
          :disabled="submitting"
          aria-label="优先级"
        />
      </div>

      <div class="ta-field">
        <label for="announcement-expires-at">过期时间（选填）</label>
        <TeacherDateTimeField
          id="announcement-expires-at"
          v-model="form.expires_at"
          :disabled="submitting"
          :clearable="true"
          :optional="true"
          :invalid="Boolean(expiresError)"
          aria-label="过期时间（选填）"
          @error="onDateParseError"
        />
        <p v-if="expiresError" class="ta-error field-error" role="alert">{{ expiresError }}</p>
      </div>

      <p v-if="formError" class="ta-alert is-danger composer-error" role="alert">{{ formError }}</p>
    </form>

    <template #footer>
      <template v-if="confirmDiscard">
        <button ref="discardCancel" type="button" class="ta-btn ta-btn-ghost" :disabled="submitting" @click="cancelDiscard">继续编辑</button>
        <button type="button" class="ta-btn ta-btn-primary" :disabled="submitting" @click="discardAndClose">放弃并关闭</button>
      </template>
      <template v-else>
        <button type="button" class="ta-btn ta-btn-ghost composer-cancel" :disabled="submitting" @click="requestClose">取消</button>
        <button type="button" class="ta-btn ta-btn-primary composer-submit" :disabled="!canSubmit" @click="submit">
          {{ submitting ? '发布中…' : '发布公告' }}
        </button>
      </template>
    </template>
  </TeacherDialog>
</template>

<style scoped>
.composer-form { display: grid; gap: 16px; }
.ta-field { display: grid; gap: 6px; min-width: 0; }
.ta-label, .ta-field > label { color: var(--ta-ink, #222a29); font-size: 13px; font-weight: 500; }
.ta-textarea { min-height: 106px; }
.field-error { margin-top: 1px; }
.composer-error { margin: 0; }
.discard-panel { display: grid; gap: 10px; }
.discard-title { margin: 0; color: var(--ta-ink, #222a29); font-size: 15px; font-weight: 500; line-height: 1.7; }
.composer-form .ta-input[disabled], .composer-form .ta-textarea[disabled] { background: #f6f7f4; color: var(--ta-muted, #66706c); }
.composer-form .ta-help { line-height: 1.65; }
</style>
