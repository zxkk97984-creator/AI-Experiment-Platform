<script setup>
// C02 布置新作业：教学班与共享课程模板分开选择；保留原有全部创建字段
// （标题、描述、课程选择/手输课程 ID、截止、环境、导入规则与白名单、教学班归属）。
import { computed, nextTick, ref, watch } from 'vue'
import TeacherDialog from '../teacher/ui/TeacherDialog.vue'
import TeacherSelect from '../teacher/ui/TeacherSelect.vue'
import TeacherDateTimeField from '../teacher/ui/TeacherDateTimeField.vue'
import EnvironmentProfilePicker from '../common/EnvironmentProfilePicker.vue'
import { assignmentsAPI } from '../../api/assignments.js'
import { coursesAPI } from '../../api/courses.js'
import { offeringsAPI } from '../../api/offerings.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { offeringClassLabel } from '../../utils/offeringLabel.js'
import { useAppStore } from '../../stores/app.js'
import { DEFAULT_TEACHING_TIMEZONE } from '../../utils/teacherTime.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  initialOfferingId: { type: [String, Number], default: null },
})
const emit = defineEmits(['update:modelValue', 'created', 'close'])
const app = useAppStore()

const form = ref({ title: '', description: '', course_id: '', due_at: null, environment_version_id: null })
const courses = ref([])
const coursesFailed = ref(false)
const offerings = ref([])
const offeringId = ref('')
const scopeKind = ref('template') // template | offering
const manualOpen = ref(false)
const manualCourseId = ref('')
const manualCourseError = ref('')
const envOptions = ref([])
const importPolicy = ref('unrestricted')
const allowedImports = ref([])
const errors = ref({})
const saving = ref(false)
const titleInput = ref(null)
const courseSelectWrap = ref(null)
const offeringSelectWrap = ref(null)

function isWritableOffering(o) {
  if (!o || o.status !== 'active') return false
  if (o.read_only || o.readonly || o.is_readonly || o.can_write === false) return false
  const termStatus = String(o.term_status || '').toLowerCase()
  if (['closed', 'archived', 'ended'].includes(termStatus)) return false
  return true
}

const selectedCourse = computed(() => courses.value.find((c) => String(c.id) === String(form.value.course_id)) || null)
const selectedOffering = computed(() => offerings.value.find((o) => String(o.id) === String(offeringId.value)) || null)
const courseOfferings = computed(() => offerings.value.filter((o) => String(o.course_id) === String(form.value.course_id) && isWritableOffering(o)))
const selectedEnv = computed(() => envOptions.value.find((o) => Number(o.environment_version_id) === Number(form.value.environment_version_id)) || null)
const envImportCandidates = computed(() => {
  const seen = new Set()
  const names = []
  for (const pkg of selectedEnv.value?.packages || []) {
    for (const name of pkg.import_names || []) {
      if (!seen.has(name)) { seen.add(name); names.push(name) }
    }
  }
  return names
})
const importMismatchWarning = computed(() => {
  if (importPolicy.value !== 'restricted' || !allowedImports.value.length || !selectedEnv.value) return ''
  const installed = new Set(envImportCandidates.value)
  const missing = allowedImports.value.filter((name) => !installed.has(name))
  return missing.length ? `注意：${missing.join('、')} 未在当前环境安装，学生运行时会提示环境配置问题` : ''
})
const canCreate = computed(() => envOptions.value.length > 0)

function termStatusTag(status) {
  if (status === 'closed') return '已结课'
  if (status === 'planned') return '下学期/待开课'
  return ''
}

function offeringsForCourse(course) {
  const fromFeed = offerings.value.filter((o) => String(o.course_id) === String(course.id))
  if (fromFeed.length) return fromFeed
  return Array.isArray(course.course_offerings) ? course.course_offerings : []
}

