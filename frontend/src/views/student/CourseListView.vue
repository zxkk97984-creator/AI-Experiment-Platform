<script setup>
// 我的课程（参考图 02）：标题 + 状态标签页 + 搜索 + 横向课程行。
// 选课状态以后端 is_enrolled 为准，只对已选课程抓取章节；
// 进度与下一步来自各教学班的服务端记录，失败时保留课程入口。

import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import AppLayout from '../../components/layout/AppLayout.vue'
import CourseIdentity from '../../components/student/CourseIdentity.vue'
import DashboardAsyncState from '../../components/dashboard/DashboardAsyncState.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import UiProgress from '../../components/ui/UiProgress.vue'
import { gradebookAPI } from '../../api/gradebook.js'
import { coursesAPI } from '../../api/courses.js'
import { progressAPI } from '../../api/progress.js'
import { getCourseCoverUrl } from '../../utils/courseCover.js'
import { courseOfferingLabel } from '../../utils/courseOffering.js'

const route = useRoute()
const router = useRouter()
const courses = ref([])
const rows = ref([])
const loading = ref(true)
const error = ref(false)
const activeTab = ref('all')
const gradeOfferings = ref([]), gradesError = ref(false), gradesLoading = ref(false)
let gradeGeneration = 0
const historicalCourses = computed(() => {
  const grouped = new Map()
  for (const offering of gradeOfferings.value) {
    if (!offering.course_id) continue
    const current = courses.value.find(course => String(course.id) === String(offering.course_id))
    if (!offering.read_only && current?.is_enrolled) continue
    if (!grouped.has(offering.course_id)) grouped.set(offering.course_id, { id: offering.course_id, title: offering.course_title, offerings: [] })
    grouped.get(offering.course_id).offerings.push(offering)
  }
  const search = query.value.trim().toLowerCase()
  return [...grouped.values()].filter(course => !search || course.title.toLowerCase().includes(search))
})
async function fetchGradeOfferings() {
  const request = ++gradeGeneration
  gradesLoading.value = true; gradesError.value = false
  try {
    const { data } = await gradebookAPI.offerings()
    if (request === gradeGeneration) gradeOfferings.value = data.items || []
  } catch { if (request === gradeGeneration) gradesError.value = true }
  finally { if (request === gradeGeneration) gradesLoading.value = false }
}
function goGrades(id) { router.push({ path: `/student/courses/${id}`, query: { tab: 'grades' } }) }
const query = ref(typeof route.query?.q === 'string' ? route.query.q : '')

async function fetchCourses() {
  loading.value = true
  error.value = false
  try {
    const res = await coursesAPI.list({ page: 1, page_size: 100 })
    courses.value = res.data.items || []
  } catch {
    error.value = true
    courses.value = []
  }
  await loadRows()
  loading.value = false
}

async function loadRows() {
  // 章节属于课程，只加载一次；进度属于教学班，同课不同班必须分别查。
  const groups = await Promise.all(courses.value.map(async course => {
    if (!course.is_enrolled) return [{ course, enrolled: false }]
    const offerings = course.course_offerings?.length ? course.course_offerings : [null]
    const [chapters, ...progressResults] = await Promise.allSettled([
      coursesAPI.getChapters(course.id),
      ...offerings.map(item => progressAPI.getCourse(course.id, item?.id)),
    ])
    const lessons = (chapters.value?.data?.items || []).flatMap(chapter => chapter.lessons || [])
    return offerings.map((offering, index) => {
      const progress = progressResults[index].value?.data
      const nextId = progress?.next_lesson_id
      // 下一课可能在章节列表的下一页；章节请求失败也不应吞掉已知的课时 ID。
      const nextTitle = nextId == null ? null : lessons.find(lesson => lesson.id === nextId)?.title
      const done = progress?.total > 0 && progress.completed === progress.total && nextId == null
      return { course, enrolled: true, offering, progress, nextId, nextTitle, done }
    })
  }))
  rows.value = groups.flat()
}

const filteredRows = computed(() => {
  let list = rows.value
  const q = query.value.trim().toLowerCase()
  if (q) {
    list = list.filter((r) =>
      [r.course.title, r.course.description || '', courseOfferingLabel(r.offering)].join(' ').toLowerCase().includes(q),
    )
  }
  if (activeTab.value === 'active') return list.filter((r) => r.progress?.completed > 0 && !r.done)
  if (activeTab.value === 'done') return list.filter((r) => r.done)
  return list
})

