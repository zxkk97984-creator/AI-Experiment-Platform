<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import CourseWhitelistManager from './CourseWhitelistManager.vue'
import TeacherDialog from './ui/TeacherDialog.vue'
import { coursesAPI } from '../../api/courses.js'
import { useAuthStore } from '../../stores/auth.js'
import { useAppStore } from '../../stores/app.js'

const props = defineProps({
  terms: { type: Array, default: () => [] },
})

// created 契约：emit('created', course, destination)，
// destination = 'chapters' | 'offering' | 'existing' | 'dismiss'。
// 旧调用只监听 created 时仍会收到课程对象并刷新列表。
const emit = defineEmits(['close', 'created'])
const app = useAppStore()
const auth = useAuthStore()

const FORM_ID = 'course-create-form'
const titleInput = ref(null)
const successHeading = ref(null)
const form = reactive({
  title: '',
  code: '',
  description: '',
  academic_term_id: null,
  start_time: '',
  visibility: 'class',
  default_score: 100,
  whitelist_students: [],
})
const titleError = ref('')
const createError = ref('')
const coverError = ref('')
const selectedCoverFile = ref(null)
const coverPreviewUrl = ref('')
const coverUploadProgress = ref(null)
const phase = ref('idle')
const createdCourseId = ref(null)
const createdCourse = ref(null)
const coverUploadController = ref(null)
const syncedWhitelistStudentIds = new Set()
const optionalOpen = ref(false)
const discardPrompt = ref(false)
const deferredNote = ref('')
const MAX_COVER_BYTES = 5 * 1024 * 1024
const ALLOWED_COVER_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp', '.gif']
const ALLOWED_COVER_MIMES = ['image/jpeg', 'image/png', 'image/webp', 'image/gif']

const isBusy = computed(() => ['creating', 'syncing-whitelist', 'uploading'].includes(phase.value))
const canSubmit = computed(() => form.title.trim().length > 0 && !isBusy.value && phase.value === 'idle')
const fieldsLocked = computed(() => isBusy.value || createdCourseId.value !== null)
const needsFollowUp = computed(() => phase.value === 'created')
const created = computed(() => phase.value === 'success')
const canRetry = computed(() => needsFollowUp.value && (!coverError.value || selectedCoverFile.value !== null))
const submitLabel = computed(() => {
  if (phase.value === 'creating') return '创建中…'
  if (phase.value === 'syncing-whitelist') return '保存白名单中…'
  if (phase.value === 'uploading') return '封面上传中…'
  return '创建草稿'
})

const isDirty = computed(() => {
  if (createdCourseId.value !== null) return false
  return Boolean(
    form.title.trim()
    || form.code.trim()
    || form.description.trim()
    || form.academic_term_id != null
    || form.start_time
    || form.visibility !== 'class'
    || String(form.default_score) !== '100'
    || form.whitelist_students.length
    || selectedCoverFile.value,
  )
})

// 创建成功后的去向：以服务端返回能力为准，未返回时默认课程负责人可开班。
const createdCanManage = computed(() => createdCourse.value?.can_manage !== false)
const createdOfferings = computed(() => {
  const rows = createdCourse.value?.course_offerings
  return Array.isArray(rows) ? rows : []
})

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function revokeCoverPreview() {
  if (coverPreviewUrl.value) URL.revokeObjectURL(coverPreviewUrl.value)
  coverPreviewUrl.value = ''
}

function resetForm() {
  revokeCoverPreview()
  form.title = ''
  form.code = ''
  form.description = ''
  form.academic_term_id = null
  form.start_time = ''
  form.visibility = 'class'
  form.default_score = 100
  form.whitelist_students = []
  syncedWhitelistStudentIds.clear()
  titleError.value = ''
  createError.value = ''
  coverError.value = ''
  selectedCoverFile.value = null
  coverUploadProgress.value = null
  createdCourseId.value = null
  createdCourse.value = null
  phase.value = 'idle'
  discardPrompt.value = false
  deferredNote.value = ''
}

function requestClose() {
  if (isBusy.value) return
  if (createdCourseId.value !== null) {
    dismissCreated()
    return
  }
  // 脏守卫：Esc / 遮罩 / 关闭按钮第一次只提示，不直接丢弃已填内容。
  if (isDirty.value && !discardPrompt.value) {
    discardPrompt.value = true
    return
  }
  resetForm()
  emit('close')
}

