<script setup>
import { computed, ref } from 'vue'
import { vDialogFocus } from '../../directives/dialogFocus.js'

const props = defineProps({
  material: { type: Object, default: null }, chapters: { type: Array, default: () => [] },
  checkCreateUrl: { type: String, default: '' },
  busy: Boolean, progress: { type: Number, default: null }, error: { type: String, default: '' },
  ordinaryMaxBytes: { type: Number, default: null }, largeMaxBytes: { type: Number, default: null },
})
const emit = defineEmits(['save', 'cancel', 'abort', 'checked-empty'])
// 编辑器由 v-if 为每次编辑创建；中间回执只提供版本和已上传文件，不能重置本次表单。
const initial = props.material
const isEditing = computed(() => Boolean(props.material?.id))
const form = ref({
  title: initial?.title || '', description: initial?.description || '', chapter_id: initial?.chapter_id ?? null,
  category: initial?.category || 'lecture', source: initial?.source || 'file', external_url: initial?.external_url || '',
  status: initial?.status || 'draft', order_index: initial?.order_index || 0,
})
const file = ref(null)
const fileInput = ref(null)
function clearFile() {
  file.value = null
  if (fileInput.value) fileInput.value.value = ''
}
defineExpose({ clearFile })

const validLimit = value => Number.isSafeInteger(value) && value > 0
const limitLabel = value => {
  if (value < 1024) return `${value} 字节`
  const unit = value < 1048576 ? 'KiB' : 'MiB'
  return `${(value / (unit === 'KiB' ? 1024 : 1048576)).toLocaleString('zh-CN', { maximumFractionDigits: 3 })} ${unit}`
}
const limitsAvailable = computed(() => validLimit(props.ordinaryMaxBytes) && validLimit(props.largeMaxBytes))
const categoryHint = computed(() => ({
  lecture: '建议上传 PDF、PPT 或 PPTX 讲义文件。',
  notebook: '建议上传 IPYNB 或包含配套数据的 ZIP 压缩包。',
  video: '建议上传 MP4、WebM 或 MOV 教学视频。',
  tool: '可上传安装包压缩包（ZIP），或切换为官网链接。',
})[form.value.category] || '')
const selectedChapterTitle = computed(() => {
  if (form.value.chapter_id == null) return '课程公共资料'
  return props.chapters.find(ch => String(ch.id) === String(form.value.chapter_id))?.title || '所选章节'
})
const fileError = computed(() => {
  if (form.value.source !== 'file') return ''
  if (!file.value) return form.value.status === 'published' && !props.material?.filename ? '发布前请选择资料文件。' : ''
  const large = /\.(zip|mp4|webm|mov)$/i.test(file.value.name)
  const maximum = large ? props.largeMaxBytes : props.ordinaryMaxBytes
  if (!validLimit(maximum)) return '上传大小限制暂不可用，请关闭窗口并刷新课程资料后重试。'
  return file.value.size > maximum ? `文件大小超过 ${limitLabel(maximum)} 限制，请选择较小文件。` : ''
})
const submitLabel = computed(() => {
  if (props.busy) return '保存中…'
  if (form.value.status === 'published') return isEditing.value ? '保存并保持发布' : '保存并发布'
  return isEditing.value ? '保存资料' : '保存草稿'
})
function save() {
  if (props.busy || props.checkCreateUrl || fileError.value) return
  emit('save', { ...form.value, file: form.value.source === 'file' ? file.value : null })
}
</script>

