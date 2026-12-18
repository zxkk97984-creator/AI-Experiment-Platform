<script setup>
import { computed } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'

const props = defineProps({
  page: { type: Number, default: 1 },
  pageCount: { type: Number, default: 1 },
  total: { type: Number, default: 0 },
  pageSize: { type: Number, default: 10 },
  sizes: { type: Array, default: () => [10, 20, 50] },
  unitSuffix: { type: String, default: '条' },
  ariaLabel: { type: String, default: '列表分页' },
})
const emit = defineEmits(['change', 'update:pageSize'])

const pages = computed(() => {
  const count = Math.max(1, Number(props.pageCount) || 1)
  const current = Math.min(Math.max(1, Number(props.page) || 1), count)
  if (count <= 7) return Array.from({ length: count }, (_, index) => index + 1)
  const wanted = [1, count, current - 1, current, current + 1].filter(value => value >= 1 && value <= count)
  const sorted = [...new Set(wanted)].sort((a, b) => a - b)
  const out = []
  sorted.forEach((value, index) => {
    if (index && value - sorted[index - 1] > 1) out.push(`gap-${value}`)
    out.push(value)
  })
  return out
})

function change(next) {
  const count = Math.max(1, Number(props.pageCount) || 1)
  if (next < 1 || next > count || next === props.page) return
  emit('change', next)
}
function changeSize(event) {
  const value = Number(event.target.value)
  if (Number.isFinite(value) && value > 0 && value !== props.pageSize) emit('update:pageSize', value)
}
</script>

<template>
  <footer v-if="total > 0" class="exam-pagination">
    <span class="exam-pagination-total">共 {{ total }} {{ unitSuffix }}</span>
    <div class="exam-pagination-controls">
      <label class="exam-pagination-size">
        <span>每页</span>
        <select :value="pageSize" class="ta-select" aria-label="每页显示数量" @change="changeSize">
          <option v-for="size in sizes" :key="size" :value="size">{{ size }} 条</option>
        </select>
      </label>
      <nav class="exam-pagination-pages" :aria-label="ariaLabel">
        <button type="button" class="exam-page-btn" aria-label="上一页" :disabled="page <= 1" @click="change(page - 1)">
          <AppIcon name="back" :size="15" />
        </button>
        <template v-for="item in pages" :key="item">
          <span v-if="typeof item === 'string'" class="exam-page-gap" aria-hidden="true">…</span>
          <button
            v-else
            type="button"
            class="exam-page-btn"
            :class="{ 'is-active': item === page }"
            :aria-label="`第 ${item} 页`"
            :aria-current="item === page ? 'page' : undefined"
            @click="change(item)"
          >{{ item }}</button>
        </template>
        <button type="button" class="exam-page-btn" aria-label="下一页" :disabled="page >= pageCount" @click="change(page + 1)">
          <AppIcon name="chevron-right" :size="15" />
        </button>
      </nav>
    </div>
  </footer>
</template>

<style scoped>
.exam-pagination { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px 20px; padding: 16px 0 2px; color: var(--ta-muted, #66706c); font-size: 13px; }
.exam-pagination-total { white-space: nowrap; }
.exam-pagination-controls { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-left: auto; }
.exam-pagination-size { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.exam-pagination-size .ta-select { min-height: 32px; height: 32px; padding: 3px 24px 3px 8px; font-size: 13px; width: auto; }
.exam-pagination-pages { display: flex; align-items: center; gap: 2px; }
.exam-page-btn { display: inline-grid; place-items: center; min-width: 32px; height: 32px; padding: 0 6px; border: 1px solid transparent; border-radius: 4px; background: transparent; color: var(--ta-muted, #66706c); font-size: 13px; font-variant-numeric: tabular-nums; }
.exam-page-btn:hover:not(:disabled) { background: #f0f2ed; color: var(--ta-green, #136548); }
.exam-page-btn.is-active { color: var(--ta-green, #136548); font-weight: 700; border-color: var(--ta-line, #e1e4df); background: #fff; }
.exam-page-btn:disabled { opacity: .35; cursor: not-allowed; }
.exam-page-gap { min-width: 20px; text-align: center; color: var(--ta-faint, #8a938f); }
@media (max-width: 720px) {
  .exam-pagination { align-items: flex-start; }
  .exam-pagination-controls { margin-left: 0; }
  .exam-page-btn { min-width: 40px; height: 40px; }
}
</style>
