import { onBeforeUnmount, onMounted, ref } from 'vue'
import { errorMessage } from './labHelpers.js'

// Page boundaries count all server rows, not just ready versions of the selected task type.
// A separately fetched selection must not consume a page slot.
export function useDatasetCatalog(fetchPage) {
  const datasets = ref([])
  const loading = ref(false)
  const listError = ref('')
  const nextPage = ref(null)
  const failedPage = ref(1)
  let generation = 0

  async function load(page = 1) {
    const request = ++generation
    loading.value = true
    listError.value = ''
    try {
      const data = await fetchPage({ page, page_size: 100 })
      if (request !== generation) return
      const versions = new Map((page > 1 ? datasets.value : []).map(d => [d.id, d]))
      for (const item of data.items || []) versions.set(item.id, item)
      datasets.value = [...versions.values()]
      nextPage.value = page * (data.page_size || 100) < data.total ? page + 1 : null
    } catch (cause) {
      if (request !== generation) return
      listError.value = errorMessage(cause, '数据集列表加载失败')
      failedPage.value = page
    } finally {
      if (request === generation) loading.value = false
    }
  }
  onMounted(() => load())
  onBeforeUnmount(() => { generation++ })
  return { datasets, loading, listError, nextPage, load, retryList: () => load(failedPage.value) }
}
