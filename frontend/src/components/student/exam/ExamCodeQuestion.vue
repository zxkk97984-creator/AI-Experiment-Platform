<script setup>
import { computed, ref } from 'vue'
import AppIcon from '../../ui/AppIcon.vue'
import ExamPromptContent from './ExamPromptContent.vue'
import { formatCaseExpected, formatCaseInput } from './examFormat.js'

const props = defineProps({
  question: { type: Object, required: true },
  index: { type: Number, required: true },
  code: { type: String, default: '' },
  canEdit: { type: Boolean, default: false },
  running: { type: Boolean, default: false },
  runResult: { type: Object, default: null },
  runStatusLabel: { type: String, default: '' },
  isPending: { type: Boolean, default: false },
  hasRunCurrent: { type: Boolean, default: false },
  environmentName: { type: String, default: '' },
  saving: { type: Boolean, default: false },
})

const emit = defineEmits(['update:code', 'blur', 'run', 'save'])

const expanded = ref(false)
const gutterRef = ref(null)

const publicCases = computed(() => (
  Array.isArray(props.question.public_cases) ? props.question.public_cases : []
))

const lineCount = computed(() => Math.max(8, String(props.code || '').split('\n').length))

const fileName = computed(() => `第 ${props.index + 1} 题.py`)

const resultAlertClass = computed(() => {
  const status = props.runResult?.status
  if (status === 'accepted') return 'is-ok'
  if (status === 'wrong_answer' || status === 'no_public_cases') return 'is-warning'
  return 'is-danger'
})

function syncScroll(event) {
  if (gutterRef.value) {
    gutterRef.value.scrollTop = event.target.scrollTop
  }
}

function onInput(event) {
  emit('update:code', event.target.value)
}
</script>

