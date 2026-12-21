<script setup>
import { computed, watch } from 'vue'
import AppIcon from '../ui/AppIcon.vue'
import WsSelect from './WsSelect.vue'

const props = defineProps({
  page: { type: Number, required: true },
  pageSize: { type: Number, default: 10 },
  total: { type: Number, required: true },
  pageSizeOptions: { type: Array, default: () => [10, 20, 50, 100] },
  showPageSize: { type: Boolean, default: true },
  totalSuffix: { type: String, default: '条' },
  ariaLabel: { type: String, default: '列表分页' },
  hideIfEmpty: { type: Boolean, default: true },
})

const emit = defineEmits(['update:page', 'update:pageSize', 'change', 'size-change'])

const pageCount = computed(() => {
  const size = Math.max(1, Number(props.pageSize) || 10)
  return Math.max(1, Math.ceil(Math.max(0, Number(props.total) || 0) / size))
})

const sizeOptions = computed(() => props.pageSizeOptions.map(size => ({
  value: Number(size),
  label: `每页 ${size} ${props.totalSuffix}`,
})))

const visiblePages = computed(() => {
  const total = pageCount.value
  const current = Math.min(Math.max(1, props.page), total)
  if (total <= 5) return Array.from({ length: total }, (_, i) => i + 1)
  const items = [1]
  if (current > 3) items.push('…-left')
  const start = Math.max(2, current - 1)
  const end = Math.min(total - 1, current + 1)
  for (let p = start; p <= end; p += 1) items.push(p)
  if (current < total - 2) items.push('…-right')
  items.push(total)
  return items
})

// Clamp to a valid page when the last item on the current page disappears.
watch(() => [props.page, pageCount.value, props.total], () => {
  if (props.total > 0 && props.page > pageCount.value) {
    emit('update:page', pageCount.value)
    emit('change', pageCount.value)
  } else if (props.page < 1) {
    emit('update:page', 1)
    emit('change', 1)
  }
})

function goTo(nextPage) {
  const clamped = Math.min(Math.max(1, Number(nextPage)), pageCount.value)
  if (clamped === props.page) return
  emit('update:page', clamped)
  emit('change', clamped)
}

function onSizeChange(nextSize) {
  const numeric = Number(nextSize)
  if (!Number.isFinite(numeric) || numeric <= 0 || numeric === props.pageSize) return
  emit('update:pageSize', numeric)
  emit('size-change', numeric)
  if (props.page !== 1) {
    emit('update:page', 1)
    emit('change', 1)
  }
}
</script>

<template>
  <nav v-if="!hideIfEmpty || total > 0" class="ws-pagination" :aria-label="ariaLabel">
    <span class="ws-mono" style="font-family:var(--ws-font-body)">共 <span class="ws-mono">{{ total }}</span> {{ totalSuffix }}</span>
    <div v-if="total > 0" class="ws-pagination-right">
      <div v-if="showPageSize && sizeOptions.length > 1" class="ws-pagination-size">
        <WsSelect
          :model-value="pageSize"
          :options="sizeOptions"
          :min-width="116"
          align="right"
          aria-label="每页显示条数"
          @change="onSizeChange"
        />
      </div>
      <div class="ws-pagination-pages">
        <button
          type="button"
          class="ws-page-btn"
          :disabled="page <= 1"
          aria-label="上一页"
          @click="goTo(page - 1)"
        >
          <AppIcon name="chevron-right" :size="16" style="transform:rotate(180deg)" aria-hidden="true" />
        </button>
        <template v-for="item in visiblePages" :key="item">
          <span v-if="typeof item === 'string'" class="ws-muted" style="padding:0 4px" aria-hidden="true">…</span>
          <button
            v-else
            type="button"
            class="ws-page-btn"
            :class="{ 'is-active': item === page }"
            :aria-label="`第 ${item} 页`"
            :aria-current="item === page ? 'page' : undefined"
            @click="goTo(item)"
          >
            {{ item }}
          </button>
        </template>
        <button
          type="button"
          class="ws-page-btn"
          :disabled="page >= pageCount"
          aria-label="下一页"
          @click="goTo(page + 1)"
        >
          <AppIcon name="chevron-right" :size="16" aria-hidden="true" />
        </button>
      </div>
    </div>
  </nav>
</template>