<template>
  <div class="modal-backdrop me-backdrop" @click.self="!busy && emit('cancel')" @keydown.esc="!busy && emit('cancel')">
    <section v-dialog-focus class="modal material-editor" role="dialog" aria-modal="true" aria-labelledby="material-editor-title">
      <header class="modal-head me-head">
        <div>
          <h2 id="material-editor-title">{{ isEditing ? '编辑资料' : '添加课程资料' }}</h2>
          <p v-if="isEditing && material?.version != null" class="me-version">当前版本 v{{ material.version }}</p>
        </div>
        <button type="button" class="me-close" aria-label="关闭窗口" :disabled="busy" @click="emit('cancel')">×</button>
      </header>
      <form class="me-form" @submit.prevent="save">
        <div class="modal-body fields me-body">
          <label class="me-field">
            <span>所属章节</span>
            <select v-model="form.chapter_id" :disabled="busy">
              <option :value="null">课程公共资料</option>
              <option v-for="chapter in chapters" :key="chapter.id" :value="chapter.id">{{ chapter.title }}</option>
            </select>
          </label>
          <div class="me-row">
            <label class="me-field">
              <span>资料分类</span>
              <select v-model="form.category" :disabled="busy">
                <option value="lecture">课件与讲义</option>
                <option value="notebook">Notebook</option>
                <option value="tool">软件与工具</option>
                <option value="video">视频</option>
              </select>
            </label>
            <label class="me-field">
              <span>资料标题</span>
              <input v-model="form.title" required maxlength="200" placeholder="例如：列表练习讲义" :disabled="busy" />
            </label>
          </div>
          <label v-if="!isEditing" class="me-field">
            <span>资料来源</span>
            <select v-model="form.source" :disabled="busy" @change="clearFile">
              <option value="file">上传文件</option>
              <option value="external">官网链接</option>
            </select>
          </label>
          <label v-if="form.source === 'external'" class="me-field">
            <span>官网地址</span>
            <input v-model="form.external_url" type="url" required placeholder="https://" :disabled="busy" />
          </label>
          <label v-else class="me-field">
            <span>{{ material?.filename ? '替换文件（可选）' : '资料文件' }}</span>
            <input ref="fileInput" type="file" accept=".pdf,.ppt,.pptx,.ipynb,.zip,.mp4,.webm,.mov" :disabled="busy" @change="file = $event.target.files?.[0] || null" />
          </label>
          <p v-if="file" class="hint me-current-file">已选择文件：{{ file.name }}</p>
          <p v-else-if="material?.filename" class="hint me-current-file">当前文件：{{ material.filename }}</p>
          <p v-if="categoryHint" class="hint">{{ categoryHint }}</p>
          <p v-if="form.source === 'file' && limitsAvailable" class="hint">PDF、PPT、PPTX、IPYNB 最大 {{ limitLabel(ordinaryMaxBytes) }}；视频、ZIP 最大 {{ limitLabel(largeMaxBytes) }}。替换后保留版本信息，旧文件不再提供下载。</p>
          <p v-else-if="form.source === 'file'" class="hint">上传大小限制暂不可用，请关闭窗口并刷新课程资料后重试。</p>
          <label class="me-field">
            <span>资料说明</span>
            <textarea v-model="form.description" rows="3" maxlength="5000" placeholder="选填，补充阅读说明或版本备注" :disabled="busy"></textarea>
          </label>
          <div class="me-row">
            <label class="me-field">
              <span>显示顺序</span>
              <input v-model.number="form.order_index" type="number" min="0" max="100000" :disabled="busy" />
            </label>
            <label class="me-field">
              <span>发布状态</span>
              <select v-model="form.status" :disabled="busy">
                <option value="draft">草稿（仅教师与管理员可见）</option>
                <option value="published">发布给学生</option>
              </select>
            </label>
          </div>
          <p class="me-scope-note">
            这份{{ form.source === 'external' ? '链接' : '文件' }}属于<strong>共享课程</strong>（归属：{{ selectedChapterTitle }}）。发布后，本课程下有权访问的学生均可查看；草稿不会对学生公开。
          </p>
          <p v-if="busy" role="status" class="me-progress">
            <span>{{ progress === null ? '正在保存…' : `正在上传 ${progress}%` }}</span>
            <button v-if="progress !== null" type="button" class="btn-ghost" @click="emit('abort')">取消上传</button>
          </p>
          <p v-if="error" role="alert" class="error me-error">{{ error }}</p>
          <div v-if="checkCreateUrl" class="check-create">
            <a class="btn-outline" :href="checkCreateUrl" target="_blank" rel="noopener noreferrer">核对资料列表（新窗口）</a>
            <button type="button" class="btn-ghost" @click="emit('checked-empty')">已核对，没有草稿，允许重试</button>
          </div>
          <p v-if="fileError" role="alert" class="error me-error">{{ fileError }}</p>
        </div>
        <footer class="modal-foot me-foot">
          <button type="button" class="btn-ghost me-btn-cancel" :disabled="busy" @click="emit('cancel')">取消</button>
          <button type="submit" class="btn-primary me-btn-submit" :disabled="busy || !!checkCreateUrl || !form.title.trim() || !!fileError">{{ submitLabel }}</button>
        </footer>
      </form>
    </section>
  </div>
</template>

<style scoped>
.me-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1050;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 12px;
  background: rgb(23 34 30 / 40%);
  overscroll-behavior: contain;
}