<template>
  <div class="ex-code-split" :class="{ 'is-expanded': expanded }">
    <div class="ex-code-stem">
      <ExamPromptContent :prompt="question.prompt" />

      <div v-if="publicCases.length" class="ex-cases">
        <h4 class="ex-cases-title">输入与输出</h4>
        <div class="ws-table-wrap">
          <table class="ws-table ex-cases-table">
            <thead>
              <tr>
                <th scope="col">公开输入</th>
                <th scope="col">预期结果</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(sample, idx) in publicCases" :key="idx">
                <td class="ws-mono ex-case-cell">{{ formatCaseInput(sample) }}</td>
                <td class="ws-mono ex-case-cell">{{ formatCaseExpected(sample) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="environmentName" class="ex-env-row">
        <span class="ws-muted">环境</span>
        <span class="ex-env-val">{{ environmentName }}</span>
      </div>
    </div>

    <div class="ex-code-pane">
      <div class="ex-code-pane-head">
        <h4 class="ex-pane-title">我的答案</h4>
        <span class="ex-pane-status">
          <template v-if="isPending">待保存</template>
          <template v-else-if="hasRunCurrent">已保存 · 已自测</template>
          <template v-else>按题保存</template>
        </span>
      </div>

      <div class="ex-editor-frame">
        <div class="ex-editor-bar">
          <span class="ex-editor-file">{{ fileName }}</span>
          <div class="ex-editor-meta">
            <span class="ws-muted">Python</span>
            <button
              type="button"
              class="ws-icon-btn ex-expand-btn"
              :aria-label="expanded ? '还原代码区宽度' : '展开代码区'"
              :aria-pressed="expanded"
              @click="expanded = !expanded"
            >
              <AppIcon :name="expanded ? 'contract-left' : 'expand-right'" :size="15" aria-hidden="true" />
            </button>
          </div>
        </div>

        <div class="ex-editor-body">
          <div ref="gutterRef" class="ex-editor-gutter" aria-hidden="true">
            <span v-for="n in lineCount" :key="n">{{ n }}</span>
          </div>
          <textarea
            class="code-editor"
            :value="code"
            :disabled="!canEdit"
            :rows="expanded ? 18 : 13"
            :aria-label="`第 ${index + 1} 题代码编辑区`"
            spellcheck="false"
            autocapitalize="off"
            autocomplete="off"
            autocorrect="off"
            @input="onInput"
            @scroll="syncScroll"
            @blur="emit('blur')"
          ></textarea>
        </div>

        <div class="ex-editor-foot code-actions">
          <button
            type="button"
            class="ws-btn run-button"
            :data-action="`run-code-${question.id}`"
            :disabled="!canEdit || running"
            @click="emit('run')"
          >
            {{ running ? '运行中…' : '运行自测' }}
          </button>
          <button
            type="button"
            class="ws-btn"
            :data-action="`save-code-${question.id}`"
            :disabled="!canEdit || saving || !isPending"
            @click="emit('save')"
          >
            {{ saving ? '保存中…' : '保存答案' }}
          </button>
        </div>
      </div>

      <div v-if="runResult" class="ex-run-section">
        <h4 class="ex-pane-title">自测结果</h4>
        <div
          class="ws-alert run-result"
          :class="[runResult.status, resultAlertClass]"
          role="status"
          aria-live="polite"
        >
          <strong>{{ runStatusLabel }}</strong>
          <pre v-if="runResult.output" class="ex-run-output">{{ runResult.output }}</pre>
        </div>
      </div>

      <p class="ex-code-footnote">自测结果不计入本场考试成绩，仅运行教师公开样例。</p>
    </div>
  </div>
</template>

<style scoped>
.ex-code-split {
  display: grid;
  grid-template-columns: minmax(0, 0.88fr) minmax(0, 1.12fr);
  gap: 28px;
  align-items: start;
}

.ex-code-split.is-expanded {
  grid-template-columns: minmax(0, 1fr);
  gap: 20px;
}

.ex-code-stem {
  min-width: 0;
}

.ex-cases {
  margin-top: 18px;
}

.ex-cases-title,
.ex-pane-title {
  margin: 0 0 10px;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.ex-cases-table {
  font-size: 13px;
}

.ex-cases-table thead th {
  height: 38px;
  padding: 0 12px;
}

.ex-cases-table tbody td {
  height: auto;
  min-height: 44px;
  padding: 10px 12px;
}

.ex-case-cell {
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 13px;
}

.ex-env-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-top: 16px;
  padding: 12px 0;
  border-top: 1px solid var(--ws-border, #e1e4df);
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  font-size: 13px;
}

.ex-env-val {
  color: var(--ws-ink, #222a29);
  font-weight: 500;
}

.ex-code-pane {
  min-width: 0;
  padding-left: 24px;
  border-left: 1px solid var(--ws-border, #e1e4df);
}

.ex-code-split.is-expanded .ex-code-pane {
  padding-left: 0;
  border-left: 0;
}

.ex-code-pane-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.ex-code-pane-head .ex-pane-title {
  margin-bottom: 0;
}

.ex-pane-status {
  color: var(--ws-muted, #596862);
  font-size: 12px;
}

.ex-editor-frame {
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-canvas, #ffffff);
  overflow: hidden;
}

.ex-editor-frame:focus-within {
  border-color: var(--ws-primary, #136548);
}

.ex-editor-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  height: 40px;
  padding: 0 10px 0 14px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-surface-subtle, #f6f6f2);
  font-size: 13px;
}

.ex-editor-file {
  color: var(--ws-primary, #136548);
  font-weight: 500;
}

.ex-editor-meta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.ex-expand-btn {
  width: 28px;
  min-width: 28px;
  height: 28px;
  min-height: 28px;
}

.ex-editor-body {
  display: flex;
  align-items: stretch;
  background: var(--ws-canvas, #ffffff);
}

.ex-editor-gutter {
  width: 40px;
  flex-shrink: 0;
  padding: 14px 10px 14px 0;
  border-right: 1px solid var(--ws-border-soft, #eef0ec);
  background: #fafaf7;
  color: var(--ws-faint, #687570);
  font: 13px/1.7 var(--ws-font-mono, monospace);
  text-align: right;
  user-select: none;
  overflow: hidden;
}

.ex-editor-gutter span {
  display: block;
}

.code-editor {
  flex: 1;
  min-width: 0;
  width: 100%;
  padding: 14px 16px;
  border: 0;
  background: var(--ws-canvas, #ffffff);
  color: var(--ws-ink, #222a29);
  font: 13px/1.7 var(--ws-font-mono, monospace);
  tab-size: 4;
  resize: vertical;
  outline: none;
  white-space: pre;
  overflow-x: auto;
}

.code-editor:disabled {
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, #596862);
  cursor: not-allowed;
}

.ex-editor-foot {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-top: 1px solid var(--ws-border, #e1e4df);
  background: var(--ws-canvas, #ffffff);
}

.run-button {
  min-height: var(--ws-btn-h, 37px);
}

.ex-run-section {
  margin-top: 18px;
}

.run-result strong {
  display: block;
  font-weight: 600;
}

.ex-run-output {
  margin: 8px 0 0;
  max-height: 180px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font: 12px/1.6 var(--ws-font-mono, monospace);
  color: inherit;
}

.ex-code-footnote {
  margin: 10px 0 0;
  color: var(--ws-muted, #596862);
  font-size: 12px;
  line-height: 1.5;
}

@media (max-width: 1180px) {
  .ex-code-split {
    grid-template-columns: minmax(0, 1fr);
    gap: 18px;
  }

  .ex-code-pane {
    padding-left: 0;
    border-left: 0;
  }
}
</style>
