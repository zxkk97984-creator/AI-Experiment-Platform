<script setup>
import { computed, onMounted, ref } from 'vue'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import TeacherPagination from '../../components/teacher/TeacherPagination.vue'
import { offeringsAPI } from '../../api/offerings.js'
import { useAppStore } from '../../stores/app.js'

const app = useAppStore()
const classes = ref([])
const selectedClassId = ref(null)
const roster = ref([])
const classPage = ref(1)
const studentPage = ref(1)
const loading = ref(true)
const rosterLoading = ref(false)
const query = ref('')
const pageSize = 20

const selectedClass = computed(() => classes.value.find(item => String(item.id) === String(selectedClassId.value)) || null)
const classPageCount = computed(() => Math.max(1, Math.ceil(classes.value.length / pageSize)))
const visibleClasses = computed(() => classes.value.slice((classPage.value - 1) * pageSize, classPage.value * pageSize))
const filteredStudents = computed(() => {
  const text = query.value.trim().toLocaleLowerCase()
  return roster.value.filter(student => !text || [student.real_name, student.student_no, student.username]
    .some(value => String(value || '').toLocaleLowerCase().includes(text)))
})
const studentPageCount = computed(() => Math.max(1, Math.ceil(filteredStudents.value.length / pageSize)))
const visibleStudents = computed(() => filteredStudents.value.slice((studentPage.value - 1) * pageSize, studentPage.value * pageSize))
const activeStudents = computed(() => roster.value.filter(student => student.status === 'active').length)

function classTitle(item) {
  return [item.course_title, item.class_name || item.name].filter(Boolean).join(' · ')
}
function classSubtitle(item) {
  return [item.term_name, item.code, `${item.student_count ?? 0} 人`,
    item.status === 'active' ? '教学中' : item.status === 'archived' ? '已归档' : '待确认'].filter(Boolean).join(' · ')
}
async function loadRoster(id) {
  rosterLoading.value = true
  roster.value = []
  studentPage.value = 1
  try {
    const response = await offeringsAPI.students(Number(id))
    if (String(selectedClassId.value) !== String(id)) return
    roster.value = response.data.items || []
  } catch {
    if (String(selectedClassId.value) === String(id)) app.showToast('加载授课名单失败，请重试', 'error')
  } finally {
    if (String(selectedClassId.value) === String(id)) rosterLoading.value = false
  }
}
async function selectClass(item) {
  selectedClassId.value = String(item.id)
  query.value = ''
  await loadRoster(item.id)
}
async function load() {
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
    if (!selectedClassId.value && visibleClasses.value.length) selectedClassId.value = String(visibleClasses.value[0].id)
    if (selectedClassId.value) await loadRoster(selectedClassId.value)
  } catch {
    classes.value = []
    roster.value = []
    app.showToast('加载课程教学班失败，请重试', 'error')
  } finally {
    loading.value = false
  }
}
async function changeClassPage(nextPage) {
  classPage.value = nextPage
  studentPage.value = 1
}
function searchStudents() { studentPage.value = 1 }
function clearSearch() { query.value = ''; studentPage.value = 1 }
onMounted(load)
</script>

<template>
  <AppLayout content-mode="list">
    <section class="roster-page">
      <section class="page-head">
        <div class="ph-title">
          <p class="eyebrow">教学 / 课程教学班</p>
          <h1>班级与学员</h1>
          <p class="lead">按课程教学班查看自己的授课名单。行政班只在练习榜和选人来源中使用。</p>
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
            <p class="muted">仅当前教学班在册及历史状态</p>
          </div>
          <div class="panel-body">
            <label class="searchbox" style="width: 100%; margin-bottom: 12px;">
              <AppIcon name="search" :size="15" />
              <input v-model="query" type="search" class="input" placeholder="搜索姓名、学号或账号" @keyup.enter="searchStudents" />
              <button v-if="query" type="button" class="clear" aria-label="清空搜索" @click="clearSearch">
                <AppIcon name="close" :size="13" />
              </button>
            </label>
            <button type="button" class="button button-secondary roster-search-button" @click="searchStudents">搜索</button>
            <div v-if="rosterLoading" class="loading-text">正在加载授课名单…</div>
            <div v-else-if="filteredStudents.length === 0" class="empty">
              <div class="empty-mark"><AppIcon name="user" :size="20" /></div>
              <h3>{{ roster.length ? '没有匹配学员' : '暂无学员' }}</h3>
              <p>{{ roster.length ? '调整搜索条件后重试。' : '管理员可在授课安排中按行政班或单个学生加入名单。' }}</p>
            </div>
            <div v-else class="table-scroll">
              <table class="ds-table">
                <thead><tr><th>姓名</th><th>学号</th><th>状态</th></tr></thead>
                <tbody>
                  <tr v-for="student in visibleStudents" :key="student.id">
                    <td><span class="cell-main">{{ student.real_name }}</span></td>
                    <td>{{ student.student_no || '—' }}</td>
                    <td>{{ student.status === 'active' ? '在班' : student.status === 'removed' ? '已移出' : '已转出' }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <TeacherPagination v-if="filteredStudents.length > pageSize" :current-page="studentPage" :page-count="studentPageCount" :total="filteredStudents.length" :page-size="pageSize" aria-label="授课名单分页" @change="studentPage = $event" />
          </div>
        </section>
      </div>
    </section>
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
@media (max-width: 760px) { .roster-grid { grid-template-columns: 1fr; } }
</style>