function courseMetaParts(course) {
  const courseOffs = offeringsForCourse(course)
  const termName = course.term_name || courseOffs.find((o) => o.term_name)?.term_name || ''
  const termStatus = course.term_status || courseOffs.find((o) => o.term_status)?.term_status || ''
  const statusTag = termStatusTag(termStatus)
  const code = course.code || courseOffs.find((o) => o.course_code)?.course_code || ''
  const offeringCodes = courseOffs.map((o) => o.code || o.offering_code).filter(Boolean)
  let offeringSummary = ''
  if (courseOffs.length === 1) {
    const only = courseOffs[0]
    const cls = offeringClassLabel(only)
    offeringSummary = [only.code || only.offering_code, cls].filter(Boolean).join(' · ')
  } else if (courseOffs.length > 1) {
    offeringSummary = offeringCodes.length
      ? `${courseOffs.length} 个教学班（${offeringCodes.join('、')}）`
      : `${courseOffs.length} 个教学班`
  }
  let headcount = null
  if (courseOffs.some((o) => o.student_count != null && Number.isFinite(Number(o.student_count)))) {
    headcount = courseOffs.reduce((sum, o) => sum + (Number.isFinite(Number(o.student_count)) ? Number(o.student_count) : 0), 0)
  } else if (course.student_count != null && Number.isFinite(Number(course.student_count))) {
    headcount = Number(course.student_count)
  }
  return {
    termName,
    statusTag,
    code,
    offeringSummary,
    headcount,
    teacherName: course.teacher_name || courseOffs.find((o) => o.teacher_name)?.teacher_name || '',
  }
}

function formatCourseOption(course) {
  const meta = courseMetaParts(course)
  const label = [
    course.title || `课程 ${course.id}`,
    meta.termName ? `${meta.termName}${meta.statusTag ? `（${meta.statusTag}）` : ''}` : (meta.statusTag || ''),
  ].filter(Boolean).join(' · ')
  const description = [
    meta.code ? `课程 ${meta.code}` : `课程 ID ${course.id}`,
    meta.offeringSummary,
    meta.headcount != null ? `${meta.headcount} 人` : '',
    meta.teacherName ? `授课 ${meta.teacherName}` : '',
    `ID ${course.id}`,
  ].filter(Boolean).join(' · ')
  return { value: String(course.id), label, description }
}

const courseOptionList = computed(() => {
  const list = courses.value.map(formatCourseOption)
  if (form.value.course_id && !list.some((c) => c.value === String(form.value.course_id))) {
    list.push({
      value: String(form.value.course_id),
      label: `课程 ID：${form.value.course_id}（手动填写）`,
      description: `手动输入的课程编号 · ID ${form.value.course_id}`,
    })
  }
  return list
})

const selectedCourseSummary = computed(() => {
  if (!form.value.course_id) return ''
  if (!selectedCourse.value) return `已选课程 ID：${form.value.course_id}（手动填写）`
  const meta = courseMetaParts(selectedCourse.value)
  return [
    selectedCourse.value.title,
    meta.code ? `课程 ${meta.code}` : '',
    meta.termName ? `${meta.termName}${meta.statusTag ? `（${meta.statusTag}）` : ''}` : '',
    meta.offeringSummary,
    meta.headcount != null ? `${meta.headcount} 人` : '',
    `课程 ID：${selectedCourse.value.id}`,
  ].filter(Boolean).join(' · ')
})

const offeringOptionList = computed(() => courseOfferings.value.map((o) => {
  const cls = offeringClassLabel(o) || o.class_name || o.name || '教学班'
  const label = [cls, o.code || o.offering_code].filter(Boolean).join(' · ')
  const description = [
    o.term_name,
    o.student_count != null && Number.isFinite(Number(o.student_count)) ? `${Number(o.student_count)} 人` : '',
    o.teacher_name ? `授课 ${o.teacher_name}` : '',
  ].filter(Boolean).join(' · ')
  return { value: String(o.id), label, description }
}))
const inheritanceHint = computed(() => {
  if (scopeKind.value === 'offering') {
    if (!selectedOffering.value) return '请选择本班的教学班；题目、时间和成绩将在本班独立设置。'
    const headcount = selectedOffering.value.student_count != null && Number.isFinite(Number(selectedOffering.value.student_count))
      ? ` · ${Number(selectedOffering.value.student_count)} 人`
      : ''
    return `已选教学班「${selectedOffering.value.term_name || '当前学期'} · ${offeringClassLabel(selectedOffering.value) || selectedOffering.value.class_name || selectedOffering.value.code || '教学班'}${selectedOffering.value.code ? ` · ${selectedOffering.value.code}` : ''}${headcount}」：本班独立设置题目、时间和成绩；运行环境默认沿用该班基础环境，可在下方调整。`
  }
  return '共享课程模板不绑定教学班，不会直接面向学生发布；后续为教学班安排任务时再确认范围与截止。运行环境默认使用基础环境，可在此调整。'
})