function openCourse(row, lessonId) {
  const path = `/student/courses/${row.course.id}` + (lessonId == null ? '' : `/lessons/${lessonId}`)
  router.push(row.offering?.id ? { path, query: { offering_id: String(row.offering.id) } } : path)
}

function nextText(row) {
  if (!row.enrolled) return '加入课程后开始学习'
  if (!row.progress) return '进入课程查看学习安排'
  if (row.nextId != null) return row.nextTitle ? `下一步：${row.nextTitle}` : '继续下一课时'
  if (row.done) return '本课程已全部完成'
  return row.progress.total === 0 ? '暂无已发布课时' : '进入课程查看学习安排'
}

onMounted(() => { fetchCourses(); fetchGradeOfferings() })
onBeforeUnmount(() => { ++gradeGeneration })
</script>

<template>
  <AppLayout content-mode="list">
    <div class="page">
      <!-- 页头 -->
      <section class="page-head">
        <div class="ph-title">
          <p class="eyebrow">学习 / 课程</p>
          <h1 class="page-title">我的课程</h1>
          <p class="lead page-sub">查看课程进度，继续你的学习旅程</p>
        </div>
        <div class="ph-actions"><span class="page-count">{{ courses.length }} 门课程</span></div>
      </section>

      <p v-if="route.query?.notice === 'invalid-course-context'" role="alert" class="account-error">旧链接指定的课程或班级不可访问，请从课程列表重新选择。</p>
      <!-- 标签页 + 搜索 -->
      <div class="course-toolbar">
        <div class="tabs course-tabs" role="tablist" aria-label="课程状态">
          <button
            v-for="tab in [
              { key: 'all', label: '全部课程' },
              { key: 'active', label: '进行中' },
              { key: 'done', label: '已完成' },
            ]"
            :key="tab.key"
            type="button"
            class="tab tab-btn"
            :class="{ active: activeTab === tab.key }"
            role="tab"
            :aria-selected="activeTab === tab.key"
            @click="activeTab = tab.key"
          >
            {{ tab.label }}
          </button>
        </div>
        <label class="searchbox search-box" :class="{ 'has-value': query }" style="width: 260px;">
          <AppIcon name="search" :size="15" />
          <input
            v-model="query"
            type="search"
            class="input search-input"
            placeholder="搜索课程"
            aria-label="搜索课程"
          />
          <button v-if="query" type="button" class="clear" aria-label="清空课程搜索" @click="query = ''">
            <AppIcon name="close" :size="13" />
          </button>
        </label>
      </div>

      <!-- 状态区 -->
      <DashboardAsyncState
        :loading="loading"
        :error="error"
        :empty="filteredRows.length === 0"
        empty-title="暂无课程"
        empty-body="没有符合条件的课程"
        @retry="fetchCourses"
      >
        <!-- 课程行列表 -->
        <div class="course-list">
          <article v-for="row in filteredRows" :key="[row.course.id, row.offering?.id].join(':')" class="course-row">
            <!-- 身份（约 34%） -->
            <button type="button" class="course-row-link" @click="openCourse(row)">
              <CourseIdentity
                :title="row.course.title"
                :meta="courseOfferingLabel(row.offering) || '课程教学班待管理员安排'"
                :cover-url="getCourseCoverUrl(row.course)"
              />
            </button>

            <!-- 进度（约 22%） -->
            <div class="course-row-progress">
              <span v-if="!row.enrolled" class="progress-text">尚未加入</span>
              <span v-else-if="!row.progress" class="progress-text">进度暂不可用</span>
              <span v-else-if="!row.done && row.progress.percent === 100" class="progress-text">
                已学 {{ row.progress.completed }} / {{ row.progress.total }} 课时
              </span>
              <template v-else>
                <span class="progress-text">已学 {{ row.progress.percent }}%</span>
                <UiProgress :value="row.progress.percent" />
              </template>
            </div>

            <!-- 下一步 + 动作 -->
            <div class="course-row-action">
              <span class="action-next">{{ nextText(row) }}</span>
              <div class="action-buttons">
                <button
                  v-if="row.enrolled"
                  type="button"
                  class="btn-primary continue-btn"
                  @click="openCourse(row, row.nextId)"
                >
                  {{ row.nextId != null ? '继续学习' : '查看课程' }}
                </button>
                <span v-else class="class-enrolled">等待管理员安排教学班</span>
                <button type="button" class="btn-outline detail-btn" @click="openCourse(row)">
                  课程详情
                </button>
              </div>
            </div>
          </article>
        </div>
      </DashboardAsyncState>
      <section v-if="historicalCourses.length || gradesLoading || gradesError" class="historical-courses">
        <h2>往期课程成绩</h2>
        <p v-if="gradesLoading" role="status">正在查找往期课程成绩…</p>
        <div v-else-if="gradesError" role="alert"><p>往期成绩入口加载失败。</p><button type="button" class="btn-outline" @click="fetchGradeOfferings">重试</button></div>
        <div v-else class="course-list">
          <article v-for="course in historicalCourses" :key="course.id" class="course-row historical-course">
            <div class="grow"><h3>{{ course.title }}</h3><p class="account-muted">{{ course.offerings.map(item => `${item.class_name} · ${item.term_name}`).join('；') }}</p></div>
            <button type="button" class="btn-outline" @click="goGrades(course.id)">查看课程成绩</button>
          </article>
        </div>
      </section>
    </div>
  </AppLayout>
