<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import NotebookPlayer from '../../components/notebook/NotebookPlayer.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import { coursesAPI } from '../../api/courses.js'
import { useAuthStore } from '../../stores/auth.js'
import { useStudentContext } from '../../stores/studentContext.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const studentContext = useStudentContext()

const courseId = computed(() => route.params.id)
const lessonId = computed(() => route.params.lid)
const offeringId = computed(() => positiveRouteId(route.query?.offering_id) || '')

const chapters = ref([])
const courseTitle = ref('')
const tocLoading = ref(false)
const tocError = ref(false)
const tocGuard = createLatestRequestGuard()

const matchedEntry = computed(() => (studentContext.visibleCourses.value || []).find((entry) => (
  offeringId.value
    ? String(entry.offeringId) === offeringId.value
    : String(entry.courseId) === String(courseId.value)
)))

const contextLabel = computed(() => {
  const parts = []
  const title = courseTitle.value || matchedEntry.value?.title
  if (title) parts.push(title)
  const cls = [matchedEntry.value?.className, matchedEntry.value?.termName].filter(Boolean).join(' · ')
  if (cls) parts.push(cls)
  return parts.join(' / ')
})

function withOffering(path) {
  return offeringId.value ? { path, query: { offering_id: offeringId.value } } : path
}

async function loadToc() {
  const cid = courseId.value
  if (!cid) {
    chapters.value = []
    return
  }
  const token = tocGuard.begin()
  tocLoading.value = true
  tocError.value = false
  try {
    const params = offeringId.value ? { offering_id: Number(offeringId.value) } : undefined
    const [chRes, cRes] = await Promise.allSettled([
      coursesAPI.getChapters(cid, params),
      coursesAPI.get(cid),
    ])
    if (!tocGuard.isLatest(token)) return
    if (chRes.status === 'fulfilled') {
      const data = chRes.value.data
      chapters.value = data?.items || data || []
    } else {
      tocError.value = true
    }
    if (cRes.status === 'fulfilled') {
      courseTitle.value = cRes.value.data?.title || ''
    }
  } finally {
    if (tocGuard.isLatest(token)) tocLoading.value = false
  }
}

function openLesson(lesson, dismiss) {
  if (!lesson?.id) return
  dismiss?.()
  const isNotebook = lesson.content_type === 'notebook'
  const path = isNotebook
    ? `/student/courses/${courseId.value}/notebook/${lesson.id}`
    : `/student/courses/${courseId.value}/lessons/${lesson.id}`
  router.push(withOffering(path))
}

function backToCourse(dismiss) {
  dismiss?.()
  router.push(withOffering(`/student/courses/${courseId.value}`))
}

watch([courseId, offeringId], loadToc)
watch(() => [auth.user?.id ?? null, auth.role ?? null], ([nid, nrole], [pid, prole]) => {
  if (nid !== pid || nrole !== prole) {
    tocGuard.invalidate()
    chapters.value = []
    courseTitle.value = ''
  }
})

onMounted(loadToc)
onBeforeUnmount(() => tocGuard.invalidate())
</script>

<template>
  <AppLayout content-mode="workspace" mobile-title="实验">
    <template #sidebar="{ dismiss }">
      <div class="ws-side-switcher-wrap">
        <button type="button" class="ws-side-switcher" @click="backToCourse(dismiss)">
          <span class="ws-side-switcher-label">课程目录</span>
          <AppIcon name="chevron-down" :size="16" aria-hidden="true" />
        </button>
      </div>

      <div v-if="tocLoading && !chapters.length" class="ws-side-skeleton" aria-label="正在加载课程目录">
        <span></span><span></span><span></span>
      </div>
      <p v-else-if="tocError && !chapters.length" class="ws-side-note" role="alert">
        目录加载失败。<button type="button" class="ws-link" @click="loadToc">重试</button>
      </p>
      <template v-else-if="chapters.length">
        <section v-for="(chapter, cIdx) in chapters" :key="chapter.id ?? cIdx" class="toc-chapter">
          <div class="ws-side-heading-row">
            <p class="ws-side-heading">第 {{ cIdx + 1 }} 章</p>
          </div>
          <p class="toc-chapter-title">{{ chapter.title }}</p>
          <nav v-if="chapter.lessons?.length" class="ws-side-links" :aria-label="chapter.title || `第 ${cIdx + 1} 章`">
            <button
              v-for="(lesson, lIdx) in chapter.lessons"
              :key="lesson.id"
              type="button"
              class="ws-side-link"
              :class="{ 'is-active': String(lesson.id) === String(lessonId) }"
              :aria-current="String(lesson.id) === String(lessonId) ? 'page' : undefined"
              @click="openLesson(lesson, dismiss)"
            >
              <span class="toc-lesson-label">{{ cIdx + 1 }}.{{ lIdx + 1 }} {{ lesson.title }}</span>
            </button>
          </nav>
        </section>
      </template>
      <p v-else class="ws-side-note">暂无章节目录。</p>
    </template>

    <!-- 保留 preserveRouteView: true，不加 :key，由 NotebookPlayer.onBeforeRouteUpdate 原地切换 -->
    <NotebookPlayer
      mode="lesson"
      :entry-id="lessonId"
      :course-id="courseId"
      :context-label="contextLabel"
    />
  </AppLayout>
</template>

<style scoped>
.toc-chapter + .toc-chapter {
  margin-top: 4px;
}

.toc-chapter-title {
  margin: 0 10px 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ws-ink);
  line-height: 1.4;
}

.toc-lesson-label {
  min-width: 0;
  overflow-wrap: anywhere;
}
</style>
