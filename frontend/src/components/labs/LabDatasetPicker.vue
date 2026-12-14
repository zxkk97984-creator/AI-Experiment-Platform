<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useDatasetCatalog } from './useDatasetCatalog.js'
import { labsAPI } from '../../api/labs.js'
import { useAppStore } from '../../stores/app.js'
import { errorMessage, isActive, statusLabel } from './labHelpers.js'
const selected = defineModel({ type: Number, default: null })
const props = defineProps({ taskType: { type: String, required: true } })
const app = useAppStore()
const uploading = ref(false)
const error = ref('')
const upload = ref(null)
const name = ref('')
const target = ref('label')
const idColumn = ref('sample_id')
const split = ref('')
const seed = ref(42)
const { datasets, loading, listError, nextPage, load, retryList } = useDatasetCatalog(async params => {
  const { data } = await labsAPI.listDatasets(params)
  const id = selected.value
  if (params.page === 1 && id && !data.items.some(d => d.id === id)) {
    const response = await labsAPI.getDataset(id)
    if (selected.value === id) return { ...data, items: [...data.items, response.data] }
  }
  return data
})
const options = computed(() => {
  const ready = datasets.value.filter(d => d.task_type === props.taskType && d.status === 'ready')
  const current = upload.value
  if (current?.status === 'ready' && current.task_type === props.taskType && !ready.some(d => d.id === current.id)) {
    return [current, ...ready]
  }
  return ready
})
let timer
let disposed = false
let polls = 0
let pollRequest = 0
let selectionRevision = 0
let uploadSelection = 0
watch([selected, () => props.taskType], () => { selectionRevision++ })
async function poll() {
  clearTimeout(timer)
  if (disposed || !upload.value || polls++ >= 360) return
  const request = ++pollRequest
  error.value = ''
  try {
    const { data } = await labsAPI.getDataset(upload.value.id)
    if (disposed || request !== pollRequest) return
    upload.value = data
    if (data.status === 'ready') {
      const select = uploadSelection === selectionRevision && data.task_type === props.taskType
      if (select) selected.value = data.id
      app.showToast(select ? '数据集校验完成，已选择该版本' : '数据集校验完成，已保留当前设置', 'success')
      await load()
    } else if (isActive(data.status)) timer = setTimeout(poll, 5000)
  } catch (e) {
    if (!disposed && request === pollRequest) error.value = errorMessage(e, '数据集状态加载失败，可手动刷新')
  }
}
async function onUpload(event) {
  const file = event.target.files?.[0]
  if (!file) return
  uploading.value = true
  pollRequest++
  upload.value = null
  uploadSelection = selectionRevision
  error.value = ''
  clearTimeout(timer)
  try {
    upload.value = (await labsAPI.uploadDataset(file, name.value.trim() || file.name, props.taskType, {
      target_column: target.value, id_column: idColumn.value, split_column: split.value.trim() || null, seed: seed.value,
    })).data
    polls = 0
    await poll()
  } catch (e) { error.value = errorMessage(e, '数据集上传失败') }
  finally { uploading.value = false; event.target.value = '' }
}
onBeforeUnmount(() => { disposed = true; clearTimeout(timer) })
</script>
<template>
  <div>
    <label class="lab-field">数据集版本<select v-model="selected"><option :value="null">请选择已校验的数据集</option><option v-for="d in options" :key="d.id" :value="d.id">{{ d.name }} · 版本 #{{ d.id }}</option></select></label>
    <button v-if="nextPage" :disabled="loading" class="btn btn-ghost btn-sm" type="button" @click="load(nextPage)">加载更多数据集</button>
    <details><summary>上传新数据集</summary>
      <p class="lab-muted">CSV 支持自动划分；已划分数据可将 train.csv、validation.csv、test.csv 打包为 ZIP。图像支持按类别分目录，或使用 labels.csv（sample_id、image_path、label、split）。默认最大 500 MiB。</p>
      <div class="lab-grid">
        <label class="lab-field">数据集名称<input v-model="name" maxlength="160" placeholder="例如：花卉分类入门" /></label>
        <label class="lab-field">标签列<input v-model="target" placeholder="label" /></label>
        <label class="lab-field">样本编号列<input v-model="idColumn" placeholder="sample_id" /></label>
        <label class="lab-field">划分列（可选）<input v-model="split" placeholder="留空时固定随机划分" /></label>
        <label class="lab-field">随机种子<input v-model.number="seed" type="number" min="0" /></label>
      </div>
      <label class="lab-field">选择 CSV 或 ZIP<input type="file" accept=".csv,.zip" :disabled="uploading" @change="onUpload" /></label>
      <p v-if="uploading" role="status">上传中，请保持页面打开…</p>
      <div v-if="upload" class="lab-notice" role="status">
        {{ upload.name }}：{{ statusLabel(upload.status) }}
        <p v-if="upload.error">{{ upload.error }}</p>
        <button v-if="isActive(upload.status)" class="btn btn-ghost btn-sm" type="button" @click="polls = 0; poll()">刷新校验状态</button>
      </div>
    </details>
    <p v-if="error" role="alert" class="lab-error">{{ error }}</p>
    <p v-if="listError" role="alert" class="lab-error">{{ listError }} <button type="button" class="btn btn-ghost btn-sm" @click="retryList">重试</button></p>
    <p class="lab-muted">训练集与公开验证集提供给学生；最终测试标签由平台独立保管。</p>
  </div>
</template>
