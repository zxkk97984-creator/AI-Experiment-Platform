<script setup>
import { computed, ref } from 'vue'
import { labProgressionAPI } from '../../api/labProgression.js'
import { useAppStore } from '../../stores/app.js'
import {
  datasetReadExample,
  formatBytes,
  isImageDataFile,
  NOTEBOOK_DATA_HINT,
  progressionErrorMessage,
} from '../labs/labProgressionHelpers.js'

const props = defineProps({
  datasets: { type: Array, default: () => [] },
})
const app = useAppStore()
const copiedKey = ref('')
const downloadingId = ref(null)
const visible = computed(() => props.datasets || [])

function fileKey(dataset, file) {
  return `${dataset.id}:${file.id ?? file.path}`
}
function canDownload(file) {
  return file.id != null
}
function exampleFor(file) {
  return datasetReadExample(file)
}
function coursePath(file) {
  return file.course_path || `/course/${String(file.path || '').replace(/^\.?\//, '')}`
}
function datasetFiles(dataset) {
  return dataset.files || []
}

async function copyText(text, key) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
    } else {
      const area = document.createElement('textarea')
      area.value = text
      document.body.appendChild(area)
      area.select()
      document.execCommand?.('copy')
      area.remove()
    }
    copiedKey.value = key
    app.showToast('读取示例已复制，可粘贴到 Notebook 单元格', 'success')
  } catch {
    app.showToast('复制失败，请手动选择代码复制', 'warning')
  }
}

async function download(dataset, file) {
  if (downloadingId.value) return
  downloadingId.value = `${dataset.id}:${file.id}`
  try {
    const response = await labProgressionAPI.getNotebookDatasetFile(dataset.id, file.id)
    const url = URL.createObjectURL(response.data)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = file.path?.split('/').pop() || 'dataset-file'
    document.body.appendChild(anchor)
    anchor.click()
    anchor.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch (cause) {
    app.showToast(progressionErrorMessage(cause, '下载数据文件失败'), 'error')
  } finally {
    downloadingId.value = null
  }
}
</script>

<template>
  <section v-if="visible.length" class="notebook-data-files" aria-label="公开教学数据">
    <h3 class="data-heading">公开教学数据</h3>
    <p class="data-hint">{{ NOTEBOOK_DATA_HINT }}</p>
    <details v-for="dataset in visible" :key="dataset.id" class="data-dataset">
      <summary>{{ dataset.name }}（{{ datasetFiles(dataset).length }} 个文件）</summary>
      <ul class="data-file-list">
        <li v-for="file in datasetFiles(dataset)" :key="fileKey(dataset, file)" class="data-file">
          <div class="data-file-row">
            <code class="data-path">{{ coursePath(file) }}</code>
            <span v-if="file.size_bytes" class="data-size">{{ formatBytes(file.size_bytes) }}</span>
            <span v-if="isImageDataFile(file.path)" class="data-tag">图片</span>
            <div class="data-file-actions">
              <button
                class="ws-btn ws-btn-sm ws-btn-text"
                type="button"
                @click="copyText(exampleFor(file).code, fileKey(dataset, file))"
              >
                {{ copiedKey === fileKey(dataset, file) ? '已复制' : '复制读取示例' }}
              </button>
              <button
                v-if="canDownload(file)"
                class="ws-btn ws-btn-sm ws-btn-ghost"
                type="button"
                :disabled="downloadingId === fileKey(dataset, file)"
                @click="download(dataset, file)"
              >
                {{ downloadingId === fileKey(dataset, file) ? '下载中…' : '下载' }}
              </button>
            </div>
          </div>
          <pre class="data-example">{{ exampleFor(file).code }}</pre>
        </li>
      </ul>
    </details>
  </section>
</template>

<style scoped>
.notebook-data-files {
  margin-top: 20px;
  padding-top: 16px;
  border-top: 1px solid var(--ws-border, var(--border));
  min-width: 0;
}

.data-heading {
  margin: 0 0 6px;
  font-family: var(--ws-font-title, var(--font-display));
  font-size: 15px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.data-hint {
  margin: 0 0 10px;
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
  line-height: 1.55;
}

.data-dataset {
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  padding: 8px 12px;
  background: var(--ws-canvas, var(--surface));
}

.data-dataset + .data-dataset {
  margin-top: 8px;
}

.data-dataset summary {
  cursor: pointer;
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink, var(--fg));
}

.data-file-list {
  list-style: none;
  padding: 0;
  margin: 10px 0 2px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.data-file {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--ws-border-soft, var(--border));
}

.data-file:first-child {
  padding-top: 0;
  border-top: 0;
}

.data-file-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  font-size: 12px;
}

.data-path {
  overflow-wrap: anywhere;
  color: var(--ws-primary, #136548);
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 12px;
}

.data-size {
  color: var(--ws-muted, var(--muted));
  font-family: var(--ws-font-mono, var(--font-mono));
  font-variant-numeric: tabular-nums;
}

.data-tag {
  padding: 0 5px;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  color: var(--ws-muted, var(--muted));
  font-size: 11px;
}

.data-file-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
}

.data-example {
  margin: 0;
  padding: 8px 10px;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-sidebar, #f7f7f3);
  color: var(--ws-ink, var(--fg));
  font-family: var(--ws-font-mono, var(--font-mono));
  font-size: 12px;
  line-height: 1.55;
  overflow-x: auto;
  max-width: 100%;
}
</style>
