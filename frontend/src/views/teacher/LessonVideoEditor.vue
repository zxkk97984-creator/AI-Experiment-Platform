<script setup>
// 视频编辑页：标题 + 视频来源（外链 / 本地上传）+ 简介
// 外链来源：URL 输入 + 外链预览；上传来源：拖拽/选择上传 + 进度 + 本地播放器
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import ConfirmDialog from '../../components/ui/ConfirmDialog.vue'
import { coursesAPI } from '../../api/courses.js'
import { useLessonEditor } from '../../composables/useLessonEditor.js'

const props = defineProps({
  initialLesson: { type: Object, default: null },
  courseId: { type: [String, Number], required: true },
  lessonId: { type: [String, Number], required: true },
  backPath: { type: [String, Object], required: true },
})

const title = ref('')
const videoUrl = ref('')
const content = ref('')
const snapshot = ref(null)

// ── 视频来源状态：external（外链）/ upload（本地上传） ──
const sourceMode = ref('external')
const selectedFile = ref(null)
const uploading = ref(false)
const uploadProgress = ref(null) // 0~100，无进度事件时为 null（不确定进度）
const uploadError = ref('')
const uploadCancelled = ref(false)
const playbackUrl = ref('')
const previewError = ref('')
const uploadController = ref(null)
const removing = ref(false)
const pendingSwitch = ref(null)
const dragOver = ref(false)

// 前端快速校验（后端仍执行权威校验）
const MAX_UPLOAD_BYTES = 500 * 1024 * 1024
const ALLOWED_EXTS = ['.mp4', '.webm', '.mov']
const ALLOWED_MIMES = ['video/mp4', 'video/webm', 'video/quicktime']

function readForm() {
  return { title: title.value, videoUrl: videoUrl.value, content: content.value }
}

function isDirty() {
  if (!snapshot.value) return false
  return title.value !== snapshot.value.title
    || videoUrl.value !== snapshot.value.videoUrl
    || content.value !== snapshot.value.content
}

const {
  lesson, loading, loadError, saving, publishing, saveState, showLeaveDialog,
  load, save, publish, goBack, onConfirmLeave, onCancelLeave,
} = useLessonEditor({
  courseId: props.courseId,
  lessonId: props.lessonId,
  backPath: props.backPath,
  isDirty,
  buildPayload: () => ({
    title: title.value.trim(),
    // 空串归一 null：后端字段可空
    video_url: videoUrl.value.trim() || null,
    content: content.value,
  }),
})

let previewRequest = 0
async function fetchPlaybackUrl() {
  if (!lesson.value) return
  const request = ++previewRequest
  previewError.value = ''
  try {
    const res = await coursesAPI.getLessonVideoPlaybackUrl(props.lessonId)
    if (request === previewRequest) playbackUrl.value = res.data.url
  } catch (err) {
    if (request !== previewRequest) return
    previewError.value = '视频预览加载失败，请重试'
    playbackUrl.value = ''
    console.error('[LessonVideoEditor] 获取播放地址失败', err)
  }
}

async function initForm() {
  await load(props.initialLesson)
  if (lesson.value) {
    title.value = lesson.value.title || ''
    content.value = lesson.value.content || ''
    // 兼容缺少 video_source 的旧响应：视为 external
    if (lesson.value.video_source === 'upload') {
      sourceMode.value = 'upload'
      videoUrl.value = ''
    } else {
      sourceMode.value = 'external'
      videoUrl.value = lesson.value.video_url || ''
    }
    snapshot.value = readForm()
    if (sourceMode.value === 'upload') await fetchPlaybackUrl()
  }
}
onMounted(initForm)

// 卸载时取消进行中的上传
onBeforeUnmount(() => {
  if (uploadController.value) uploadController.value.abort()
})

