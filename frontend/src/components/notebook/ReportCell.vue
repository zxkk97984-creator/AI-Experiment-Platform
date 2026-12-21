<script setup>
import { ref } from 'vue'
import MarkdownCell from './MarkdownCell.vue'

defineProps({
  cell: { type: Object, required: true },
  readonly: Boolean,
})
const emit = defineEmits(['update:source'])
const preview = ref(false)
</script>

<template>
  <section class="report-cell" :class="{ readonly }" :aria-label="`实验报告 ${cell.id}`">
    <div class="report-head">
      <div class="report-title">
        <strong>实验报告</strong>
        <span v-if="readonly" class="report-readonly">只读</span>
      </div>
      <button
        type="button"
        class="ws-btn ws-btn-sm ws-btn-text"
        :aria-pressed="preview"
        @click="preview = !preview"
      >
        {{ preview ? '继续编辑' : '预览报告' }}
      </button>
    </div>
    <div v-if="preview" class="report-preview">
      <MarkdownCell :cell="cell" />
    </div>
    <label v-else class="report-label">
      <span class="report-hint">分析过程与结论（支持 Markdown）</span>
      <textarea
        class="ws-textarea report-textarea"
        :value="cell.source"
        :readonly="readonly"
        rows="5"
        :aria-label="`报告内容 ${cell.id}`"
        placeholder="记录你的方法、参数对比、结果分析和改进方向…"
        @input="emit('update:source', cell.id, $event.target.value)"
      />
    </label>
  </section>
</template>

<style scoped>
.report-cell {
  min-width: 0;
  border: 1px solid var(--ws-border, var(--border));
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, var(--surface));
  overflow: hidden;
}

.report-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 12px 6px 14px;
  border-bottom: 1px solid var(--ws-border, var(--border));
  background: var(--ws-sidebar, #f7f7f3);
}

.report-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--ws-ink, var(--fg));
}

.report-readonly {
  color: var(--ws-muted, var(--muted));
  font-size: 12px;
  font-weight: 400;
}

.report-preview {
  padding: 12px 16px;
}

.report-label {
  display: flex;
  flex-direction: column;
  gap: 0;
  margin: 0;
}

.report-hint {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
}

.report-textarea {
  width: 100%;
  min-width: 0;
  min-height: 112px;
  padding: 12px 14px;
  border: 0;
  border-radius: 0;
  background: var(--ws-canvas, var(--surface));
  color: var(--ws-ink, var(--fg));
  font-family: var(--ws-font-body, var(--font-body));
  font-size: 14px;
  line-height: 1.7;
  resize: vertical;
  box-shadow: none;
}

.report-textarea:focus {
  outline: none;
  box-shadow: inset 0 0 0 2px rgb(19 101 72 / 18%);
}

.report-cell.readonly .report-textarea {
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, var(--muted));
  cursor: default;
}
</style>
