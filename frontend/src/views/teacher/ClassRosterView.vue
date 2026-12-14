<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { fetchAllPages } from '../../utils/pagination.js'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import CredentialExportPanel from '../../components/admin/CredentialExportPanel.vue'
import { administrativeAPI } from '../../api/administrative.js'
import { offeringsAPI } from '../../api/offerings.js'
import { usersAPI } from '../../api/users.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { useAppStore } from '../../stores/app.js'

const app = useAppStore()
const route = useRoute()
const router = useRouter()
const targetStudentId = ref(null)
const targetUnavailable = ref(false)
const classes = ref([])
const selectedClassId = ref(null)
const roster = ref([])
const classPage = ref(1)
const studentPage = ref(1)
const loading = ref(true)
const rosterLoading = ref(false)
const classesFailed = ref(false)
const rosterFailed = ref(false)
const rosterRequest = createLatestRequestGuard()
const query = ref('')
const pageSize = 20
const createOpen = ref(false)
const createBusy = ref(false)
const createError = ref('')
const createForm = ref({ student_no: '', real_name: '', department: '', administrative_class_id: '', reason: '' })
const administrativeClasses = ref([])
const classesLoading = ref(false)
const classesError = ref('')
const majorsError = ref('')
const classDialogOpen = ref(false)
const classDialogBusy = ref(false)
const classDialogError = ref('')
const classForm = ref({ major_id: '', entry_year: '', code: '', name: '', reason: '' })
const majors = ref([])
const majorsLoading = ref(false)
const resetTarget = ref(null)
const resetBusy = ref(false)
const resetError = ref('')
const resetForm = ref({ current_password: '', reason: '' })
const credentialStudent = ref(null)

const selectedClass = computed(() => classes.value.find(item => String(item.id) === String(selectedClassId.value)) || null)
const classPageCount = computed(() => Math.max(1, Math.ceil(classes.value.length / pageSize)))
const visibleClasses = computed(() => classes.value.slice((classPage.value - 1) * pageSize, classPage.value * pageSize))
const filteredStudents = computed(() => {
  if (targetStudentId.value) return roster.value.filter(student => String(student.id) === targetStudentId.value)
  const text = query.value.trim().toLocaleLowerCase()
  return roster.value.filter(student => !text || [student.real_name, student.student_no, student.username]
    .some(value => String(value || '').toLocaleLowerCase().includes(text)))
})
const studentPageCount = computed(() => Math.max(1, Math.ceil(filteredStudents.value.length / pageSize)))
const visibleStudents = computed(() => filteredStudents.value.slice((studentPage.value - 1) * pageSize, studentPage.value * pageSize))
const activeStudents = computed(() => roster.value.filter(student => student.status === 'active').length)
// 只读教学班（学期关闭或档案只读）不开放建号与重置；下载既有凭据不受影响。
const writable = computed(() => selectedClass.value?.status === 'active' && !selectedClass.value?.read_only)
const canCreateStudent = computed(() => [createForm.value.student_no, createForm.value.real_name, createForm.value.administrative_class_id, createForm.value.reason].every(value => String(value ?? '').trim()))
const classDialogReady = computed(() => [classForm.value.major_id, classForm.value.entry_year, classForm.value.code, classForm.value.name, classForm.value.reason].every(value => String(value ?? '').trim()))

