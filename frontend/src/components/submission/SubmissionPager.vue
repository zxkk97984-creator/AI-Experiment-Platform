<script setup>
// Server pagination footer in the A01 vocabulary. `total` is always the
// server-side filtered total, never the length of the current page.
import { computed } from 'vue'
import AppIcon from '../ui/AppIcon.vue'

const props = defineProps({
  currentPage: { type: Number, required: true },
  total: { type: Number, default: 0 },
  pageSize: { type: Number, default: 10 },
  ariaLabel: { type: String, default: '分页' },
  summaryText: { type: String, default: '' },
})
const emit = defineEmits(['change'])
const pageCount = computed(() => Math.max(1, Math.ceil(props.total / Math.max(1, props.pageSize))))

// First, last and neighbours of the current page; an ellipsis when a gap > 1.
const pageItems = computed(() => {
  const count = pageCount.value
  const current = Math.min(Math.max(1, props.currentPage), count)
  if (count <= 7) return Array.from({ length: count }, (_, index) => ({ key: `p-${index + 1}`, value: index + 1, label: String(index + 1) }))
  const values = new Set([1, count, current - 1, current, current + 1])
  const sorted = [...values].filter((value) => value >= 1 && value <= count).sort((a, b) => a - b)
  const items = []
  sorted.forEach((value, index) => {
    if (index > 0) {
      const previous = sorted[index - 1]
      if (value - previous === 2) items.push({ key: `p-${previous + 1}`, value: previous + 1, label: String(previous + 1) })
      else if (value - previous > 2) items.push({ key: `gap-${previous}`, value: null, label: '…' })
    }
    items.push({ key: `p-${value}`, value, label: String(value) })
  })
  return items
})

function change(nextPage) {
  if (!Number.isInteger(nextPage) || nextPage < 1 || nextPage > pageCount.value || nextPage === props.currentPage) return
  emit('change', nextPage)
}
</script>

<template>
  <footer class="sm-pager" :aria-label="ariaLabel">
    <span class="sm-pager-total">{{ summaryText || `共 ${total} 条` }}</span>
    <div class="sm-pager-right">
      <span class="sm-pager-size">每页 {{ pageSize }} 条</span>
      <nav class="sm-pager-nav" :aria-label="`${ariaLabel}翻页`">
        <button type="button" class="sm-pager-step" :disabled="currentPage <= 1" aria-label="上一页" @click="change(currentPage - 1)">
          <AppIcon name="back" :size="15" />
        </button>
        <template v-for="item in pageItems" :key="item.key">
          <span v-if="item.value == null" class="sm-pager-gap" aria-hidden="true">{{ item.label }}</span>
          <button
            v-else
            type="button"
            class="sm-pager-num"
            :class="{ 'is-active': item.value === currentPage }"
            :aria-label="`第 ${item.value} 页`"
            :aria-current="item.value === currentPage ? 'page' : undefined"
            @click="change(item.value)"
          >{{ item.label }}</button>
        </template>
        <button type="button" class="sm-pager-step" :disabled="currentPage >= pageCount" aria-label="下一页" @click="change(currentPage + 1)">
          <AppIcon name="chevron-right" :size="15" />
        </button>
      </nav>
    </div>
  </footer>
</template>

<style scoped>
.sm-pager {
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px 20px;
  min-height: 58px; padding: 14px 6px 0; color: var(--ta-muted, #66706c); font-size: 13px;
}
.sm-pager-right { display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
.sm-pager-size { color: var(--ta-muted, #66706c); }
.sm-pager-nav { display: inline-flex; align-items: center; gap: 2px; }
.sm-pager-step, .sm-pager-num {
  min-width: 30px; height: 30px; padding: 0 6px; display: inline-grid; place-items: center;
  border: 0; border-radius: 4px; background: transparent; color: var(--ta-muted, #66706c); font-size: 13px;
}
.sm-pager-num:hover, .sm-pager-step:hover:not(:disabled) { color: var(--ta-green, #136548); background: #f4f5f1; }
.sm-pager-num.is-active { color: var(--ta-green, #136548); font-weight: 700; }
.sm-pager-step:disabled { opacity: .35; cursor: not-allowed; }
.sm-pager-gap { min-width: 22px; text-align: center; color: var(--ta-faint, #8a938f); }
@media (max-width: 640px) {
  .sm-pager { align-items: flex-start; flex-direction: column; }
  .sm-pager-step, .sm-pager-num { min-width: 40px; height: 40px; }
}
</style>
