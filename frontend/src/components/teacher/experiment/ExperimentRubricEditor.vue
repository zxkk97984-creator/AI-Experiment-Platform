<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import { randomUuid } from '../../../utils/randomUuid.js'

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  errors: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:modelValue'])
const editingIndex = ref(null)
const criteria = computed(() => props.modelValue || [])
const sourceLabels = { ai: 'AI 按等级评阅', metric: '平台客观指标', check: '检查脚本', cell: '单元格检查', efficiency: '运行效率' }
const sourceShort = { ai: 'AI 评阅', metric: '客观指标', check: '检查脚本', cell: '单元格', efficiency: '运行效率' }

function rowErrors(index) {
  return props.errors.filter((error) => error.index === index)
}
function emitNext(next) { emit('update:modelValue', next) }
function patch(index, key, value) {
  emitNext(criteria.value.map((item, i) => (i === index ? { ...item, [key]: value } : item)))
}
function patchLevel(index, levelIndex, key, value) {
  emitNext(criteria.value.map((item, i) => (i !== index ? item : {
    ...item,
    levels: (item.levels || []).map((level, li) => (li === levelIndex ? { ...level, [key]: value } : level)),
  })))
}
function setSource(index, value) {
  const criterion = criteria.value[index]
  if (!criterion) return
  let levels = criterion.levels || []
  if (value === 'ai') {
    if (!levels.length) {
      levels = [
        { id: 'missing', description: '未达到要求', points: 0 },
        { id: 'complete', description: '完整达到要求', points: Number(criterion.max_score) || 10 },
      ]
    }
  } else {
    levels = []
  }
  emitNext(criteria.value.map((item, i) => (i === index ? { ...item, source: value, levels } : item)))
}
function addCriterion() {
  const id = `criterion_${randomUuid().slice(0, 8)}`
  const next = [...criteria.value, {
    id, name: '', description: '', source: 'ai', max_score: 10,
    levels: [
      { id: 'missing', description: '未达到要求', points: 0 },
      { id: 'complete', description: '完整达到要求', points: 10 },
    ],
  }]
  emitNext(next)
  editingIndex.value = next.length - 1
}
function removeCriterion(index) {
  const next = criteria.value.filter((_, i) => i !== index)
  emitNext(next)
  editingIndex.value = null
}
function addLevel(index) {
  const criterion = criteria.value[index]
  if (!criterion || (criterion.levels || []).length >= 10) return
  emitNext(criteria.value.map((item, i) => (i === index ? {
    ...item,
    levels: [...(item.levels || []), { id: `level_${randomUuid().slice(0, 8)}`, description: '', points: 0 }],
  } : item)))
}
function removeLevel(index, levelIndex) {
  const criterion = criteria.value[index]
  if (!criterion || (criterion.levels || []).length <= 2) return
  emitNext(criteria.value.map((item, i) => (i === index ? { ...item, levels: (item.levels || []).filter((_, li) => li !== levelIndex) } : item)))
}
function toggle(index) {
  editingIndex.value = editingIndex.value === index ? null : index
}

async function focusItem(index) {
  if (!Number.isInteger(index) || index < 0 || index >= criteria.value.length) {
    editingIndex.value = null
    await nextTick()
    document.getElementById('rubric-total')?.focus?.()
    return
  }
  editingIndex.value = index
  await nextTick()
  const row = document.getElementById(`rubric-edit-${index}`)
  row?.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
  row?.querySelector('input, textarea, select')?.focus?.()
}
defineExpose({ focusItem })

watch(() => criteria.value.length, (length) => {
  if (editingIndex.value != null && editingIndex.value >= length) editingIndex.value = null
})
</script>