function classTitle(item) {
  return [item.course_title, item.class_name || item.name].filter(Boolean).join(' · ')
}
function classSubtitle(item) {
  const state = item.read_only ? '只读' : item.status === 'active' ? '教学中' : item.status === 'archived' ? '已归档' : '待确认'
  return [item.term_name, item.code, `${item.student_count ?? 0} 人`, state].filter(Boolean).join(' · ')
}
function administrativeClassLabel(item) {
  if (!item) return ''
  const base = [item.major?.name, item.entry_year ? `${item.entry_year}级` : '', item.name].filter(Boolean).join(' · ')
  return item.code ? `${base}（${item.code}）` : base
}
async function loadRoster(id) {
  const request = rosterRequest.begin()
  rosterFailed.value = false
  rosterLoading.value = true
  roster.value = []
  studentPage.value = 1
  try {
    const response = await offeringsAPI.students(Number(id))
    if (!rosterRequest.isLatest(request)) return
    const members = response.data.items
    roster.value = Array.isArray(members) ? members : []
    // The directory predates roster changes. Count all active members, not
    // just the focused learner or the search results, after a complete read.
    if (Array.isArray(members)) {
      classes.value = classes.value.map(item => String(item.id) === String(id)
        ? { ...item, student_count: activeStudents.value }
        : item)
    }
  } catch {
    if (rosterRequest.isLatest(request)) rosterFailed.value = true
  } finally {
    if (rosterRequest.isLatest(request)) rosterLoading.value = false
  }
}
function clearTarget() {
  targetStudentId.value = null
  targetUnavailable.value = false
  if (route.query.offering_id === undefined && route.query.student_id === undefined) return
  const next = { ...route.query }
  delete next.offering_id
  delete next.student_id
  router.replace({ query: next })
}
async function selectClass(item, studentId = null) {
  if (item && !studentId) clearTarget()
  targetStudentId.value = studentId
  targetUnavailable.value = !item
  selectedClassId.value = item ? String(item.id) : null
  query.value = ''
  createOpen.value = false
  classDialogOpen.value = false
  resetTarget.value = null
  credentialStudent.value = null
  if (item) return loadRoster(item.id)
  rosterRequest.invalidate()
  roster.value = []
  rosterLoading.value = false
}
function openSearchTarget() {
  const { offering_id: offeringId, student_id: studentId } = route.query
  if (offeringId === undefined && studentId === undefined) return false
  // Resolve only against the teacher's loaded offerings. Never fall back to the
  // first roster for a stale link, or fetch a class directly by the URL ID.
  const index = classes.value.findIndex(item => String(item.id) === offeringId)
  if (index < 0 || typeof studentId !== 'string' || !/^[1-9]\d*$/.test(studentId)) {
    selectClass(null)
    return true
  }
  classPage.value = Math.floor(index / pageSize) + 1
  selectClass(classes.value[index], studentId)
  return true
}
async function load() {
  classesFailed.value = false
  loading.value = true
  try {
    const first = await offeringsAPI.list({ page: 1, page_size: 100 })
    const items = [...(first.data.items || [])]
    const total = first.data.total ?? items.length
    for (let page = 2; items.length < total; page++) {
      const next = await offeringsAPI.list({ page, page_size: 100 })
      const batch = next.data.items || []
      if (!batch.length) break
      items.push(...batch)
    }
    classes.value = items
    if (openSearchTarget()) return
    if (!selectedClassId.value && visibleClasses.value.length) selectedClassId.value = String(visibleClasses.value[0].id)
    if (selectedClassId.value) loadRoster(selectedClassId.value)
  } catch {
    classes.value = []
    roster.value = []
    classesFailed.value = true
  } finally {
    loading.value = false
  }
}
async function changeClassPage(nextPage) {
  classPage.value = nextPage
  if (visibleClasses.value.length) await selectClass(visibleClasses.value[0])
}
function searchStudents() { clearTarget(); studentPage.value = 1 }
function clearSearch() { query.value = ''; studentPage.value = 1 }

