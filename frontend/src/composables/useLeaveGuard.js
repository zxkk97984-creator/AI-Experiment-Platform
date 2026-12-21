import { reactive, readonly } from 'vue'
import { registerSessionResetter } from '../stores/authSessionBoundary.js'

// Shared in-memory draft registry for teacher, admin, and student workspaces.
// Sensitive values must never be registered here; entries only expose dirty/save callbacks.
const sources = new Map()
const state = reactive({
  open: false,
  busy: false,
  error: '',
  actionLabel: '',
  pending: null,
  dirtyLabels: [],
})

export function registerDraftSource(id, source) {
  sources.set(id, source)
  return () => {
    if (sources.get(id) === source) sources.delete(id)
  }
}

export function clearDraftSources() {
  sources.clear()
  state.open = false
  state.pending = null
  state.busy = false
  state.error = ''
  state.actionLabel = ''
  state.dirtyLabels = []
}

registerSessionResetter(() => clearDraftSources())

export function requestNavigation(navigate, { actionLabel = '离开当前页面' } = {}) {
  const dirty = [...sources.values()].filter(source => {
    try { return Boolean(source.isDirty?.()) } catch { return true }
  })
  if (!dirty.length) {
    Promise.resolve().then(navigate).catch(() => {})
    return true
  }
  state.pending = { navigate, dirty }
  state.actionLabel = actionLabel
  state.dirtyLabels = dirty.map(source => source.label || '当前编辑内容')
  state.error = ''
  state.open = true
  return false
}

export function cancelPendingLeave() {
  if (state.busy) return
  state.open = false
  state.pending = null
  state.error = ''
  state.dirtyLabels = []
}

export function discardAndLeave() {
  if (state.busy || !state.pending) return
  const { navigate } = state.pending
  state.open = false
  state.pending = null
  state.error = ''
  state.dirtyLabels = []
  Promise.resolve().then(navigate).catch(() => {})
}

export async function saveDirtyAndLeave() {
  if (state.busy || !state.pending) return
  const { dirty, navigate } = state.pending
  if (dirty.some(source => typeof source.save !== 'function')) {
    state.error = '存在无法自动保存的草稿，请先回到内容处手动保存，或选择放弃后离开。'
    return
  }
  state.busy = true
  state.error = ''
  try {
    for (const source of dirty) await source.save()
    state.busy = false
    state.open = false
    state.pending = null
    state.dirtyLabels = []
    Promise.resolve().then(navigate).catch(() => {})
  } catch (error) {
    state.busy = false
    state.error = error?.response?.data?.detail?.message || error?.message || '保存失败，草稿已保留，请修正后重试。'
  }
}

export function hasDirtyDrafts() {
  return [...sources.values()].some(source => {
    try { return Boolean(source.isDirty?.()) } catch { return true }
  })
}

export function canSavePending() {
  return Boolean(state.pending?.dirty.every(source => typeof source.save === 'function'))
}

export function useLeaveGuard() {
  return {
    state: readonly(state),
    registerDraftSource,
    clearDraftSources,
    hasDirtyDrafts,
    requestNavigation,
    cancelPendingLeave,
    discardAndLeave,
    saveDirtyAndLeave,
    canSavePending,
  }
}