function keepEditing() {
  discardPrompt.value = false
  nextTick(() => titleInput.value?.focus())
}

function discardAndClose() {
  if (isBusy.value) return
  resetForm()
  emit('close')
}

function dismissCreated() {
  if (isBusy.value || createdCourseId.value === null) return
  const course = createdCourse.value || { id: createdCourseId.value }
  resetForm()
  emit('created', course, 'dismiss')
}

function chooseDestination(destination) {
  if (isBusy.value || createdCourseId.value === null) return
  if (destination === 'offering' && !createdCanManage.value) return
  if (destination === 'existing' && !createdOfferings.value.length) return
  const course = createdCourse.value || { id: createdCourseId.value }
  resetForm()
  emit('created', course, destination)
}

function validateCoverFile(file) {
  const extension = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!ALLOWED_COVER_EXTENSIONS.includes(extension)) return '仅支持 JPG、PNG、WebP、GIF 图片'
  if (!ALLOWED_COVER_MIMES.includes(file.type)) return '该文件类型不受支持'
  if (file.size > MAX_COVER_BYTES) return '封面图片超过 5 MB 大小限制'
  return ''
}

function selectCoverFile(file) {
  if (isBusy.value || !file) return
  const validationError = validateCoverFile(file)
  if (validationError) {
    coverError.value = validationError
    selectedCoverFile.value = null
    revokeCoverPreview()
    return
  }
  coverError.value = ''
  selectedCoverFile.value = file
  revokeCoverPreview()
  coverPreviewUrl.value = URL.createObjectURL(file)
}

function handleCoverChange(event) {
  selectCoverFile(event.target.files?.[0])
  event.target.value = ''
}

function handleCoverDrop(event) {
  selectCoverFile(event.dataTransfer?.files?.[0])
}

function courseErrorMessage(error, fallback) {
  const detail = error.response?.data?.detail
  if (typeof detail === 'string') return detail
  return detail?.message || fallback
}

function buildPayload() {
  return {
    title: form.title.trim(),
    code: form.code.trim() || null,
    description: form.description.trim() || null,
    academic_term_id: form.academic_term_id || null,
    start_time: form.start_time ? form.start_time.slice(0, 16) : null,
    visibility: form.visibility,
    default_score: form.default_score === '' || form.default_score == null ? 100 : Number(form.default_score),
  }
}

async function uploadCover(courseId) {
  if (!selectedCoverFile.value) return true

  phase.value = 'uploading'
  coverError.value = ''
  coverUploadProgress.value = null
  coverUploadController.value = new AbortController()
  try {
    const res = await coursesAPI.uploadCourseCover(courseId, selectedCoverFile.value, {
      onUploadProgress: (event) => {
        coverUploadProgress.value = event.total
          ? Math.round((event.loaded / event.total) * 100)
          : null
      },
      signal: coverUploadController.value.signal,
    })
    createdCourse.value = res.data
    coverUploadProgress.value = 100
    return true
  } catch (error) {
    coverError.value = error.code === 'ERR_CANCELED'
      ? '封面上传已取消，可点击重试'
      : courseErrorMessage(error, '封面上传失败，请重试')
    phase.value = 'created'
    return false
  } finally {
    coverUploadController.value = null
  }
}

async function syncWhitelist(courseId) {
  if (!auth.isAdmin || form.visibility !== 'whitelist' || !form.whitelist_students.length) return true

  phase.value = 'syncing-whitelist'
  createError.value = ''
  try {
    for (const student of form.whitelist_students) {
      const studentId = Number(student.id)
      if (syncedWhitelistStudentIds.has(studentId)) continue
      try {
        await coursesAPI.addWhitelistStudent(courseId, studentId)
      } catch (error) {
        // The previous POST may have succeeded even if its response was lost.
        const response = error.response
        if (response?.status !== 409 || response.data?.detail?.code !== 'WHITELIST_ENTRY_EXISTS') throw error
      }
      syncedWhitelistStudentIds.add(studentId)
    }
    return true
  } catch (error) {
    createError.value = courseErrorMessage(error, '学生白名单保存失败，请重试')
    phase.value = 'created'
    return false
  }
}

