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
    <h3>公开教学数据</h3>
    <p class="data-hint">{{ NOTEBOOK_DATA_HINT }}</p>
    <details v-for="dataset in visible" :key="dataset.id" class="data-dataset">
      <summary>{{ dataset.name }}（{{ datasetFiles(dataset).length }} 个文件）</summary>
      <ul class="data-file-list">
        <li v-for="file in datasetFiles(dataset)" :key="fileKey(dataset, file)" class="data-file">
          <code>{{ coursePath(file) }}</code>
          <span v-if="file.size_bytes" class="data-size">{{ formatBytes(file.size_bytes) }}</span>
          <span v-if="isImageDataFile(file.path)" class="data-tag">图片</span>
          <button class="btn btn-ghost btn-sm" type="button" @click="copyText(exampleFor(file).code, fileKey(dataset, file))">
            {{ copiedKey === fileKey(dataset, file) ? '已复制' : '复制读取示例' }}
          </button>
          <button v-if="canDownload(file)" class="btn btn-ghost btn-sm" type="button" :disabled="downloadingId === fileKey(dataset, file)" @click="download(dataset, file)">
            {{ downloadingId === fileKey(dataset, file) ? '下载中…' : '下载' }}
          </button>
          <pre class="data-example">{{ exampleFor(file).code }}</pre>
        </li>
      </ul>
    </details>
  </section>
</template>
<style scoped>
.notebook-data-files { margin-block: var(--space-3); padding: var(--space-3); border: 1px solid var(--border); border-left: 3px solid var(--accent); border-radius: var(--radius-md); background: var(--surface); }
.notebook-data-files h3 { margin: 0 0 var(--space-2); font-size: var(--text-md); }
.data-hint { margin: 0 0 var(--space-2); color: var(--muted); font-size: var(--text-xs); }
.data-dataset { margin-block: var(--space-2); }
.data-dataset summary { cursor: pointer; font-weight: 600; font-size: var(--text-sm); }
.data-file-list { list-style: none; padding: 0; margin: var(--space-2) 0 0; display: flex; flex-direction: column; gap: var(--space-2); }
.data-file { display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2); font-size: var(--text-xs); }
.data-file code { overflow-wrap: anywhere; color: var(--accent); font-family: var(--font-mono); }
.data-size, .data-tag { color: var(--muted); font-size: var(--text-xs); }
.data-tag { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 0 4px; }
.data-example { flex-basis: 100%; margin: 0; padding: var(--space-2); background: var(--surface-subtle); border-radius: var(--radius-sm); font-family: var(--font-mono); font-size: var(--text-xs); white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
