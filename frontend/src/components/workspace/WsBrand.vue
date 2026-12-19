<script setup>
defineProps({
  to: { type: [String, Object], default: '/' },
  label: { type: String, default: '人工智能基础实验平台' },
  ariaLabel: { type: String, default: '' },
})
</script>

<template>
  <RouterLink :to="to" class="ws-brand" :aria-label="ariaLabel || label">
    <span class="ws-brand-mark" aria-hidden="true">D</span>
    <span class="ws-brand-name">{{ label }}</span>
  </RouterLink>
</template>