async function completePostCreate() {
  const whitelistSaved = await syncWhitelist(createdCourseId.value)
  if (!whitelistSaved) return
  const uploaded = await uploadCover(createdCourseId.value)
  if (!uploaded) return
  completeCreation()
}

function completeCreation() {
  phase.value = 'success'
  deferredNote.value = ''
  nextTick(() => successHeading.value?.focus?.())
  app.showToast('课程草稿已创建', 'success')
}

async function handleSubmit() {
  if (fieldsLocked.value) return
  titleError.value = ''
  createError.value = ''
  if (!form.title.trim()) {
    titleError.value = '请输入课程名称'
    await nextTick()
    titleInput.value?.focus()
    return
  }

  phase.value = 'creating'
  try {
    const res = await coursesAPI.create(buildPayload())
    createdCourseId.value = res.data.id
    createdCourse.value = res.data
    await completePostCreate()
  } catch (error) {
    phase.value = 'idle'
    createError.value = courseErrorMessage(error, '创建课程失败，请重试')
  }
}

async function retryPostCreate() {
  if (!createdCourseId.value || !canRetry.value) return
  await completePostCreate()
}

function continueWithoutPostCreate() {
  if (!createdCourse.value || isBusy.value) return
  deferredNote.value = createError.value || (coverError.value ? `封面${coverError.value}` : '')
  phase.value = 'success'
  nextTick(() => successHeading.value?.focus?.())
  app.showToast('草稿已创建，未完成的步骤可稍后在课程设置处理', 'info')
}

onMounted(() => {
  nextTick(() => titleInput.value?.focus())
})

onBeforeUnmount(() => {
  if (coverUploadController.value) coverUploadController.value.abort()
  revokeCoverPreview()
})
</script>

