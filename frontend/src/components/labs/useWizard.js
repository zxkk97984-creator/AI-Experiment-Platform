import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { labsAPI } from '../../api/labs.js'

export function useWizard(props, config, emit) {
  const step = ref(0), mode = ref('manual'), status = ref(''), conflict = ref(null)
  const base = ref(null)
  const auto = computed(() => !props.wizard || mode.value === 'auto')
  const steps = computed(() => auto.value
    ? ['实验任务','运行环境','评分标准','分关设置','确认与试跑']
    : ['实验任务','运行环境','确认发布'])
  const args = [props.kind, props.entryId]
  let ready = false, revision = 0, timer, saving, previous
  const snapshot = () => JSON.stringify({ step: step.value, mode: mode.value, config: config.value,
    policy: props.policy, allowed: props.allowed, base: base.value })
  function restore(data, published) {
    const s = data.state
    ready = false
    revision = data.revision
    base.value = data.current || 0
    mode.value = published?.template_version_id === data.current ? 'auto' : 'manual'
    if (s.config) {
      config.value = s.config
      step.value = s.step
      mode.value = s.mode
      emit('restore', s)
      if (s.base !== base.value) {
        status.value = '发布版本已变化，请核对草稿'
        conflict.value = data
      }
    }
    previous = snapshot()
    ready = true
  }
  async function flush(clear = false) {
    clearTimeout(timer)
    if (!ready || conflict.value) return false
    if (saving) {
      if (!await saving) return false
      return flush(clear)
    }
    const raw = snapshot()
    if (!clear && raw === previous) {
      status.value = '已自动保存'
      emit('pending', false)
      return true
    }
    status.value = '保存中…'
    saving = labsAPI.saveWizard(...args, {revision, state: clear ? {} : JSON.parse(raw)})
      .then(({data}) => {
        revision = data.revision
        previous = raw
        if (snapshot() === raw) {
          status.value = clear ? '已发布' : '已自动保存'
          emit('pending', false)
        }
        return true
      }).catch(async e => {
        status.value = '保存失败，输入已保留'
        if (e.response?.status === 409) {
          status.value = '其他设备已更新，请核对'
          try { conflict.value = (await labsAPI.wizard(...args)).data } catch { status.value = '读取冲突失败' }
        }
        return false
      }).finally(() => { saving = null })
    return saving
  }
  function resolveConflict(remote) {
    const data = conflict.value
    conflict.value = null
    if (remote) {
      restore(data, null)
      status.value = '已载入服务器草稿'
      emit('pending', false)
    } else {
      revision = data.revision
      base.value = data.current || 0
      previous = ''
      flush()
    }
  }
  // 在途请求可能把服务器改成中间值。即使用户改回上次保存的内容，
  // 也要让 flush 等待新修订号，再比较最终快照，避免撤回的内容丢失。
  const needsFlush = () => ready && !conflict.value && (saving || snapshot() !== previous)
  watch(snapshot, () => {
    if (!needsFlush()) return
    clearTimeout(timer)
    status.value = '待保存'
    emit('pending', true)
    timer = setTimeout(() => flush(), 650)
  })
  watch(step, () => { if (needsFlush()) flush() })
  watch(mode, () => { if (step.value >= steps.value.length) step.value = 0 })
  onBeforeUnmount(() => { if (needsFlush()) flush() })
  function discard() {
    ready = false
    clearTimeout(timer)
    emit('pending', false)
  }
  return {step, mode, auto, steps, status, conflict, discard, flush, restore, resolveConflict, base}
}