</template>

<style scoped>
.historical-course { flex-wrap: wrap; overflow-wrap: anywhere; }
.historical-course .grow { min-width: 0; }
.historical-courses h2 { margin-bottom: var(--space-3); }
.page { display: flex; flex-direction: column; gap: var(--space-5); }
.page-title { margin: 0; font-size: var(--text-3xl); font-weight: 600; color: var(--fg); letter-spacing: -0.01em; line-height: var(--lh-tight); font-family: var(--font-display); }
.page-sub { margin-top: 6px; }
.page-count { padding: 4px 10px; background: var(--surface-sunken); border: 1px solid var(--border); border-radius: var(--radius-sm); font-family: var(--font-mono); font-size: var(--text-sm); color: var(--muted); font-weight: 500; }

.course-toolbar { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap; }
.course-tabs { flex: 1; }
.search-box { flex: none; }
.search-input { width: 100%; }

.course-list { display: flex; flex-direction: column; gap: 12px; }
.course-row {
  display: flex; align-items: center; gap: 24px; min-height: 132px; padding: 20px;
  background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-lg);
}
.course-row:hover { background: var(--surface); border-color: var(--border-strong); }
.course-row-link { flex: 0 0 34%; justify-content: flex-start; background: none; border: 0; padding: 0; cursor: pointer; text-align: left; }
.course-row-progress { flex: 0 0 22%; display: flex; flex-direction: column; gap: 8px; }
.progress-text { font-size: var(--text-sm); font-weight: 600; color: var(--fg); }
.course-row-action { flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: flex-end; gap: 10px; }
.action-next { font-size: var(--text-sm); color: var(--muted); text-align: right; }
.action-buttons { display: flex; gap: 8px; }
.btn-outline { height: 32px; padding: 0 12px; background: var(--surface); border: 1px solid var(--border-strong); border-radius: var(--radius-md); font-size: var(--text-md); font-weight: 500; color: var(--fg); cursor: pointer; }
.btn-outline:hover { border-color: var(--fg); }
.class-enrolled { padding: 4px 8px; border-radius: var(--radius-sm); background: var(--accent-soft); color: var(--accent); font-size: var(--text-sm); white-space: nowrap; }

@media (max-width: 1024px) {
  .course-row { flex-wrap: wrap; }
  .course-row-link { flex: 1 1 100%; }
  .course-row-progress { flex: 1 1 40%; }
  .course-row-action { flex: 1 1 50%; }
}
@media (max-width: 820px) {
  .course-toolbar { flex-direction: column; align-items: stretch; }
  .search-box { width: 100% !important; }
  .course-row { padding: 16px; gap: 16px; }
  .course-row-progress, .course-row-action { flex: 1 1 100%; align-items: flex-start; }
  .action-next { text-align: left; }
}
</style>
