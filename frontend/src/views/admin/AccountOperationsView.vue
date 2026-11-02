<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import { administrativeAPI } from '../../api/administrative.js'
import { offeringsAPI } from '../../api/offerings.js'
import { usersAPI } from '../../api/users.js'
import { accountAPI, batchKinds, batchStatuses, downloadBlob, errorMessage } from '../../api/accountManagement.js'
import { areaPathForRole } from '../../router/roleHome.js'
import { useAuthStore } from '../../stores/auth.js'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const role = computed(() => auth.role || auth.user?.role || '')
const isTeacher = computed(() => role.value === 'teacher')
const area = (suffix) => areaPathForRole(role.value, suffix)
const batchPath = (id) => area(`/batches/${id}`)
const kind = ref(route.query.administrative_class_id ? 'administrative_class_students' : 'administrative_students')
const classId = ref(route.query.administrative_class_id || '')
const classes = ref([])
const activeClasses = ref([])
const file = ref(null)
const batches = ref([])
const page = ref(1)
const total = ref(0)
const offeringId = ref('')
const offerings = ref([])
const auditEvents = ref([])
const auditPage = ref(1)
const auditTotal = ref(0)
const studentForm = ref({ student_no: '', real_name: '', department: '', administrative_class_id: '', offering_id: '', reason: '' })
const studentBusy = ref(false)
const studentError = ref('')
const studentNotice = ref('')
const classDialogOpen = ref(false)
const classDialogBusy = ref(false)
const classDialogError = ref('')
const classForm = ref({ major_id: '', entry_year: '', code: '', name: '', reason: '' })
const majors = ref([])
const majorsLoading = ref(false)
const busy = ref(false)
const error = ref('')
const resetScope = ref('class')
const resetQuery = ref('')
const resetMode = ref('file')
const resetFile = ref(null)
const resetClassId = ref(route.query.administrative_class_id || '')
const resetReady = computed(() => resetScope.value === 'class' ? !!resetClassId.value : resetMode.value === 'file' ? !!resetFile.value : true)
// 教师只能把新账号加入自己的教学班：仅 active 且非只读的教学班可选。
const offeringChoices = computed(() => offerings.value.filter(item => item.status === 'active' && !item.read_only))
const canCreateStudent = computed(() => [studentForm.value.student_no, studentForm.value.real_name, studentForm.value.reason,
  ...(isTeacher.value ? [studentForm.value.administrative_class_id] : [])].every(value => String(value ?? '').trim()))
