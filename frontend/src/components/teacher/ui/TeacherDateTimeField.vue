<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import { DEFAULT_TEACHING_TIMEZONE, formatTeachingDateTime, fromTeachingLocal, parseTeachingInput, zonedParts } from '../../../utils/teacherTime.js'

const props = defineProps({
  modelValue: { type: String, default: null },
  id: { type: String, default: undefined },
  name: { type: String, default: undefined },
  placeholder: { type: String, default: '例如 2026-12-18 18:00' },
  disabled: { type: Boolean, default: false },
  clearable: { type: Boolean, default: true },
  invalid: { type: Boolean, default: false },
  ariaLabel: { type: String, default: '' },
  timeZone: { type: String, default: DEFAULT_TEACHING_TIMEZONE },
  optional: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue', 'change', 'error'])

const root = ref(null)
const input = ref(null)
const trigger = ref(null)
const popover = ref(null)
const open = ref(false)
const inputText = ref('')
const error = ref('')
const viewYear = ref(2026)
const viewMonth = ref(1)
const pendingDay = ref('')
const pendingTime = ref('09:00')
const placement = ref({})

const todayKey = () => {
  const p = zonedParts(new Date(), props.timeZone)
  return p ? `${p.year}-${String(p.month).padStart(2, '0')}-${String(p.day).padStart(2, '0')}` : ''
}
const weekLabels = ['一', '二', '三', '四', '五', '六', '日']
const monthLabel = computed(() => `${viewYear.value} 年 ${viewMonth.value} 月`)
const days = computed(() => {
  const first = new Date(Date.UTC(viewYear.value, viewMonth.value - 1, 1))
  const offset = (first.getUTCDay() + 6) % 7
  return Array.from({ length: 42 }, (_, index) => {
    const date = new Date(Date.UTC(viewYear.value, viewMonth.value - 1, 1 - offset + index))
    const key = `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, '0')}-${String(date.getUTCDate()).padStart(2, '0')}`
    return { key, day: date.getUTCDate(), month: date.getUTCMonth() + 1, outside: date.getUTCMonth() !== viewMonth.value - 1 }
  })
})

function syncFromModel() {
  if (!props.modelValue) { inputText.value = ''; return }
  inputText.value = formatTeachingDateTime(props.modelValue, { timeZone: props.timeZone })
}
function clearError() {
  error.value = ''
  emit('error', '')
}
function setError(message) {
  error.value = message
  emit('error', message)
}
function updatePosition() {
  if (!open.value || !trigger.value) return
  const rect = trigger.value.getBoundingClientRect()
  const edge = 12
  const width = Math.min(308, window.innerWidth - edge * 2)
  const estimated = 382
  const below = window.innerHeight - rect.bottom - edge
  const above = rect.top - edge
  const placeAbove = below < estimated && above > below
  placement.value = {
    position: 'fixed', left: `${Math.max(edge, Math.min(rect.left, window.innerWidth - width - edge))}px`, width: `${width}px`,
    top: placeAbove ? 'auto' : `${rect.bottom + 6}px`, bottom: placeAbove ? `${window.innerHeight - rect.top + 6}px` : 'auto',
    maxHeight: `${Math.max(280, Math.min(430, (placeAbove ? above : below) - 6))}px`, overflowY: 'auto',
  }
}
function syncPendingFromValueOrInput() {
  let parts = parseTeachingInput(inputText.value)
  if (!parts && props.modelValue) parts = zonedParts(new Date(props.modelValue), props.timeZone)
  const now = zonedParts(new Date(), props.timeZone)
  const chosen = parts || now
  viewYear.value = chosen.year
  viewMonth.value = chosen.month
  pendingDay.value = parts ? `${parts.year}-${String(parts.month).padStart(2, '0')}-${String(parts.day).padStart(2, '0')}` : ''
  pendingTime.value = parts ? `${String(parts.hour).padStart(2, '0')}:${String(parts.minute).padStart(2, '0')}` : '09:00'
}
function show() {
  if (props.disabled) return
  clearError()
  syncPendingFromValueOrInput()
  open.value = true
  document.addEventListener('pointerdown', onOutside, true)
  window.addEventListener('resize', updatePosition)
  window.addEventListener('scroll', updatePosition, true)
  nextTick(() => {
    updatePosition()
    const preferred = popover.value?.querySelector('.ta-date-day.is-selected')
      || popover.value?.querySelector('.ta-date-day.is-today')
      || popover.value?.querySelector('.ta-date-day:not(.is-outside)')
      || popover.value?.querySelector('.ta-date-day:not(:disabled)')
    preferred?.focus()
  })
}
function close({ restore = false } = {}) {
  if (!open.value) return
  open.value = false
  document.removeEventListener('pointerdown', onOutside, true)
  window.removeEventListener('resize', updatePosition)
  window.removeEventListener('scroll', updatePosition, true)
  if (restore) nextTick(() => trigger.value?.focus())
}
function onOutside(event) {
  if (!root.value?.contains(event.target) && !popover.value?.contains(event.target)) close()
}
function changeMonth(delta) {
  const next = new Date(Date.UTC(viewYear.value, viewMonth.value - 1 + delta, 1))
  viewYear.value = next.getUTCFullYear()
  viewMonth.value = next.getUTCMonth() + 1
  nextTick(() => popover.value?.querySelector('.ta-date-day:not(.is-outside)')?.focus())
}
function chooseDay(cell) {
  pendingDay.value = cell.key
  if (cell.outside) {
    const parts = cell.key.split('-').map(Number)
    viewYear.value = parts[0]
    viewMonth.value = parts[1]
    nextTick(() => popover.value?.querySelector(`[data-day="${cell.key}"]`)?.focus())
  }
}
function chooseToday() {
  const key = todayKey()
  const parts = key.split('-').map(Number)
  viewYear.value = parts[0]
  viewMonth.value = parts[1]
  pendingDay.value = key
  nextTick(() => popover.value?.querySelector(`[data-day="${key}"]`)?.focus())
}
function confirm() {
  if (!pendingDay.value) { setError('请选择日期，或直接输入完整日期和时分。'); return }
  const iso = fromTeachingLocal(`${pendingDay.value} ${pendingTime.value}`, props.timeZone)
  if (!iso) { setError('日期或时间无效，请检查后重试。'); return }
  clearError()
  emit('update:modelValue', iso)
  emit('change', iso)
  inputText.value = formatTeachingDateTime(iso, { timeZone: props.timeZone })
  close({ restore: true })
}
function clearValue() {
  clearError()
  inputText.value = ''
  emit('update:modelValue', null)
  emit('change', null)
  close({ restore: true })
}
function commitTyped() {
  const text = inputText.value.trim()
  if (!text) {
    if (props.optional || props.clearable) { clearValue(); return }
    setError('请填写日期和时间。')
    return
  }
  const parts = parseTeachingInput(text)
  if (!parts) { setError('请按“年-月-日 时:分”输入有效日期和时间，例如 2026-12-18 18:00。'); return }
  const iso = fromTeachingLocal(parts, props.timeZone)
  if (!iso) { setError('该时间在所选教学时区无效，请调整日期或时间。'); return }
  clearError()
  emit('update:modelValue', iso)
  emit('change', iso)
  inputText.value = formatTeachingDateTime(iso, { timeZone: props.timeZone })
}
function onInputKey(event) {
  if (event.key === 'ArrowDown' || event.key === 'F4') { event.preventDefault(); show() }
  else if (event.key === 'Enter') { event.preventDefault(); commitTyped() }
  else if (event.key === 'Escape' && open.value) { event.preventDefault(); event.stopPropagation(); close({ restore: true }) }
  else if (event.target?.isComposing) return
}
function onGridKey(event) {
  const focusDay = key => nextTick(() => popover.value?.querySelector(`[data-day="${key}"]`)?.focus())
  if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'PageUp', 'PageDown'].includes(event.key)) return
  event.preventDefault()
  const base = pendingDay.value ? new Date(`${pendingDay.value}T12:00:00Z`) : new Date(Date.UTC(viewYear.value, viewMonth.value - 1, 1))
  if (event.key === 'ArrowLeft') base.setUTCDate(base.getUTCDate() - 1)
  else if (event.key === 'ArrowRight') base.setUTCDate(base.getUTCDate() + 1)
  else if (event.key === 'ArrowUp') base.setUTCDate(base.getUTCDate() - 7)
  else if (event.key === 'ArrowDown') base.setUTCDate(base.getUTCDate() + 7)
  else if (event.key === 'Home') { const offset = (base.getUTCDay() + 6) % 7; base.setUTCDate(base.getUTCDate() - offset) }
  else if (event.key === 'PageUp') base.setUTCMonth(base.getUTCMonth() - 1)
  else if (event.key === 'PageDown') base.setUTCMonth(base.getUTCMonth() + 1)
  viewYear.value = base.getUTCFullYear()
  viewMonth.value = base.getUTCMonth() + 1
  pendingDay.value = `${base.getUTCFullYear()}-${String(base.getUTCMonth() + 1).padStart(2, '0')}-${String(base.getUTCDate()).padStart(2, '0')}`
  focusDay(pendingDay.value)
}

