<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { administrativeAPI, allAdministrativeClasses } from '../../api/administrative.js'
import { errorMessage } from '../../api/accountManagement.js'
import TeacherPagination from '../teacher/TeacherPagination.vue'
const inventory=ref({items:[],total:0,unmapped_classes:0,unassigned_students:0}),page=ref(1),classes=ref([])
const selected=ref([]),targets=ref({}),assignments=ref({}),plan=ref(null),reason=ref(''),error=ref(''),message=ref('')
const previewDirty=ref(false)
const loading = ref(false)
const loadFailed = ref(false)
const previewing = ref(false)
const confirming = ref(false)
const busy = computed(() => loading.value || previewing.value || confirming.value)
const canPreview = computed(() => !busy.value && selected.value.length > 0 && selected.value.every(id => targets.value[id]))
let generation = 0
const canConfirm=computed(()=>plan.value && !previewDirty.value && !plan.value.summary.conflicts && reason.value.trim() && !busy.value)
const classLabel=id=>{const c=classes.value.find(c=>c.id===Number(id));return c?`${c.major?.name || ''} · ${c.entry_year}级 · ${c.name}（${c.code}）`:`行政班 #${id}`}
function invalidate() {
  plan.value = null
  assignments.value = {}
  previewDirty.value = false
  reason.value = ''
  message.value = ''
}

async function load(next = page.value) {
  const request = ++generation
  page.value = next
  loading.value = true
  loadFailed.value = false
  previewing.value = false
  error.value = ''
  selected.value = []
  targets.value = {}
  invalidate()
  try {
    const [result, options] = await Promise.all([
      administrativeAPI.migrationInventory({ page: next, page_size: 20 }),
      allAdministrativeClasses({ status: 'active' }),
    ])
    if (request !== generation) return
    inventory.value = result.data
    classes.value = options
  } catch (e) {
    if (request === generation) {
      loadFailed.value = true
      error.value = errorMessage(e)
    }
  } finally {
    if (request === generation) loading.value = false
  }
}

function changePage(next) {
  if (!confirming.value) load(next)
}

async function preview() {
  if (!canPreview.value) return
  // A preview token authorizes one batch, not the currently visible page.
  const request = generation
  previewing.value = true
  error.value = ''
  message.value = ''
  try {
    const { data } = await administrativeAPI.previewMigration({
      mappings: selected.value.map(id => ({ legacy_class_id: id, administrative_class_id: Number(targets.value[id]) })),
      assignments: Object.entries(assignments.value).filter(([, id]) => id)
        .map(([id, target]) => ({ student_id: Number(id), administrative_class_id: Number(target) })),
    })
    if (request !== generation) return
    plan.value = data
    previewDirty.value = false
  } catch (e) {
    if (request === generation) {
      previewDirty.value = true
      error.value = errorMessage(e)
    }
  } finally {
    if (request === generation) previewing.value = false
  }
}

