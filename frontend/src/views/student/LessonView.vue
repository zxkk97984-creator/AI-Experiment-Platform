<script setup>
// 讲义与视频阅读页（S05）：
// 通过 AppLayout #sidebar="{ dismiss }" 注入左侧章节/课时目录，与上一课/下一课同步。
// Markdown 经 sanitizeHtml + SafeHtml 安全渲染（禁用 v-html）；代码块复用 CodeBlock。
// 显式完成/撤回按钮——打开课时仅记录 in_progress，绝不自动标记完成。
// 保留本地视频签名播放（媒体错误自动刷新一次）、外链安全跳转与失败重试。

import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { marked } from 'marked'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import CodeBlock from '../../components/common/CodeBlock.vue'
import SafeHtml from '../../components/common/SafeHtml.vue'
import { coursesAPI } from '../../api/courses.js'
import { progressAPI } from '../../api/progress.js'
import { useAppStore } from '../../stores/app.js'
import { createLatestRequestGuard } from '../../utils/latestRequest.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { sanitizeHtml } from '../../utils/sanitize.js'
import { positiveRouteId } from '../../utils/taskEditorNavigation.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()

const chapters = ref([])
const course = ref(null)
const lesson = ref(null)
const loading = ref(true)
const forbidden = ref(false)
const fetchError = ref(false)

// TASK-018：本课时服务端进度状态（in_progress / completed，'' = 未知）
const lessonStatus = ref('')
const progressLoading = ref(false)
const progressStartFailed = ref(false)
const progressBusy = ref(false)
const completedLessonIds = ref(new Set())
const expandedChapters = reactive({})

const lessonRequest = createLatestRequestGuard()
const progressRequest = createLatestRequestGuard()
const videoRequest = createLatestRequestGuard()
let loadedCourseId = null
let tocScope = null
let tocLoaded = false
let pendingTocUpdates = null

// 本地视频播放：签名 URL / 加载中 / 错误态
const videoPlaybackUrl = ref('')
const videoLoading = ref(false)
const videoError = ref('')
let videoRetryCount = 0

const courseId = computed(() => route.params.id)
const lessonId = computed(() => route.params.lid)
const offeringId = computed(() => positiveRouteId(route.query?.offering_id))

// 扁平课时导航数组 [{ lesson, chapterId, chapterTitle, chapterIndex, lessonIndex }]
const flatLessons = computed(() => {
  const result = []
  for (let i = 0; i < chapters.value.length; i += 1) {
    const ch = chapters.value[i]
    const list = ch?.lessons || []
    for (let j = 0; j < list.length; j += 1) {
      result.push({
        lesson: list[j],
        chapterId: ch.id,
        chapterTitle: ch.title,
        chapterIndex: i,
        chapterNumber: (ch.order_index ?? i) + 1,
        lessonIndex: j,
      })
    }
  }
  return result
})

const currentIndex = computed(() => (
  flatLessons.value.findIndex(f => String(f.lesson.id) === String(lessonId.value))
))
const currentEntry = computed(() => (currentIndex.value >= 0 ? flatLessons.value[currentIndex.value] : null))
const prevLesson = computed(() => (currentIndex.value > 0 ? flatLessons.value[currentIndex.value - 1] : null))
const nextLesson = computed(() => (
  currentIndex.value >= 0 && currentIndex.value < flatLessons.value.length - 1
    ? flatLessons.value[currentIndex.value + 1]
    : null
))

const currentChapterLabel = computed(() => (
  currentEntry.value ? `第 ${currentEntry.value.chapterNumber} 章` : ''
))
const currentLessonCode = computed(() => (
  currentEntry.value ? `${currentEntry.value.chapterNumber}.${currentEntry.value.lessonIndex + 1}` : ''
))

const safeVideoUrl = computed(() => {
  const raw = String(lesson.value?.video_url || '').trim()
  if (!raw) return ''
  return /^(https?:\/\/|\/)/i.test(raw) ? raw : ''
})

function withOffering(path) {
  const offering = offeringId.value
  return offering ? { path, query: { offering_id: offering } } : path
}

