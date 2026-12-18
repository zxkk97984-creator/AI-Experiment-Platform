<script setup>
import { computed, ref, watch } from 'vue'
import TeacherDialog from '../ui/TeacherDialog.vue'

// 教师端教学班名单操作确认：原因与身份核验保存在本组件内存，关闭即清空。
const props = defineProps({
  removeStudent: { type: Object, default: null },
  transferStudent: { type: Object, default: null },
  detailStudent: { type: Object, default: null },
  otherClasses: { type: Array, default: () => [] },
  offering: { type: Object, default: null },
  busy: { type: Boolean, default: false },
  error: { type: String, default: '' },
})
const emit = defineEmits(['cancel-remove', 'confirm-remove', 'cancel-transfer', 'confirm-transfer', 'close-detail'])

const removeReason = ref('')
const removeAcknowledged = ref(false)
const transferTarget = ref('')
const transferReason = ref('')
const transferAcknowledged = ref(false)

watch(() => props.removeStudent, student => {
  if (student) { removeReason.value = ''; removeAcknowledged.value = false }
})
watch(() => props.transferStudent, student => {
  if (student) { transferTarget.value = ''; transferReason.value = ''; transferAcknowledged.value = false }
})

const removeReady = computed(() => Boolean(removeReason.value.trim()) && removeAcknowledged.value && !props.busy)
const transferReady = computed(() => Boolean(transferTarget.value) && Boolean(transferReason.value.trim()) && transferAcknowledged.value && !props.busy)
const statusText = status => status === 'active' ? '在班' : status === 'removed' ? '已移出' : '已转出'
// TeacherDialog 只在自身渲染时刷新插槽；用不可见字符计数生成标题信号，保证输入/勾选时按钮状态即时更新。
const removeTick = ref(0)
const transferTick = ref(0)
watch([removeReason, removeAcknowledged, () => props.busy, () => props.error], () => { removeTick.value += 1 })
watch([transferTarget, transferReason, transferAcknowledged, () => props.busy, () => props.error], () => { transferTick.value += 1 })
const removeTitle = computed(() => `确认移出课程名单${'\u200B'.repeat(removeTick.value % 10 + 1)}`)
const transferTitle = computed(() => `确认转班${'\u200B'.repeat(transferTick.value % 10 + 1)}`)

function submitRemove() {
  if (!removeReady.value) return
  emit('confirm-remove', { reason: removeReason.value.trim() })
}
function submitTransfer() {
  if (!transferReady.value) return
  emit('confirm-transfer', { destination_offering_id: Number(transferTarget.value), reason: transferReason.value.trim() })
}
</script>

