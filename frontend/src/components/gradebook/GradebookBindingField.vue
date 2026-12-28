<script setup>
// 任务发布时的「计入课程总评 + 分类」控件：默认勾选并预选分类，教师可以取消或改分类。
// 分类列表来自班级成绩册；作业和考试保留内置分类兜底，实验重发必须确认当前班级的实际绑定。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { gradebookAPI } from '../../api/gradebook.js'
import GradebookImpactDialog from '../teacher/gradebook/GradebookImpactDialog.vue'
import { preflightFromError, requestGradebookPreflight } from '../teacher/gradebook/preflight.js'

const props = defineProps({
  modelValue: { type: Object, default: () => ({ enabled: true, category_key: null }) },
  offeringId: { type: [Number, String], default: null },
  defaultKey: { type: String, default: 'regular' },
  // 「其他」类型考试必须由教师显式选择分类，此时不自动预选。
  requireChoice: { type: Boolean, default: false },
  kind: { type: String, default: '' },
  source: { type: [Number, String], default: null },
  published: Boolean,
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'ready', 'load-error', 'saving'])

const FALLBACK = [
  { key: 'regular', title: '平时成绩' },
  { key: 'labs', title: '实验成绩' },
  { key: 'midterm', title: '期中成绩' },
  { key: 'final', title: '期末成绩' },
]
const categories = ref(FALLBACK)
const enabled = computed(() => props.modelValue?.enabled !== false)
const selected = computed(() => props.modelValue?.category_key || '')
const mustChoose = computed(() => props.requireChoice || (
  props.kind === 'experiment' && !categories.value.some(item => item.key === props.defaultKey)
))

function publishValue(key) {
  emit('update:modelValue', { enabled: true, category_key: key })
}

const saving = ref(false)
const notice = ref('')
const bindingId = ref(null)
const bindingDialog = ref(null)
let originalBinding = null
let ticket = 0
const dialogState = computed(() => bindingDialog.value ? {
  title: '变更计分归属？',
  confirmText: '确认变更',
  warningText: '确认后成绩册草稿会按新的计分归属重算；受影响的人工录入将不再计入当前草稿。原始成绩、官方版本与历史归档不受影响。',
  ...bindingDialog.value,
  busy: saving.value,
} : {})
const bindingPayload = () => ({ enabled: enabled.value, category_key: enabled.value ? (selected.value || null) : null })

async function submitBinding(payload, confirmation = '') {
  if (saving.value || props.disabled) return
  const current = ticket
  saving.value = true
  emit('saving', true)
  try {
    const body = { ...payload, ...(confirmation ? { confirmation } : {}) }
    await gradebookAPI.changeBinding(props.offeringId, props.kind, bindingId.value, body)
    if (current !== ticket) return
    notice.value = '已更新成绩簿草稿，请核对栏目比例'
    originalBinding = { ...payload }
    bindingDialog.value = null
  } catch (e) {
    if (current !== ticket) return
    const server = preflightFromError(e)
    if (server && server.confirmation) {
      const wasServer = bindingDialog.value?.stage === 'server'
      bindingDialog.value = {
        payload, stage: 'server', confirmation: server.confirmation, expiresAt: server.expiresAt || '',
        impact: server,
        error: wasServer ? '预检令牌可能已过期或计分归属已变化，服务端尚未保存。已更新预检结果，请重新核对后确认。' : '',
      }
      return
    }
    notice.value = e.response?.data?.detail?.message || '保存失败，请刷新重试'
    bindingDialog.value = null
  }
  finally {
    if (current === ticket) {
      saving.value = false
      emit('saving', false)
    }
  }
}
// 已发布或存在人工录入的绑定变更需要服务端预检令牌；预检不可用时直接提交，再由 409 令牌兜底确认。
async function requestBindingSave() {
  if (saving.value || props.disabled) return
  const payload = bindingPayload()
  notice.value = ''
  if (originalBinding && originalBinding.enabled === payload.enabled
    && (originalBinding.category_key || null) === (payload.category_key || null)) {
    notice.value = '计分归属没有变化'
    return
  }
  const current = ticket
  saving.value = true
  emit('saving', true)
  let preflight
  try {
    preflight = await requestGradebookPreflight('binding', props.offeringId, payload, { bindingKind: props.kind, sourceId: bindingId.value })
  } catch (e) {
    if (current !== ticket) return
    notice.value = e.response?.data?.detail?.message || '保存失败，请刷新重试'
    saving.value = false
    emit('saving', false)
    return
  }
  if (current !== ticket) return
  saving.value = false
  emit('saving', false)
  if (preflight && preflight.requiresConfirmation && preflight.confirmation) {
    bindingDialog.value = {
      payload, stage: 'server', confirmation: preflight.confirmation, expiresAt: preflight.expiresAt || '',
      impact: preflight, error: '',
    }
    return
  }
  await submitBinding(payload)
}
function confirmBindingDialog() {
  const dialog = bindingDialog.value
  if (!dialog || saving.value) return
  void submitBinding(dialog.payload, dialog.confirmation || '')
}
function cancelBindingDialog() {
  if (saving.value) return
  bindingDialog.value = null
}
async function load() {
  const current = ++ticket
  if (saving.value) {
    saving.value = false
    emit('saving', false)
  }
  bindingId.value = null
  originalBinding = null
  bindingDialog.value = null
  notice.value = ''
  if (props.offeringId) {
    try {
      const result = await gradebookAPI.bindingOptions(props.offeringId)
      if (current !== ticket) return
      if (props.kind === 'experiment' && (!Array.isArray(result.data?.bindings) || !Array.isArray(result.data?.categories))) {
        emit('load-error')
        return
      }
      const bound = result.data?.bindings?.find(b => b.kind === props.kind &&
        (b.kind === 'experiment' ? b.entry === props.source : b.id === Number(props.source)))
      bindingId.value = bound?.id || (props.kind !== 'experiment' ? Number(props.source) : null)
      categories.value = result.data?.categories?.length ? result.data.categories : FALLBACK
      if (bound || props.published) {
        const category = bound?.category_key || (mustChoose.value ? null : props.defaultKey) || null
        emit('update:modelValue', { enabled: !!bound?.enabled, category_key: category })
        if (bound) originalBinding = { enabled: !!bound.enabled, category_key: bound.category_key || null }
      } else if (props.kind === 'experiment') publishValue(mustChoose.value ? null : props.defaultKey)
      if (props.kind === 'experiment') emit('ready')
      if (bound || props.published || props.kind === 'experiment') return
    } catch {
      if (current !== ticket) return
      // 实验重发会一并写入计分归属，不能把加载失败误认为未绑定。
      if (props.kind === 'experiment') { emit('load-error'); return }
      categories.value = FALLBACK
    }
  } else {
    categories.value = FALLBACK
  }
  // 预选分类：优先沿用上级已选/任务默认分类，分类被删除时回落到第一个可用分类。
  selectPreferred(props.modelValue?.category_key || props.defaultKey)
}