function isChapterExpanded(chapter, index) {
  if (chapter.id in expandedChapters) return expandedChapters[chapter.id]
  if (currentEntry.value && currentEntry.value.chapterId === chapter.id) return true
  return chapters.value.length <= 2 && index === 0
}

function toggleChapter(chapterId, index) {
  const chapter = chapters.value[index]
  expandedChapters[chapterId] = !isChapterExpanded(chapter, index)
}

function ensureCurrentChapterExpanded() {
  if (currentEntry.value) {
    expandedChapters[currentEntry.value.chapterId] = true
  }
}

function lessonDisplayLabel(chapterNumber, lessonIndex, title) {
  const clean = String(title || '').trim()
  if (/^\d+\.\d+/.test(clean)) return clean
  return `${chapterNumber}.${lessonIndex + 1}  ${clean}`
}

function isLessonCompleted(id) {
  return completedLessonIds.value.has(Number(id)) || completedLessonIds.value.has(String(id))
}

function setLessonCompletedLocal(id, completed) {
  // 全课快照可能比这次写入更早发出；合并时保留已获服务端确认的课时状态。
  pendingTocUpdates?.set(Number(id), completed)
  const next = new Set(completedLessonIds.value)
  if (completed) next.add(Number(id))
  else {
    next.delete(Number(id))
    next.delete(String(id))
  }
  completedLessonIds.value = next
}

// ── 本地视频播放 ────────────────────────────────────────────────────
function resetVideoState() {
  videoPlaybackUrl.value = ''
  videoLoading.value = false
  videoError.value = ''
  videoRetryCount = 0
}

function loadVideoForCurrentLesson() {
  const current = lesson.value
  resetVideoState()
  // 仅本地来源需要签名地址；外链直接渲染链接，不调用播放接口
  if (!current || current.content_type !== 'video' || current.video_source !== 'upload') return
  fetchVideoPlayback(current.id)
}

async function fetchVideoPlayback(id) {
  const token = videoRequest.begin()
  videoLoading.value = true
  videoError.value = ''
  try {
    const res = await coursesAPI.getLessonVideoPlaybackUrl(id)
    if (videoRequest.isLatest(token)) videoPlaybackUrl.value = res.data.url
  } catch {
    if (videoRequest.isLatest(token)) videoError.value = '视频加载失败，请重试'
  } finally {
    if (videoRequest.isLatest(token)) videoLoading.value = false
  }
}

function onVideoMediaError() {
  if (videoRetryCount >= 1) {
    videoError.value = '视频加载失败，请重试'
    return
  }
  videoRetryCount += 1
  videoPlaybackUrl.value = ''
  fetchVideoPlayback(lesson.value?.id)
}

function retryVideo() {
  videoRetryCount = 0
  fetchVideoPlayback(lesson.value?.id)
}

// ── 进度同步（打开仅记录 in_progress，绝不自动完成） ────────────────
async function loadCourseProgressSnapshot(cid, offering) {
  if (typeof progressAPI.getCourse !== 'function' || tocLoaded || pendingTocUpdates) return
  const updates = new Map()
  pendingTocUpdates = updates
  try {
    const res = await progressAPI.getCourse(cid, offering)
    if (pendingTocUpdates !== updates) return
    const next = new Set()
    for (const item of res?.data?.items || []) {
      if (item?.status === 'completed') next.add(Number(item.lesson_id))
    }
    for (const [id, completed] of updates) {
      if (completed) next.add(id)
      else next.delete(id)
    }
    completedLessonIds.value = next
    tocLoaded = true
  } catch {
    // 目录完成标记为辅助信息，失败不阻断课时阅读
  } finally {
    if (pendingTocUpdates === updates) pendingTocUpdates = null
  }
}

async function recordStart() {
  if (!lesson.value) return
  const targetId = lesson.value.id
  const token = progressRequest.begin()
  progressLoading.value = true
  progressStartFailed.value = false
  try {
    const res = await progressAPI.start(targetId, offeringId.value)
    if (!progressRequest.isLatest(token)) return
    const status = res?.data?.status || ''
    lessonStatus.value = status
    if (status === 'completed' || status === 'in_progress') setLessonCompletedLocal(targetId, status === 'completed')
  } catch {
    if (progressRequest.isLatest(token)) progressStartFailed.value = true
  } finally {
    if (progressRequest.isLatest(token)) progressLoading.value = false
  }
}

