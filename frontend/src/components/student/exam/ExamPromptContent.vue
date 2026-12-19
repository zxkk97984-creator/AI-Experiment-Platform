<script setup>
import { computed } from 'vue'
import CodeBlock from '../../common/CodeBlock.vue'
import { parsePromptBlocks } from './examFormat.js'

const props = defineProps({
  prompt: { type: String, default: '' },
  promptClass: { type: String, default: 'prompt' },
})

const blocks = computed(() => parsePromptBlocks(props.prompt))
</script>

<template>
  <p v-if="blocks.length === 1 && blocks[0].type === 'text'" :class="promptClass">{{ blocks[0].text }}</p>
  <div v-else-if="blocks.length" class="ex-prompt-blocks" :class="promptClass">
    <template v-for="(block, idx) in blocks" :key="`${block.type}-${idx}`">
      <p v-if="block.type === 'text'" class="ex-prompt-text">{{ block.text }}</p>
      <CodeBlock
        v-else
        :code="block.code"
        :language="block.language"
        filename=""
        class="ex-prompt-code"
      />
    </template>
  </div>
</template>

<style scoped>
.ex-prompt-blocks {
  display: grid;
  gap: 14px;
  margin: 0 0 20px;
}

.ex-prompt-text {
  margin: 0;
  color: var(--ws-ink, #222a29);
  font-size: 15px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-word;
}

.ex-prompt-code {
  margin: 0;
  border-left-width: 1px;
  border-radius: var(--ws-radius, 4px);
  box-shadow: none;
  background: var(--ws-surface-subtle, #f6f6f2);
}

.ex-prompt-code :deep(.cb-toolbar) {
  padding: 9px 14px;
  background: var(--ws-surface-subtle, #f6f6f2);
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.ex-prompt-code :deep(.cb-lang) {
  font-family: var(--ws-font-body);
  font-size: 13px;
  color: var(--ws-muted, #596862);
}

.ex-prompt-code :deep(.cb-copy) {
  border: 0;
  background: transparent;
  color: var(--ws-primary, #136548);
  font-size: 13px;
  padding: 4px 6px;
}

.ex-prompt-code :deep(.cb-copy:hover) {
  background: var(--ws-selected, #e1ebe3);
}

.ex-prompt-code :deep(.cb-gutter) {
  background: var(--ws-surface-subtle, #f6f6f2);
  border-right: 0;
  padding: 14px 12px 14px 14px;
  color: var(--ws-faint, #687570);
  width: 40px;
}

.ex-prompt-code :deep(.cb-code) {
  padding: 14px 16px 14px 6px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--ws-ink, #222a29);
}
</style>
