import { computed, onScopeDispose, reactive, ref } from 'vue'
import { useAppStore } from '../stores/app.js'

function sameIds(ids, saved = []) {
  const expected = new Set(saved.map(Number))
  return ids.length === expected.size && ids.every(id => expected.has(Number(id)))
}

// CSV 直接写入服务端，题目刷新可能重新挂载选择器，故由编辑页持有锁直至读回最新学生 ID。
export function useTaskAudienceImport(task, api, whitelistIds, excludedIds) {
  const app = useAppStore()
  const importing = ref('')
  const refreshFailed = ref(false)
  const report = ref(null)
  const blocked = computed(() => Boolean(importing.value || refreshFailed.value))
  const dirty = computed(() => !sameIds(whitelistIds.value, task.value?.whitelist_student_ids)
    || !sameIds(excludedIds.value, task.value?.excluded_student_ids))

  let disposed = false
  onScopeDispose(() => { disposed = true })

  async function refresh() {
    const id = task.value.id
    importing.value = report.value.kind
    refreshFailed.value = false
    try {
      const { data } = await api.get(id)
      if (disposed || task.value?.id !== id) return
      const { whitelist_student_ids: included, excluded_student_ids: excluded } = data
      if (data.id !== id || !Array.isArray(included) || !Array.isArray(excluded)) throw new Error('Missing task audience')
      // 只更新名单，不重置题目、截止时间、考试设置等未保存草稿。
      task.value = { ...task.value, whitelist_student_ids: included, excluded_student_ids: excluded }
      whitelistIds.value = [...included]
      excludedIds.value = [...excluded]
      app.showToast(report.value.summary, report.value.type)
    } catch {
      if (disposed || task.value?.id !== id) return
      refreshFailed.value = true
      app.showToast('名单刷新失败，请重试刷新后再保存或发布', 'error')
    } finally {
      importing.value = ''
    }
  }

  async function upload(kind, file) {
    if (blocked.value || dirty.value || task.value?.status !== 'draft') return
    const id = task.value.id
    importing.value = kind
    report.value = null
    const label = kind === 'include' ? '白名单' : '排除名单'
    try {
      const { data } = await api.importAudienceStudents(id, kind, file)
      if (disposed || task.value?.id !== id) return
      const { created = 0, updated = 0, skipped = 0, errors = [] } = data
      const accepted = created + updated
      const status = !accepted ? '未导入任何学生' : skipped ? '部分导入' : '导入完成'
      const summary = `${label}${status}：新增 ${created}，更新 ${updated}，跳过 ${skipped}`
      const type = !accepted || skipped ? 'warning' : 'success'
      report.value = { kind, summary, type, errors }
      if (accepted) await refresh()
      else app.showToast(summary, type)
    } catch (error) {
      if (disposed || task.value?.id !== id) return
      if (!error.response || error.response.status >= 500) {
        // 无法判断服务端是否已写入，不自动重传。
        report.value = { kind, summary: `${label}导入结果无法确认，请核对名单后再操作。`, type: 'warning', errors: [] }
        await refresh()
        return
      }
      const summary = error.response.data?.detail?.message || '导入失败，请检查 CSV 文件'
      report.value = { kind, summary, type: 'error', errors: [] }
      app.showToast(summary, 'error')
    } finally {
      importing.value = ''
    }
  }

  return reactive({ importing, blocked, dirty, report, refreshFailed, upload, refresh })
}