<template>
  <TeacherDialog
    :model-value="!!removeStudent"
    :title="removeTitle"
    size="confirm"
    :busy="busy"
    :close-on-backdrop="!busy"
    @update:model-value="value => { if (!value) emit('cancel-remove') }"
  >
    <template v-if="removeStudent">
      <div class="confirm-identity">
        <span class="confirm-label">学员</span>
        <strong>{{ removeStudent.real_name }}</strong>
        <span class="ta-mono">{{ removeStudent.student_no || '无学号' }}</span>
      </div>
      <p class="confirm-impact">仅移出当前课程教学班。行政班归属、历史提交和成绩保留；进行中的考试会阻止移出。</p>
      <form id="teacher-remove-member-form" class="confirm-form" @submit.prevent="submitRemove">
        <label class="ta-field"><span>移出原因 *</span><input :value="removeReason" class="ta-input" required maxlength="500" :disabled="busy" placeholder="请说明移出原因" @input="removeReason = $event.target.value" /></label>
      </form>
      <label class="teacher-ack"><input :checked="removeAcknowledged" type="checkbox" :disabled="busy" @change="removeAcknowledged = $event.target.checked" /> 我已核对学员身份与移出影响</label>
      <p v-if="error" role="alert" class="ta-error">{{ error }}</p>
    </template>
    <template #footer>
      <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="busy" @click="emit('cancel-remove')">取消</button>
      <button type="submit" form="teacher-remove-member-form" class="ta-btn ta-btn-danger" :disabled="!removeReady">确认移出</button>
    </template>
  </TeacherDialog>

  <TeacherDialog
    :model-value="!!transferStudent"
    :title="transferTitle"
    size="confirm"
    :busy="busy"
    :close-on-backdrop="!busy"
    @update:model-value="value => { if (!value) emit('cancel-transfer') }"
  >
    <template v-if="transferStudent">
      <div class="confirm-identity">
        <span class="confirm-label">学员</span>
        <strong>{{ transferStudent.real_name }}</strong>
        <span class="ta-mono">{{ transferStudent.student_no || '无学号' }}</span>
      </div>
      <p class="confirm-impact">转班仅在当前课程同一学期内进行；原班历史提交与成绩保留原归属，行政班不变。</p>
      <form id="teacher-transfer-form" class="confirm-form" @submit.prevent="submitTransfer">
        <label class="ta-field"><span>转入教学班 *</span><select :value="transferTarget" class="ta-select" required :disabled="busy || !otherClasses.length" @change="transferTarget = $event.target.value"><option value="">选择同课程同学期班级</option><option v-for="o in otherClasses" :key="o.id" :value="o.id">{{ o.class_name || o.name || o.code }} · {{ o.code }}</option></select></label>
        <label class="ta-field"><span>转班原因 *</span><input :value="transferReason" class="ta-input" required maxlength="500" :disabled="busy" placeholder="请说明转班原因" @input="transferReason = $event.target.value" /></label>
      </form>
      <p v-if="!otherClasses.length" class="ta-help">当前课程与学期没有其他可转入的教学班。</p>
      <label class="teacher-ack"><input :checked="transferAcknowledged" type="checkbox" :disabled="busy" @change="transferAcknowledged = $event.target.checked" /> 我已核对学员身份、目标班级与转班影响</label>
      <p v-if="error" role="alert" class="ta-error">{{ error }}</p>
    </template>
    <template #footer>
      <button type="button" class="ta-btn ta-btn-ghost" data-cancel :disabled="busy" @click="emit('cancel-transfer')">取消</button>
      <button type="submit" form="teacher-transfer-form" class="ta-btn ta-btn-primary" :disabled="!transferReady">确认转班</button>
    </template>
  </TeacherDialog>

  <TeacherDialog
    :model-value="!!detailStudent"
    title="学员信息"
    size="confirm"
    @update:model-value="value => { if (!value) emit('close-detail') }"
  >
    <template v-if="detailStudent">
      <div class="confirm-identity">
        <span class="confirm-label">学员</span>
        <strong>{{ detailStudent.real_name }}</strong>
        <span class="ta-mono">{{ detailStudent.student_no || '无学号' }}</span>
      </div>
      <dl class="member-detail-list">
        <div><dt>名单状态</dt><dd>{{ statusText(detailStudent.status) }}</dd></div>
        <div><dt>所属教学班</dt><dd>{{ offering?.class_name || offering?.name }} · {{ offering?.code }}</dd></div>
        <div><dt>课程</dt><dd>{{ offering?.course_title }}</dd></div>
      </dl>
      <p class="ta-help">移出或转班不会删除历史提交与成绩；行政班归属不变。</p>
    </template>
    <template #footer>
      <button type="button" class="ta-btn ta-btn-primary" @click="emit('close-detail')">关闭</button>
    </template>
  </TeacherDialog>
</template>

<style scoped>
.confirm-identity { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border: 1px solid #e1e4df; background: #f7f7f3; }
.confirm-label { color: #66706c; font-size: 12px; }
.confirm-identity strong { color: #222a29; font-size: 15px; }
.confirm-impact { margin: 14px 0 0; color: #37433f; font-size: 14px; line-height: 1.7; }
.confirm-form { display: grid; gap: 14px; margin-top: 16px; }
.confirm-form .ta-field > span { color: #222a29; font-size: 13px; font-weight: 500; }
.confirm-form .ta-input, .confirm-form .ta-select { min-height: 40px; }
.teacher-ack { display: inline-flex; align-items: flex-start; gap: 8px; margin-top: 14px; color: #37433f; font-size: 13px; line-height: 1.5; cursor: pointer; }
.teacher-ack input { flex: none; width: 16px; height: 16px; margin: 2px 0 0; accent-color: #136548; }
.member-detail-list { display: grid; gap: 0; margin: 16px 0 0; }
.member-detail-list > div { display: grid; grid-template-columns: 96px minmax(0, 1fr); gap: 12px; padding: 10px 0; border-bottom: 1px solid #eef0ec; }
.member-detail-list dt { color: #66706c; font-size: 13px; }
.member-detail-list dd { margin: 0; color: #222a29; font-size: 14px; }
</style>