async function updateProgress(action, message) {
  if (!lesson.value || progressBusy.value || typeof action !== 'function') return
  const targetId = lesson.value.id
  const token = progressRequest.begin()
  progressBusy.value = true
  try {
    const res = await action(targetId, offeringId.value)
    if (!progressRequest.isLatest(token)) return
    const status = res?.data?.status || ''
    lessonStatus.value = status
    progressStartFailed.value = false
    setLessonCompletedLocal(targetId, status === 'completed')
    app.showToast(message, 'success')
  } catch (e) {
    if (progressRequest.isLatest(token)) {
      app.showToast(e?.response?.data?.detail?.message || '操作失败，请稍后重试', 'error')
    }
  } finally {
    if (progressRequest.isLatest(token)) progressBusy.value = false
  }
}

const completeLesson = () => updateProgress(progressAPI.complete, '已标记完成本课时')
const revertLesson = () => updateProgress(progressAPI.revert, '已撤回完成标记')

async function findOrFetchLesson(id) {
  const cached = flatLessons.value.find(entry => String(entry.lesson.id) === String(id))
  if (cached) return cached.lesson
  const { data } = await coursesAPI.getLesson(id)
  return String(data?.id) === String(id) && chapters.value.some(ch => ch.id === data.chapter_id) ? data : null
}

async function fetchData(id, cid) {
  const token = lessonRequest.begin()
  const offering = offeringId.value
  const scope = `${cid}:${offering || ''}`
  if (scope !== tocScope) {
    // 同一课程在不同教学班有独立进度；切换后不能再沿用旧标记或接受旧请求。
    tocScope = scope
    tocLoaded = false
    pendingTocUpdates = null
    completedLessonIds.value = new Set()
  }
  progressRequest.invalidate()
  videoRequest.invalidate()
  loading.value = true
  forbidden.value = false
  fetchError.value = false
  lesson.value = null
  lessonStatus.value = ''
  progressLoading.value = false
  progressStartFailed.value = false
  progressBusy.value = false
  resetVideoState()
  try {
    if (loadedCourseId !== cid) {
      const [chapterItems, cRes] = await Promise.all([
        fetchAllPages((params) => coursesAPI.getChapters(cid, params)),
        coursesAPI.get(cid),
      ])
      if (!lessonRequest.isLatest(token)) return
      chapters.value = chapterItems
      course.value = cRes.data
      loadedCourseId = cid
    }
    loadCourseProgressSnapshot(cid, offering)
    const found = await findOrFetchLesson(id)
    if (!lessonRequest.isLatest(token) || !found) return
    lesson.value = found
    ensureCurrentChapterExpanded()
    recordStart()
    if (found.content_type === 'notebook') {
      router.replace(withOffering(`/student/courses/${cid}/notebook/${found.id}`))
      return
    }
    loadVideoForCurrentLesson()
  } catch (e) {
    if (!lessonRequest.isLatest(token)) return
    if (e.response?.status === 403) {
      forbidden.value = true
    } else if (e.response?.status !== 404) {
      fetchError.value = true
      app.showToast('加载课时失败', 'error')
    }
  } finally {
    if (lessonRequest.isLatest(token)) loading.value = false
  }
}

function goLesson(targetId, dismiss) {
  dismiss?.()
  router.push(withOffering(`/student/courses/${courseId.value}/lessons/${targetId}`))
}

function goPrev() {
  if (prevLesson.value) goLesson(prevLesson.value.lesson.id)
}

function goNext() {
  if (nextLesson.value) goLesson(nextLesson.value.lesson.id)
}

function goCourse(dismiss) {
  dismiss?.()
  router.push(withOffering(`/student/courses/${courseId.value}`))
}

function goNotebook() {
  if (!lesson.value) return
  router.push(withOffering(`/student/courses/${courseId.value}/notebook/${lesson.value.id}`))
}

// ── 内容分段：将 Markdown 拆分为文字块与代码块 ────────────────────
function addHeadingIds(html, startIndex) {
  let idx = startIndex
  return html.replace(/<(h[23])>/g, (_, tag) => `<${tag} id="section-${idx++}">`)
}