async function loadCourses() {
  try {
    courses.value = await fetchAllPages((params) => coursesAPI.list(params))
    coursesFailed.value = false
  } catch {
    courses.value = []
    coursesFailed.value = true
    // 课程列表失败不阻塞手输课程 ID 创建
  }
}
async function loadOfferings() {
  try {
    offerings.value = (await offeringsAPI.options())?.data?.items || []
  } catch {
    offerings.value = []
  }
  if (props.initialOfferingId) {
    const preset = offerings.value.find((o) => String(o.id) === String(props.initialOfferingId) && isWritableOffering(o))
    if (preset) {
      form.value.course_id = String(preset.course_id)
      offeringId.value = String(preset.id)
      scopeKind.value = 'offering'
    }
  }
}

function resetForm() {
  form.value = { title: '', description: '', course_id: '', due_at: null, environment_version_id: null }
  offeringId.value = ''
  scopeKind.value = 'template'
  manualOpen.value = false
  manualCourseId.value = ''
  manualCourseError.value = ''
  importPolicy.value = 'unrestricted'
  allowedImports.value = []
  errors.value = {}
  saving.value = false
}

function onEnvLoaded(options) {
  envOptions.value = Array.isArray(options) ? options : []
  if (envOptions.value.length && !form.value.environment_version_id) {
    form.value.environment_version_id = envOptions.value[0].environment_version_id
  }
  if (envOptions.value.length && form.value.environment_version_id
    && !envOptions.value.some((o) => Number(o.environment_version_id) === Number(form.value.environment_version_id))) {
    form.value.environment_version_id = envOptions.value[0].environment_version_id
  }
}

function setFieldError(key, message) {
  if (message) {
    if (errors.value[key] === message) return
    errors.value = { ...errors.value, [key]: message }
  } else if (errors.value[key]) {
    const next = { ...errors.value }
    delete next[key]
    errors.value = next
  }
}

function validateField(key, { onlyClearIfUnset = false } = {}) {
  if (key === 'title') {
    const valid = Boolean(form.value.title.trim())
    if (valid) setFieldError('title', '')
    else if (!onlyClearIfUnset || errors.value.title) setFieldError('title', '请输入作业名称')
    return valid
  }
  if (key === 'course') {
    const valid = Boolean(form.value.course_id) && /^\d+$/.test(String(form.value.course_id))
    if (valid) setFieldError('course', '')
    else if (!onlyClearIfUnset || errors.value.course) setFieldError('course', '请选择课程，或手动输入课程 ID')
    return valid
  }
  if (key === 'offering') {
    const valid = scopeKind.value !== 'offering' || Boolean(offeringId.value)
    if (valid) setFieldError('offering', '')
    else if (!onlyClearIfUnset || errors.value.offering) setFieldError('offering', '请选择教学班，或切换为共享课程模板')
    return valid
  }
  if (key === 'environment') {
    const valid = Boolean(form.value.environment_version_id)
    if (valid) setFieldError('environment', '')
    return valid
  }
  return true
}

function onTitleInput() {
  if (errors.value.title) validateField('title')
}
function onTitleBlur() {
  if (errors.value.title) validateField('title')
}
function onCourseChange(value) {
  form.value.course_id = value == null ? '' : String(value)
  validateField('course', { onlyClearIfUnset: true })
}
function onCourseBlur() {
  if (errors.value.course) validateField('course')
}
function onOfferingChange(value) {
  offeringId.value = value == null ? '' : String(value)
  validateField('offering', { onlyClearIfUnset: true })
}
function onOfferingBlur() {
  if (errors.value.offering) validateField('offering')
}