const classDialogReady = computed(() => [classForm.value.major_id, classForm.value.entry_year, classForm.value.code, classForm.value.name, classForm.value.reason].every(value => String(value ?? '').trim()))
const actorRoles = { admin: '管理员', teacher: '教师', student: '学生' }
// 审计动作用中文展示，原始 action 保留在 title 中便于追溯。
const actionLabels = {
  'user.create': '创建学生账号',
  'user.department_fill': '补全院系',
  'offering.create': '创建课程教学班',
  'administrative_class.create': '创建行政班',
  'administrative_class.assign': '分配行政班',
  'offering.students.add': '加入课程名单',
  'offering.student.remove': '移出课程名单',
  'offering.student.transfer': '课程转班',
  'password.reset': '重置学生密码',
  'credential.export': '导出临时凭据',
  'batch.confirm': '确认批次',
  'batch.complete': '批次完成',
  'account_policy.update': '更新账号策略',
  'gradebook.bind': '绑定成绩册',
  'offering.task.copy': '复制教学任务',
  'offering.experiment.release': '发布本班实验',
  'offering.update': '更新授课安排',
  'class.members_change': '调整班级成员',
  'password.cli_reset': '重置账号密码',
}
function actionLabel(action) { return actionLabels[action] || action }
function classLabel(item) {
  if (!item) return ''
  const base = [item.major?.name, item.entry_year ? `${item.entry_year}级` : '', item.name].filter(Boolean).join(' · ')
  return item.code ? `${base}（${item.code}）` : base
}
async function allPages(fetcher) {
  const rows = []; let current = 1
  while (true) { const { data } = await fetcher({ page: current++, page_size: 100 }); rows.push(...data.items); if (rows.length >= data.total || !data.items.length) return rows }
}
async function loadBatches() {
  try { const { data } = await accountAPI.batches({ page: page.value }); batches.value = data.items; total.value = data.total }
  catch (e) { error.value = errorMessage(e) }
}
async function loadAudit() {
  try { const { data } = await accountAPI.audit({ page: auditPage.value }); auditEvents.value = data.items || []; auditTotal.value = data.total || 0 }
  catch (e) { error.value = errorMessage(e) }
}
async function loadAll() {
  // 教师账号操作记录只需要本人教学班；管理员仍使用行政班与学生筛选。
  const tasks = [loadBatches(), loadAudit(), allPages(administrativeAPI.listClasses).then(rows => { classes.value = rows }),
    administrativeAPI.listClasses({ status: 'active', page: 1, page_size: 100 }).then(({ data }) => { activeClasses.value = data.items || [] })]
  if (isTeacher.value) tasks.push(offeringsAPI.options().then(({ data }) => { offerings.value = data.items || [] }))
  try { await Promise.all(tasks) } catch (e) { error.value = errorMessage(e) }
}
onMounted(loadAll)
async function loadMajors() {
  if (majors.value.length || majorsLoading.value) return
  majorsLoading.value = true; classDialogError.value = ''
  try { const { data } = await administrativeAPI.listMajors({ status: 'active', page: 1, page_size: 100 }); majors.value = data.items || [] }
  catch (e) { classDialogError.value = e.response?.data?.detail?.message || '专业列表加载失败，请重试' }
  finally { majorsLoading.value = false }
}
function openClassDialog() {
  classForm.value = { major_id: '', entry_year: '', code: '', name: '', reason: '' }
  classDialogError.value = ''
  classDialogOpen.value = true
  loadMajors()
}
async function createAdministrativeClass() {
  if (classDialogBusy.value || !classDialogReady.value) return
  const form = classForm.value
  classDialogBusy.value = true; classDialogError.value = ''
  try {
    const { data } = await administrativeAPI.createClass({
      code: form.code.trim(), name: form.name.trim(), entry_year: Number(form.entry_year), major_id: Number(form.major_id),
      reason: form.reason.trim(),
    })
    classes.value = [data, ...classes.value]
    activeClasses.value = [data, ...activeClasses.value]
    studentForm.value.administrative_class_id = data.id
    classDialogOpen.value = false
    studentNotice.value = `行政班已创建并选中：${classLabel(data)}。${form.reason.trim() ? `原因：${form.reason.trim()}` : ''}`
  } catch (e) {
    classDialogError.value = e.response?.data?.detail?.message || '创建行政班失败，请检查编码后重试'
  } finally { classDialogBusy.value = false }
}
async function createStudent() {
  if (studentBusy.value || !canCreateStudent.value) return
  const form = studentForm.value
  const realName = form.real_name.trim()
  studentBusy.value = true; studentError.value = ''; studentNotice.value = ''
  try {
    const payload = {
      student_no: form.student_no.trim(), real_name: realName, role: 'student', reason: form.reason.trim(),
    }
    // 教师必须带行政班；管理员可留空（未分班例外）。
    if (form.administrative_class_id) payload.administrative_class_id = Number(form.administrative_class_id)
    if (form.department.trim()) payload.department = form.department.trim()
    if (isTeacher.value && form.offering_id) payload.offering_id = Number(form.offering_id)
    await usersAPI.create(payload)
    studentForm.value = { student_no: '', real_name: '', department: '', administrative_class_id: '', offering_id: '', reason: '' }
    studentNotice.value = payload.offering_id
      ? `${realName} 的账号已创建并加入本人教学班，可在「班级与学员」下载临时凭据。`
      : payload.administrative_class_id
        ? `${realName} 的账号已创建并加入所选行政班，首次登录须修改密码。`
        : `${realName} 的账号已创建（未分班，管理员例外），首次登录须修改密码。`
    await loadAudit()
  } catch (e) {
    studentError.value = e.response?.data?.detail?.message || '创建学生失败，请检查学号后重试'
  } finally { studentBusy.value = false }
}
async function template() {
  try { downloadBlob((await accountAPI.template(kind.value)).data, `${kind.value}.xlsx`) }
  catch (e) { error.value = errorMessage(e) }
}
async function preview() {
  if (!file.value) { error.value = '请选择名单文件'; return }
  busy.value = true; error.value = ''
  try {
    const data = new FormData(); data.append('kind', kind.value); data.append('file', file.value)
    if (kind.value === 'administrative_class_students' && classId.value) data.append('administrative_class_id', classId.value)
    if (isTeacher.value && offeringId.value) data.append('offering_id', String(offeringId.value))
    const result = await accountAPI.preview(data)
    await router.push(batchPath(result.data.id))
  } catch (e) { error.value = e.response?.status === 413 ? '名单文件最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e) }
  finally { busy.value = false }
}
async function resetTemplate() {
  try { downloadBlob((await accountAPI.resetTemplate()).data, '学生密码重置名单.xlsx') }
  catch (e) { error.value = errorMessage(e) }
}
async function previewReset() {
  if (!resetReady.value) { error.value = resetScope.value === 'class' ? '请选择行政班' : '请选择重置名单文件'; return }
  busy.value = true; error.value = ''
  try {
    let result
    if (resetScope.value === 'filter' && resetMode.value === 'file') {
      const form = new FormData(); form.append('file', resetFile.value)
      result = await accountAPI.previewResetFile(form)
    } else {
      const selection = resetScope.value === 'class' ? { administrative_class_id: Number(resetClassId.value) } : { all_matching: true, q: resetQuery.value.trim() || null }
      result = await accountAPI.previewReset(selection)
    }
    const { data } = result
    await router.push(batchPath(data.id))
  } catch (e) { error.value = e.response?.status === 413 ? '重置名单最大 5 MiB，请检查文件大小或代理限制' : errorMessage(e) }
  finally { busy.value = false }
}
</script>
<template>
  <AppLayout content-mode="list"><div class="account-page">
    <header><h1>名单与批次</h1><p class="account-muted">先预检，再确认。导入只追加名单，不移除未出现在文件中的学生。</p></header>
    <p v-if="route.query.class_id" class="account-notice">旧班级链接不能直接作为行政班使用，请重新选择目标行政班。</p>
    <p v-if="error" role="alert" class="account-error">{{ error }}</p>
    <section class="account-panel account-panel--student">
      <header class="operation-heading"><h2>新建学生</h2><p class="account-muted">{{ isTeacher ? '学号即登录账号，必须选择已建档的行政班；可同时加入本人教学班。学生首次登录须修改密码。' : '学号即登录账号；行政班可留空（未分班例外）。学生首次登录须修改密码。' }}</p></header>
      <form class="account-form student-form" @submit.prevent="createStudent">
        <div class="student-form-grid">
          <label>学号<input v-model="studentForm.student_no" required maxlength="40" placeholder="须全校唯一" :disabled="studentBusy" /></label>
          <label>姓名<input v-model="studentForm.real_name" required maxlength="80" :disabled="studentBusy" /></label>
          <label>院系（可选）<input v-model="studentForm.department" maxlength="120" :disabled="studentBusy" /></label>
          <label>行政班{{ isTeacher ? '' : '（可选，留空=未分班）' }}<DsSelect v-model="studentForm.administrative_class_id" :required="isTeacher" :disabled="studentBusy"><option value="">{{ isTeacher ? '请选择行政班' : '留空=未分班（管理员）' }}</option><option v-for="c in activeClasses" :key="c.id" :value="c.id">{{ classLabel(c) }}</option></DsSelect></label>
          <label v-if="isTeacher">同时加入教学班（可选）<DsSelect v-model="studentForm.offering_id" :disabled="studentBusy"><option value="">暂不加入教学班</option><option v-for="o in offeringChoices" :key="o.id" :value="o.id">{{ o.class_name || o.code }}（{{ o.code }}）</option></DsSelect></label>
          <label>原因<input v-model="studentForm.reason" required maxlength="500" placeholder="如：本学期补录学生" :disabled="studentBusy" /></label>
        </div>
        <div class="student-form-actions">
          <button type="button" class="btn-ghost" :disabled="studentBusy" @click="openClassDialog">新建行政班</button>
          <button class="btn-primary" :disabled="studentBusy || !canCreateStudent">{{ studentBusy ? '正在创建…' : '创建学生账号' }}</button>
        </div>
        <p v-if="studentError" role="alert" class="account-error">{{ studentError }}</p>
        <p v-if="studentNotice" role="status" class="account-notice">{{ studentNotice }}</p>
      </form>
    </section>
    <div class="account-grid account-grid--operations">
      <section class="account-panel account-panel--operation">
        <header class="operation-heading"><h2>Excel 名单导入</h2><p class="account-muted">{{ isTeacher ? '批量创建学生账号或把已有学生加入本人教学班。已有账号的密码不会被覆盖。' : '批量创建学生账号或追加行政名单。已有账号的密码不会被覆盖。' }}</p></header>
        <form class="account-form" @submit.prevent="preview">
          <label>导入类型<DsSelect v-model="kind"><option value="administrative_students">学生账号及行政归属</option><option value="administrative_class_students">某行政班学生名单</option><option v-if="!isTeacher" value="administrative_classes">行政班档案</option></DsSelect></label>
          <label v-if="kind === 'administrative_class_students'">目标行政班<DsSelect v-model="classId" required><option value="">请选择</option><option v-for="c in activeClasses" :key="c.id" :value="c.id">{{ classLabel(c) }}</option></DsSelect></label>
          <label v-if="isTeacher">目标教学班（可选）<DsSelect v-model="offeringId" :disabled="busy"><option value="">暂不绑定教学班</option><option v-for="o in offeringChoices" :key="o.id" :value="o.id">{{ o.class_name || o.code }}（{{ o.code }}）</option></DsSelect></label>
          <p class="account-muted">{{ isTeacher ? '模板共 7 列：学号、姓名、院系、行政班编码、行政班名称、专业编码、入学年份。教师导入时行政班编码每行必填；编码不存在但专业编码、入学年份和行政班名称齐全时，预览会提示将自动建班，请在确认页核对。' : '模板共 7 列：学号、姓名、院系、行政班编码、行政班名称、专业编码、入学年份。行政班跨学期延续，不关联课程；专业和行政班须先建档。' }}</p>
          <button type="button" class="btn-ghost" @click="template">下载 Excel 模板</button>
          <label>名单文件<input type="file" accept=".xlsx" required @change="file = $event.target.files[0]" /></label>
          <small class="account-muted">单表，最多 5000 行 / 5 MiB。学号、专业编码和行政班编码请使用文本格式。</small>
          <button class="btn-primary operation-submit" :disabled="busy">{{ busy ? '正在预检…' : '上传并预检' }}</button>
        </form>
      </section>
      <section class="account-panel account-panel--operation">
        <header class="operation-heading"><h2>批量重置学生密码</h2><p class="account-muted">每人生成独立随机临时密码。禁用或正在考试的学生会跳过；执行后旧登录失效，请下载凭据发放。</p></header>
        <form class="account-form" @submit.prevent="previewReset">
          <label>选择范围<DsSelect v-model="resetScope" :disabled="busy"><option value="class">整个行政班</option><option value="filter">全部匹配学生</option></DsSelect></label>
          <label v-if="resetScope === 'class'">行政班<DsSelect v-model="resetClassId" required :disabled="busy"><option value="">请选择</option><option v-for="c in classes" :key="c.id" :value="c.id">{{ classLabel(c) }}</option></DsSelect></label>
          <template v-else>
            <fieldset class="reset-method"><legend>匹配方式</legend><div class="reset-method-options">
              <label><input v-model="resetMode" type="radio" value="file" :disabled="busy" /> Excel 名单匹配</label>
              <label><input v-model="resetMode" type="radio" value="query" :disabled="busy" /> 条件筛选</label>
            </div></fieldset>
            <template v-if="resetMode === 'file'">
              <button type="button" class="btn-ghost reset-template" :disabled="busy" @click="resetTemplate">下载重置名单模板</button>
              <label>重置名单文件<input type="file" accept=".xlsx" required :disabled="busy" @change="resetFile = $event.target.files[0] || null" /></label>
              <small class="account-muted">按学号匹配现有学生；姓名可选，填写后会核对。单表，最多 5000 行 / 5 MiB，学号须为文本格式。</small>
            </template>
            <template v-else>
              <label>精确匹配姓名、账号或学号<input v-model="resetQuery" :disabled="busy" placeholder="输入完整姓名、账号或学号" /></label>
              <p class="account-notice reset-scope-note">留空将选择全部学生，请在下一步仔细核对人数。</p>
            </template>
          </template>
          <button class="btn-primary operation-submit" :disabled="busy || !resetReady">{{ busy ? '正在预览…' : '预览重置名单' }}</button>
        </form>
      </section>
    </div>
    <section class="account-panel"><div class="account-actions"><h2>操作批次</h2><button class="btn-ghost" @click="loadBatches">刷新</button></div>
      <p v-if="!batches.length" class="account-muted">还没有批次。上传文件预检后，会在这里留下记录。</p>
      <table v-else class="account-data"><thead><tr><th>操作</th><th>状态</th><th>创建时间</th><th>详情</th></tr></thead><tbody><tr v-for="b in batches" :key="b.id"><td>{{ batchKinds[b.kind] }}</td><td>{{ batchStatuses[b.status] }}</td><td>{{ new Date(b.created_at).toLocaleString() }}</td><td><RouterLink :to="batchPath(b.id)">查看批次</RouterLink></td></tr></tbody></table>
      <TeacherPagination :current-page="page" :page-count="Math.max(1, Math.ceil(total / 20))" :total="total" :page-size="20" @change="page = $event; loadBatches()" />
    </section>
    <section class="account-panel">
      <div class="account-actions"><h2>{{ isTeacher ? '我的账号操作记录' : '账号操作记录' }}</h2><button class="btn-ghost" @click="loadAudit">刷新</button></div>
      <p class="account-muted">{{ isTeacher ? '仅显示本人的账号操作，用于核对班级建号、重置与凭据签发。' : '显示账号管理操作，可按批次追溯复核人、目标与原因。' }}</p>
      <p v-if="!auditEvents.length" class="account-muted">暂无账号操作记录。</p>
      <table v-else class="account-data"><thead><tr><th>时间</th><th>动作</th><th>目标</th><th>原因</th></tr></thead><tbody><tr v-for="event in auditEvents" :key="event.id"><td>{{ new Date(event.created_at).toLocaleString() }}</td><td><span :title="event.action">{{ actionLabel(event.action) }}</span><p v-if="event.changes?.actor_role">{{ actorRoles[event.changes.actor_role] || event.changes.actor_role }}</p></td><td>{{ event.target_label || `${event.target_type} #${event.target_id}` }}</td><td>{{ event.reason || '—' }} <RouterLink v-if="event.batch_id" :to="batchPath(event.batch_id)">查看批次</RouterLink></td></tr></tbody></table>
      <TeacherPagination :current-page="auditPage" :page-count="Math.max(1, Math.ceil(auditTotal / 20))" :total="auditTotal" :page-size="20" @change="auditPage = $event; loadAudit()" />
    </section>
    <div v-if="classDialogOpen" class="class-dialog-backdrop" @click.self="classDialogOpen = false">
      <section role="dialog" aria-modal="true" aria-labelledby="class-dialog-title" class="class-dialog">
        <header class="class-dialog-head">
          <div><h2 id="class-dialog-title">新建行政班</h2><p>行政班跨学期延续；专业须已建档并启用，编码全校唯一。</p></div>
          <button type="button" class="class-dialog-close" aria-label="关闭新建行政班对话框" @click="classDialogOpen = false"><AppIcon name="close" :size="15" /></button>
        </header>
        <form class="account-form class-dialog-form" @submit.prevent="createAdministrativeClass">
          <label>专业<DsSelect v-model="classForm.major_id" required :disabled="classDialogBusy || majorsLoading"><option value="">{{ majorsLoading ? '正在加载专业…' : '请选择专业' }}</option><option v-for="m in majors" :key="m.id" :value="m.id">{{ m.name }}</option></DsSelect></label>
          <div class="class-dialog-grid">
            <label>入学年份<input v-model.number="classForm.entry_year" type="number" min="1900" max="9999" required placeholder="如 2026" :disabled="classDialogBusy" /></label>
            <label>行政班编码<input v-model="classForm.code" required maxlength="80" placeholder="如 24621601" :disabled="classDialogBusy" /></label>
          </div>
          <label>行政班名称<input v-model="classForm.name" required maxlength="160" placeholder="如 2026级1班" :disabled="classDialogBusy" /></label>
          <label>原因<input v-model="classForm.reason" required maxlength="500" placeholder="如：新生分班" :disabled="classDialogBusy" /></label>
          <p v-if="classDialogError" role="alert" class="account-error">{{ classDialogError }}</p>
          <footer class="class-dialog-actions">
            <button type="button" class="btn-ghost" :disabled="classDialogBusy" @click="classDialogOpen = false">取消</button>
            <button type="submit" class="btn-primary" :disabled="classDialogBusy || !classDialogReady">{{ classDialogBusy ? '正在创建…' : '创建行政班' }}</button>
          </footer>
        </form>
      </section>
    </div>
  </div></AppLayout>
</template>
<style scoped>
.account-panel--student .account-form { max-width: none; }
.student-form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 16px; }
.student-form-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
.class-dialog-backdrop { position: fixed; inset: 0; z-index: 1100; display: grid; place-items: center; padding: var(--space-4); background: color-mix(in oklch, var(--fg) 35%, transparent); }
.class-dialog { width: min(100%, 560px); max-height: 90vh; overflow: auto; padding: var(--space-5); border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); box-shadow: var(--shadow-lg); }
.class-dialog-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-3); margin-bottom: var(--space-4); }
.class-dialog-head h2 { margin: 0; font-size: var(--text-xl); }
.class-dialog-head p { margin: var(--space-1) 0 0; color: var(--muted); font-size: var(--text-sm); }
.class-dialog-close { display: inline-flex; flex: none; align-items: center; justify-content: center; width: 30px; height: 30px; padding: 0; border: 0; border-radius: var(--radius-md); background: transparent; color: var(--muted); }
.class-dialog-close:hover { background: var(--surface-sunken); color: var(--fg); }
.class-dialog-form { max-width: none; }
.class-dialog-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.class-dialog-actions { display: flex; justify-content: flex-end; gap: var(--space-2); }
@media (max-width: 600px) { .class-dialog-grid { grid-template-columns: 1fr; } }
</style>