watch(() => props.modelValue, syncFromModel, { immediate: true })
watch(() => props.disabled, value => { if (value) close() })
onMounted(() => window.addEventListener('hashchange', close))
onBeforeUnmount(() => {
  close()
  window.removeEventListener('hashchange', close)
  document.removeEventListener('pointerdown', onOutside, true)
  window.removeEventListener('resize', updatePosition)
  window.removeEventListener('scroll', updatePosition, true)
})
</script>

<template>
  <div ref="root" class="ta-date-field">
    <div class="ta-date-control">
      <input :id="id" ref="input" v-model="inputText" class="ta-input" type="text" inputmode="numeric" autocomplete="off" :name="name" :placeholder="placeholder" :disabled="disabled" :aria-label="ariaLabel || undefined" :aria-invalid="invalid || Boolean(error) || undefined" :aria-describedby="error ? `${id || 'ta-date'}-error` : undefined" @input="clearError" @blur="commitTyped" @keydown="onInputKey" />
      <button ref="trigger" type="button" class="ta-icon-button" style="border:1px solid var(--ta-line-strong,#cfd5cf);min-width:40px;height:40px" :disabled="disabled" :aria-label="open ? '关闭日期选择器' : '打开日期选择器'" aria-haspopup="dialog" :aria-expanded="open" @click="open ? close({ restore: true }) : show()"><AppIcon name="calendar" :size="19" /></button>
      <button v-if="clearable && inputText && !disabled" type="button" class="ta-icon-button" aria-label="清空时间" @click="clearValue"><AppIcon name="close" :size="16" /></button>
    </div>
    <p v-if="error" :id="`${id || 'ta-date'}-error`" class="ta-error" role="alert" style="margin-top:5px">{{ error }}</p>
    <p v-else class="ta-help" style="margin-top:5px">教学时区：{{ timeZone }}，可直接输入或使用日历。</p>
    <Teleport to="#teacher-overlay-root">
      <section v-if="open" ref="popover" class="ta-overlay-root ta-date-popover" :style="placement" role="dialog" aria-label="选择日期和时间" @keydown.esc.prevent.stop="close({ restore: true })" @keydown.tab.prevent.stop="close({ restore: true })">
        <header class="ta-date-head">
          <button type="button" class="ta-icon-button" aria-label="上个月" @click="changeMonth(-1)"><AppIcon name="chevron-right" :size="18" style="transform:rotate(180deg)" /></button>
          <span aria-live="polite">{{ monthLabel }}</span>
          <button type="button" class="ta-icon-button" aria-label="下个月" @click="changeMonth(1)"><AppIcon name="chevron-right" :size="18" /></button>
        </header>
        <div class="ta-date-week" aria-hidden="true" :style="{ display: 'grid', gridTemplateColumns: 'repeat(7,1fr)' }"><span v-for="day in weekLabels" :key="day" class="ta-date-week">{{ day }}</span></div>
        <div class="ta-date-grid" role="grid" :aria-label="monthLabel" @keydown="onGridKey">
          <button v-for="cell in days" :key="cell.key" type="button" role="gridcell" class="ta-date-day" :class="{ 'is-outside': cell.outside, 'is-selected': pendingDay === cell.key, 'is-today': cell.key === todayKey() }" :data-day="cell.key" :aria-label="`${cell.key} ${['星期日','星期一','星期二','星期三','星期四','星期五','星期六'][new Date(`${cell.key}T12:00:00Z`).getUTCDay()]}`" :aria-pressed="pendingDay === cell.key" :tabindex="pendingDay === cell.key || (!pendingDay && cell.key === todayKey()) ? 0 : -1" @click="chooseDay(cell)">{{ cell.day }}</button>
        </div>
        <footer class="ta-date-foot" style="flex-wrap:wrap">
          <div class="ta-date-time">
            <label for="ta-date-popover-time" class="sr-only">时间</label>
            <input id="ta-date-popover-time" v-model="pendingTime" type="time" aria-label="时间" />
            <button type="button" class="ta-btn ta-btn-sm ta-btn-ghost" @click="chooseToday">今天</button>
          </div>
          <div style="display:flex;gap:6px;margin-left:auto">
            <button v-if="clearable || optional" type="button" class="ta-btn ta-btn-sm ta-btn-text" @click="clearValue">清空</button>
            <button type="button" class="ta-btn ta-btn-sm ta-btn-primary" @click="confirm">确定</button>
          </div>
        </footer>
      </section>
    </Teleport>
  </div>
</template>