<template>
  <div class="exp-rubric-editor">
    <table class="rubric-table" aria-label="评分标准列表">
      <thead>
        <tr><th scope="col">评分项</th><th scope="col">检查方式</th><th scope="col">分值</th><th scope="col">操作</th></tr>
      </thead>
      <tbody>
        <template v-for="(criterion, index) in criteria" :key="criterion.id || index">
          <tr :class="{ 'is-invalid': rowErrors(index).length, 'is-editing': editingIndex === index }" :data-criterion-index="index">
            <td>{{ criterion.name || '新评分项' }}</td>
            <td>{{ sourceShort[criterion.source] || 'AI 评阅' }}</td>
            <td class="ta-mono">{{ Number(criterion.max_score) || 0 }} 分</td>
            <td class="is-actions">
              <button type="button" class="wizard-btn-text" :aria-expanded="editingIndex === index" :aria-controls="`rubric-edit-${index}`" @click="toggle(index)">
                {{ editingIndex === index ? '收起' : '编辑' }}
              </button>
            </td>
          </tr>
          <tr v-if="rowErrors(index).length" class="rubric-error-row">
            <td colspan="4" :id="`rubric-error-${index}`">
              <ul class="rubric-row-error">
                <li v-for="(error, ei) in rowErrors(index)" :key="ei">{{ error.message }}</li>
              </ul>
            </td>
          </tr>
          <tr v-if="editingIndex === index" :id="`rubric-edit-${index}`" class="rubric-edit-row">
            <td colspan="4">
              <div class="rubric-edit">
                <div class="wizard-grid is-three">
                  <label class="wizard-field">
                    <span>名称</span>
                    <input :value="criterion.name" maxlength="200" required aria-label="评分项名称" @input="patch(index, 'name', $event.target.value)" />
                  </label>
                  <label class="wizard-field">
                    <span>评分依据</span>
                    <select :value="criterion.source || 'ai'" aria-label="评分依据" @change="setSource(index, $event.target.value)">
                      <option v-for="(label, key) in sourceLabels" :key="key" :value="key">{{ label }}</option>
                    </select>
                  </label>
                  <label class="wizard-field">
                    <span>满分</span>
                    <input :value="criterion.max_score" type="number" min="0.5" max="100" step="0.5" required aria-label="评分项满分" @input="patch(index, 'max_score', $event.target.value === '' ? '' : Number($event.target.value))" />
                  </label>
                </div>
                <label class="wizard-field" style="margin-top:10px">
                  <span>具体要求</span>
                  <textarea :value="criterion.description" rows="2" maxlength="3000" placeholder="明确必须实现的算法、应出现的结果或要回答的问题" aria-label="评分项具体要求" @input="patch(index, 'description', $event.target.value)"></textarea>
                </label>
                <label v-if="criterion.source === 'check'" class="wizard-field" style="margin-top:10px">
                  <span>检查项编号（脚本输出使用此编号）</span>
                  <input :value="criterion.id" pattern="[a-zA-Z0-9_\-]{1,40}" maxlength="40" required aria-label="检查项编号" @input="patch(index, 'id', $event.target.value)" />
                </label>
                <template v-if="criterion.source === 'ai'">
                  <div class="rubric-levels">
                    <div v-for="(level, li) in criterion.levels || []" :key="level.id || li" class="rubric-level-row">
                      <input :value="level.description" maxlength="1500" :aria-label="`第 ${index + 1} 项等级 ${li + 1} 判据`" placeholder="等级判据" @input="patchLevel(index, li, 'description', $event.target.value)" />
                      <input :value="level.points" type="number" min="0" :max="criterion.max_score" step="0.5" :aria-label="`第 ${index + 1} 项等级 ${li + 1} 得分`" @input="patchLevel(index, li, 'points', $event.target.value === '' ? '' : Number($event.target.value))" />
                      <button type="button" class="wizard-btn wizard-btn-ghost wizard-btn-sm" :disabled="(criterion.levels || []).length <= 2" :aria-label="`移除第 ${index + 1} 项的等级 ${li + 1}`" @click="removeLevel(index, li)">移除</button>
                    </div>
                  </div>
                  <button type="button" class="wizard-btn wizard-btn-sm" :disabled="(criterion.levels || []).length >= 10" @click="addLevel(index)">添加等级</button>
                </template>
                <div class="wizard-inline-actions" style="margin-top:12px">
                  <button type="button" class="wizard-btn wizard-btn-ghost wizard-btn-sm" @click="removeCriterion(index)">删除这项标准</button>
                </div>
              </div>
            </td>
          </tr>
        </template>
        <tr v-if="!criteria.length">
          <td colspan="4" style="color:var(--ta-muted);text-align:center;padding:24px 12px">还没有评分项，请添加评分项或使用内置量表。</td>
        </tr>
      </tbody>
    </table>
    <div class="wizard-inline-actions" style="margin-top:12px">
      <button type="button" class="wizard-btn-text" @click="addCriterion">＋ 添加评分项</button>
    </div>
  </div>
</template>
