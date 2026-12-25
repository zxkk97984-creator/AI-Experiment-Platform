<script setup>
// C03 学生预览（只读）：按学生可见范围预览当前正在编辑的题目内容。
// 不调用学生提交接口，不展示私有测试 / 教师参考解 / AI 配置。
import { computed } from 'vue'
import SafeHtml from '../common/SafeHtml.vue'
import TeacherDialog from '../teacher/ui/TeacherDialog.vue'
import { renderMarkdown } from '../../utils/markdown.js'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  question: { type: Object, default: () => ({}) },
  assignmentTitle: { type: String, default: '' },
  published: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue'])

const descriptionHtml = computed(() => renderMarkdown(props.question?.description))
const publicCases = computed(() => (Array.isArray(props.question?.public_cases) ? props.question.public_cases : []))
function formatValue(value) {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'string') return value
  try { return JSON.stringify(value) } catch { return String(value) }
}
function caseArgs(item) {
  if (Array.isArray(item?.args)) return item.args.map(formatValue).join(', ')
  if (Array.isArray(item?.input)) return item.input.map(formatValue).join(', ')
  return formatValue(item?.args ?? item?.input)
}
function close() {
  emit('update:modelValue', false)
}
</script>

<template>
  <TeacherDialog
    :model-value="modelValue"
    title="学生预览"
    size="wide"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="preview" data-testid="student-preview">
      <p class="ta-alert is-info preview-note">
        此处仅预览当前编辑中的题目内容，不会向学生发布，也不会创建提交。
        <template v-if="!published">作业尚未发布，学生端暂不可见。</template>
      </p>
      <p class="preview-assignment">{{ assignmentTitle || '作业' }}</p>
      <h2 class="preview-title">{{ question?.title || '未命名题目' }}</h2>
      <p v-if="question?.signature" class="preview-signature"><code>{{ question.signature }}</code></p>
      <SafeHtml v-if="descriptionHtml" class="preview-desc markdown-body" :html="descriptionHtml" />
      <p v-else class="ta-help">暂无题目描述。</p>

      <section class="preview-section">
        <h3>学生起始代码</h3>
        <pre class="preview-code">{{ question?.starter_code || '# 尚未填写学生起始代码' }}</pre>
      </section>

      <section class="preview-section">
        <h3>公开样例</h3>
        <p v-if="!publicCases.length" class="ta-help">本题目尚未添加公开样例。</p>
        <table v-else class="ta-table preview-table">
          <thead><tr><th>#</th><th>输入参数</th><th>预期输出</th><th>说明</th></tr></thead>
          <tbody>
            <tr v-for="(item, index) in publicCases" :key="index">
              <td>{{ index + 1 }}</td>
              <td><code>{{ caseArgs(item) }}</code></td>
              <td><code>{{ formatValue(item?.expected) }}</code></td>
              <td>{{ item?.desc || '—' }}</td>
            </tr>
          </tbody>
        </table>
      </section>
      <p class="ta-help">私有测试、教师参考解与 AI 评分配置仅教师可见，不会出现在学生预览中。</p>
    </div>
    <template #footer>
      <button type="button" class="ta-btn ta-btn-primary" data-autofocus @click="close">关闭预览</button>
    </template>
  </TeacherDialog>
</template>

<style scoped>
.preview { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; color: #222a29; overflow-wrap: anywhere; }
.preview-note { margin: 0; }
.preview-assignment { margin: 4px 0 0; color: #6b7772; font-size: 13px; }
.preview-title { margin: 0; font: 600 24px/1.35 Georgia, "Noto Serif SC", "Songti SC", serif; }
.preview-signature { margin: 0; }
.preview-signature code { padding: 3px 8px; border-radius: 4px; background: #f3f4ef; font-family: var(--ta-mono, Consolas, monospace); font-size: 13px; }
.preview-desc { font-size: 14px; line-height: 1.75; }
.preview-desc :deep(pre) {
  margin: 12px 0;
  padding: 12px 14px;
  overflow-x: auto;
  border: 1px solid #e1e4df;
  border-radius: 4px;
  background: #f3f4ef;
  font: 13px/1.65 var(--ta-mono, Consolas, monospace);
}
.preview-desc :deep(pre code) {
  display: block;
  padding: 0;
  background: transparent;
  font: inherit;
  white-space: pre;
  overflow-wrap: normal;
  word-break: normal;
}
.preview-desc :deep(img) { max-width: 100%; }
.preview-section { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; overflow-x: auto; }
.preview-section h3 { margin: 4px 0 0; font-size: 15px; font-weight: 600; }
.preview-code { margin: 0; padding: 14px 16px; border: 1px solid #e1e4df; border-radius: 4px; background: #1f2523; color: #eef2ed; font: 13px/1.7 var(--ta-mono, Consolas, monospace); overflow: auto; max-height: 300px; white-space: pre; }
.preview-table { min-width: 520px; }
.preview-table td, .preview-table th { padding-left: 10px; padding-right: 10px; }
.preview-table code { font-family: var(--ta-mono, Consolas, monospace); font-size: 13px; }
</style>
