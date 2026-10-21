<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { administrativeAPI } from '../../api/administrative.js'
import { errorMessage } from '../../api/accountManagement.js'
import TeacherPagination from '../teacher/TeacherPagination.vue'
import AdministrativeRosterPanel from './AdministrativeRosterPanel.vue'
const majors = ref([]), classes = ref([]), total = ref(0), page = ref(1), loading = ref(true)
const filters = ref({ q: '', major_id: '', entry_year: '', status: 'active' })
const selected = ref(null), action = ref(null), busy = ref(false), error = ref('')
const availableMajors = computed(() => majors.value.filter(m=>m.status==='active'))
let generation = 0
async function loadMajors() {
  const result=[]
  for (let p=1; ; p++) { const {data}=await administrativeAPI.listMajors({page:p,page_size:100});result.push(...data.items);if(result.length>=data.total || !data.items.length) break }
  majors.value=result
}
async function load() {
  const request=++generation;loading.value=true;error.value=''
  try {
    const {data}=await administrativeAPI.listClasses({page:page.value,page_size:20,q:filters.value.q || undefined,major_id:filters.value.major_id || undefined,entry_year:filters.value.entry_year || undefined,status:filters.value.status || undefined})
    if(request===generation) { classes.value=data.items;total.value=data.total;if(selected.value) selected.value=data.items.find(c=>c.id===selected.value.id) || selected.value }
  } catch(e) { if(request===generation) error.value=errorMessage(e) }
  finally { if(request===generation) loading.value=false }
}
function begin(kind,row=null) { action.value={kind,row,code:row?.code || '',name:row?.name || '',major_id:row?.major_id || '',entry_year:row?.entry_year || new Date().getFullYear(),status:row?.status || 'active',reason:''} }
async function apply() {
  if(busy.value) return
  busy.value=true;error.value=''
  try {
    const a=action.value
    const data={code:a.code,name:a.name}
    if(a.kind==='class') Object.assign(data,{major_id:Number(a.major_id),entry_year:Number(a.entry_year)})
    if(a.row) Object.assign(data,{status:a.status,reason:a.reason})
    if(a.kind==='major') await (a.row?administrativeAPI.updateMajor(a.row.id,data):administrativeAPI.createMajor(data))
    else await (a.row?administrativeAPI.updateClass(a.row.id,data):administrativeAPI.createClass(data))
    action.value=null;await loadMajors();await load()
  } catch(e) { error.value=errorMessage(e) }
  finally { busy.value=false }
}
onMounted(async()=>{try{await loadMajors();await load()}catch(e){error.value=errorMessage(e);loading.value=false}})
onBeforeUnmount(()=>generation++)
</script>
<template>
  <AdministrativeRosterPanel v-if="selected" :klass="selected" @close="selected=null" @changed="load" />
  <div v-else class="admin-two-columns">
    <aside class="admin-panel"><header class="admin-section-head"><h2>专业</h2><button type="button" class="btn btn-secondary btn-sm" @click="begin('major')">新增专业</button></header><p class="admin-muted">专业与行政班跨学期延续。</p><p v-if="!majors.length">暂无专业，请先建立专业档案。</p><ul class="admin-options"><li v-for="m in majors" :key="m.id"><div><strong>{{ m.name }}</strong><small>{{ m.code }} · {{ m.status==='active'?'使用中':'已归档' }}</small></div><button class="btn btn-ghost btn-sm" type="button" @click="begin('major',m)">编辑</button></li></ul></aside>
    <section class="admin-panel"><header class="admin-section-head"><div><h2>行政班</h2><p class="admin-muted">维护学生归属；课程名单在授课安排中独立管理。</p></div><button class="btn btn-primary" type="button" :disabled="!availableMajors.length" @click="begin('class')">新增行政班</button></header><p v-if="error" class="account-error" role="alert">{{ error }}</p>
      <form class="admin-toolbar" @submit.prevent="page=1;load()"><label>搜索<input v-model="filters.q" placeholder="班名或编码" /></label><label>专业<DsSelect v-model="filters.major_id"><option value="">全部专业</option><option v-for="m in majors" :key="m.id" :value="m.id">{{ m.name }}</option></DsSelect></label><label>入学年级<input v-model="filters.entry_year" type="number" min="1900" max="9999" placeholder="例如2024" /></label><label>状态<DsSelect v-model="filters.status"><option value="active">使用中</option><option value="archived">已归档</option><option value="">全部状态</option></DsSelect></label><button class="btn btn-secondary">筛选</button></form>
      <p v-if="loading" role="status">正在加载行政班…</p><p v-else-if="!classes.length" class="admin-muted">暂无符合条件的行政班。</p><ul v-else class="admin-class-list"><li v-for="c in classes" :key="c.id"><button class="admin-row-title" type="button" @click="selected=c"><strong>{{ c.major?.name }} · {{ c.entry_year }}级 · {{ c.name }}</strong><span>{{ c.code }} · {{ c.student_count }}人 · {{ c.status==='active'?'使用中':'已归档' }}</span></button><button type="button" class="btn btn-ghost btn-sm" @click="begin('class',c)">编辑 / 归档</button></li></ul><TeacherPagination :current-page="page" :page-count="Math.max(1,Math.ceil(total/20))" :total="total" :page-size="20" aria-label="行政班列表分页" @change="page=$event;load()" />
    </section>
    <Teleport to="body"><div v-if="action" class="modal-backdrop" @click.self="!busy && (action=null)"><section v-dialog-focus class="modal" role="dialog" aria-modal="true" :aria-label="`${action.row?'编辑':'新增'}${action.kind==='major'?'专业':'行政班'}`" @keydown.esc="!busy && (action=null)"><header class="modal-head"><h2>{{ action.row?'编辑':'新增' }}{{ action.kind==='major'?'专业':'行政班' }}</h2></header><form @submit.prevent="apply"><fieldset class="modal-body account-form" :disabled="busy"><p v-if="error" class="account-error" role="alert">{{ error }}</p><label>编码<input v-model="action.code" required maxlength="80" /></label><label>名称<input v-model="action.name" required maxlength="160" /></label><template v-if="action.kind==='class'"><label>专业<DsSelect v-model="action.major_id" required><option value="">请选择专业</option><option v-for="m in majors" :key="m.id" :value="m.id" :disabled="m.status!=='active'">{{ m.name }}</option></DsSelect></label><label>入学年级<input v-model="action.entry_year" type="number" min="1900" max="9999" required /></label></template><template v-if="action.row"><label>状态<DsSelect v-model="action.status"><option value="active">使用中</option><option value="archived">归档</option></DsSelect></label><p class="admin-muted">有有效成员的行政班、仍有有效行政班的专业不能归档。</p><label>操作原因<input v-model="action.reason" maxlength="500" required /></label></template></fieldset><footer class="modal-foot"><button type="button" class="btn btn-ghost" :disabled="busy" @click="action=null">取消</button><button class="btn btn-primary" :disabled="busy">{{ busy?'保存中…':'保存' }}</button></footer></form></section></div></Teleport>
  </div>
</template>
