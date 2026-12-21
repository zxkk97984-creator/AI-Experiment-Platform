<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { gradebookAPI } from '../../api/gradebook.js'
import { legacyCourseRedirect } from '../../router/studentCourseNavigation.js'

const route = useRoute()
const router = useRouter()
const offerings = ref([])
const loading = ref(false)
const error = ref('')
const redirecting = ref(false)
let requestToken = 0

const resourceTab = computed(() => (
  route.meta?.resourceTab === 'grades' || route.path === '/admin/gradebook' ? 'grades' : 'materials'
))
const isGrades = computed(() => resourceTab.value === 'grades')
const pageTitle = computed(() => (isGrades.value ? '选择课程成绩簿的教学班' : '选择课程资料的教学班'))
const subtitle = computed(() => (
  isGrades.value
    ? '先选择课程，再进入对应教学班的成绩管理。下面不会替你默认打开任意一个班级。'
    : '先选择课程，再进入对应教学班的资料管理。课程资料按教学班分别维护，请明确选择本次要处理的班级。'
))

const groups = computed(() => {
  const map = new Map()
  for (const item of offerings.value) {
    if (!Number.isSafeInteger(Number(item?.course_id))) continue
    const key = String(item.course_id)
    if (!map.has(key)) {
      map.set(key, {
        courseId: key,
        courseTitle: item.course_title || `课程 #${key}`,
        items: [],
      })
    }
    map.get(key).items.push(item)
  }
  return [...map.values()]
})

function hasExplicitContext() {
  return route.query?.course_id != null || route.query?.offering_id != null
}

async function loadOptions() {
  const token = ++requestToken
  loading.value = true
  error.value = ''
  try {
    const { data } = await gradebookAPI.offerings()
    if (token !== requestToken) return
    offerings.value = Array.isArray(data?.items) ? data.items : []
  } catch {
    if (token !== requestToken) return
    offerings.value = []
    error.value = '暂时无法读取课程与教学班，请重试。'
  } finally {
    if (token === requestToken) loading.value = false
  }
}

async function enterWithContext() {
  redirecting.value = true
  const target = await legacyCourseRedirect(resourceTab.value, 'admin')(route)
  if (target) await router.replace(target)
}

function choose(offering) {
  router.push({
    path: `/admin/courses/${offering.course_id}/manage`,
    query: { tab: resourceTab.value, offering_id: String(offering.id) },
  })
}

function offeringStatus(item) {
  if (item.read_only || item.status === 'archived') return '只读'
  if (item.status === 'active') return '教学中'
  return '待分配 / 待启用'
}

async function initialize() {
  requestToken += 1
  offerings.value = []
  error.value = ''
  redirecting.value = false
  if (hasExplicitContext()) {
    loading.value = false
    await enterWithContext()
    return
  }
  await loadOptions()
}

onMounted(initialize)
watch(() => [route.path, route.query?.course_id, route.query?.offering_id], () => {
  initialize()
})
</script>

<template>
  <AppLayout content-mode="list">
    <section v-if="!redirecting" class="ta-page admin-context-chooser" :data-resource-tab="resourceTab">
      <div class="context-chooser">
        <header class="chooser-head">
          <p class="chooser-step">课程与考试 / 选择教学班</p>
          <h1>{{ pageTitle }}</h1>
          <p class="chooser-sub">{{ subtitle }}</p>
        </header>

        <div v-if="loading" class="chooser-state" role="status" aria-busy="true">
          <span class="chooser-spinner" aria-hidden="true"></span>
          正在读取课程与教学班…
        </div>

        <div v-else-if="error" class="chooser-state is-error" role="alert">
          <AppIcon name="warning" :size="22" />
          <p>{{ error }}</p>
          <button type="button" class="ta-btn retry-context-options" @click="loadOptions">重新加载</button>
        </div>

        <div v-else-if="!groups.length" class="chooser-state is-empty">
          <AppIcon name="courses" :size="24" />
          <strong>还没有可选择的授课教学班</strong>
          <p>请先在教务管理中完成教师分配与授课安排，再回来选择资料或成绩簿。</p>
          <button type="button" class="ta-btn go-offerings" @click="router.push('/admin/offerings')">前往授课安排</button>
        </div>

        <div v-else class="course-groups">
          <article v-for="group in groups" :key="group.courseId" class="course-option-group">
            <h2>{{ group.courseTitle }}</h2>
            <div class="context-choice-list">
              <button
                v-for="offering in group.items"
                :key="offering.id"
                type="button"
                class="context-choice"
                :data-offering-id="offering.id"
                :aria-label="`${group.courseTitle}，${offering.class_name || '教学班'}，${offering.term_name || '未设置学期'}，${offeringStatus(offering)}，进入${isGrades ? '成绩管理' : '课程资料'}`"
                @click="choose(offering)"
              >
                <span class="choice-main">
                  <strong>{{ offering.class_name || `教学班 #${offering.id}` }}</strong>
                  <small>{{ offering.term_name || '未设置学期' }} · 教学班编号 {{ offering.id }}</small>
                </span>
                <span class="choice-side">
                  <span class="choice-badge" :class="{ 'is-readonly': offering.read_only || offering.status === 'archived' }">
                    {{ offeringStatus(offering) }}
                  </span>
                  <span class="choice-action">
                    {{ isGrades ? '进入成绩管理' : '进入课程资料' }}
                    <AppIcon name="arrow-right" :size="15" />
                  </span>
                </span>
              </button>
            </div>
          </article>
        </div>
      </div>
    </section>
  </AppLayout>
