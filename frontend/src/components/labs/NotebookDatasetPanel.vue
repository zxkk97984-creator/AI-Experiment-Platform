<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { labProgressionAPI } from '../../api/labProgression.js'
import { useAppStore } from '../../stores/app.js'
import { errorMessage } from './labHelpers.js'
import {
  applyDatasetPathFix,
  datasetReadExample,
  findDatasetPathSuggestions,
  formatBytes,
  isImageDataFile,
  NOTEBOOK_DATA_HINT,
  progressionErrorMessage,
} from './labProgressionHelpers.js'

const datasetId = defineModel({ type: Number, default: null })
const props = defineProps({
  cells: { type: Array, default: () => [] },
  disabled: Boolean,
})
const emit = defineEmits(['apply-source'])
const app = useAppStore()

const datasets = ref([])
const loading = ref(false)
const error = ref('')
const notice = ref('')
const uploadName = ref('')
const uploading = ref(false)
const activeUpload = ref(null)
const detail = ref(null)
const detailLoading = ref(false)
const preview = ref(null)
const previewError = ref('')
const previewLoadingId = ref(null)
const copiedKey = ref('')
let pollTimer
let disposed = false
let polls = 0

const readyDatasets = computed(() => datasets.value.filter((dataset) => dataset.status === 'ready'))
const selectedDataset = computed(() => detail.value || datasets.value.find((dataset) => dataset.id === datasetId.value) || null)
const dataFiles = computed(() => selectedDataset.value?.files || [])
const pathSuggestions = computed(() => findDatasetPathSuggestions(props.cells, dataFiles.value))
const canPreview = (file) => ['csv', 'tsv', 'json', 'txt'].includes(String(file.path || '').split('.').pop().toLowerCase())
const fileExamples = computed(() => dataFiles.value.map((file) => ({ file, example: datasetReadExample(file) })))

async function load() {
  loading.value = true
  error.value = ''
  try {
    const response = await labProgressionAPI.listNotebookDatasets({ page: 1, page_size: 100 })
    if (disposed) return
    datasets.value = (response.data?.items || []).filter((dataset) => !dataset.task_type || dataset.task_type === 'notebook')
    if (datasetId.value && !datasets.value.some((dataset) => dataset.id === datasetId.value)) await loadDetail(datasetId.value)
  } catch (cause) {
    if (!disposed) error.value = errorMessage(cause, 'Notebook 数据集加载失败')
  } finally {
    if (!disposed) loading.value = false
  }
}
async function loadDetail(id) {
  if (!id) { detail.value = null; return }
  detailLoading.value = true
  try {
    const response = await labProgressionAPI.getNotebookDataset(id)
    if (!disposed) detail.value = response.data || null
  } catch (cause) {
    if (!disposed) error.value = errorMessage(cause, '数据集清单加载失败')
  } finally {
    if (!disposed) detailLoading.value = false
  }
}
function selectDataset(id) {
  datasetId.value = id ? Number(id) : null
  preview.value = null
  previewError.value = ''
}
async function pollUpload() {
  clearTimeout(pollTimer)
  if (disposed || !activeUpload.value || polls++ >= 360) return
  try {
    activeUpload.value = (await labProgressionAPI.getNotebookDataset(activeUpload.value.id)).data
    if (disposed) return
    if ((activeUpload.value.status || 'queued') === 'ready') {
      notice.value = `数据集「${activeUpload.value.name}」校验完成，已选择该版本。请运行参考试跑验证数据读取。`
      await load()
      selectDataset(activeUpload.value.id)
      await loadDetail(activeUpload.value.id)
    } else if (['queued', 'pending', 'running', 'validating'].includes(activeUpload.value.status || 'queued')) {
      pollTimer = setTimeout(pollUpload, 5000)
    }
  } catch (cause) {
    error.value = errorMessage(cause, '数据集校验状态加载失败，可手动刷新')
  }
}
async function upload(event) {
  const file = event.target.files?.[0]
  if (!file) return
  uploading.value = true
  error.value = ''
  notice.value = ''
  clearTimeout(pollTimer)
  try {
    const response = await labProgressionAPI.uploadNotebookDataset(file, uploadName.value.trim() || file.name)
    activeUpload.value = response.data || null
    polls = 0
    await pollUpload()
  } catch (cause) {
    error.value = progressionErrorMessage(cause, '数据集上传失败')
  } finally {
    uploading.value = false
    event.target.value = ''
  }
}
async function showPreview(file) {
  if (!selectedDataset.value || !canPreview(file)) return
  previewLoadingId.value = file.id
  previewError.value = ''
  try {
    const response = await labProgressionAPI.previewNotebookDataset(selectedDataset.value.id, { file_id: file.id, row_limit: 20 })
    if (!disposed) preview.value = { file, ...(response.data || {}) }
  } catch (cause) {
    if (!disposed) previewError.value = progressionErrorMessage(cause, '预览失败，请下载后查看')
  } finally {
    if (!disposed) previewLoadingId.value = null
  }
}
async function copyExample(example) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(example.code)
    } else {
      const area = document.createElement('textarea')
      area.value = example.code
      document.body.appendChild(area)
      area.select()
      document.execCommand?.('copy')
      area.remove()
    }
    copiedKey.value = example.code
    app.showToast('读取示例已复制，可粘贴到 Notebook 单元格', 'success')
  } catch {
    copyFailure()
  }
}
function copyFailure() {
  app.showToast('复制失败，请手动选择代码复制', 'warning')
}
function applySuggestion(suggestion) {
  emit('apply-source', {
    cell_id: suggestion.cell_id,
    source: applyDatasetPathFix(suggestion.source, suggestion.from, suggestion.to),
    message: suggestion.message,
  })
  notice.value = `已应用建议：${suggestion.message}`
}