watch(() => form.value.course_id, (nextCourseId) => {
  const currentOff = offerings.value.find((o) => String(o.id) === String(offeringId.value))
  if (!currentOff || String(currentOff.course_id) !== String(nextCourseId)) {
    offeringId.value = ''
  }
  setFieldError('offering', '')
  validateField('course', { onlyClearIfUnset: true })
})
watch(() => form.value.title, () => {
  validateField('title', { onlyClearIfUnset: true })
})
watch(() => offeringId.value, () => {
  if (scopeKind.value === 'offering') validateField('offering', { onlyClearIfUnset: true })
})
watch(() => form.value.environment_version_id, () => {
  validateField('environment', { onlyClearIfUnset: true })
})

function chooseScope(kind) {
  if (kind === 'offering' && !courseOfferings.value.length) return
  scopeKind.value = kind
  if (kind === 'template') {
    offeringId.value = ''
    setFieldError('offering', '')
  }
}

function toggleManual() {
  manualOpen.value = !manualOpen.value
  manualCourseError.value = ''
  if (manualOpen.value) manualCourseId.value = form.value.course_id ? String(form.value.course_id) : ''
}

function applyManualCourse() {
  const id = manualCourseId.value.trim()
  if (!/^\d+$/.test(id) || Number(id) <= 0) {
    manualCourseError.value = '请输入有效的数字课程 ID'
    return
  }
  form.value.course_id = id
  manualCourseError.value = ''
  manualOpen.value = false
  validateField('course')
}

function toggleAllowedImport(name) {
  const index = allowedImports.value.indexOf(name)
  if (index >= 0) allowedImports.value.splice(index, 1)
  else allowedImports.value.push(name)
}

function clearError(key) {
  setFieldError(key, '')
}

function focusFirstError() {
  nextTick(() => {
    if (errors.value.title) titleInput.value?.focus?.()
    else if (errors.value.course) courseSelectWrap.value?.querySelector?.('button, select')?.focus?.()
    else if (errors.value.offering) offeringSelectWrap.value?.querySelector?.('button, select')?.focus?.()
  })
}

function close() {
  if (saving.value) return
  emit('update:modelValue', false)
  emit('close')
}

async function submit() {
  if (saving.value) return
  errors.value = {}
  if (!form.value.title.trim()) errors.value.title = '请输入作业名称'
  if (!form.value.course_id || !/^\d+$/.test(String(form.value.course_id))) errors.value.course = '请选择课程，或手动输入课程 ID'
  if (scopeKind.value === 'offering' && !offeringId.value) errors.value.offering = '请选择教学班，或切换为共享课程模板'
  else if (scopeKind.value === 'offering' && !isWritableOffering(selectedOffering.value)) {
    errors.value.offering = '所选教学班处于只读或已关闭学期，不能布置作业'
  }
  if (!canCreate.value) app.showToast('暂无可用环境，请联系管理员', 'error')
  if (Object.keys(errors.value).length) {
    app.showToast(Object.values(errors.value)[0], 'error')
    focusFirstError()
    return
  }
  if (!canCreate.value) return
  saving.value = true
  try {
    const payload = {
      title: form.value.title.trim(),
      description: form.value.description || '',
      due_at: form.value.due_at || null,
      course_id: Number(form.value.course_id),
      environment_version_id: form.value.environment_version_id,
      import_policy_mode: importPolicy.value,
      allowed_imports: importPolicy.value === 'restricted' ? [...allowedImports.value] : [],
      ...(scopeKind.value === 'offering' && offeringId.value ? { offering_id: Number(offeringId.value) } : {}),
    }
    const res = await assignmentsAPI.create(payload)
    const created = res?.data || {}
    app.showToast('创建成功', 'success')
    emit('created', created)
    emit('update:modelValue', false)
  } catch (e) {
    const message = e?.response?.data?.detail?.message || '创建失败'
    app.showToast(message, 'error')
  } finally {
    saving.value = false
  }
}

watch(() => props.modelValue, (open) => {
  if (!open) return
  resetForm()
  loadCourses()
  loadOfferings()
}, { immediate: true })

defineExpose({ submit, onEnvLoaded, applyManualCourse })
</script>