async function activeDirectory(fetchPage) {
  let expected
  const rows = await fetchAllPages(async params => {
    const result = await fetchPage({ ...params, status: 'active' })
    expected ??= result.data.total
    return result
  })
  const unique = new Map(rows.map(row => [row.id, row]))
  // A page can disappear when someone archives a class during loading.
  if (unique.size < expected) throw new Error('候选列表已变化')
  return [...unique.values()]
}
async function loadAdministrativeClasses() {
  if (administrativeClasses.value.length || classesLoading.value) return
  classesLoading.value = true
  classesError.value = ''
  try {
    administrativeClasses.value = await activeDirectory(administrativeAPI.listClasses)
  } catch (e) {
    classesError.value = e.response?.data?.detail?.message || '行政班列表加载失败，请重试'
  } finally { classesLoading.value = false }
}
async function loadMajors() {
  if (majors.value.length || majorsLoading.value) return
  majorsLoading.value = true
  majorsError.value = ''
  try { majors.value = await activeDirectory(administrativeAPI.listMajors) }
  catch (e) { majorsError.value = e.response?.data?.detail?.message || '专业列表加载失败，请重试' }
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
    administrativeClasses.value = [data, ...administrativeClasses.value]
    createForm.value.administrative_class_id = data.id
    classDialogOpen.value = false
    app.showToast(`行政班已创建并选中：${administrativeClassLabel(data)}`)
  } catch (e) {
    classDialogError.value = e.response?.data?.detail?.message || '创建行政班失败，请检查编码后重试'
  } finally { classDialogBusy.value = false }
}
async function openCreate() {
  if (!writable.value) return
  createForm.value = { student_no: '', real_name: '', department: '', administrative_class_id: '', reason: '' }
  createError.value = ''
  createOpen.value = true
  await loadAdministrativeClasses()
}
async function submitCreate() {
  if (createBusy.value || !writable.value || !selectedClass.value || !canCreateStudent.value) return
  const form = createForm.value
  createBusy.value = true
  createError.value = ''
  try {
    const payload = {
      student_no: form.student_no.trim(),
      real_name: form.real_name.trim(),
      role: 'student',
      administrative_class_id: Number(form.administrative_class_id),
      offering_id: Number(selectedClass.value.id),
      reason: form.reason.trim(),
    }
    if (form.department.trim()) payload.department = form.department.trim()
    const { data } = await usersAPI.create(payload)
    createOpen.value = false
    classDialogOpen.value = false
    await loadRoster(selectedClass.value.id)
    credentialStudent.value = data
    app.showToast('学生已创建并加入行政班与本班，可下载临时凭据')
  } catch (e) {
    createError.value = e.response?.data?.detail?.message || '创建学生失败，请检查学号后重试'
  } finally {
    createBusy.value = false
  }
}

function openReset(student) {
  if (!writable.value || student.status !== 'active') return
  resetTarget.value = student
  resetForm.value = { current_password: '', reason: '' }
  resetError.value = ''
}
async function submitReset() {
  if (resetBusy.value || !writable.value || !resetTarget.value) return
  const form = resetForm.value
  if (!form.current_password || !form.reason.trim()) {
    resetError.value = '请填写当前密码和重置原因'
    return
  }
  resetBusy.value = true
  resetError.value = ''
  try {
    await usersAPI.resetPassword(resetTarget.value.id, { current_password: form.current_password, reason: form.reason.trim() })
    resetTarget.value = null
    app.showToast('学生密码已重置，可在「下载凭据」中导出临时凭据')
  } catch (e) {
    resetError.value = e.response?.data?.detail?.message || '重置密码失败，请核对当前密码后重试'
  } finally {
    resetBusy.value = false
  }
}

function openCredentials(student) {
  credentialStudent.value = student
}

watch(() => [route.query.offering_id, route.query.student_id], () => {
  if (loading.value || classesFailed.value) return
  if (!openSearchTarget()) {
    targetStudentId.value = null
    targetUnavailable.value = false
  }
})
onMounted(load)
onBeforeUnmount(() => rosterRequest.invalidate())
</script>