onMounted(async () => {
  await load()
  if (datasetId.value && detail.value?.id !== datasetId.value) await loadDetail(datasetId.value)
})
watch(datasetId, (id, previous) => {
  if (id !== previous) {
    if (id) loadDetail(id)
    else detail.value = null
  }
})
onBeforeUnmount(() => { disposed = true; clearTimeout(pollTimer) })
</script>
<template>
  <section class="notebook-data-panel" aria-label="Notebook 教学数据">
    <p class="lab-muted">{{ NOTEBOOK_DATA_HINT }}</p>
    <p v-if="error" role="alert" class="lab-error">{{ error }} <button class="btn btn-ghost btn-sm" type="button" @click="load">重新加载</button></p>
    <p v-if="notice" role="status" class="lab-notice">{{ notice }}</p>
    <p v-if="loading" role="status" class="lab-muted">正在加载 Notebook 数据集…</p>

    <div class="lab-grid">
      <label class="lab-field">数据集版本
        <select :value="datasetId ?? ''" :disabled="disabled" aria-label="Notebook 数据集版本" @change="selectDataset($event.target.value)">
          <option value="">未选择（学生运行时没有 /course 数据）</option>
          <option v-for="dataset in readyDatasets" :key="dataset.id" :value="dataset.id">{{ dataset.name }} · 版本 #{{ dataset.id }}</option>
        </select>
      </label>
      <label class="lab-field">上传名称
        <input v-model="uploadName" maxlength="200" placeholder="例如：实验二 Iris 教学数据" :disabled="disabled || uploading" />
      </label>
    </div>
    <div class="lab-actions">
      <label class="btn btn-secondary btn-sm">上传 CSV / ZIP 数据集
        <input class="hidden-input" type="file" accept=".csv,.tsv,.txt,.json,.npy,.npz,.png,.jpg,.jpeg,.gif,.webp,.zip" :disabled="disabled || uploading" @change="upload" />
      </label>
      <button class="btn btn-ghost btn-sm" type="button" :disabled="loading" @click="load">刷新数据列表</button>
      <span v-if="uploading" role="status" class="lab-muted">上传中，请保持页面打开…</span>
    </div>
    <div v-if="activeUpload" class="lab-notice" role="status">
      {{ activeUpload.name }}：{{ activeUpload.status }}
      <p v-if="activeUpload.error" class="lab-error">{{ activeUpload.error }}</p>
      <button v-if="['queued', 'pending', 'running', 'validating'].includes(activeUpload.status)" class="btn btn-ghost btn-sm" type="button" @click="polls = 0; pollUpload()">刷新校验状态</button>
    </div>

    <template v-if="selectedDataset">
      <div class="notebook-data-detail">
        <div class="lab-heading">
          <h4>数据清单：{{ selectedDataset.name }}</h4>
          <span class="lab-pill">{{ dataFiles.length }} 个文件<template v-if="selectedDataset.checksum"> · 校验 {{ String(selectedDataset.checksum).slice(0, 12) }}</template></span>
        </div>
        <p v-if="detailLoading" class="lab-muted" role="status">正在加载文件清单…</p>
        <ul v-else class="notebook-data-files">
          <li v-for="file in dataFiles" :key="file.id" class="notebook-data-file">
            <code>/course/{{ file.path }}</code>
            <span class="lab-pill">{{ formatBytes(file.size_bytes) }}</span>
            <span v-if="isImageDataFile(file.path)" class="lab-pill">图片</span>
            <button v-if="canPreview(file)" class="btn btn-ghost btn-sm" type="button" :disabled="previewLoadingId === file.id" @click="showPreview(file)">
              {{ previewLoadingId === file.id ? '读取中…' : '预览前 20 行' }}
            </button>
          </li>
        </ul>
        <div v-if="preview" class="notebook-data-preview">
          <h5>预览：/course/{{ preview.file.path }}<template v-if="preview.total_rows != null"> · 共 {{ preview.total_rows }} 行</template></h5>
          <p v-if="previewError" role="alert" class="lab-error">{{ previewError }}</p>
          <table v-if="preview.columns?.length" class="notebook-data-table">
            <thead><tr><th v-for="column in preview.columns" :key="column">{{ column }}</th></tr></thead>
            <tbody><tr v-for="(row, index) in preview.rows || []" :key="index"><td v-for="(value, columnIndex) in row" :key="columnIndex">{{ value }}</td></tr></tbody>
          </table>
          <p v-if="preview.truncated" class="lab-muted">仅展示前 {{ preview.rows?.length || 0 }} 行，完整数据请下载后查看。</p>
        </div>
        <p v-if="previewError && !preview" role="alert" class="lab-error">{{ previewError }}</p>

        <details class="notebook-data-examples">
          <summary>可复制的读取示例</summary>
          <div v-for="item in fileExamples" :key="item.file.id" class="notebook-data-example">
            <div class="lab-heading">
              <strong>/course/{{ item.file.path }}</strong>
              <button class="btn btn-ghost btn-sm" type="button" @click="copyExample(item.example)">{{ copiedKey === item.example.code ? '已复制' : '复制示例' }}</button>
            </div>
            <pre>{{ item.example.code }}</pre>
          </div>
        </details>

        <div v-if="pathSuggestions.length" class="notebook-data-paths" role="note">
          <h5>旧相对路径修改建议</h5>
          <p class="lab-muted">检测到 Notebook 中使用相对路径读取数据。建议改为只读的 /course 路径，确认后应用到对应单元格：</p>
          <div v-for="suggestion in pathSuggestions" :key="`${suggestion.cell_id}-${suggestion.from}`" class="notebook-data-path-suggestion">
            <div class="path-diff">
              <code class="from">{{ suggestion.from }}</code>
              <span aria-hidden="true">→</span>
              <code class="to">{{ suggestion.to }}</code>
            </div>
            <span class="lab-muted">单元格 {{ suggestion.cell_id }}</span>
            <button class="btn btn-secondary btn-sm" type="button" :disabled="disabled" @click="applySuggestion(suggestion)">应用建议</button>
          </div>
        </div>
        <p v-else-if="dataFiles.length && cells.length" class="lab-muted">未检测到与数据清单匹配的旧相对路径，Notebook 读取路径无需调整。</p>
      </div>
    </template>
  </section>