<template>
  <TeacherDialog
    :model-value="modelValue"
    title="布置作业"
    size="form"
    :busy="saving"
    :close-on-backdrop="false"
    @update:model-value="emit('update:modelValue', $event)"
    @close="emit('close')"
  >
    <form class="create-modal" data-testid="create-assignment-dialog" novalidate @submit.prevent="submit">
      <div class="ta-field create-field">
        <label for="create-title">作业名称 <span class="req">*</span></label>
        <input
          id="create-title"
          ref="titleInput"
          v-model="form.title"
          class="ta-input"
          :aria-invalid="Boolean(errors.title) || undefined"
          placeholder="输入作业名称"
          data-autofocus
          maxlength="120"
          @input="onTitleInput"
          @blur="onTitleBlur"
        />
        <p v-if="errors.title" class="ta-error" role="alert">{{ errors.title }}</p>
      </div>

      <div class="ta-field create-field">
        <span id="create-course-label" class="ta-label">课程 <span class="req">*</span></span>
        <div ref="courseSelectWrap" data-testid="create-course-wrap" @focusout="onCourseBlur">
          <TeacherSelect
            :model-value="form.course_id"
            :options="courseOptionList"
            placeholder="请选择课程（支持按课程名、学期、编码、教学班搜索）"
            aria-label="选择课程"
            filterable
            :disabled="saving || !courseOptionList.length"
            :invalid="Boolean(errors.course)"
            data-testid="create-course"
            @update:model-value="onCourseChange"
          />
        </div>
        <p v-if="errors.course" class="ta-error" role="alert" data-testid="create-course-error">{{ errors.course }}</p>
        <p v-if="coursesFailed || courses.length === 0" class="ta-help">课程列表暂不可用，可手动输入课程 ID 继续创建。</p>
        <button type="button" class="ta-link create-manual-toggle" :aria-expanded="manualOpen" @click="toggleManual">
          {{ manualOpen ? '收起手动输入' : '找不到课程？手动输入课程 ID' }}
        </button>
        <div v-if="manualOpen" class="create-manual-row">
          <input
            v-model="manualCourseId"
            class="ta-input course-id-input"
            type="text"
            inputmode="numeric"
            placeholder="输入课程 ID"
            aria-label="手动输入课程 ID"
            @input="manualCourseError = ''"
            @keydown.enter.prevent="applyManualCourse"
          />
          <button type="button" class="ta-btn ta-btn-sm manual-confirm" @click="applyManualCourse">使用此 ID</button>
        </div>
        <p v-if="manualCourseError" class="ta-error" role="alert">{{ manualCourseError }}</p>
        <p v-else-if="selectedCourseSummary" class="ta-help" data-testid="selected-course-summary">{{ selectedCourseSummary }}</p>
      </div>

      <fieldset class="ta-field create-field create-scope">
        <legend>任务归属 <span class="req">*</span></legend>
        <div class="create-scope-switch" role="radiogroup" aria-label="任务归属方式">
          <button
            type="button"
            role="radio"
            class="create-scope-option"
            :class="{ 'is-active': scopeKind === 'offering' }"
            :aria-checked="scopeKind === 'offering'"
            :disabled="!courseOfferings.length"
            @click="chooseScope('offering')"
          >教学班</button>
          <button
            type="button"
            role="radio"
            class="create-scope-option"
            :class="{ 'is-active': scopeKind === 'template' }"
            :aria-checked="scopeKind === 'template'"
            @click="chooseScope('template')"
          >课程共享模板</button>
        </div>
        <template v-if="scopeKind === 'offering'">
          <div ref="offeringSelectWrap" @focusout="onOfferingBlur">
            <TeacherSelect
              :model-value="offeringId"
              :options="offeringOptionList"
              placeholder="请选择教学班（支持按班级名、编号、学期搜索）"
              aria-label="选择教学班"
              filterable
              :disabled="saving || !offeringOptionList.length"
              :invalid="Boolean(errors.offering)"
              data-testid="assignment-offering"
              @update:model-value="onOfferingChange"
            />
          </div>
          <p v-if="errors.offering" class="ta-error" role="alert">{{ errors.offering }}</p>
        </template>
        <p v-else-if="form.course_id && !courseOfferings.length" class="ta-help">所选课程暂无可用的教学班，可保存为共享模板，或先到教学班管理创建教学班。</p>
        <p class="ta-help">{{ inheritanceHint }}</p>
      </fieldset>

      <div class="create-grid-2">
        <div class="ta-field create-field">
          <label for="create-assignment-due">截止时间</label>
          <TeacherDateTimeField
            id="create-assignment-due"
            v-model="form.due_at"
            placeholder="例如 2026-12-18 23:59（留空为长期开放）"
            clearable
            aria-label="截止时间"
            @update:model-value="clearError('due')"
          />
          <p class="ta-help">留空为长期开放；按教学时区 {{ DEFAULT_TEACHING_TIMEZONE }} 生效，可创建后在编辑页调整。</p>
        </div>
        <div class="ta-field create-field create-env-field">
          <EnvironmentProfilePicker
            v-model="form.environment_version_id"
            label="运行环境"
            show-memory
            @loaded="onEnvLoaded"
          />
          <p v-if="!canCreate && envOptions.length === 0" class="ta-help env-warn">暂无可用环境，请联系管理员配置后创建作业。</p>
          <p v-if="errors.environment" class="ta-error" role="alert">{{ errors.environment }}</p>
          <p v-if="selectedEnv && form.environment_version_id" class="ta-help">
            环境最低内存 {{ selectedEnv.minimum_memory_mb }} MB——题目的内存上限不得低于该值。
          </p>
          <p v-if="selectedEnv && envImportCandidates.length" class="ta-help">
            当前环境包含：{{ envImportCandidates.join('、') }}
          </p>
        </div>
      </div>

      <div class="ta-field create-field">
        <label for="create-description">作业说明（选填）</label>
        <textarea
          id="create-description"
          v-model="form.description"
          class="ta-textarea create-description"
          rows="3"
          placeholder="作业描述（可选）"
        ></textarea>
      </div>

      <details class="create-advanced">
        <summary>导入规则 <span class="ta-help">使用当前运行环境的默认设置，可按教学需要展开调整</span></summary>
        <div class="ta-field create-field">
          <label for="create-import-policy">导入规则</label>
          <select id="create-import-policy" v-model="importPolicy" class="ta-select import-policy-select">
            <option value="unrestricted">不限制（学生可导入任何库）</option>
            <option value="restricted">限定白名单（教学规则）</option>
          </select>
          <p class="ta-help">导入检查是教学反馈，不是安全边界；安全由运行容器隔离负责。</p>
        </div>
        <div v-if="importPolicy === 'restricted'" class="ta-field create-field">
          <span class="ta-label">允许导入（白名单）</span>
          <div v-if="envImportCandidates.length" class="import-candidates">
            <label v-for="name in envImportCandidates" :key="name" class="import-chip">
              <input type="checkbox" :checked="allowedImports.includes(name)" @change="toggleAllowedImport(name)" />
              {{ name }}
            </label>
          </div>
          <p v-else class="ta-help">当前环境未提供教学库，可留空白名单（仅允许 Python 标准库）。</p>
          <p v-if="importMismatchWarning" class="ta-help env-warn">{{ importMismatchWarning }}</p>
        </div>
      </details>
    </form>

    <template #footer>
      <button type="button" class="ta-btn" :disabled="saving" @click="close">取消</button>
      <button type="button" class="ta-btn ta-btn-primary" :disabled="!canCreate || saving" data-testid="create-submit" @click="submit">
        {{ saving ? '创建中…' : '创建草稿并编题' }}
      </button>
    </template>
  </TeacherDialog>
