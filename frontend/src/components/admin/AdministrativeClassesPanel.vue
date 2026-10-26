<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { administrativeAPI } from '../../api/administrative.js'
import { errorMessage } from '../../api/accountManagement.js'
import TeacherPagination from '../teacher/TeacherPagination.vue'
import AdministrativeRosterPanel from './AdministrativeRosterPanel.vue'
import AppIcon from '../ui/AppIcon.vue'
const majors = ref([]), classes = ref([]), total = ref(0), page = ref(1), loading = ref(true)
const filters = ref({ q: '', major_id: '', entry_year: '', status: 'active' })
const selected = ref(null), action = ref(null), busy = ref(false), error = ref('')
const availableMajors = computed(() => majors.value.filter(m=>m.status==='active'))
const dialogId = useId()
const actionSubject = computed(() => action.value?.kind === 'major' ? '专业' : '行政班')
const actionTitle = computed(() => `${action.value?.row ? '编辑' : '新增'}${actionSubject.value}`)
const actionDescription = computed(() => {
  if (action.value?.row) return '更新档案信息，状态调整需填写操作原因。'
  return action.value?.kind === 'major'
    ? '建立专业档案，用于管理行政班的专业归属。'
    : '建立行政班档案，用于维护学生的长期归属。'
})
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
function begin(kind,row=null) { error.value='';action.value={kind,row,code:row?.code || '',name:row?.name || '',major_id:row?.major_id || '',entry_year:row?.entry_year || new Date().getFullYear(),status:row?.status || 'active',reason:''} }
function closeAction() { if (!busy.value) action.value = null }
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
    <Teleport to="body">
      <div v-if="action" class="modal-backdrop" @click.self="closeAction">
        <section
          v-dialog-focus
          class="modal academic-dialog"
          role="dialog"
          aria-modal="true"
          :aria-labelledby="`${dialogId}-title`"
          :aria-describedby="`${dialogId}-description`"
          @keydown.esc="closeAction"
        >
          <header class="modal-head">
            <div>
              <h2 :id="`${dialogId}-title`">{{ actionTitle }}</h2>
              <p :id="`${dialogId}-description`" class="academic-dialog-description">{{ actionDescription }}</p>
            </div>
            <button type="button" class="btn btn-ghost btn-icon" aria-label="关闭弹窗" :disabled="busy" @click="closeAction">
              <AppIcon name="close" :size="18" />
            </button>
          </header>

          <form class="academic-dialog-form" :aria-busy="busy" @submit.prevent="apply">
            <div class="modal-body academic-dialog-body">
              <fieldset class="academic-dialog-fields" :disabled="busy">
                <p v-if="error" class="account-error" role="alert">{{ error }}</p>
                <div class="academic-dialog-field">
                  <label :for="`${dialogId}-code`">编码<span class="academic-dialog-required" aria-hidden="true">*</span></label>
                  <input
                    :id="`${dialogId}-code`"
                    v-model="action.code"
                    class="input input-lg"
                    :placeholder="action.kind === 'major' ? '例如：DATA' : '例如：DATA-2026-01'"
                    :aria-describedby="`${dialogId}-code-hint`"
                    required
                    maxlength="80"
                  />
                  <p :id="`${dialogId}-code-hint`" class="academic-dialog-hint">填写学校使用的{{ actionSubject }}编码，便于识别与管理。</p>
                </div>
                <div class="academic-dialog-field">
                  <label :for="`${dialogId}-name`">名称<span class="academic-dialog-required" aria-hidden="true">*</span></label>
                  <input :id="`${dialogId}-name`" v-model="action.name" class="input input-lg" :placeholder="action.kind === 'major' ? '例如：大数据专业' : '例如：大数据1班'" required maxlength="160" />
                </div>

                <div v-if="action.kind === 'class'" class="academic-dialog-row">
                  <div class="academic-dialog-field">
                    <label :for="`${dialogId}-major`">专业<span class="academic-dialog-required" aria-hidden="true">*</span></label>
                    <DsSelect :id="`${dialogId}-major`" v-model="action.major_id" aria-label="专业" :disabled="busy" required>
                      <option value="">请选择专业</option>
                      <option v-for="m in majors" :key="m.id" :value="m.id" :disabled="m.status !== 'active'">{{ m.name }}</option>
                    </DsSelect>
                  </div>
                  <div class="academic-dialog-field">
                    <label :for="`${dialogId}-year`">入学年级<span class="academic-dialog-required" aria-hidden="true">*</span></label>
                    <input :id="`${dialogId}-year`" v-model="action.entry_year" class="input input-lg" type="number" min="1900" max="9999" required />
                  </div>
                </div>

                <template v-if="action.row">
                  <div class="academic-dialog-field">
                    <label :for="`${dialogId}-status`">状态</label>
                    <DsSelect :id="`${dialogId}-status`" v-model="action.status" aria-label="状态" :disabled="busy">
                      <option value="active">使用中</option>
                      <option value="archived">归档</option>
                    </DsSelect>
                    <p class="academic-dialog-hint">有有效成员的行政班、仍有有效行政班的专业不能归档。</p>
                  </div>
                  <div class="academic-dialog-field">
                    <label :for="`${dialogId}-reason`">操作原因<span class="academic-dialog-required" aria-hidden="true">*</span></label>
                    <input :id="`${dialogId}-reason`" v-model="action.reason" class="input input-lg" placeholder="请说明本次修改的原因" maxlength="500" required />
                  </div>
                </template>
              </fieldset>
            </div>
            <footer class="modal-foot">
              <button type="button" class="btn btn-secondary" :disabled="busy" @click="closeAction">取消</button>
              <button type="submit" class="btn btn-primary" :disabled="busy">{{ busy ? '保存中…' : '保存' }}</button>
            </footer>
          </form>
        </section>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