<template>
  <AppLayout content-mode="list">
    <section class="roster-page">
      <section class="page-head">
        <div class="ph-title">
          <p class="eyebrow">教学 / 课程教学班</p>
          <h1>班级与学员</h1>
          <p class="lead">按课程教学班查看自己的授课名单，并在此新建学生、重置密码和下载临时凭据。批量导入请前往「账号与名单」。</p>
        </div>
      </section>

      <section class="metric-strip">
        <div class="metric"><span class="m-value">{{ classes.length }}</span><span class="m-label">课程教学班</span></div>
        <div class="metric"><span class="m-value">{{ selectedClass?.student_count ?? activeStudents }}</span><span class="m-label">当前在册人数</span></div>
        <div class="metric"><span class="m-value">{{ filteredStudents.length }}</span><span class="m-label">筛选结果</span></div>
      </section>

      <div class="roster-grid">
        <section class="panel">
          <div class="panel-head"><div class="ph-label"><p class="eyebrow">Offerings</p><h3>课程教学班</h3></div></div>
          <div class="panel-body">
            <div v-if="loading" class="loading-text">加载中…</div>
            <div v-else-if="classesFailed" role="alert" class="empty">
              <p>课程教学班加载失败。</p>
              <button type="button" class="button button-secondary" @click="load">重新加载教学班</button>
            </div>
            <div v-else-if="classes.length === 0" class="empty">
              <div class="empty-mark"><AppIcon name="user" :size="20" /></div>
              <h3>暂无课程教学班</h3>
              <p>请联系管理员在「授课安排」中分配课程、学期和独立教学班。</p>
            </div>
            <div v-else class="class-list">
              <button
                v-for="item in visibleClasses"
                :key="item.id"
                type="button"
                class="class-row"
                :class="{ active: selectedClassId === String(item.id) }"
                @click="selectClass(item)"
              >
                <span class="class-title">{{ classTitle(item) }}</span>
                <span class="class-meta">{{ classSubtitle(item) }}</span>
              </button>
            </div>
            <TeacherPagination v-if="classes.length > pageSize" :current-page="classPage" :page-count="classPageCount" :total="classes.length" :page-size="pageSize" aria-label="课程教学班列表分页" @change="changeClassPage" />
          </div>
        </section>

        <section class="panel">
          <div class="panel-head">
            <div class="ph-label"><p class="eyebrow">Students</p><h3>授课名单</h3></div>
            <div v-if="selectedClass" class="roster-head-actions">
              <RouterLink class="button button-secondary" :to="`/teacher/offerings/${selectedClass.id}`">管理课程名单</RouterLink>
              <button type="button" class="button button-primary" :disabled="!writable" @click="openCreate">新建学生并加入本班</button>
            </div>
          </div>
          <div class="panel-body">
            <p v-if="selectedClass && !writable" class="roster-readonly" role="status">
              <AppIcon name="lock" :size="14" />
              当前教学班只读或未处于教学中，不能新建学生或重置密码；既有名单与凭据仍可查看。
            </p>
            <p v-if="targetStudentId" class="roster-readonly" role="status">
              当前只显示全局搜索命中的学员。
              <button type="button" class="button button-ghost" @click="clearTarget">显示全班</button>
            </p>
            <label class="searchbox" style="width: 100%; margin-bottom: 12px;">
              <AppIcon name="search" :size="15" />
              <input v-model="query" type="search" class="input" placeholder="搜索姓名、学号或账号" @input="searchStudents" @keyup.enter="searchStudents" />
              <button v-if="query" type="button" class="clear" aria-label="清空搜索" @click="clearSearch">
                <AppIcon name="close" :size="13" />
              </button>
            </label>
            <button type="button" class="button button-secondary roster-search-button" @click="searchStudents">搜索</button>
            <div v-if="loading || rosterLoading" class="loading-text">正在加载授课名单…</div>
            <div v-else-if="targetUnavailable" role="alert" class="empty">未找到对应的教学班，请重新搜索或手动选班。</div>
            <div v-else-if="!selectedClass" class="empty">请先选择课程教学班。</div>
            <div v-else-if="rosterFailed" role="alert" class="empty">
              <p>授课名单加载失败。</p>
              <button type="button" class="button button-secondary" @click="loadRoster(selectedClass.id)">重新加载名单</button>
            </div>
            <div v-else-if="targetStudentId && !filteredStudents.length" role="alert" class="empty">在本班未找到该学员，请重新搜索或显示全班。</div>
            <div v-else-if="filteredStudents.length === 0" class="empty">
              <div class="empty-mark"><AppIcon name="user" :size="20" /></div>
              <h3>{{ roster.length ? '没有匹配学员' : '暂无学员' }}</h3>
              <p>{{ roster.length ? '调整搜索条件后重试。' : '可点击「新建学生并加入本班」补录单个学生，或到「管理课程名单」按行政班批量加入。' }}</p>
            </div>
            <div v-else class="table-scroll">
              <table class="ds-table">
                <thead><tr><th>姓名</th><th>学号</th><th>状态</th><th>操作</th></tr></thead>
                <tbody>
                  <tr v-for="student in visibleStudents" :key="student.id">
                    <td><span class="cell-main">{{ student.real_name }}</span></td>
                    <td>{{ student.student_no || '—' }}</td>
                    <td>{{ student.status === 'active' ? '在班' : student.status === 'removed' ? '已移出' : '已转出' }}</td>
                    <td class="roster-actions">
                      <button type="button" class="button button-ghost roster-action" :disabled="!writable || student.status !== 'active'" @click="openReset(student)">重置密码</button>
                      <button type="button" class="button button-ghost roster-action" @click="openCredentials(student)">下载凭据</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <TeacherPagination v-if="filteredStudents.length > pageSize" :current-page="studentPage" :page-count="studentPageCount" :total="filteredStudents.length" :page-size="pageSize" aria-label="授课名单分页" @change="studentPage = $event" />
          </div>
        </section>
      </div>
    </section>

    <div v-if="createOpen" class="roster-dialog-backdrop" @click.self="createOpen = false">
      <section role="dialog" aria-modal="true" aria-labelledby="roster-create-title" class="roster-dialog roster-dialog--create">
        <header class="roster-dialog-head">
          <div><h2 id="roster-create-title">新建学生并加入本班</h2><p v-if="selectedClass">{{ classTitle(selectedClass) }} · 学生账号立即生效，首次登录须修改密码。</p></div>
          <button type="button" class="roster-dialog-close" aria-label="关闭新建学生对话框" @click="createOpen = false"><AppIcon name="close" :size="15" /></button>
        </header>
        <form class="roster-form" @submit.prevent="submitCreate">
          <label>学号<input v-model="createForm.student_no" required maxlength="40" placeholder="学生登录账号，须全校唯一" /></label>
          <label>姓名<input v-model="createForm.real_name" required maxlength="80" /></label>
          <label>院系（可选）<input v-model="createForm.department" maxlength="120" /></label>
          <div class="roster-class-field">
            <label>行政班<DsSelect v-model="createForm.administrative_class_id" required :disabled="createBusy || classesLoading || !!classesError"><option value="">{{ classesLoading ? '正在加载行政班…' : '请选择行政班' }}</option><option v-for="c in administrativeClasses" :key="c.id" :value="c.id">{{ administrativeClassLabel(c) }}</option></DsSelect></label>
            <button type="button" class="button button-secondary" :disabled="createBusy || classesLoading || !!classesError" @click="openClassDialog">新建行政班</button>
          </div>
          <p v-if="classesError" role="alert" class="error">{{ classesError }} <button type="button" @click="loadAdministrativeClasses">重试加载行政班</button></p>
          <label>操作原因<input v-model="createForm.reason" required maxlength="500" placeholder="如：本学期补录学生" /></label>
          <p v-if="createError" role="alert" class="error">{{ createError }}</p>
          <footer class="roster-dialog-actions">
            <button type="button" class="button button-secondary" :disabled="createBusy" @click="createOpen = false">取消</button>
            <button type="submit" class="button button-primary" :disabled="createBusy || !writable || !canCreateStudent">{{ createBusy ? '正在创建…' : '创建并加入本班' }}</button>
          </footer>
        </form>
      </section>
    </div>

    <div v-if="classDialogOpen" class="roster-dialog-backdrop roster-dialog-backdrop--stacked" @click.self="classDialogOpen = false">
      <section role="dialog" aria-modal="true" aria-labelledby="roster-class-title" class="roster-dialog roster-dialog--class">
        <header class="roster-dialog-head">
          <div><h2 id="roster-class-title">新建行政班</h2><p>行政班跨学期延续；专业须已建档并启用，编码全校唯一。</p></div>
          <button type="button" class="roster-dialog-close" aria-label="关闭新建行政班对话框" @click="classDialogOpen = false"><AppIcon name="close" :size="15" /></button>
        </header>
        <form class="roster-form" @submit.prevent="createAdministrativeClass">
          <label>专业<DsSelect v-model="classForm.major_id" required :disabled="classDialogBusy || majorsLoading || !!majorsError"><option value="">{{ majorsLoading ? '正在加载专业…' : '请选择专业' }}</option><option v-for="m in majors" :key="m.id" :value="m.id">{{ m.name }}</option></DsSelect></label>
          <p v-if="majorsError" role="alert" class="error">{{ majorsError }} <button type="button" @click="loadMajors">重试加载专业</button></p>
          <div class="roster-class-grid">
            <label>入学年份<input v-model.number="classForm.entry_year" type="number" min="1900" max="9999" required placeholder="如 2026" :disabled="classDialogBusy" /></label>
            <label>行政班编码<input v-model="classForm.code" required maxlength="80" placeholder="如 24621601" :disabled="classDialogBusy" /></label>
          </div>
          <label>行政班名称<input v-model="classForm.name" required maxlength="160" placeholder="如 2026级1班" :disabled="classDialogBusy" /></label>
          <label>原因<input v-model="classForm.reason" required maxlength="500" placeholder="如：新生分班" :disabled="classDialogBusy" /></label>
          <p v-if="classDialogError" role="alert" class="error">{{ classDialogError }}</p>
          <footer class="roster-dialog-actions">
            <button type="button" class="button button-secondary" :disabled="classDialogBusy" @click="classDialogOpen = false">取消</button>
            <button type="submit" class="button button-primary" :disabled="classDialogBusy || !classDialogReady">{{ classDialogBusy ? '正在创建…' : '创建行政班' }}</button>
          </footer>
        </form>
      </section>
    </div>

    <div v-if="resetTarget" class="roster-dialog-backdrop" @click.self="resetTarget = null">
      <section role="dialog" aria-modal="true" aria-labelledby="roster-reset-title" class="roster-dialog">
        <header class="roster-dialog-head">
          <div><h2 id="roster-reset-title">重置学生密码</h2><p>{{ resetTarget.real_name }} · {{ resetTarget.student_no || resetTarget.username }} · 生成独立临时密码，旧登录立即失效。</p></div>
          <button type="button" class="roster-dialog-close" aria-label="关闭重置密码对话框" @click="resetTarget = null"><AppIcon name="close" :size="15" /></button>
        </header>
        <form class="roster-form" @submit.prevent="submitReset">
          <label>重置原因<input v-model="resetForm.reason" required maxlength="500" placeholder="如：学生忘记密码" /></label>
          <label>当前密码<input v-model="resetForm.current_password" type="password" autocomplete="current-password" required placeholder="复核本人身份" /></label>
          <p v-if="resetError" role="alert" class="error">{{ resetError }}</p>
          <footer class="roster-dialog-actions">
            <button type="button" class="button button-secondary" :disabled="resetBusy" @click="resetTarget = null">取消</button>
            <button type="submit" class="button button-primary" :disabled="resetBusy || !writable">{{ resetBusy ? '正在重置…' : '确认重置' }}</button>
          </footer>
        </form>
      </section>
    </div>

    <div v-if="credentialStudent" class="roster-dialog-backdrop" @click.self="credentialStudent = null">
      <section role="dialog" aria-modal="true" aria-labelledby="roster-credential-title" class="roster-dialog roster-dialog--credential">
        <header class="roster-dialog-head">
          <div><h2 id="roster-credential-title">学生临时凭据</h2><p>{{ credentialStudent.real_name }} · {{ credentialStudent.student_no || credentialStudent.username }}</p></div>
          <button type="button" class="roster-dialog-close" aria-label="关闭凭据对话框" @click="credentialStudent = null"><AppIcon name="close" :size="15" /></button>
        </header>
        <div class="roster-dialog-body">
          <CredentialExportPanel :user-id="credentialStudent.id" />
        </div>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.roster-page { display: flex; flex-direction: column; gap: var(--space-4); }