</template>

<style scoped>
/* C02 两列表单：弹窗 Teleport 到 #teacher-overlay-root，不在 .ta-shell 内，
   需要在此处补全 box-sizing / 网格收缩约束，避免长环境名撑破列宽。 */
.create-modal { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; width: 100%; max-width: 100%; min-width: 0; }
.create-modal,
.create-modal :deep(*),
.create-modal :deep(*::before),
.create-modal :deep(*::after) { box-sizing: border-box; }
.create-field { gap: 6px; grid-template-columns: minmax(0, 1fr); width: 100%; max-width: 100%; min-width: 0; }
.create-field > * { min-width: 0; max-width: 100%; }
.create-field > label, .create-field > legend, .ta-label { font-size: 13px; font-weight: 600; color: #26322f; }
.req { color: var(--ta-danger, #a23e33); }
.create-grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; align-items: start; width: 100%; max-width: 100%; min-width: 0; }
.create-grid-2 > * { min-width: 0; width: 100%; max-width: 100%; }
/* 运行环境：长档位名 / 长依赖清单必须在当前列内省略，不得撑开网格或产生内部横向滚动 */
.create-env-field { min-width: 0; width: 100%; max-width: 100%; }
.create-modal :deep(.env-picker) {
  display: flex; flex-direction: column; gap: 6px;
  width: 100%; max-width: 100%; min-width: 0; overflow: hidden;
}
.create-modal :deep(.env-picker-label) { min-width: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.create-modal :deep(.env-picker .ds-select),
.create-modal :deep(.ds-select) {
  display: block; width: 100%; max-width: 100%; min-width: 0; box-sizing: border-box; overflow: hidden;
}
.create-modal :deep(.env-picker .ds-select-trigger) {
  width: 100%; max-width: 100%; min-width: 0; box-sizing: border-box; overflow: hidden;
}
.create-modal :deep(.env-picker .ds-select-value) {
  flex: 1 1 auto; width: auto; min-width: 0; max-width: 100%;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.create-modal :deep(.env-picker .ds-select-chevron) {
  flex: 0 0 auto; width: 16px; min-width: 16px; height: 16px;
  visibility: visible; opacity: 1;
}
.create-modal :deep(.env-picker-hint) { min-width: 0; max-width: 100%; overflow-wrap: anywhere; }
.create-modal :deep(.ta-date-field),
.create-modal :deep(.ta-date-control) { width: 100%; max-width: 100%; min-width: 0; }
.create-modal :deep(.ta-date-control input) { flex: 1 1 0; width: 100%; max-width: 100%; min-width: 0; }
.create-modal :deep(.ta-date-control button) { flex: none; }
.create-scope { border: 0; margin: 0; padding: 0; min-width: 0; }
.create-scope legend { padding: 0; margin-bottom: 6px; }
.create-scope-switch { display: inline-flex; border: 1px solid #cfd5cf; border-radius: 4px; overflow: hidden; }
.create-scope-option { min-height: 34px; padding: 0 16px; border: 0; background: #fff; color: #36433f; font-size: 13px; }
.create-scope-option + .create-scope-option { border-left: 1px solid #cfd5cf; }
.create-scope-option.is-active { background: #e1ebe3; color: var(--ta-green, #136548); font-weight: 600; }
.create-scope-option:disabled { opacity: .45; }
.create-manual-toggle { justify-self: start; font-size: 13px; padding: 0; }
.create-manual-row { display: flex; gap: 8px; align-items: center; }
.create-manual-row input { flex: 1; min-width: 0; }
.create-description { min-height: 82px; }
.env-warn { color: var(--ta-warn, #9a5a16); }
.import-candidates { display: flex; flex-wrap: wrap; gap: 8px; }
.import-chip { display: inline-flex; align-items: center; gap: 6px; max-width: 100%; padding: 5px 10px; border: 1px solid #cfd5cf; border-radius: 999px; font-size: 13px; cursor: pointer; overflow-wrap: anywhere; }
.import-chip input { margin: 0; }
.create-advanced { border-top: 1px solid #e1e4df; padding-top: 12px; }
.create-advanced summary { display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px; min-width: 0; max-width: 100%; cursor: pointer; font-size: 14px; font-weight: 600; color: #26322f; list-style-position: inside; overflow-wrap: anywhere; }
.create-advanced summary .ta-help { font-weight: 400; }
.create-advanced > .create-field { margin-top: 12px; }
.create-modal :deep(.ta-date-help), .create-modal :deep(.ta-date-field .ta-help) { font-size: 12px; }
@media (max-width: 640px) {
  .create-grid-2 { grid-template-columns: minmax(0, 1fr); }
}
</style>