const contentBlocks = computed(() => {
  const src = lesson.value?.content || ''
  if (!src.trim()) return []
  const blocks = []
  const parts = src.split(/(```[\s\S]*?```)/g)
  let headingIndex = 0
  for (const part of parts) {
    if (part.startsWith('```')) {
      const lines = part.split('\n')
      const language = lines[0].replace(/```/g, '').trim() || 'python'
      const code = lines.slice(1, -1).join('\n')
      blocks.push({ type: 'code', code, language })
    } else if (part.trim()) {
      const html = marked.parse(part, { async: false })
      const safe = sanitizeHtml(typeof html === 'string' ? html : '')
      const withIds = addHeadingIds(safe, headingIndex)
      headingIndex += (safe.match(/<h[23]/g) || []).length
      blocks.push({ type: 'markdown', html: withIds })
    }
  }
  return blocks
})

// ── 页内小节 TOC + 滚动监听（保留卸载清理） ─────────────────────────
const tocItems = ref([])
const activeTocId = ref('')
let tocObserver = null
const tocTimerIds = new Set()
let tocDisposed = false

function scheduleTOC(delay) {
  if (tocDisposed) return
  const timerId = setTimeout(() => {
    tocTimerIds.delete(timerId)
    if (tocDisposed) return
    extractTOC()
  }, delay)
  tocTimerIds.add(timerId)
}

function extractTOC() {
  const items = []
  const containers = document.querySelectorAll('.lesson-content')
  containers.forEach(container => {
    const headings = container.querySelectorAll('h2, h3')
    headings.forEach(h => {
      const id = h.getAttribute('id') || h.textContent?.replace(/\s+/g, '-').toLowerCase()
      if (!h.id && id) h.id = id
      if (id) {
        items.push({
          id,
          text: h.textContent?.trim() || '',
          level: h.tagName === 'H2' ? 2 : 3,
        })
      }
    })
  })
  tocItems.value = items
  setupTocObserver()
}

function setupTocObserver() {
  if (tocObserver) tocObserver.disconnect()
  if (typeof IntersectionObserver === 'undefined') return
  const headingEls = document.querySelectorAll('.lesson-content h2[id], .lesson-content h3[id]')
  if (headingEls.length === 0) return
  tocObserver = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) activeTocId.value = entry.target.id
      }
    },
    { rootMargin: '-80px 0px -60% 0px' },
  )
  headingEls.forEach(el => tocObserver.observe(el))
}

function scrollToHeading(id, dismiss) {
  activeTocId.value = id
  dismiss?.()
  const el = document.getElementById(id)
  if (el) {
    const top = el.getBoundingClientRect().top + window.scrollY - 88
    window.scrollTo?.({ top, behavior: 'smooth' })
  }
}

onMounted(() => {
  nextTick(() => { scheduleTOC(200) })
})

watch(() => lesson.value?.content, () => {
  nextTick(() => { scheduleTOC(300) })
})

onBeforeUnmount(() => {
  lessonRequest.invalidate()
  progressRequest.invalidate()
  pendingTocUpdates = null
  videoRequest.invalidate()
  tocDisposed = true
  for (const timerId of tocTimerIds) clearTimeout(timerId)
  tocTimerIds.clear()
  tocObserver?.disconnect()
  tocObserver = null
})

watch([lessonId, courseId, offeringId], ([id, cid]) => fetchData(id, cid), { immediate: true })
</script>

<template>
  <AppLayout content-mode="reading" :mobile-title="lesson?.title || '课时学习'">
    <template #sidebar="{ dismiss }">
      <div class="toc-sidebar">
        <div class="toc-sidebar-head">
          <p class="toc-sidebar-title">课程目录</p>
          <p v-if="course?.title" class="toc-sidebar-course">{{ course.title }}</p>
        </div>

        <nav v-if="chapters.length" class="toc-chapters" aria-label="课程章节目录">
          <div v-for="(ch, ci) in chapters" :key="ch.id" class="toc-chapter-group">
            <button
              type="button"
              class="toc-chapter-btn"
              :aria-expanded="isChapterExpanded(ch, ci)"
              @click="toggleChapter(ch.id, ci)"
            >
              <span class="toc-chapter-num">第 {{ (ch.order_index ?? ci) + 1 }} 章</span>
              <span class="toc-chapter-title">{{ ch.title }}</span>
              <AppIcon
                :name="isChapterExpanded(ch, ci) ? 'chevron-down' : 'chevron-right'"
                :size="15"
                class="toc-chapter-chevron"
                aria-hidden="true"
              />
            </button>

            <div v-if="isChapterExpanded(ch, ci) && ch.lessons?.length" class="ws-side-links toc-lesson-list">
              <button
                v-for="(item, li) in ch.lessons"
                :key="item.id"
                type="button"
                class="ws-side-link toc-lesson-link"
                :class="{
                  'is-active': String(item.id) === String(lessonId),
                  'is-completed': isLessonCompleted(item.id),
                }"
                :aria-current="String(item.id) === String(lessonId) ? 'page' : undefined"
                @click="goLesson(item.id, dismiss)"
              >
                <span class="toc-lesson-text">
                  {{ lessonDisplayLabel((ch.order_index ?? ci) + 1, li, item.title) }}
                </span>
                <AppIcon
                  v-if="isLessonCompleted(item.id)"
                  name="check"
                  :size="14"
                  class="toc-done-icon"
                  aria-label="已完成"
                />
              </button>
            </div>
          </div>
        </nav>
        <p v-else-if="!loading" class="ws-side-note">暂无章节目录。</p>

        <template v-if="tocItems.length >= 2">
          <div class="ws-side-rule"></div>
          <div class="ws-side-heading-row" style="margin-top:0">
            <p class="ws-side-heading">本节小节</p>
          </div>
          <nav class="ws-side-links" aria-label="本节小节目录">
            <a
              v-for="item in tocItems"
              :key="item.id"
              :href="`#${item.id}`"
              class="ws-side-link toc-anchor-link"
              :class="{ 'is-sub': item.level === 3, 'is-active': item.id === activeTocId }"
              @click.prevent="scrollToHeading(item.id, dismiss)"
            >
              {{ item.text }}
            </a>
          </nav>
        </template>

        <div class="ws-side-rule"></div>
        <button type="button" class="ws-side-action" @click="goCourse(dismiss)">
          <AppIcon name="back" :size="15" aria-hidden="true" />
          返回课程
        </button>
      </div>
    </template>

    <div class="ws-page lesson-page">
      <div v-if="loading" class="lesson-loading" aria-busy="true">
        <div class="skeleton-bar is-title"></div>
        <div class="skeleton-bar is-sub"></div>
        <div class="skeleton-bar"></div>
        <div class="skeleton-bar"></div>
        <div class="skeleton-bar is-short"></div>
      </div>

      <div v-else-if="forbidden" class="ws-empty empty-state">
        <strong>无权访问或课程不可见</strong>
        <p>请确认你已加入该课程并拥有对应教学班访问权限。</p>
        <button type="button" class="ws-btn ws-btn-primary" @click="goCourse()">返回课程详情</button>
      </div>

      <div v-else-if="fetchError" class="ws-empty empty-state" role="alert">
        <strong>加载课时失败</strong>
        <p>请检查网络后重试。</p>
        <div class="error-actions">
          <button type="button" class="ws-btn ws-btn-primary retry-btn" @click="fetchData(lessonId, courseId)">
            <AppIcon name="refresh" :size="14" aria-hidden="true" />
            重试
          </button>
          <button type="button" class="ws-btn" @click="goCourse()">返回课程</button>
        </div>
      </div>

      <div v-else-if="!lesson" class="ws-empty empty-state">
        <strong>课时不存在</strong>
        <p>该课时可能已被移除、未发布或不属于当前课程。</p>
        <button type="button" class="ws-btn ws-btn-primary" @click="goCourse()">返回课程</button>
      </div>

      <article v-else class="lesson-article">
        <header class="ws-page-head lesson-head">
          <div class="lesson-head-copy">
            <h1 class="ws-page-title lesson-title">{{ lesson.title }}</h1>
            <div class="ws-page-sub lesson-meta">
              <button type="button" class="ws-link topbar-back" @click="goCourse()">
                <AppIcon name="back" :size="14" aria-hidden="true" />
                返回课程
              </button>
              <template v-if="currentChapterLabel">
                <span class="meta-text">{{ currentChapterLabel }}</span>
                <span class="meta-sep" aria-hidden="true">/</span>
                <span class="meta-text ws-mono">课时 {{ currentLessonCode }}</span>
              </template>
            </div>
          </div>

          <div class="ws-page-actions lesson-head-actions">
            <button
              type="button"
              class="ws-btn"
              :disabled="!prevLesson"
              :title="prevLesson?.lesson?.title"
              @click="goPrev"
            >
              上一课
            </button>
            <button
              type="button"
              class="ws-btn ws-btn-primary"
              :disabled="!nextLesson"
              :title="nextLesson?.lesson?.title"
              @click="goNext"
            >
              下一课
            </button>
          </div>
        </header>

        <div class="lesson-body">
          <template v-if="lesson.content_type === 'markdown'">
            <template v-if="contentBlocks.length">
              <template v-for="(block, bi) in contentBlocks" :key="bi">
                <SafeHtml v-if="block.type === 'markdown'" class="lesson-content" :html="block.html" />
                <CodeBlock
                  v-else
                  :code="block.code"
                  :language="block.language"
                  :filename="`example.${block.language === 'python' ? 'py' : block.language}`"
                />
              </template>
            </template>
            <p v-else class="ws-empty">本课时暂无讲义正文。</p>
          </template>

          <div v-else-if="lesson.content_type === 'video'" class="lesson-video">
            <template v-if="lesson.video_source === 'upload'">
              <div class="video-wrapper">
                <p v-if="videoLoading" class="video-state" role="status">视频加载中…</p>
                <div v-else-if="videoError" class="video-state video-error" role="alert">
                  <p>{{ videoError }}</p>
                  <button type="button" class="ws-btn ws-btn-sm" @click="retryVideo">重新加载视频</button>
                </div>
                <video
                  v-else-if="videoPlaybackUrl"
                  controls
                  playsinline
                  preload="metadata"
                  class="lesson-video-player"
                  :src="videoPlaybackUrl"
                  @error="onVideoMediaError"
                ></video>
                <p v-else class="video-state">视频暂不可用</p>
              </div>
            </template>

            <template v-else>
              <div v-if="safeVideoUrl" class="video-wrapper">
                <div class="video-placeholder">
                  <AppIcon name="video" :size="36" class="video-icon" aria-hidden="true" />
                  <p class="video-caption">视频课时：{{ lesson.title }}</p>
                  <a
                    :href="safeVideoUrl"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="ws-btn ws-btn-primary btn-primary"
                  >
                    打开视频
                  </a>
                </div>
              </div>
              <div v-else class="ws-empty empty-state">
                <strong>视频暂不可用</strong>
                <p>当前未配置可访问的视频地址。</p>
              </div>
            </template>
          </div>

          <div v-else class="ws-empty lesson-notebook">
            <strong>Notebook 课时：{{ lesson.title }}</strong>
            <button type="button" class="ws-btn ws-btn-primary" @click="goNotebook">进入实验环境</button>
          </div>
        </div>

        <footer class="lesson-footer">
          <div class="lesson-completion">
            <span v-if="lessonStatus === 'completed'" class="completion-state is-done">
              <AppIcon name="check" :size="16" aria-hidden="true" />
              本课时已完成
            </span>
            <span v-else-if="progressLoading" class="completion-state" role="status">
              正在同步学习状态…
            </span>
            <span v-else-if="progressStartFailed" class="completion-state">
              学习状态同步暂不可用
            </span>
            <span v-else class="completion-state">
              本课时学习中（阅读后可手动标记完成）
            </span>

            <button
              v-if="lessonStatus === 'completed'"
              type="button"
              class="ws-link nav-complete is-completed"
              :disabled="progressBusy"
              aria-label="撤回完成标记"
              @click="revertLesson"
            >
              {{ progressBusy ? '处理中…' : '撤回完成标记' }}
            </button>
            <button
              v-else
              type="button"
              class="ws-btn ws-btn-primary nav-complete"
              :disabled="progressBusy || progressLoading"
              aria-label="标记完成本课时"
              @click="completeLesson"
            >
              <AppIcon name="check" :size="15" aria-hidden="true" />
              {{ progressBusy ? '保存中…' : '标记为已完成' }}
            </button>
          </div>

          <div class="lesson-pager">
            <button
              v-if="prevLesson"
              type="button"
              class="ws-link pager-link"
              @click="goPrev"
            >
              <AppIcon name="back" :size="14" aria-hidden="true" />
              上一课：{{ prevLesson.lesson.title }}
            </button>
            <span v-else class="ws-muted pager-placeholder">已是第一课</span>

            <button
              v-if="nextLesson"
              type="button"
              class="ws-link pager-link is-next"
              @click="goNext"
            >
              下一课：{{ nextLesson.lesson.title }}
            </button>
            <span v-else class="ws-muted pager-placeholder">已是最后一课</span>
          </div>
        </footer>
      </article>
    </div>
  </AppLayout>
</template>

<style scoped>
.toc-sidebar {
  display: flex;
  flex-direction: column;
}

.toc-sidebar-head {
  padding: 4px 10px 14px;
}

.toc-sidebar-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
}

.toc-sidebar-course {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--ws-muted, #596862);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.toc-chapters {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.toc-chapter-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.toc-chapter-btn {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 2px 8px;
  align-items: center;
  width: 100%;
  padding: 8px 10px;
  border: 0;
  border-radius: var(--ws-radius, 4px);
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.toc-chapter-btn:hover {
  background: #eceee8;
}

.toc-chapter-num {
  grid-column: 1;
  font-size: 12px;
  color: var(--ws-muted, #596862);
}

.toc-chapter-title {
  grid-column: 1;
  font-size: 14px;
  font-weight: 600;
  color: var(--ws-ink, #222a29);
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.toc-chapter-chevron {
  grid-column: 2;
  grid-row: 1 / span 2;
  color: var(--ws-muted, #596862);
}

.toc-lesson-list {
  margin-top: 2px;
}

.toc-lesson-link {
  font-size: 13px;
  padding: 7px 10px 7px 14px;
}

.toc-lesson-text {
  min-width: 0;
  overflow-wrap: anywhere;
}

.toc-done-icon {
  flex-shrink: 0;
  color: var(--ws-primary, #136548);
}

.toc-anchor-link {
  font-size: 13px;
  color: var(--ws-muted, #596862);
  padding: 5px 10px;
}

.toc-anchor-link.is-sub {
  padding-left: 22px;
  font-size: 12px;
}

.lesson-page {
  max-width: 820px;
  margin: 0 auto;
}

.lesson-loading {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px 0;
}

.skeleton-bar {
  height: 14px;
  width: 100%;
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f0f2ed);
}

.skeleton-bar.is-title { height: 32px; width: 62%; }
.skeleton-bar.is-sub { height: 14px; width: 34%; margin-bottom: 12px; }
.skeleton-bar.is-short { width: 48%; }

.error-actions {
  display: flex;
  gap: 10px;
  margin-top: 8px;
}

.lesson-article {
  display: flex;
  flex-direction: column;
}

.lesson-head {
  padding-bottom: 20px;
  margin-bottom: 28px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
}

.lesson-head-copy {
  min-width: 0;
  flex: 1;
}

.lesson-title {
  overflow-wrap: anywhere;
}

.lesson-meta {
  gap: 8px 14px;
  font-size: var(--ws-secondary-size, 13px);
}

.meta-sep {
  color: var(--ws-border-strong, #cfd5cf);
}

.lesson-body {
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-width: 0;
}

.lesson-content {
  font-size: 15px;
  line-height: 1.85;
  color: var(--ws-ink, #222a29);
  overflow-wrap: anywhere;
}

.lesson-content :deep(h1) {
  margin: 0 0 18px;
  font-family: var(--ws-font-title, Georgia, serif);
  font-size: 28px;
  font-weight: 600;
  line-height: 1.25;
  color: var(--ws-ink, #222a29);
}

.lesson-content :deep(h2) {
  margin: 32px 0 12px;
  font-family: var(--ws-font-title, Georgia, serif);
  font-size: 21px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--ws-ink, #222a29);
}

.lesson-content :deep(h2:first-child) {
  margin-top: 0;
}

.lesson-content :deep(h3) {
  margin: 24px 0 8px;
  font-size: 17px;
  font-weight: 600;
  line-height: 1.4;
  color: var(--ws-ink, #222a29);
}

.lesson-content :deep(p) {
  margin: 12px 0;
}

.lesson-content :deep(a) {
  color: var(--ws-primary, #136548);
  text-decoration: underline;
  text-underline-offset: 2px;
}

.lesson-content :deep(code:not(pre code)) {
  padding: 2px 6px;
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-primary, #136548);
  font-family: var(--ws-font-mono, monospace);
  font-size: 0.88em;
}

.lesson-content :deep(blockquote) {
  margin: 20px 0;
  padding: 14px 18px;
  border-left: 3px solid #8a9b93;
  border-radius: 0 var(--ws-radius, 4px) var(--ws-radius, 4px) 0;
  background: var(--ws-surface-subtle, #f4f5f1);
  color: var(--ws-ink, #222a29);
  font-size: 14px;
  line-height: 1.75;
}

.lesson-content :deep(blockquote p) {
  margin: 0;
}

.lesson-content :deep(ul),
.lesson-content :deep(ol) {
  margin: 12px 0;
  padding-left: 24px;
}

.lesson-content :deep(li) {
  margin: 4px 0;
}

.lesson-content :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 16px 0;
  font-size: 14px;
}

.lesson-content :deep(th),
.lesson-content :deep(td) {
  padding: 10px 12px;
  border-bottom: 1px solid var(--ws-border, #e1e4df);
  text-align: left;
}

.lesson-content :deep(th) {
  background: var(--ws-surface-subtle, #f6f6f2);
  color: var(--ws-muted, #596862);
  font-weight: 500;
}

.lesson-content :deep(img) {
  max-width: 100%;
  height: auto;
  margin: 14px 0;
  border-radius: var(--ws-radius, 4px);
}

.lesson-video {
  margin: 4px 0;
}

.video-wrapper {
  border: 1px solid var(--ws-border, #e1e4df);
  border-radius: var(--ws-radius, 4px);
  background: var(--ws-surface-subtle, #f6f6f2);
  overflow: hidden;
}

.lesson-video-player {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 9;
  background: #101b1a;
}

.video-state {
  margin: 0;
  padding: 40px 16px;
  text-align: center;
  color: var(--ws-muted, #596862);
  font-size: 14px;
}

.video-error {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.video-error p {
  margin: 0;
  color: var(--ws-danger, #a23e33);
}

.video-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  padding: 48px 20px;
  text-align: center;
}

.video-icon {
  color: var(--ws-muted, #596862);
}

.video-caption {
  margin: 0;
  font-size: 14px;
  color: var(--ws-muted, #596862);
}

.lesson-footer {
  display: flex;
  flex-direction: column;
  gap: 18px;
  margin-top: 36px;
  padding-top: 20px;
  border-top: 1px solid var(--ws-border, #e1e4df);
}

.lesson-completion {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
}

.completion-state {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  color: var(--ws-muted, #596862);
}

.completion-state.is-done {
  color: var(--ws-primary, #136548);
  font-weight: 500;
}

.lesson-pager {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 20px;
  padding-top: 14px;
  border-top: 1px solid var(--ws-border-soft, #eef0ec);
  font-size: var(--ws-secondary-size, 13px);
}

.pager-link {
  max-width: 100%;
  overflow-wrap: anywhere;
}

.pager-link.is-next {
  margin-left: auto;
}

.pager-placeholder {
  font-size: var(--ws-secondary-size, 13px);
}

@media (max-width: 720px) {
  .lesson-head {
    flex-direction: column;
    align-items: stretch;
    gap: 14px;
  }
  .lesson-title {
    font-size: 26px;
  }
  .lesson-head-actions {
    justify-content: flex-start;
  }
  .lesson-head-actions .ws-btn {
    flex: 1;
  }
}
</style>