// ── 上传模式 ─────────────────────────────────────────────────────
function formatBytes(bytes) {
  if (!bytes && bytes !== 0) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

function validateFile(file) {
  const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
  if (!ALLOWED_EXTS.includes(ext)) return '仅支持 .mp4 / .webm / .mov 视频文件'
  if (!ALLOWED_MIMES.includes(file.type)) return '该文件类型不受支持'
  if (file.size > MAX_UPLOAD_BYTES) return '视频超过 500 MiB 大小限制'
  return ''
}

function errorMessage(err) {
  if (err.code === 'ERR_CANCELED') return '上传已取消'
  if (err.code === 'ECONNABORTED') return '上传超时，请检查网络后重试'
  const status = err.response?.status
  if (status === 413) return '视频超过 500 MiB 大小限制'
  if (status === 415) {
    const code = err.response?.data?.detail?.code
    if (code === 'VIDEO_CONTENT_INVALID') return '视频文件内容格式校验失败'
    return '文件扩展名、MIME 或内容不受支持'
  }
  if (status === 403) return '无权修改该课程的视频'
  if (status === 404) return '课时已不存在'
  const detailMessage = err.response?.data?.detail?.message
  return detailMessage || '视频上传失败，请重试'
}

async function uploadFile(file) {
  if (!canUpload.value) return
  const invalid = validateFile(file)
  if (invalid) {
    uploadError.value = invalid
    return
  }
  selectedFile.value = file
  uploading.value = true
  uploadError.value = ''
  uploadCancelled.value = false
  uploadProgress.value = null
  uploadController.value = new AbortController()
  try {
    const res = await coursesAPI.uploadLessonVideo(props.lessonId, file, {
      onUploadProgress: (e) => {
        if (e.total) uploadProgress.value = Math.round((e.loaded / e.total) * 100)
        else uploadProgress.value = null
      },
      signal: uploadController.value.signal,
    })
    // 上传成功：更新课时状态、来源与播放器地址
    previewRequest++
    lesson.value = res.data.lesson
    sourceMode.value = 'upload'
    videoUrl.value = ''
    playbackUrl.value = res.data.playback_url
    previewError.value = ''
    uploadProgress.value = 100
    // 文件接口只改变来源，未发出的标题、简介仍需保留离开提示。
    snapshot.value = { ...snapshot.value, videoUrl: '' }
  } catch (err) {
    if (err.code === 'ERR_CANCELED') {
      uploadCancelled.value = true
      uploadError.value = ''
    } else {
      uploadError.value = errorMessage(err)
    }
    // 失败保留服务器上原视频，不清空现有预览
  } finally {
    uploading.value = false
    uploadController.value = null
  }
}

function onFileChange(e) {
  const file = e.target.files?.[0]
  if (file) uploadFile(file)
  e.target.value = ''
}

function onDrop(e) {
  dragOver.value = false
  const file = e.dataTransfer?.files?.[0]
  if (file) uploadFile(file)
}

function cancelUpload() {
  if (uploadController.value) uploadController.value.abort()
}

// ── 移除本地视频 ─────────────────────────────────────────────────
async function removeVideo() {
  if (!canUpload.value) return
  removing.value = true
  uploadError.value = ''
  try {
    await coursesAPI.deleteLessonVideo(props.lessonId)
    previewRequest++
    sourceMode.value = 'external'
    playbackUrl.value = ''
    selectedFile.value = null
    uploadProgress.value = null
    lesson.value = { ...lesson.value, video_source: 'external', video_filename: null, video_content_type: null, video_size: null }
    snapshot.value = { ...snapshot.value, videoUrl: '' }
  } catch (err) {
    uploadError.value = errorMessage(err)
  } finally {
    removing.value = false
  }
}

const charCount = computed(() => content.value.length)
const canUpload = computed(() => !!lesson.value && !uploading.value && !removing.value && !saving.value && !publishing.value)
const canSave = computed(() => canUpload.value && title.value.trim().length > 0)
const isPublished = computed(() =>
  lesson.value?.status === 'published' || lesson.value?.published === true
)

// 保存、发布和转草稿均会 PATCH video_url；替换本地视频必须先确认。
async function submit(status, confirmed = false) {
  if (!canSave.value) return
  const hasUpload = lesson.value.video_source === 'upload' || !!lesson.value.video_filename
  const switchesSource = hasUpload && videoUrl.value.trim() !== ''
  if (switchesSource && !confirmed) {
    pendingSwitch.value = { status }
    return
  }
  const sent = readForm()
  const ok = status ? await publish(status) : await save()
  if (!ok) return
  snapshot.value = sent
  if (switchesSource) {
    previewRequest++
    sourceMode.value = 'external'
    playbackUrl.value = ''
    selectedFile.value = null
    uploadProgress.value = null
    lesson.value = { ...lesson.value, video_source: 'external', video_filename: null, video_content_type: null, video_size: null }
  }
}

function confirmSwitchToExternal() {
  if (!pendingSwitch.value) return
  const { status } = pendingSwitch.value
  pendingSwitch.value = null
  return submit(status, true)
}
</script>

<template>
  <div class="editor-page ta-lesson-editor">
    <header class="editor-header lesson-head">
      <div class="lesson-head-info">
        <button class="back-btn" type="button" @click="goBack">
          <AppIcon name="back" :size="15" />返回课时列表
        </button>
        <h1 class="lesson-title-heading">
          <input v-model="title" class="title-input" placeholder="课时标题" aria-label="课时标题" />
        </h1>
        <p class="lesson-meta">
          <em class="type-badge">视频</em>
          <span class="meta-sep" aria-hidden="true">/</span>
          <span class="save-state" :class="{ dirty: isDirty() }" aria-live="polite">{{ saveState }}</span>
          <span class="meta-sep" aria-hidden="true">/</span>
          <span class="meta-count">{{ charCount }} 字</span>
        </p>
      </div>
      <div class="lesson-head-actions">
        <button class="save-btn ta-btn" type="button" :disabled="!canSave" @click="submit()">保存草稿</button>
        <button
          v-if="lesson"
          class="publish-btn ta-btn ta-btn-primary"
          type="button"
          :disabled="!canSave"
          @click="submit(isPublished ? 'draft' : 'published')"
        >{{ isPublished ? '转为草稿' : '发布课时' }}</button>
      </div>
    </header>

    <nav class="type-tabs ta-tabs" aria-label="课时类型">
      <span class="type-tab is-disabled" title="当前课时类型为视频，创建后不可切换">讲义</span>
      <span class="type-tab is-active" aria-current="page">视频</span>
      <span class="type-tab is-disabled" title="当前课时类型为视频，创建后不可切换">Notebook实验</span>
      <span class="type-tab is-disabled" title="当前课时类型为视频，创建后不可切换">普通实验</span>
      <span class="type-tab is-disabled" title="课时设置在课程目录与课程设置中维护">课时设置</span>
    </nav>

    <div v-if="loading" class="editor-body">
      <div v-for="i in 4" :key="i" class="skeleton skeleton-line"></div>
    </div>

    <!-- 加载失败 / 课时不存在 -->
    <div v-else-if="loadError" class="error-card">
      <h2>{{ loadError }}</h2>
      <p>请返回课时列表确认该课时仍然存在。</p>
      <button class="ta-btn ta-btn-primary" type="button" @click="goBack">返回</button>
    </div>

    <div v-else class="editor-body">
      <div class="lesson-split is-video">
        <section class="editor-pane pane-edit" aria-label="视频课时编辑">
          <div class="pane-head">
            <h2 class="pane-title">视频来源与简介</h2>
            <span class="pane-hint">支持外链或本地上传 · 右侧实时预览</span>
          </div>

          <!-- 来源切换 -->
          <div class="tabs source-tabs" role="tablist" aria-label="视频来源">
            <button
              type="button"
              class="tab source-tab"
              role="tab"
              :aria-selected="sourceMode === 'external'"
              :class="{ active: sourceMode === 'external' }"
              :disabled="!canUpload"
              @click="sourceMode = 'external'"
            ><AppIcon name="video" :size="15" />视频链接</button>
            <button
              type="button"
              class="tab source-tab"
              role="tab"
              :aria-selected="sourceMode === 'upload'"
              :class="{ active: sourceMode === 'upload' }"
              :disabled="!canUpload"
              @click="sourceMode = 'upload'"
            ><AppIcon name="upload" :size="15" />上传视频文件</button>
          </div>

          <!-- 外链模式 -->
          <template v-if="sourceMode === 'external'">
            <label class="field-label" for="video-url">视频链接 URL</label>
            <input
              id="video-url"
              v-model="videoUrl"
              class="video-url-input"
              type="url"
              placeholder="https://example.com/video.mp4"
              aria-label="视频链接 URL"
            />
          </template>

          <!-- 上传模式 -->
          <template v-else>
            <div
              class="dropzone"
              :class="{ dragging: dragOver, disabled: uploading }"
              @dragover.prevent="dragOver = true"
              @dragleave.prevent="dragOver = false"
              @drop.prevent="onDrop"
            >
              <input
                id="video-file"
                type="file"
                accept=".mp4,.webm,.mov,video/mp4,video/webm,video/quicktime"
                class="file-input"
                :disabled="!canUpload"
                @change="onFileChange"
              />
              <label class="dropzone-inner" for="video-file">
                <AppIcon name="video" :size="22" />
                <p v-if="uploading" class="dropzone-title">正在上传…</p>
                <p v-else class="dropzone-title">点击选择或拖拽视频文件到此处</p>
                <p class="dropzone-hint">支持 .mp4 / .webm / .mov，单文件不超过 500 MiB</p>
                <p class="dropzone-hint">推荐 H.264/AAC MP4 或 VP9/Opus WebM（浏览器兼容最佳）</p>
              </label>
            </div>

            <!-- 上传进度 -->
            <div v-if="uploading || uploadProgress !== null || uploadCancelled" class="upload-status">
              <p v-if="selectedFile" class="upload-file">
                {{ selectedFile.name }}（{{ formatBytes(selectedFile.size) }}）
              </p>
              <div v-if="uploading" class="progress-row">
                <div class="progress-track" aria-label="上传进度">
                  <div class="progress-fill" :style="{ width: uploadProgress !== null ? uploadProgress + '%' : '100%' }" :class="{ indeterminate: uploadProgress === null }"></div>
                </div>
                <span class="progress-text">{{ uploadProgress !== null ? uploadProgress + '%' : '上传中…' }}</span>
                <button type="button" class="ta-btn ta-btn-sm cancel-btn" @click="cancelUpload">取消</button>
              </div>
              <p v-else-if="uploadCancelled" class="upload-cancelled">上传已取消</p>
            </div>

            <p v-if="uploadError" class="upload-error" role="alert">{{ uploadError }}</p>

            <!-- 当前本地视频 -->
            <section v-if="lesson && lesson.video_filename" class="current-file">
              <p class="field-label">已上传文件</p>
              <p class="file-meta">
                {{ lesson.video_filename }}
                <span v-if="lesson.video_size">（{{ formatBytes(lesson.video_size) }}）</span>
              </p>
              <button type="button" class="ta-btn ta-btn-sm remove-btn" :disabled="!canUpload" @click="removeVideo">移除已上传视频</button>
            </section>
          </template>

          <label class="field-label" for="video-desc">简介</label>
          <textarea
            id="video-desc"
            v-model="content"
            class="content-textarea"
            rows="8"
            placeholder="课程简介（可选）…"
            aria-label="视频简介"
          ></textarea>
          <p class="char-count">{{ charCount }} 字</p>
        </section>

        <!-- 实时预览区 -->
        <section class="preview-pane pane-preview" aria-label="实时预览">
          <div class="pane-head">
            <h2 class="pane-title">实时预览</h2>
            <span class="pane-hint">随视频来源与简介同步更新</span>
          </div>
          <!-- 外链预览 -->
          <template v-if="sourceMode === 'external'">
            <p v-if="videoUrl.trim()" class="preview-link">
              视频地址：
              <a :href="videoUrl.trim()" target="_blank" rel="noopener noreferrer">{{ videoUrl.trim() }}</a>
            </p>
            <p v-else class="preview-empty">该课时尚未设置视频地址。</p>
          </template>
          <!-- 本地视频预览 -->
          <template v-else>
            <p v-if="previewError" class="preview-error">
              {{ previewError }}
              <button type="button" class="ta-btn ta-btn-sm retry-btn" @click="fetchPlaybackUrl">重试</button>
            </p>
            <video
              v-else-if="playbackUrl"
              controls
              playsinline
              preload="metadata"
              class="video-player"
              :src="playbackUrl"
            ></video>
            <p v-else class="preview-empty">本地视频上传后在此预览。</p>
          </template>
        </section>
      </div>
    </div>

    <!-- 未保存离开确认（四页统一文案） -->
    <ConfirmDialog
      v-if="showLeaveDialog"
      title="有未保存的修改"
      message="确定离开吗？未保存的内容将丢失。"
      confirm-text="离开"
      cancel-text="取消"
      @confirm="onConfirmLeave"
      @cancel="onCancelLeave"
    />
    <!-- 外链切换确认：切换后将删除已上传文件 -->
    <ConfirmDialog
      v-if="pendingSwitch"
      title="切换为视频链接"
      message="切换后将删除已上传文件，确定继续吗？"
      confirm-text="确定切换"
      cancel-text="取消"
      @confirm="confirmSwitchToExternal"
      @cancel="pendingSwitch = null"
    />
  </div>
</template>

<style scoped>
/* A01 视频课时编辑：H1 衬线页头、类型页签、左编辑右实时预览。保留上传/续传/取消/确认逻辑。 */
.editor-page { max-width: none; margin: 0; padding: 0 0 48px; color: #222a29; font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.editor-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin: 0; padding: 0 0 4px; border: 0; background: transparent; }
.lesson-head-info { flex: 1; min-width: 0; }
.back-btn { display: inline-flex; align-items: center; gap: 5px; padding: 2px 0; border: 0; background: transparent; color: #136548; font-family: inherit; font-size: 13px; font-weight: 500; line-height: 1.4; cursor: pointer; }
.back-btn:hover { color: #0e5239; text-decoration: underline; }
.lesson-title-heading { margin: 8px 0 0; padding: 0; color: #202827; font-family: Georgia, "Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif; font-size: 32px; font-weight: 600; line-height: 1.25; letter-spacing: -0.015em; }
.title-input { display: block; width: 100%; min-width: 0; margin: 0; padding: 0; border: 0; outline: none; background: transparent; color: #202827; font: inherit; letter-spacing: inherit; }
.title-input::placeholder { color: #9aa39f; }
.title-input:focus-visible { outline: none; box-shadow: 0 2px 0 #136548; }
.lesson-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 10px 0 0; color: #66706c; font-size: 13px; line-height: 1.6; }
.meta-sep { color: #a2aaa6; }
.type-badge { flex: none; padding: 2px 8px; border: 1px solid #d9e5dc; border-radius: 3px; background: #eef4ef; color: #136548; font-size: 12px; font-style: normal; font-weight: 500; white-space: nowrap; }
.save-state { color: #66706c; white-space: nowrap; }
.save-state.dirty { color: #9a5a16; font-weight: 500; }
.meta-count { color: #8a938f; }
.lesson-head-actions { display: flex; align-items: center; gap: 10px; flex: none; padding-top: 24px; }
.ta-btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 37px; padding: 0 16px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-family: inherit; font-size: 14px; font-weight: 500; line-height: 1.2; white-space: nowrap; cursor: pointer; }
.ta-btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.ta-btn-sm { min-height: 32px; padding: 0 12px; font-size: 13px; }
.ta-btn-primary { border-color: #136548; background: #136548; color: #fff; }
.ta-btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.ta-btn:disabled { opacity: .48; cursor: not-allowed; }

.type-tabs { display: flex; align-items: center; gap: 30px; margin-top: 20px; border-bottom: 1px solid #cfd5cf; overflow-x: auto; }
.type-tab { position: relative; display: inline-flex; align-items: center; min-height: 44px; padding: 0 1px; color: #66706c; font-size: 15px; white-space: nowrap; }
.type-tab.is-active { color: #136548; font-weight: 600; }
.type-tab.is-active::after { content: ""; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: #136548; }
.type-tab.is-disabled { color: #7c8883; }

.editor-body { min-height: 260px; margin-top: 18px; }
.skeleton-line { height: 18px; margin-bottom: 14px; border-radius: 3px; background: #eef0ec; }
.lesson-split { display: grid; grid-template-columns: minmax(0, 1.04fr) minmax(0, 0.96fr); align-items: start; }
.pane-edit { min-width: 0; padding-right: 30px; }
.pane-preview { min-width: 0; min-height: 460px; padding-left: 32px; border-left: 1px solid #e1e4df; }
.pane-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.pane-title { margin: 0; color: #202827; font-family: Georgia, "Noto Serif SC", "SimSun", serif; font-size: 21px; font-weight: 600; line-height: 1.4; }
.pane-hint { color: #8a938f; font-size: 12px; white-space: nowrap; }

/* 视频来源页签 */
.source-tabs { display: flex; align-items: center; gap: 26px; margin: 0 0 16px; border-bottom: 1px solid #cfd5cf; overflow-x: auto; }
.source-tabs .source-tab { position: relative; display: inline-flex; align-items: center; gap: 6px; min-height: 40px; padding: 0 1px; border: 0; background: transparent; color: #34413e; font-family: inherit; font-size: 14px; cursor: pointer; white-space: nowrap; }
.source-tabs .source-tab:hover:not(:disabled) { color: #136548; }
.source-tabs .source-tab.active { color: #136548; font-weight: 600; }
.source-tabs .source-tab.active::after { content: ""; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: #136548; }
.source-tabs .source-tab:disabled { opacity: .5; cursor: not-allowed; }
.field-label { display: block; margin: 0 0 7px; color: #222a29; font-size: 13px; font-weight: 500; }
.video-url-input { display: block; width: 100%; height: 42px; margin-bottom: 18px; padding: 8px 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-family: inherit; font-size: 14px; }
.video-url-input:focus { outline: none; border-color: #136548; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.dropzone { margin-bottom: 16px; border: 1px dashed #b9c7bd; border-radius: 6px; background: #fafaf8; transition: border-color .15s ease, background .15s ease; }
.dropzone.dragging, .dropzone:hover { border-color: #136548; background: #f2f7f3; }
.dropzone.disabled { opacity: .6; }
.dropzone-inner { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; min-height: 140px; padding: 22px 16px; color: #66706c; text-align: center; cursor: pointer; }
.dropzone-title { margin: 4px 0 0; color: #37433f; font-size: 14px; font-weight: 500; }
.dropzone-hint { margin: 0; color: #66706c; font-size: 12px; line-height: 1.55; }
.file-input { position: absolute; width: 1px; height: 1px; opacity: 0; overflow: hidden; }
.upload-status { margin: 12px 0 4px; padding: 12px 14px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf8; }
.upload-file { margin: 0 0 8px; color: #37433f; font-size: 13px; overflow-wrap: anywhere; }
.progress-row { display: flex; align-items: center; gap: 10px; }
.progress-track { flex: 1; height: 4px; overflow: hidden; border-radius: 2px; background: #e9ece6; }
.progress-fill { height: 100%; border-radius: inherit; background: #136548; }
.progress-fill.indeterminate { width: 35% !important; }
.progress-text { color: #66706c; font-family: "JetBrains Mono", Consolas, monospace; font-size: 12px; white-space: nowrap; }
.cancel-btn { flex: none; }
.upload-cancelled { margin: 0; color: #9a5a16; font-size: 13px; }
.upload-error { margin: 10px 0; padding: 10px 12px; border-left: 3px solid #a23e33; background: #faeae6; color: #7a3028; font-size: 13px; line-height: 1.65; }
.current-file { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; margin: 12px 0 18px; padding: 12px 14px; border: 1px solid #e1e4df; border-radius: 4px; background: #fafaf8; }
.current-file .field-label { flex: 1 1 100%; margin: 0; }
.file-meta { flex: 1 1 200px; margin: 0; color: #222a29; font-size: 14px; overflow-wrap: anywhere; }
.remove-btn { flex: none; }

.content-textarea { display: block; width: 100%; min-height: 160px; margin-bottom: 0; padding: 16px 18px; border: 1px solid #cfd5cf; border-radius: 4px; background: #f8f8f5; color: #222a29; font-family: "JetBrains Mono", Consolas, "SFMono-Regular", monospace; font-size: 14px; line-height: 1.85; resize: vertical; }
.content-textarea:focus { outline: none; border-color: #136548; background: #fff; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.char-count { margin: 8px 0 0; color: #8a938f; font-size: 12px; text-align: right; }

/* 实时预览 */
.preview-pane { color: #222a29; }
.preview-link { margin: 0; padding: 14px 16px; border-left: 2px solid #cfd5cf; background: #f7f7f3; color: #66706c; font-size: 14px; line-height: 1.7; overflow-wrap: anywhere; }
.preview-link a { color: #136548; font-weight: 500; }
.preview-empty { margin: 0; padding: 16px; border: 1px dashed #cfd5cf; border-radius: 4px; color: #66706c; font-size: 13px; text-align: center; }
.preview-error { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 0; padding: 12px 14px; border-left: 3px solid #a23e33; background: #faeae6; color: #7d3028; font-size: 13px; }
.video-player { display: block; width: 100%; max-height: 420px; aspect-ratio: auto; margin-bottom: 8px; border-radius: 4px; background: #000; }
.retry-btn { flex: none; }

.error-card { max-width: 640px; margin: 36px auto; padding: 36px 24px; border: 1px solid #e1e4df; border-radius: 4px; background: #fff; text-align: center; }
.error-card h2 { margin: 0 0 10px; color: #202827; font: 600 22px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.error-card p { margin: 0 0 18px; color: #66706c; font-size: 14px; }

@media (max-width: 1080px) {
  .editor-header { flex-wrap: wrap; }
  .lesson-head-actions { padding-top: 0; }
  .lesson-split { grid-template-columns: minmax(0, 1fr); }
  .pane-edit { padding-right: 0; }
  .pane-preview { min-height: 0; margin-top: 18px; padding: 18px 0 0; border-left: 0; border-top: 1px solid #e1e4df; }
}
@media (max-width: 720px) {
  .lesson-title-heading { font-size: 26px; }
  .ta-btn { min-height: 44px; }
  .type-tabs { gap: 22px; }
  .lesson-head-actions { width: 100%; }
  .lesson-head-actions .ta-btn-primary { flex: 1; }
  .pane-hint { display: none; }
}
</style>