async function confirm() {
  if (!canConfirm.value) return
  const request = generation
  confirming.value = true
  error.value = ''
  try {
    const { data } = await administrativeAPI.confirmMigration({ preview_id: plan.value.preview_id, reason: reason.value.trim() })
    if (request !== generation) return
    await load()
    message.value = `已确认映射：新分配 ${data.assign} 人，保持原归属 ${data.unchanged} 人。课程和成绩未合并。`
  } catch (e) {
    error.value = errorMessage(e)
    plan.value = null
  } finally {
    confirming.value = false
  }
}
function chooseAssignment(){previewDirty.value=true}
onMounted(load);onBeforeUnmount(()=>generation++)
</script>
<template>
  <section class="admin-panel"><header class="admin-section-head"><div><h2>旧数据归属核对</h2><p class="admin-muted">旧班级只作来源证据，不自动猜测专业年级，不合并课程教学班或历史成绩。</p></div><button class="btn btn-secondary" :disabled="busy" @click="load()">刷新核对清单</button></header><p v-if="error" class="account-error" role="alert">{{ error }}</p><p v-if="message" role="status">{{ message }}</p>
    <p v-if="loading" role="status">正在加载核对清单…</p>
    <p v-else-if="loadFailed">清单加载失败，请刷新后再核对。</p>
    <template v-else>
    <div class="admin-summary"><span>待确认旧班级 <strong>{{ inventory.unmapped_classes }}</strong></span><span>尚未分行政班学生 <strong>{{ inventory.unassigned_students }}</strong></span></div>
    <p class="admin-muted">先在“专业与行政班”创建目标档案，再明确选择旧班级对应关系。同一学生来自多个旧关系时，必须核对其当前归属。</p><p v-if="!inventory.items.length">暂无旧班级记录。</p>
    <div v-else class="admin-table-wrap"><table class="ds-table"><thead><tr><th>选择</th><th>旧班级 / 学期</th><th>成员</th><th>目标行政班</th></tr></thead><tbody><tr v-for="row in inventory.items" :key="row.id"><td><input v-model="selected" type="checkbox" :value="row.id" :disabled="busy" :aria-label="`选择旧班级 ${row.name} ${row.term_name}`" @change="invalidate" /></td><td>{{ row.name }}<small class="admin-muted admin-block">{{ row.code }} · {{ row.term_name }}</small></td><td>{{ row.active_members }}</td><td><template v-if="row.administrative_class_id"><span>{{ classLabel(row.administrative_class_id) }} · 已确认</span><button v-if="selected.includes(row.id) && !targets[row.id]" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="targets[row.id]=row.administrative_class_id;invalidate()">使用已确认映射</button></template><DsSelect v-else v-model="targets[row.id]" :disabled="busy || !selected.includes(row.id)" :aria-label="`目标行政班 ${row.code} ${row.term_name}`" @update:model-value="invalidate"><option value="">请选择目标行政班</option><option v-for="c in classes" :key="c.id" :value="c.id">{{ classLabel(c.id) }}</option></DsSelect></td></tr></tbody></table></div>
    <TeacherPagination :current-page="page" :page-count="Math.max(1,Math.ceil(inventory.total/20))" :total="inventory.total" :page-size="20" aria-label="旧班级核对分页" :inert="confirming" @change="changePage" />
    <button class="btn btn-primary" type="button" :disabled="!canPreview" @click="preview">{{ busy?'处理中…':plan?'重新预览当前归属':'预览映射与分班' }}</button>
    <section v-if="plan" class="admin-preview"><h3>本次核对：{{ plan.summary.students }} 人</h3><p>新分配 {{ plan.summary.assign }} 人 · 原归属不变 {{ plan.summary.unchanged }} 人 · 待处理 {{ plan.summary.conflicts }} 人</p><ul class="admin-options"><li v-for="row in plan.items" :key="row.student_id"><div><strong>{{ row.real_name }} · {{ row.student_no || '无学号' }}</strong><p v-if="row.message" class="account-error">{{ row.message }}</p><p v-else class="admin-muted">{{ classLabel(row.administrative_class_id) }} · {{ row.action==='assign'?'将建立当前归属':'保持当前归属' }}</p></div><label v-if="row.action==='conflict'">确认当前行政班<DsSelect v-model="assignments[row.student_id]" :disabled="busy" @update:model-value="chooseAssignment"><option value="">请选择后重新预览</option><option v-for="id in row.candidate_class_ids" :key="id" :value="id">{{ classLabel(id) }}</option></DsSelect></label></li></ul><p v-if="previewDirty" role="status">{{ error ? '当前预览不可确认，请重新预览' : '归属选择已修改，请重新预览' }}</p><form class="account-form" @submit.prevent="confirm"><label>核对原因<input v-model="reason" maxlength="500" required :disabled="busy" /></label><p class="admin-muted">修改逐人选择后先重新预览。确认仅建立行政归属，不修改课程名单、提交或成绩。</p><button class="btn btn-primary" :disabled="!canConfirm">确认应用本次映射</button></form></section>
    </template>
  </section>
</template>