</template>

<style scoped>
.context-chooser { max-width: 920px; margin: 0 auto; padding: 8px 0 48px; }
.chooser-head { margin-bottom: 24px; }
.chooser-step { margin: 0 0 8px; color: var(--ta-muted, #66706c); font-size: 13px; }
.chooser-head h1 { margin: 0 0 8px; font-size: 28px; line-height: 1.3; color: var(--ta-ink, #21352f); }
.chooser-sub { margin: 0; max-width: 760px; color: var(--ta-muted, #66706c); line-height: 1.8; }
.chooser-state { display: flex; flex-direction: column; align-items: center; gap: 10px; padding: 48px 24px; border: 1px solid var(--ta-border, #dfe6e2); border-radius: 14px; background: var(--ta-surface, #fff); color: var(--ta-muted, #66706c); text-align: center; }
.chooser-state p { margin: 0; line-height: 1.8; }
.chooser-state.is-error { color: #9a3f1b; border-color: #f0cdbb; background: #fff8f3; }
.chooser-spinner { width: 24px; height: 24px; border: 3px solid #d8e5df; border-top-color: #2d7458; border-radius: 50%; animation: chooser-spin 0.8s linear infinite; }
.course-groups { display: grid; gap: 18px; }
.course-option-group { padding: 18px; border: 1px solid var(--ta-border, #dfe6e2); border-radius: 14px; background: var(--ta-surface, #fff); }
.course-option-group h2 { margin: 0 0 12px; font-size: 18px; }
.context-choice-list { display: grid; gap: 10px; }
.context-choice { display: flex; align-items: center; justify-content: space-between; gap: 18px; width: 100%; padding: 15px 16px; border: 1px solid var(--ta-border, #dfe6e2); border-radius: 12px; background: #fff; color: inherit; text-align: left; cursor: pointer; }
.context-choice:hover, .context-choice:focus-visible { border-color: #2d7458; background: #f4faf7; outline: none; }
.context-choice:focus-visible { box-shadow: 0 0 0 3px rgb(45 116 88 / 22%); }
.choice-main { display: grid; gap: 4px; min-width: 0; }
.choice-main strong { font-size: 15px; color: var(--ta-ink, #21352f); }
.choice-main small { color: var(--ta-muted, #66706c); line-height: 1.5; }
.choice-side { display: flex; align-items: center; flex-wrap: wrap; justify-content: flex-end; gap: 8px 14px; }
.choice-badge { padding: 3px 8px; border-radius: 999px; background: #e6f4ed; color: #1e6649; font-size: 12px; white-space: nowrap; }
.choice-badge.is-readonly { background: #fff2df; color: #8b5317; }
.choice-action { display: inline-flex; align-items: center; gap: 4px; color: #21684e; font-size: 13px; font-weight: 600; white-space: nowrap; }
@keyframes chooser-spin { to { transform: rotate(360deg); } }
@media (max-width: 640px) {
  .context-choice { align-items: flex-start; flex-direction: column; }
  .choice-side { justify-content: space-between; width: 100%; }
}
@media (prefers-reduced-motion: reduce) { .chooser-spinner { animation: none; } }
</style>
