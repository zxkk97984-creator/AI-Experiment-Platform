<script setup>
// A01-styled native select: keeps keyboard / screen-reader / test semantics of
// a real <select aria-label="…"> while drawing the quiet border and chevron.
import AppIcon from '../ui/AppIcon.vue'

const props = defineProps({
  modelValue: { type: [String, Number, null], default: '' },
  ariaLabel: { type: String, required: true },
  options: { type: Array, default: () => [] },
  disabled: { type: Boolean, default: false },
  width: { type: String, default: 'auto' },
})
const emit = defineEmits(['update:modelValue', 'change'])

function onChange(event) {
  const value = event.target.value
  emit('update:modelValue', value)
  emit('change', value)
}
</script>

<template>
  <span class="sm-select" :style="{ width: props.width }">
    <select
      class="ta-input sm-select-native"
      :value="props.modelValue ?? ''"
      :aria-label="props.ariaLabel"
      :disabled="props.disabled"
      @change="onChange"
    >
      <option v-for="option in props.options" :key="String(option.value)" :value="option.value" :disabled="option.disabled">
        {{ option.label }}
      </option>
    </select>
    <AppIcon name="chevron-down" :size="16" class="sm-select-icon" />
  </span>
</template>

<style scoped>
.sm-select { position: relative; display: inline-flex; min-width: 0; max-width: 100%; }
.sm-select-native {
  width: 100%; min-width: 128px; margin: 0; padding: 0 34px 0 13px;
  appearance: none; -webkit-appearance: none; cursor: pointer; text-overflow: ellipsis;
  background: #fff; color: var(--ta-ink, #222a29);
}
.sm-select-native:disabled { cursor: not-allowed; opacity: .55; }
.sm-select-icon { position: absolute; right: 11px; top: 50%; transform: translateY(-50%); color: #53615c; pointer-events: none; }
</style>
