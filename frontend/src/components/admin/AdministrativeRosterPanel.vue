<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { administrativeAPI, allAdministrativeClasses } from '../../api/administrative.js'
import { usersAPI } from '../../api/users.js'
import { errorMessage } from '../../api/accountManagement.js'
import TeacherPagination from '../teacher/TeacherPagination.vue'
const props = defineProps({ klass: { type: Object, required: true } })
const emit = defineEmits(['close', 'changed'])
const rows = ref([]), total = ref(0), page = ref(1), loading = ref(false), history = ref(false)
const query = ref(''), candidates = ref([]), selected = ref([]), targets = ref([])
const error = ref(''), busy = ref(false), action = ref(null)
let generation = 0, searchGeneration = 0
const active = computed(() => props.klass.status === 'active')
async function load() {
  const request = ++generation; loading.value = true; error.value = ''
  try {
    const { data } = await administrativeAPI.listStudents(props.klass.id, { page: page.value, page_size: 20, history: history.value })
    if (request === generation) { rows.value = data.items; total.value = data.total; selected.value = [] }
  } catch (e) { if (request === generation) error.value = errorMessage(e) }
  finally { if (request === generation) loading.value = false }
}
async function search() {
  const request = ++searchGeneration
  try {
    const { data } = await usersAPI.listStudents({ q: query.value.trim() || undefined, page: 1, page_size: 30 })
    if (request === searchGeneration) candidates.value = data.items || []
  } catch (e) { if (request === searchGeneration) error.value = errorMessage(e) }
}
async function transfer() {
  error.value = ''
  try {
    targets.value = (await allAdministrativeClasses({ status: 'active' })).filter(c => c.id !== props.klass.id)
    action.value = { kind: 'transfer', target: '', reason: '', studentIds: [...selected.value] }
  } catch (e) { error.value = errorMessage(e) }
}
async function apply() {
  if (busy.value || !action.value?.reason.trim()) return
  busy.value = true; error.value = ''
  try {
    const a = action.value
    if (a.kind === 'add') await administrativeAPI.addStudents(props.klass.id, { student_ids: [a.student.id], reason: a.reason })
    else if (a.kind === 'remove') await administrativeAPI.removeStudent(props.klass.id, a.student.id, a.reason)
    else await administrativeAPI.transferStudents(props.klass.id, { student_ids: a.studentIds, target_class_id: Number(a.target), reason: a.reason })
    action.value = null; candidates.value = []; await load(); emit('changed')
  } catch (e) { error.value = errorMessage(e) }
  finally { busy.value = false }
}
watch(() => props.klass.id, () => { page.value = 1; history.value = false; candidates.value = []; searchGeneration++; load() }, { immediate: true })
onBeforeUnmount(() => { generation++; searchGeneration++ })
</script>
<template>
  <section class="admin-panel administrative-roster">
    <header class="admin-section-head"><div><button class="btn btn-ghost btn-sm" type="button" @click="emit('close')">← 返回行政班列表</button><h2>{{ klass.major?.name }} · {{ klass.entry_year }}级 · {{ klass.name }}</h2><p class="admin-muted">行政归属变更不会修改课程名单或历史成绩。</p></div><RouterLink v-if="active" class="btn btn-secondary" :to="{path:'/admin/accounts',query:{administrative_class_id:klass.id}}">导入班内学生</RouterLink></header>
    <p v-if="error" role="alert" class="account-error">{{ error }}</p>
    <form v-if="active" class="admin-toolbar" @submit.prevent="search"><label>查找已有学生<input v-model="query" placeholder="姓名、学号或账号" /></label><button class="btn btn-secondary">搜索</button><button class="btn btn-secondary" type="button" :disabled="!selected.length || busy" @click="transfer">行政转班（{{ selected.length }}）</button></form>
    <ul v-if="candidates.length" class="admin-candidates"><li v-for="student in candidates" :key="student.id"><span>{{ student.real_name }} · {{ student.student_no || student.username }}</span><button type="button" class="btn btn-ghost btn-sm" @click="action={kind:'add',student,reason:''}">加入此行政班</button></li></ul>
    <label class="admin-check"><input v-model="history" type="checkbox" @change="page=1;load()" /> 包含历史关系</label>
    <p v-if="loading" role="status">正在加载名单…</p><p v-else-if="!rows.length" class="admin-muted">暂无行政成员，可搜索学生或导入名单。</p>
    <div v-else class="admin-table-wrap"><table class="ds-table"><thead><tr><th>选择</th><th>姓名</th><th>学号 / 账号</th><th>关系状态</th><th>操作</th></tr></thead><tbody><tr v-for="row in rows" :key="row.membership_id"><td><input v-if="active && row.status==='active'" v-model="selected" type="checkbox" :value="row.id" :aria-label="`选择 ${row.real_name}`" /></td><td>{{ row.real_name }}</td><td>{{ row.student_no || row.username }}</td><td>{{ {active:'在班',removed:'已离班',transferred:'已转班'}[row.status] || row.status }}</td><td><button v-if="active && row.status==='active'" class="btn btn-ghost btn-sm" type="button" @click="action={kind:'remove',student:row,reason:''}">移出行政班</button></td></tr></tbody></table></div>
    <TeacherPagination :current-page="page" :page-count="Math.max(1,Math.ceil(total/20))" :total="total" :page-size="20" aria-label="行政班成员分页" @change="page=$event;load()" />
    <Teleport to="body"><div v-if="action" class="modal-backdrop" @click.self="!busy && (action=null)"><section v-dialog-focus class="modal" role="dialog" aria-modal="true" aria-label="确认行政名单变更" @keydown.esc="!busy && (action=null)"><header class="modal-head"><h2>确认行政名单变更</h2></header><form @submit.prevent="apply"><div class="modal-body account-form"><p>{{ action.kind==='transfer' ? `转移已选择的 ${action.studentIds.length} 名学生` : `${action.kind==='add'?'加入':'移出'}：${action.student.real_name}` }}。课程安排与成绩保持原归属。</p><p v-if="error" role="alert" class="account-error">{{ error }}</p><label v-if="action.kind==='transfer'">目标行政班<DsSelect v-model="action.target" required :disabled="busy"><option value="">请选择</option><option v-for="c in targets" :key="c.id" :value="c.id">{{ c.major?.name }} · {{ c.entry_year }}级 · {{ c.name }}（{{ c.code }}）</option></DsSelect></label><label>操作原因<input v-model="action.reason" required maxlength="500" :disabled="busy" /></label></div><footer class="modal-foot"><button type="button" class="btn btn-ghost" :disabled="busy" @click="action=null">取消</button><button class="btn btn-primary" :disabled="busy">{{ busy?'保存中…':'确认变更' }}</button></footer></form></section></div></Teleport>
  </section>
</template>