.roster-grid { display: grid; grid-template-columns: minmax(260px, .85fr) minmax(0, 1.5fr); gap: var(--space-4); align-items: start; }
.class-list { display: grid; gap: 8px; }
.class-row { display: grid; gap: 4px; width: 100%; padding: 12px; color: var(--fg); text-align: left; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); cursor: pointer; }
.class-row.active { border-color: var(--accent); background: var(--accent-soft); }
.class-title { font-weight: 600; overflow-wrap: anywhere; }
.class-meta, .muted { color: var(--muted); font-size: var(--text-sm); }
.roster-search-button { margin-bottom: 12px; }
.roster-head-actions { display: flex; flex-wrap: wrap; align-items: center; justify-content: flex-end; gap: 8px; }
.roster-readonly { display: flex; align-items: flex-start; gap: 6px; margin: 0 0 12px; padding: 10px 12px; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface-subtle); color: var(--muted); font-size: var(--text-sm); }
.roster-readonly svg { flex: none; margin-top: 2px; }
.roster-actions { display: flex; flex-wrap: wrap; gap: 6px; white-space: nowrap; }
.roster-action { padding: 4px 8px; font-size: var(--text-sm); }
.roster-class-field { display: flex; align-items: flex-end; gap: 8px; }
.roster-class-field label { flex: 1; min-width: 0; }
.roster-class-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
/* 两层弹窗都需低于传送至 body 的 DsSelect 菜单（1000）。 */
.roster-dialog-backdrop { position: fixed; inset: 0; z-index: 900; display: grid; place-items: center; padding: var(--space-4); background: color-mix(in oklch, var(--fg) 35%, transparent); }
.roster-dialog-backdrop--stacked { z-index: 910; }
.roster-dialog { width: min(100%, 560px); max-height: 90vh; overflow: auto; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); box-shadow: var(--shadow-lg); }
.roster-dialog--credential { width: min(100%, 620px); }
.roster-dialog-head { display: flex; align-items: flex-start; justify-content: space-between; gap: var(--space-3); padding: var(--space-5); border-bottom: 1px solid var(--border); }
.roster-dialog-head h2 { font-size: var(--text-xl); }
.roster-dialog-head p { margin: var(--space-1) 0 0; color: var(--muted); font-size: var(--text-sm); }
.roster-dialog-close { display: inline-flex; flex: none; align-items: center; justify-content: center; width: 30px; height: 30px; padding: 0; border: 0; border-radius: var(--radius-md); background: transparent; color: var(--muted); }
.roster-dialog-close:hover { background: var(--surface-sunken); color: var(--fg); }
.roster-form { display: grid; gap: 14px; padding: var(--space-5); }
.roster-form label { display: grid; gap: 7px; color: var(--fg); font-size: var(--text-base); font-weight: 500; }
.roster-form input { width: 100%; min-width: 0; }
.roster-form .error { margin: 0; color: var(--danger); font-size: var(--text-sm); }
.roster-dialog-actions { display: flex; justify-content: flex-end; gap: var(--space-2); }
.roster-dialog-body { padding: var(--space-5); }
.roster-dialog-body :deep(.account-panel) { border: 0; padding: 0; }
@media (max-width: 760px) { .roster-grid { grid-template-columns: 1fr; } .roster-head-actions { width: 100%; justify-content: flex-start; } .roster-class-grid { grid-template-columns: 1fr; } .roster-class-field { align-items: stretch; flex-direction: column; } }
</style>