</template>
<style scoped>
.notebook-data-panel { margin-block: var(--space-3); min-width: 0; }
.notebook-data-detail { margin-top: var(--space-3); }
.notebook-data-files { list-style: none; padding: 0; margin: var(--space-2) 0; display: flex; flex-direction: column; gap: var(--space-1); }
.notebook-data-file { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); font-size: var(--text-xs); }
.notebook-data-file code { overflow-wrap: anywhere; }
.notebook-data-preview { margin-block: var(--space-3); }
.notebook-data-table { width: 100%; border-collapse: collapse; font-size: var(--text-xs); }
.notebook-data-table th, .notebook-data-table td { border: 1px solid var(--border); padding: var(--space-1) var(--space-2); text-align: left; }
.notebook-data-examples, .notebook-data-paths { margin-block: var(--space-3); }
.notebook-data-example { margin-block: var(--space-2); }
.notebook-data-example pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--surface-subtle); padding: var(--space-2); border-radius: var(--radius-sm); font-family: var(--font-mono); font-size: var(--text-xs); }
.notebook-data-path-suggestion { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); padding: var(--space-2) 0; border-bottom: 1px dashed var(--border); }
.path-diff { display: inline-flex; align-items: center; gap: var(--space-1); font-family: var(--font-mono); font-size: var(--text-xs); }
.path-diff .from { color: var(--danger); }
.path-diff .to { color: var(--success); }
.hidden-input { position: absolute; width: 1px; height: 1px; opacity: 0; }
</style>