/* Scoped styles follow the teleported dialog without changing other admin modals. */
.academic-dialog {
  max-width: 480px;
  max-height: calc(100dvh - var(--space-8));
  overflow: hidden;
}
.academic-dialog .modal-head { padding: var(--space-6) var(--space-6) var(--space-5); border-bottom: 0; }
.academic-dialog .modal-head h2 { font-family: var(--font-body); font-size: var(--text-xl); letter-spacing: normal; }
.academic-dialog .modal-head .btn-icon { flex: none; color: var(--muted); }
.academic-dialog-description { margin: var(--space-2) 0 0; color: var(--muted); font-size: var(--text-base); line-height: var(--lh-body); }
.academic-dialog-form { display: flex; flex-direction: column; min-height: 0; }
.academic-dialog-body { padding: 0 var(--space-6) var(--space-6); }
.academic-dialog-fields {
  display: grid;
  gap: var(--space-5);
  min-width: 0;
  margin: 0;
  padding: 0;
  border: 0;
}
.academic-dialog-fields .account-error { margin: 0; font-size: var(--text-base); }
.academic-dialog-field { display: grid; align-content: start; gap: var(--space-2); min-width: 0; }
.academic-dialog-field label { font-size: var(--text-base); font-weight: 500; }
.academic-dialog-field .input { width: 100%; min-width: 0; }
.academic-dialog-field :deep(.ds-select) { height: var(--h-input-lg); }
.academic-dialog-required { margin-left: var(--space-1); color: var(--danger); }
.academic-dialog-hint { margin: 0; color: var(--muted); font-size: var(--text-sm); line-height: var(--lh-body); }
.academic-dialog-row { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-4); }
.academic-dialog .modal-foot { padding: var(--space-4) var(--space-6); background: var(--surface-sunken); }
.academic-dialog .modal-foot .btn { min-width: 72px; height: var(--h-btn-lg); }

@media (max-width: 480px) {
  .academic-dialog .modal-head { padding: var(--space-5) var(--space-4) var(--space-4); }
  .academic-dialog-body { padding: 0 var(--space-4) var(--space-5); }
  .academic-dialog .modal-foot { padding: var(--space-4); }
  .academic-dialog-row { grid-template-columns: minmax(0, 1fr); }
}
</style>