.material-editor {
  display: flex;
  flex-direction: column;
  width: min(620px, calc(100vw - 24px));
  max-width: 620px;
  max-height: 90dvh;
  overflow: hidden;
  border: 1px solid var(--ws-border, var(--ta-line, #e1e4df));
  border-radius: 8px;
  background: var(--ws-canvas, var(--ta-white, #ffffff));
  color: var(--ws-ink, var(--ta-ink, #222a29));
  box-shadow: 0 24px 68px rgb(16 33 26 / 22%);
}

.me-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 20px 24px 16px;
  border-bottom: 1px solid #eef0ec;
  background: #ffffff;
}

.me-head h2 {
  margin: 0;
  font: 600 21px/1.3 var(--ws-font-title, var(--ta-title-font, Georgia, "Noto Serif SC", SimSun, serif));
  color: var(--ws-ink, var(--ta-ink, #222a29));
}

.me-version {
  margin: 4px 0 0;
  color: var(--ws-muted, var(--ta-muted, #596862));
  font-family: var(--ws-font-mono, var(--ta-mono, Consolas, monospace));
  font-size: 12px;
}

.me-close {
  display: inline-grid;
  place-items: center;
  width: 34px;
  height: 34px;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ws-ink, var(--ta-ink, #222a29));
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
}

.me-close:hover:not(:disabled) {
  background: #f4f5f1;
}

.me-close:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.me-form {
  display: flex;
  flex-direction: column;
  min-height: 0;
  flex: 1;
}

.fields {
  display: flex;
  flex-direction: column;
  gap: 14px;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 20px 24px;
}

.me-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.me-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  font-size: 13px;
  font-weight: 500;
  color: var(--ws-ink, var(--ta-ink, #222a29));
}

.me-field input,
.me-field select,
.me-field textarea {
  width: 100%;
  min-width: 0;
  padding: 8px 12px;
  border: 1px solid var(--ws-border-strong, var(--ta-line-strong, #cfd5cf));
  border-radius: 4px;
  background: #ffffff;
  color: var(--ws-ink, var(--ta-ink, #222a29));
  font: inherit;
  font-size: 14px;
  font-weight: 400;
  outline: none;
}

.me-field input:not([type="file"]),
.me-field select {
  min-height: 40px;
}

.me-field input[type="file"] {
  padding: 8px 10px;
  font-size: 13px;
}

.me-field textarea {
  resize: vertical;
  line-height: 1.6;
}

.me-field input:focus,
.me-field select:focus,
.me-field textarea:focus {
  border-color: var(--ws-primary, var(--ta-green, #136548));
  box-shadow: 0 0 0 3px rgb(19 101 72 / 12%);
}

.me-field input:disabled,
.me-field select:disabled,
.me-field textarea:disabled {
  background: #f6f6f2;
  color: #596862;
  cursor: not-allowed;
}

.hint {
  margin: -6px 0 0;
  color: var(--ws-muted, var(--ta-muted, #596862));
  font-size: 12px;
  line-height: 1.55;
}

.me-current-file {
  color: var(--ws-ink, var(--ta-ink, #222a29));
}

.me-scope-note {
  margin: 2px 0 0;
  padding: 12px 14px;
  border-left: 3px solid #6b7872;
  border-radius: 4px;
  background: #f6f6f2;
  color: #3a4642;
  font-size: 13px;
  line-height: 1.6;
}

.me-scope-note strong {
  color: var(--ws-ink, var(--ta-ink, #222a29));
  font-weight: 600;
}

.me-progress {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin: 0;
  padding: 10px 12px;
  border-radius: 4px;
  background: #edf3f8;
  color: #274a70;
  font-size: 13px;
}

.error {
  margin: 0;
  color: var(--ws-danger, var(--ta-danger, #a23e33));
  font-size: 13px;
}

.me-error {
  padding: 10px 12px;
  border-left: 3px solid var(--ws-danger, var(--ta-danger, #a23e33));
  border-radius: 4px;
  background: #faeae6;
  color: #7a3028;
  line-height: 1.55;
}

.check-create {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.me-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 24px;
  border-top: 1px solid #eef0ec;
  background: #ffffff;
}

.me-btn-cancel,
.me-btn-submit {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 37px;
  padding: 0 16px;
  border-radius: 4px;
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}

.me-btn-cancel {
  border: 1px solid #cfd5cf;
  background: #ffffff;
  color: #222a29;
}

.me-btn-cancel:hover:not(:disabled) {
  background: #f8f9f6;
  border-color: #8f9e96;
}

.me-btn-submit {
  border: 1px solid #136548;
  background: #136548;
  color: #ffffff;
}

.me-btn-submit:hover:not(:disabled) {
  border-color: #0e5239;
  background: #0e5239;
}

.me-btn-cancel:disabled,
.me-btn-submit:disabled {
  opacity: 0.48;
  cursor: not-allowed;
}

@media (max-width: 560px) {
  .me-row {
    grid-template-columns: minmax(0, 1fr);
  }

  .me-head,
  .fields,
  .me-foot {
    padding-inline: 16px;
  }
}
</style>