<template>
  <TeacherDialog
    :model-value="true"
    title="创建课程"
    size="form"
    :busy="isBusy"
    @close="requestClose"
  >
    <form
      v-if="!created"
      :id="FORM_ID"
      class="course-create-form"
      novalidate
      @submit.prevent="handleSubmit"
    >
      <div v-if="discardPrompt" class="course-create-discard" role="alertdialog" aria-label="放弃未保存的修改？">
        <div>
          <strong>放弃未保存的修改？</strong>
          <p class="ta-help">关闭后已填写的课程信息、封面与名单不会保留。</p>
        </div>
        <div class="course-create-discard-actions">
          <button type="button" class="ta-btn ta-btn-sm" data-autofocus @click="keepEditing">继续编辑</button>
          <button type="button" class="ta-btn ta-btn-sm ta-btn-danger" @click="discardAndClose">放弃并关闭</button>
        </div>
      </div>

      <label class="course-create-field course-create-field-full">
        <span class="ta-label">课程名称 <em aria-hidden="true">*</em></span>
        <input
          ref="titleInput"
          v-model="form.title"
          class="ta-input"
          type="text"
          placeholder="输入课程名称"
          autocomplete="off"
          maxlength="200"
          :disabled="fieldsLocked"
          :aria-invalid="titleError ? 'true' : undefined"
        />
        <small v-if="titleError" class="ta-error" role="alert">{{ titleError }}</small>
      </label>

      <div class="course-create-row">
        <label class="course-create-field">
          <span class="ta-label">课程编号</span>
          <input v-model="form.code" class="ta-input" type="text" placeholder="例如：CS101" maxlength="50" :disabled="fieldsLocked" />
        </label>
        <label class="course-create-field">
          <span class="ta-label">可见范围</span>
          <select v-model="form.visibility" class="ta-input course-create-select" data-testid="course-create-visibility" :disabled="fieldsLocked">
            <option value="private">仅自己可见</option>
            <option value="class">教学班可见</option>
            <option value="whitelist">指定学生可见</option>
          </select>
        </label>
      </div>

      <label class="course-create-field course-create-field-full">
        <span class="ta-label">课程简介 <small class="ta-muted">（选填）</small></span>
        <textarea v-model="form.description" class="ta-textarea course-create-textarea" rows="3" placeholder="输入课程简介" :disabled="fieldsLocked"></textarea>
      </label>

      <div v-if="form.visibility === 'whitelist'" class="course-create-whitelist-block">
        <CourseWhitelistManager
          v-if="auth.isAdmin"
          v-model="form.whitelist_students"
          :inert="fieldsLocked"
          class="course-create-whitelist"
        />
        <p v-else class="ta-help course-create-hint">
          已选择指定学生可见。课程负责人创建教学班并导入学生后，可在「课程设置」中维护本课程的指定学生名单。
        </p>
      </div>

      <section class="course-create-optional" aria-label="开课设置">
        <button
          type="button"
          class="course-create-optional-toggle"
          :aria-expanded="optionalOpen"
          aria-controls="course-create-optional-fields"
          @click="optionalOpen = !optionalOpen"
        >
          <span>
            <strong>开课设置</strong>
            <small class="ta-help">学期、开课时间、默认评分与封面</small>
          </span>
          <AppIcon :name="optionalOpen ? 'chevron-up' : 'chevron-down'" :size="16" />
        </button>
        <div v-show="optionalOpen" id="course-create-optional-fields" class="course-create-optional-body">
          <div class="course-create-row">
            <label class="course-create-field">
              <span class="ta-label">所属学期</span>
              <select v-model="form.academic_term_id" class="ta-input course-create-select" data-testid="course-create-term" :disabled="fieldsLocked">
                <option :value="null">暂不设置</option>
                <option v-for="term in props.terms" :key="term.id" :value="term.id" :disabled="term.status === 'closed'">
                  {{ term.name }}{{ term.status === 'closed' ? '（已关闭）' : '' }}
                </option>
              </select>
            </label>
            <label class="course-create-field">
              <span class="ta-label">开课时间</span>
              <input v-model="form.start_time" class="ta-input" type="datetime-local" :disabled="fieldsLocked" />
            </label>
          </div>
          <label class="course-create-field course-create-field-default">
            <span class="ta-label">默认评分</span>
            <input v-model.number="form.default_score" class="ta-input" type="number" min="0" step="1" :disabled="fieldsLocked" />
          </label>
          <div class="course-create-field course-create-field-full">
            <span class="ta-label">课程教学班</span>
            <p class="ta-help course-create-hint">课程内容不绑定学期教学班。创建后，课程负责人可在「教学班」中建立独立教学班并导入学生名单。</p>
          </div>

          <section class="course-cover-create-field" aria-label="课程图片上传">
            <div class="course-create-field-label">
              <span class="ta-label">课程封面</span>
              <small class="ta-help">支持 JPG、PNG、WebP、GIF，最大 5 MB</small>
            </div>
            <div
              class="course-cover-dropzone"
              :class="{ 'has-preview': coverPreviewUrl, disabled: isBusy }"
              @dragover.prevent
              @drop.prevent="handleCoverDrop"
            >
              <img v-if="coverPreviewUrl" :src="coverPreviewUrl" alt="课程图片预览" class="course-cover-preview" />
              <div v-else class="course-cover-placeholder">
                <AppIcon name="course" :size="22" />
                <strong>点击选择或拖拽图片到此处</strong>
                <span>创建课程后会自动上传</span>
              </div>
              <label class="course-cover-select-label" :class="{ disabled: isBusy }">
                <input
                  type="file"
                  accept=".jpg,.jpeg,.png,.webp,.gif,image/jpeg,image/png,image/webp,image/gif"
                  :disabled="isBusy"
                  @change="handleCoverChange"
                />
                {{ coverPreviewUrl ? '更换图片' : '选择图片' }}
              </label>
            </div>
            <p v-if="selectedCoverFile" class="course-cover-file">
              {{ selectedCoverFile.name }}（{{ formatBytes(selectedCoverFile.size) }}）
            </p>
            <p v-if="coverError" class="ta-error" role="alert">{{ coverError }}</p>
            <div v-if="phase === 'uploading'" class="course-cover-progress" aria-live="polite">
              <div class="course-cover-progress-track">
                <span :style="{ width: coverUploadProgress !== null ? `${coverUploadProgress}%` : '35%' }"></span>
              </div>
              <span>{{ coverUploadProgress !== null ? `${coverUploadProgress}%` : '上传中…' }}</span>
            </div>
          </section>
        </div>
      </section>

      <p v-if="createError" class="ta-error course-create-form-error" role="alert">{{ createError }}</p>
      <p v-if="needsFollowUp" class="ta-alert is-warning course-create-upload-warning" role="status">
        课程已创建，但{{ createError || (coverError ? `封面${coverError}` : '新封面尚未上传') }}。可以重试，也可以稍后在课程设置中处理。
      </p>
    </form>

    <section v-else class="course-create-success" aria-label="课程草稿已创建">
      <p class="course-create-success-mark"><AppIcon name="check" :size="18" /></p>
      <h3 ref="successHeading" tabindex="-1">课程草稿已创建</h3>
      <p class="course-create-success-title">{{ createdCourse?.title || form.title }}</p>
      <p class="ta-help">
        已保存为草稿，尚未发布。接下来可以维护章节与课时，或为课程创建教学班并安排学生。
      </p>
      <p v-if="deferredNote" class="ta-alert is-warning" role="status">已跳过未完成步骤：{{ deferredNote }}。可稍后到「课程设置」中处理。</p>
      <p v-if="!createdCanManage" class="ta-alert is-warning">
        当前账号不是该课程负责人，无法创建教学班。你可以先维护课程章节，或联系课程负责人为本课程开班。
      </p>
      <p v-else class="ta-help">
        {{ auth.isAdmin ? '管理员可以为课程创建教学班并安排授课教师与名单。' : '课程负责人可以自行创建教学班，再导入学生名单。' }}
      </p>
      <div v-if="createdOfferings.length" class="course-create-success-existing">
        <button type="button" class="ta-link" @click="chooseDestination('existing')">
          已有班级：{{ createdOfferings[0].class_name || createdOfferings[0].name || '查看已有教学班' }}
        </button>
      </div>
    </section>

    <template #footer>
      <template v-if="created">
        <button type="button" class="ta-btn ta-btn-ghost is-leading" @click="dismissCreated">稍后处理</button>
        <button
          v-if="createdOfferings.length"
          type="button"
          class="ta-btn"
          @click="chooseDestination('existing')"
        >已有班级</button>
        <button
          v-if="createdCanManage"
          type="button"
          class="ta-btn"
          @click="chooseDestination('offering')"
        >{{ auth.isAdmin ? '创建教学班' : '创建教学班（课程负责人）' }}</button>
        <button type="button" class="ta-btn ta-btn-primary" data-autofocus @click="chooseDestination('chapters')">维护章节</button>
      </template>
      <template v-else-if="needsFollowUp">
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="isBusy" @click="dismissCreated">返回列表</button>
        <button type="button" class="ta-btn ta-btn-ghost" @click="continueWithoutPostCreate">稍后处理</button>
        <button type="button" class="ta-btn ta-btn-primary" :disabled="!canRetry" @click="retryPostCreate">
          {{ createError ? '重试保存' : '重试上传' }}
        </button>
      </template>
      <template v-else>
        <button type="button" class="ta-btn ta-btn-ghost" :disabled="isBusy" @click="requestClose">取消</button>
        <button type="submit" class="ta-btn ta-btn-primary" :form="FORM_ID" :disabled="!canSubmit">{{ submitLabel }}</button>
      </template>
    </template>
  </TeacherDialog>
