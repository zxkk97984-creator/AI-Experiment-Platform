<script setup>
import { computed, ref } from 'vue'
import {
  ARRAY_KIND_LABELS,
  CHECK_KIND_LABELS,
  CHECK_KINDS,
  checkRuleIssues,
  checkSummary,
  defaultStageCheck,
  PLOT_KIND_LABELS,
} from './labProgressionHelpers.js'
import { labsAPI } from '../../api/labs.js'
import { errorMessage } from './labHelpers.js'

const check = defineModel({ type: Object, required: true })
const props = defineProps({
  entryKind: { type: String, default: 'module' },
  entryId: { type: [Number, String], default: null },
  offeringId: { type: [Number, String], default: null },
  cells: { type: Array, default: () => [] },
  disabled: Boolean,
})
const emit = defineEmits(['remove'])
const uploadError = ref('')
const uploading = ref(false)
async function uploadScript(event) {
  const input = event.target
  const file = input.files?.[0]
  input.value = ''
  if (!file || props.disabled || uploading.value) return
  uploadError.value = ''
  if (!/\.py$/i.test(file.name) || file.size > 20000) {
    uploadError.value = '请选择不超过 20 KB 的 .py 脚本。'
    return
  }
  const id = check.value.id
  uploading.value = true
  try {
    const script = props.entryId == null
      ? await file.text()
      : (await labsAPI.uploadCheckScript(props.entryKind, props.entryId, file, props.offeringId)).data.script
    if (typeof script !== 'string' || !script.trim()) throw new Error('脚本为空')
    if (check.value.id === id && check.value.kind === 'python') check.value = { ...check.value, script }
  } catch (error) {
    uploadError.value = errorMessage(error, '脚本读取或校验失败。')
  } finally {
    uploading.value = false
  }
}
const kind = computed({
  get: () => check.value.kind,
  set: (nextKind) => {
    if (nextKind === check.value.kind) return
    const merged = defaultStageCheck(nextKind, {
      id: check.value.id,
      stage_id: check.value.stage_id,
      cell_id: check.value.cell_id,
      required: check.value.required,
      student_hint: check.value.student_hint,
      message_pass: check.value.message_pass,
      message_fail: check.value.message_fail,
    })
    check.value = merged
  },
})
const ruleIssues = computed(() => checkRuleIssues(check.value))
const summary = computed(() => checkSummary(check.value))
function setShape(text) {
  check.value.shape = String(text).split(',').map((value) => value.trim()).filter((value) => value !== '').map(Number)
}
function setList(field, text) {
  check.value[field] = String(text).split(',').map((value) => value.trim()).filter(Boolean)
}
function optionalInt(value) {
  return value === '' || value == null ? null : Number(value)
}
function dtypesText(rule) {
  return Object.entries(rule.expected_dtypes || {}).map(([column, dtype]) => `${column}:${dtype}`).join(', ')
}
function setDtypes(text) {
  const dtypes = {}
  for (const pair of String(text).split(',')) {
    const [column, ...rest] = pair.split(':')
    const name = column?.trim()
    if (!name) continue
    dtypes[name] = rest.join(':').trim()
  }
  check.value.expected_dtypes = dtypes
}
</script>
<template>
  <fieldset class="stage-check-editor" :disabled="disabled">
    <legend>{{ CHECK_KIND_LABELS[check.kind] || '检查规则' }} · {{ summary }}</legend>
    <div class="lab-grid">
      <label class="lab-field">检查类型
        <select v-model="kind" aria-label="检查类型">
          <option v-for="item in CHECK_KINDS" :key="item" :value="item">{{ CHECK_KIND_LABELS[item] }}</option>
        </select>
      </label>
      <label class="lab-field">检查代码格
        <select v-model="check.cell_id" aria-label="检查代码格">
          <option value="">选择代码格</option>
          <option v-for="(cell, index) in cells" :key="cell.id" :value="cell.id">{{ index + 1 }} · {{ cell.id }}</option>
        </select>
      </label>
      <label class="lab-field">变量/观察对象
        <input v-model="check.variable" maxlength="100" placeholder="例如 n_rows、X_pca" aria-label="变量名称" />
      </label>
      <label class="lab-check"><input v-model="check.required" type="checkbox" />必过检查（不通过则不能解锁下一关）</label>
    </div>

    <div v-if="check.kind === 'numeric_range'" class="lab-grid">
      <label class="lab-field">最小值<input v-model.number="check.minimum" type="number" step="any" aria-label="最小值" /></label>
      <label class="lab-field">最大值<input v-model.number="check.maximum" type="number" step="any" aria-label="最大值" /></label>
    </div>
    <div v-if="check.kind === 'numeric_close'" class="lab-grid">
      <label class="lab-field">期望数值<input v-model.number="check.expected_value" type="number" step="any" aria-label="期望数值" /></label>
      <label class="lab-field">绝对容差<input v-model.number="check.tolerance" type="number" min="0" step="any" aria-label="绝对容差" /></label>
    </div>
    <label v-if="check.kind === 'shape'" class="lab-field">期望形状（逗号分隔）
      <input :value="(check.shape || []).join(',')" placeholder="例如 150,2" aria-label="期望形状" @input="setShape($event.target.value)" />
    </label>
    <template v-if="check.kind === 'stdout'">
      <label class="lab-field">匹配方式
        <select v-model="check.stdout_mode">
          <option value="exact">完整输出一致（忽略末尾换行）</option>
          <option value="contains">包含指定文本</option>
        </select>
      </label>
      <label class="lab-field">期望输出<textarea v-model="check.expected_output" rows="3" maxlength="10000" /></label>
    </template>
    <template v-if="check.kind === 'table'">
      <label class="lab-field">期望列集合（逗号分隔）<input :value="(check.table_columns || []).join(',')" placeholder="例如 sepal_length,species" @input="setList('table_columns', $event.target.value)" /></label>
      <div class="lab-grid">
        <label class="lab-field">最少行数（留空不限制）<input :value="check.minimum_rows ?? ''" type="number" min="0" @input="check.minimum_rows = optionalInt($event.target.value)" /></label>
        <label class="lab-field">最多行数（留空不限制）<input :value="check.maximum_rows ?? ''" type="number" min="0" @input="check.maximum_rows = optionalInt($event.target.value)" /></label>
        <label class="lab-field">期望数据类型（列名:类型，逗号分隔）<input :value="dtypesText(check)" placeholder="例如 sepal_length:float64,species:object" @input="setDtypes($event.target.value)" /></label>
      </div>
    </template>
    <template v-if="check.kind === 'array'">
      <div class="lab-grid">
        <label class="lab-field">检查对象
          <select v-model="check.array_kind">
            <option v-for="(label, key) in ARRAY_KIND_LABELS" :key="key" :value="key">{{ label }}</option>
          </select>
        </label>
        <label class="lab-field">期望长度（留空不检查）<input :value="check.expected_length ?? ''" type="number" min="0" @input="check.expected_length = optionalInt($event.target.value)" /></label>
        <label class="lab-field">期望唯一值数量（留空不检查）<input :value="check.expected_unique ?? ''" type="number" min="1" @input="check.expected_unique = optionalInt($event.target.value)" /></label>
      </div>
    </template>
    <template v-if="check.kind === 'plot'">
      <div class="lab-grid">
        <label class="lab-field">图表类型
          <select v-model="check.plot_kind">
            <option v-for="(label, key) in PLOT_KIND_LABELS" :key="key" :value="key">{{ label }}</option>
          </select>
        </label>
        <label class="lab-field">期望标注/数据条件（逗号分隔）<input :value="(check.expected_annotations || []).join(',')" placeholder="例如 簇中心,3 个簇" @input="setList('expected_annotations', $event.target.value)" /></label>
      </div>
      <p class="lab-muted">图表基础检查只验证图表输出与声明的数据/标注存在；视觉质量按发布量表人工评分。</p>
    </template>
    <template v-if="check.kind === 'python'">
      <p class="lab-muted">脚本接收 --evidence-dir 与 --output-dir，读取观察证据并在输出目录生成 checks.json：<code>{"&lt;检查规则 ID&gt;": {"passed": true, "message": "说明"}}</code>。脚本在独立检查器执行，仅教师可见。</p>
      <label class="lab-field">上传 .py 脚本文件<input type="file" accept=".py" :disabled="disabled || uploading" @change="uploadScript" /></label>
      <p v-if="uploadError" class="lab-error" role="alert">{{ uploadError }}</p>
      <label class="lab-field">Python 检查脚本<textarea v-model="check.script" rows="7" maxlength="20000" /></label>
    </template>

    <div class="lab-grid">
      <label class="lab-field">通过提示（学生可见）<input v-model="check.message_pass" maxlength="500" placeholder="例如 数据集行数正确" /></label>
      <label class="lab-field">失败提示（学生可见，必填）<input v-model="check.message_fail" maxlength="500" placeholder="例如 请确认读取的是完整 Iris 数据" required /></label>
      <label class="lab-field">检查说明（可选）<input v-model="check.student_hint" maxlength="500" placeholder="说明这条规则检查什么" /></label>
    </div>
    <ul v-if="ruleIssues.length" class="lab-error" aria-label="检查规则问题">
      <li v-for="issue in ruleIssues" :key="issue.code + issue.message">{{ issue.message }}</li>
    </ul>
    <button class="btn btn-ghost btn-sm" type="button" :disabled="disabled" @click="emit('remove')">删除检查规则</button>
  </fieldset>
</template>
<style scoped>
.stage-check-editor { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: var(--space-3); margin-block: var(--space-3); min-width: 0; }
.stage-check-editor legend { font-weight: 600; font-size: var(--text-sm); padding-inline: var(--space-1); }
</style>
