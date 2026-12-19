<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import {
  DEFAULT_TEACHING_TIMEZONE,
  formatTeachingDateTime,
  fromTeachingLocal,
  parseStoredTime,
  parseTeachingInput,
  zonedParts,
} from '../../utils/teacherTime.js'
import {
  bindViewportReposition,
  computeFloatingPlacement,
  getOverlayTarget,
  registerFloatingMenu,
  unregisterFloatingMenu,
} from './overlayStack.js'

const props = defineProps({
  modelValue: { type: String, default: null },
  mode: { type: String, default: 'datetime', validator: v => ['datetime', 'date'].includes(v) },
  id: { type: String, default: undefined },
  name: { type: String, default: undefined },
  placeholder: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
  clearable: { type: Boolean, default: true },
  optional: { type: Boolean, default: false },
  invalid: { type: Boolean, default: false },
  ariaLabel: { type: String, default: '' },
  timeZone: { type: String, default: DEFAULT_TEACHING_TIMEZONE },
  showHint: { type: Boolean, default: true },
  hint: { type: String, default: '' },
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
const teleportTo = ref('body')
const uid = Math.random().toString(36).slice(2, 8)
const timeInputId = `ws-date-time-${uid}`

let unbindViewport = null

const isDateOnly = computed(() => props.mode === 'date')
const resolvedPlaceholder = computed(() => props.placeholder || (isDateOnly.value ? '例如 2026-12-18' : '例如 2026-12-18 18:00'))
const weekLabels = ['一', '二', '三', '四', '五', '六', '日']
const monthLabel = computed(() => `${viewYear.value} 年 ${viewMonth.value} 月`)

function pad(n) {
  return String(n).padStart(2, '0')
}

function todayKey() {
  const p = zonedParts(new Date(), props.timeZone)
  return p ? `${p.year}-${pad(p.month)}-${pad(p.day)}` : ''
}

function parseDateOnly(text) {
  const match = String(text || '').trim().match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/)
  if (!match) return null
  const [, year, month, day] = match.map(Number)
  if (year < 1970 || year > 2100 || month < 1 || month > 12) return null
  const probe = new Date(Date.UTC(year, month - 1, day))
  if (probe.getUTCFullYear() !== year || probe.getUTCMonth() !== month - 1 || probe.getUTCDate() !== day) return null
  return { year, month, day, hour: 0, minute: 0 }
}

const days = computed(() => {
  const first = new Date(Date.UTC(viewYear.value, viewMonth.value - 1, 1))
  const offset = (first.getUTCDay() + 6) % 7
  return Array.from({ length: 42 }, (_, index) => {
    const date = new Date(Date.UTC(viewYear.value, viewMonth.value - 1, 1 - offset + index))
    const key = `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`
    return {
      key,
      day: date.getUTCDate(),
      outside: date.getUTCMonth() !== viewMonth.value - 1,
    }
  })
})

function syncFromModel() {
  if (!props.modelValue) {
    inputText.value = ''
    return
  }
  if (isDateOnly.value) {
    const direct = parseDateOnly(props.modelValue)
    if (direct) {
      inputText.value = `${direct.year}-${pad(direct.month)}-${pad(direct.day)}`
      return
    }
    const parts = zonedParts(parseStoredTime(props.modelValue), props.timeZone)
    inputText.value = parts ? `${parts.year}-${pad(parts.month)}-${pad(parts.day)}` : String(props.modelValue)
    return
  }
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
  placement.value = computeFloatingPlacement(trigger.value, {
    width: 308,
    minWidth: 280,
    maxWidth: 352,
    estimatedHeight: isDateOnly.value ? 340 : 388,
    flipThreshold: 340,
    maxHeight: 440,
    minHeight: 260,
    align: 'right',
    gap: 6,
    edge: 12,
  })
  placement.value.overflowY = 'auto'
}

function syncPending() {
  let parts = isDateOnly.value ? parseDateOnly(inputText.value) : parseTeachingInput(inputText.value)
  if (!parts && props.modelValue) {
    parts = isDateOnly.value
      ? (parseDateOnly(props.modelValue) || zonedParts(parseStoredTime(props.modelValue), props.timeZone))
      : zonedParts(parseStoredTime(props.modelValue), props.timeZone)
  }
  const chosen = parts || zonedParts(new Date(), props.timeZone) || { year: 2026, month: 1, day: 1, hour: 9, minute: 0 }
  viewYear.value = chosen.year
  viewMonth.value = chosen.month
  pendingDay.value = parts ? `${parts.year}-${pad(parts.month)}-${pad(parts.day)}` : ''
  pendingTime.value = parts ? `${pad(parts.hour)}:${pad(parts.minute)}` : '09:00'
}

function close({ restore = false } = {}) {
  if (!open.value) return
  open.value = false
  unregisterFloatingMenu(close)
  document.removeEventListener('pointerdown', onOutside, true)
  unbindViewport?.()
  unbindViewport = null
  if (restore) nextTick(() => trigger.value?.focus?.())
}

function show() {
  if (props.disabled) return
  clearError()
  syncPending()
  teleportTo.value = getOverlayTarget()
  registerFloatingMenu(close)
  open.value = true
  document.addEventListener('pointerdown', onOutside, true)
  unbindViewport = bindViewportReposition(updatePosition)
  nextTick(() => {
    updatePosition()
    const target = popover.value?.querySelector('.ws-date-day.is-selected')
      || popover.value?.querySelector('.ws-date-day.is-today')
      || popover.value?.querySelector('.ws-date-day:not(.is-outside)')
    target?.focus?.()
  })
}

function onOutside(event) {
  if (!root.value?.contains(event.target) && !popover.value?.contains(event.target)) {
    close({ restore: false })
  }
}

function changeMonth(delta) {
  const next = new Date(Date.UTC(viewYear.value, viewMonth.value - 1 + delta, 1))
  viewYear.value = next.getUTCFullYear()
  viewMonth.value = next.getUTCMonth() + 1
  nextTick(() => popover.value?.querySelector('.ws-date-day:not(.is-outside)')?.focus?.())
}

function chooseDay(cell) {
  pendingDay.value = cell.key
  if (cell.outside) {
    const [y, m] = cell.key.split('-').map(Number)
    viewYear.value = y
    viewMonth.value = m
  }
  if (isDateOnly.value) {
    confirm()
    return
  }
  nextTick(() => popover.value?.querySelector(`[data-day="${cell.key}"]`)?.focus?.())
}

function chooseToday() {
  const key = todayKey()
  if (!key) return
  const [y, m] = key.split('-').map(Number)
  viewYear.value = y
  viewMonth.value = m
  pendingDay.value = key
  nextTick(() => popover.value?.querySelector(`[data-day="${key}"]`)?.focus?.())
}

function emitValue(value, formatted) {
  clearError()
  inputText.value = formatted
  emit('update:modelValue', value)
  emit('change', value)
}

function confirm() {
  if (!pendingDay.value) {
    setError(isDateOnly.value ? '请选择日期，或直接输入有效日期。' : '请选择日期，或直接输入完整日期和时分。')
    return
  }
  if (isDateOnly.value) {
    emitValue(pendingDay.value, pendingDay.value)
    close({ restore: true })
    return
  }
  const iso = fromTeachingLocal(`${pendingDay.value} ${pendingTime.value}`, props.timeZone)
  if (!iso) {
    setError('日期或时间无效，请检查后重试。')
    return
  }
  emitValue(iso, formatTeachingDateTime(iso, { timeZone: props.timeZone }))
  close({ restore: true })
}

function clearValue() {
  emitValue(null, '')
  close({ restore: true })
}

function commitTyped() {
  const text = inputText.value.trim()
  if (!text) {
    if (props.optional || props.clearable) {
      if (props.modelValue !== null) emitValue(null, '')
      else clearError()
      return
    }
    setError(isDateOnly.value ? '请填写日期。' : '请填写日期和时间。')
    return
  }
  if (isDateOnly.value) {
    const parts = parseDateOnly(text)
    if (!parts) {
      setError('请按“年-月-日”输入有效日期，例如 2026-12-18。')
      return
    }
    const formatted = `${parts.year}-${pad(parts.month)}-${pad(parts.day)}`
    emitValue(formatted, formatted)
    return
  }
  const parts = parseTeachingInput(text)
  if (!parts) {
    setError('请按“年-月-日 时:分”输入有效日期和时间，例如 2026-12-18 18:00。')
    return
  }
  const iso = fromTeachingLocal(parts, props.timeZone)
  if (!iso) {
    setError('该时间在所选时区无效，请调整日期或时间。')
    return
  }
  emitValue(iso, formatTeachingDateTime(iso, { timeZone: props.timeZone }))
}

function onInputKey(event) {
  if (event.isComposing) return
  if (event.key === 'ArrowDown' || event.key === 'F4') {
    event.preventDefault()
    show()
  } else if (event.key === 'Enter') {
    event.preventDefault()
    commitTyped()
  } else if (event.key === 'Escape' && open.value) {
    event.preventDefault()
    event.stopPropagation()
    close({ restore: true })
  }
}

function onGridKey(event) {
  const keys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'PageUp', 'PageDown']
  if (!keys.includes(event.key)) return
  event.preventDefault()
  const base = pendingDay.value
    ? new Date(`${pendingDay.value}T12:00:00Z`)
    : new Date(Date.UTC(viewYear.value, viewMonth.value - 1, 1))
  if (event.key === 'ArrowLeft') base.setUTCDate(base.getUTCDate() - 1)
  else if (event.key === 'ArrowRight') base.setUTCDate(base.getUTCDate() + 1)
  else if (event.key === 'ArrowUp') base.setUTCDate(base.getUTCDate() - 7)
  else if (event.key === 'ArrowDown') base.setUTCDate(base.getUTCDate() + 7)
  else if (event.key === 'Home') base.setUTCDate(base.getUTCDate() - ((base.getUTCDay() + 6) % 7))
  else if (event.key === 'End') base.setUTCDate(base.getUTCDate() + (6 - ((base.getUTCDay() + 6) % 7)))
  else if (event.key === 'PageUp') base.setUTCMonth(base.getUTCMonth() - 1)
  else if (event.key === 'PageDown') base.setUTCMonth(base.getUTCMonth() + 1)
  viewYear.value = base.getUTCFullYear()
  viewMonth.value = base.getUTCMonth() + 1
  pendingDay.value = `${base.getUTCFullYear()}-${pad(base.getUTCMonth() + 1)}-${pad(base.getUTCDate())}`
  nextTick(() => popover.value?.querySelector(`[data-day="${pendingDay.value}"]`)?.focus?.())
}