</template>

<style scoped>
/* A01 创建课程表单：白底细线、4px 圆角、主绿按钮；位于统一浮层根节点内。 */
.course-create-form { display: flex; flex-direction: column; gap: 16px; }
.course-create-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.course-create-field { display: flex; min-width: 0; flex-direction: column; gap: 7px; color: #222a29; font-size: 14px; }
.course-create-field-full { grid-column: 1 / -1; }
.course-create-field .ta-label { color: #222a29; font-size: 14px; font-weight: 500; }
.course-create-field em { color: #a23e33; font-style: normal; margin-left: 2px; }
.course-create-field .ta-input,
.course-create-field .ta-textarea { width: 100%; min-width: 0; min-height: 42px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 14px; padding: 8px 12px; }
.course-create-field .ta-textarea { min-height: 96px; resize: vertical; line-height: 1.65; }
.course-create-field .ta-input:focus,
.course-create-field .ta-textarea:focus { border-color: #136548; outline: none; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.course-create-field .ta-input:disabled,
.course-create-field .ta-textarea:disabled { background: #f6f6f2; color: #68746f; }
.course-create-select { appearance: none; background-image: linear-gradient(45deg, transparent 50%, #53615c 50%), linear-gradient(135deg, #53615c 50%, transparent 50%); background-position: calc(100% - 17px) 17px, calc(100% - 12px) 17px; background-size: 5px 5px, 5px 5px; background-repeat: no-repeat; padding-right: 32px; }
.course-create-field-default { max-width: 220px; }
.course-create-hint { margin: 0; font-weight: 400; line-height: 1.6; }
.course-create-whitelist-block { border-top: 1px solid #eef0ec; padding-top: 14px; }
.course-create-whitelist { margin-top: 0; }
.course-create-optional { border-top: 1px solid #e1e4df; padding-top: 14px; margin-top: 2px; }
.course-create-optional-toggle { display: flex; width: 100%; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 2px; border: 0; background: transparent; color: #222a29; text-align: left; cursor: pointer; }
.course-create-optional-toggle strong { display: block; font-size: 14px; font-weight: 500; }
.course-create-optional-toggle small { display: block; margin-top: 3px; color: #68746f; }
.course-create-optional-body { display: flex; flex-direction: column; gap: 16px; padding-top: 12px; }
.course-cover-create-field { display: flex; flex-direction: column; gap: 8px; }
.course-create-field-label { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
.course-cover-dropzone { position: relative; min-height: 120px; overflow: hidden; border: 1px dashed #cfd5cf; border-radius: 4px; background: #fafaf8; }
.course-cover-dropzone:hover:not(.disabled) { border-color: #136548; background: #f2f7f3; }
.course-cover-dropzone.disabled { opacity: 0.65; }
.course-cover-dropzone.has-preview { min-height: 150px; }
.course-cover-placeholder { display: flex; align-items: center; justify-content: center; min-height: 120px; flex-direction: column; gap: 5px; color: #68746f; padding: 16px; text-align: center; }
.course-cover-placeholder strong { color: #37433f; font-size: 13px; font-weight: 500; }
.course-cover-placeholder span { font-size: 12px; }
.course-cover-preview { display: block; width: 100%; height: 150px; object-fit: cover; }
.course-cover-select-label { position: absolute; right: 10px; bottom: 10px; display: inline-flex; align-items: center; min-height: 32px; padding: 0 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #136548; cursor: pointer; font-size: 13px; font-weight: 500; }
.course-cover-select-label.disabled { cursor: not-allowed; }
.course-cover-select-label input { position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }
.course-cover-file { margin: 0; color: #66706c; font-size: 12px; overflow-wrap: anywhere; }
.course-cover-progress { display: flex; align-items: center; gap: 10px; color: #66706c; font-size: 12px; }
.course-cover-progress-track { height: 4px; flex: 1; overflow: hidden; border-radius: 2px; background: #e9ece6; }
.course-cover-progress-track span { display: block; height: 100%; border-radius: inherit; background: #136548; }
.course-cover-progress > span { font-family: "JetBrains Mono", Consolas, monospace; font-variant-numeric: tabular-nums; }
.course-create-form-error { margin: 0; }
.course-create-upload-warning { margin: 0; }
.course-create-discard { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 14px; border-left: 3px solid #b67b25; background: #fff6df; color: #694817; border-radius: 2px; }
.course-create-discard strong { display: block; font-size: 14px; }
.course-create-discard p { margin: 2px 0 0; color: #694817; }
.course-create-discard-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.course-create-discard :deep(.ta-btn) { background: #fff; }
.course-create-discard :deep(.ta-btn-danger) { background: #a23e33; color: #fff; border-color: #a23e33; }
.course-create-success { display: flex; flex-direction: column; gap: 10px; padding: 4px 0; }
.course-create-success-mark { display: inline-grid; place-items: center; width: 38px; height: 38px; margin: 0; border-radius: 50%; background: #e1ebe3; color: #136548; }
.course-create-success h3 { margin: 0; color: #202827; font: 600 23px/1.3 Georgia, "Noto Serif SC", "SimSun", serif; }
.course-create-success-title { margin: 0; color: #222a29; font-size: 15px; font-weight: 500; }
.course-create-success .ta-help { margin: 0; font-size: 13px; line-height: 1.65; color: #66706c; }
.course-create-success .ta-alert { margin: 0; font-size: 13px; }
.course-create-success-existing { margin-top: 2px; }
.course-create-success-existing .ta-link { border: 0; background: transparent; cursor: pointer; font-size: 13px; padding: 0; }

@media (max-width: 720px) {
  .course-create-row { grid-template-columns: minmax(0, 1fr); }
  .course-create-field .ta-input { min-height: 44px; }
}
</style>