function enableBinding() {
  // 重新计入时沿用预选规则；默认分类可能已被教师删除。
  const preferred = selected.value || (mustChoose.value ? null : props.defaultKey)
  const fallback = mustChoose.value ? null : categories.value[0]?.key || null
  publishValue(categories.value.some(item => item.key === preferred) ? preferred : fallback)
}

function selectPreferred(preferred) {
  if (props.requireChoice && !categories.value.some(item => item.key === preferred)) return
  const key = categories.value.some(item => item.key === preferred) ? preferred : categories.value[0]?.key || null
  if (enabled.value && key !== props.modelValue?.category_key) publishValue(key)
}

// 任务默认分类随「考试类型」等条件变化：教师没有手动改过时才跟随更新。
let lastDefaultKey = props.defaultKey
watch(() => props.defaultKey, key => {
  const followsDefault = !props.modelValue?.category_key || props.modelValue.category_key === lastDefaultKey
  lastDefaultKey = key
  if (!followsDefault) return
  if (!key && props.requireChoice) {
    if (props.modelValue?.category_key) emit('update:modelValue', { enabled: true, category_key: null })
    return
  }
  selectPreferred(key)
})
watch(() => props.requireChoice, () => selectPreferred(props.modelValue?.category_key || props.defaultKey))

watch(() => [props.offeringId, props.source, props.published], load)
onMounted(load)
onBeforeUnmount(() => { ++ticket })
</script>

<template>
  <fieldset class="binding-field" :disabled="disabled || saving">
    <legend>课程总评</legend>
    <label class="binding-toggle">
      <input type="checkbox" :checked="enabled" :disabled="disabled"
             @change="enabled ? emit('update:modelValue', { enabled: false, category_key: null }) : enableBinding()" />
      计入课程总评
    </label>
    <label v-if="enabled" class="binding-category">计入分类
      <DsSelect :model-value="selected" :disabled="disabled" aria-label="计入课程总评的分类"
                @update:model-value="publishValue($event)">
        <option v-if="mustChoose" value="" disabled>请选择分类</option>
        <option v-for="item in categories" :key="item.key" :value="item.key">{{ item.title }}</option>
      </DsSelect>
    </label>
    <button v-if="bindingId && (published || kind === 'experiment')" type="button" class="btn btn-secondary" :disabled="saving || (enabled && !selected)" @click="requestBindingSave">保存计分归属</button>
    <small v-if="notice" role="status">{{ notice }}</small>
    <small class="account-muted">不计入的发布不会出现在班级成绩册；计入后仍可在成绩册中调整栏目与比例。</small>
  </fieldset>
  <GradebookImpactDialog :model-value="Boolean(bindingDialog)" :state="dialogState" @confirm="confirmBindingDialog" @cancel="cancelBindingDialog" />
</template>

<style scoped>
.binding-field { display: flex; flex-wrap: wrap; align-items: end; gap: 12px; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
.binding-field legend { padding: 0 6px; font-size: 12px; color: var(--muted); }
.binding-toggle { display: flex; align-items: center; gap: 6px; font-size: 14px; }
.binding-category { display: grid; gap: 6px; min-width: 180px; }
.binding-field small { flex-basis: 100%; }
</style>