function onHashChange() {
  close({ restore: false })
}

watch(() => props.modelValue, syncFromModel, { immediate: true })
watch(() => props.disabled, value => { if (value) close({ restore: false }) })
onMounted(() => window.addEventListener('hashchange', onHashChange))
onBeforeUnmount(() => {
  close({ restore: false })
  window.removeEventListener('hashchange', onHashChange)
})
</script>

<template>
  <div ref="root" class="ws-date-field">
    <div class="ws-date-control">
      <input
        :id="id"
        ref="input"
        v-model="inputText"
        class="ws-input"
        type="text"
        inputmode="numeric"
        autocomplete="off"
        :name="name"
        :placeholder="resolvedPlaceholder"
        :disabled="disabled"
        :aria-label="ariaLabel || undefined"
        :aria-invalid="invalid || Boolean(error) || undefined"
        :aria-describedby="error ? `${id || 'ws-date'}-${uid}-err` : undefined"
        @input="clearError"
        @blur="commitTyped"
        @keydown="onInputKey"
      />
      <button
        ref="trigger"
        type="button"
        class="ws-icon-btn is-bordered"
        :disabled="disabled"
        :aria-label="open ? '关闭日期选择器' : '打开日期选择器'"
        aria-haspopup="dialog"
        :aria-expanded="open"
        @click="open ? close({ restore: true }) : show()"
      >
        <AppIcon name="calendar" :size="18" aria-hidden="true" />
      </button>
      <button
        v-if="clearable && inputText && !disabled"
        type="button"
        class="ws-icon-btn"
        aria-label="清空日期"
        @click="clearValue"
      >
        <AppIcon name="close" :size="16" aria-hidden="true" />
      </button>
    </div>
    <p v-if="error" :id="`${id || 'ws-date'}-${uid}-err`" class="ws-error" role="alert" style="margin-top:5px">{{ error }}</p>
    <p v-else-if="showHint" class="ws-help" style="margin-top:5px">
      {{ hint || (isDateOnly ? '可直接输入日期或使用日历选择。' : `教学时区：${timeZone}，可直接输入或使用日历。`) }}
    </p>
    <Teleport :to="teleportTo" :disabled="!open">
      <section
        v-if="open"
        ref="popover"
        class="ws-overlay-root ws-date-popover"
        :style="placement"
        role="dialog"
        :aria-label="isDateOnly ? '选择日期' : '选择日期和时间'"
        @keydown.esc.prevent.stop="close({ restore: true })"
      >
        <header class="ws-date-head">
          <button type="button" class="ws-icon-btn" aria-label="上个月" @click="changeMonth(-1)">
            <AppIcon name="chevron-right" :size="18" style="transform:rotate(180deg)" aria-hidden="true" />
          </button>
          <span aria-live="polite">{{ monthLabel }}</span>
          <button type="button" class="ws-icon-btn" aria-label="下个月" @click="changeMonth(1)">
            <AppIcon name="chevron-right" :size="18" aria-hidden="true" />
          </button>
        </header>
        <div class="ws-date-weekdays" aria-hidden="true">
          <span v-for="day in weekLabels" :key="day" class="ws-date-week">{{ day }}</span>
        </div>
        <div class="ws-date-grid" role="grid" :aria-label="monthLabel" @keydown="onGridKey">
          <button
            v-for="cell in days"
            :key="cell.key"
            type="button"
            role="gridcell"
            class="ws-date-day"
            :class="{ 'is-outside': cell.outside, 'is-selected': pendingDay === cell.key, 'is-today': cell.key === todayKey() }"
            :data-day="cell.key"
            :aria-label="cell.key"
            :aria-pressed="pendingDay === cell.key"
            :tabindex="pendingDay === cell.key || (!pendingDay && cell.key === todayKey()) ? 0 : -1"
            @click="chooseDay(cell)"
          >
            {{ cell.day }}
          </button>
        </div>
        <footer class="ws-date-foot">
          <div class="ws-date-time">
            <template v-if="!isDateOnly">
              <label :for="timeInputId" class="ws-sr-only">时间</label>
              <input :id="timeInputId" v-model="pendingTime" type="time" aria-label="时间" />
            </template>
            <button type="button" class="ws-btn ws-btn-sm ws-btn-ghost" @click="chooseToday">今天</button>
          </div>
          <div style="display:flex;gap:6px;margin-left:auto">
            <button v-if="clearable || optional" type="button" class="ws-btn ws-btn-sm ws-btn-text" @click="clearValue">清空</button>
            <button v-if="!isDateOnly" type="button" class="ws-btn ws-btn-sm ws-btn-primary" @click="confirm">确定</button>
          </div>
        </footer>
      </section>
    </Teleport>
  </div>
</template>
