<script setup>
import { vDialogFocus } from '../../directives/dialogFocus.js'
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { marked } from 'marked'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import CourseCoverUploader from '../../components/teacher/CourseCoverUploader.vue'
import CourseWhitelistManager from '../../components/teacher/CourseWhitelistManager.vue'
import CourseGradebookTemplateModal from '../../components/teacher/CourseGradebookTemplateModal.vue'
import TeacherActionMenu from '../../components/teacher/ui/TeacherActionMenu.vue'
import { coursesAPI } from '../../api/courses.js'
import { academicsAPI } from '../../api/academics.js'
import { studioAPI } from '../../api/studio.js'
import EnvironmentProfilePicker from '../../components/common/EnvironmentProfilePicker.vue'
import SafeHtml from '../../components/common/SafeHtml.vue'
import { useAppStore } from '../../stores/app.js'
import { useAuthStore } from '../../stores/auth.js'
import { getCoursePublishMissingFields } from '../../utils/coursePublish.js'
import { fetchAllPages } from '../../utils/pagination.js'
import { sanitizeHtml } from '../../utils/sanitize.js'
import { safeInternalPath } from '../../components/submission/queryState.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()
const auth = useAuthStore()
const CourseGrades = defineAsyncComponent(() => import('../GradebookView.vue'))
const CourseMaterials = defineAsyncComponent(() => import('../shared/CourseMaterialsView.vue'))
const gradesActive = computed(() => route.query?.tab === 'grades')
const settingsActive = computed(() => route.query?.tab === 'settings')
const templateOpen = ref(false)

// ── 后端 API 能力边界 ─────────────────────────────────────────────────
// 只为已接通的 API 渲染真实操作。排序接口尚未实现 → 不显示拖拽手柄。
const API_CAPS = {
  chapterCopy: true, // 复制章节 = 新建章节 + 逐课时复制（POST /chapters + /chapters/:id/lessons）
  chapterEdit: true, // PATCH /chapters/:id
  chapterDelete: true, // DELETE /chapters/:id
  chapterMove: true, // 上移 / 下移 = 批量重排 order_index（PATCH /chapters/:id）
  lessonCopy: true, // 复制课时（POST /chapters/:id/lessons）
  lessonMove: true, // 移动到其他章节（PATCH /lessons/:id 传 chapter_id）
  lessonPublish: true, // 发布 / 设为草稿（PATCH /lessons/:id 传 status）
  lessonDelete: true, // DELETE /lessons/:id
  dragSort: false, // 无排序接口 → 不显示拖拽手柄
}

const CONTENT_TYPES = [
  { type: 'markdown', label: '讲义', desc: '创建文字与代码讲解内容' },
  { type: 'notebook', label: 'Notebook 实验', desc: '创建可运行的交互式实验' },
  { type: 'experiment', label: '普通实验', desc: '创建实验任务和提交要求' },
  { type: 'video', label: '视频', desc: '添加视频课程' },
]

const course = ref(null)
const chapters = ref([])
const loading = ref(true)

const expanded = ref({})
const openMenu = ref(null) // 'chapter:{id}' | 'lesson:{id}'
const chapterDialog = ref(false)
const chapterTitle = ref('')

// 添加课时两步弹窗：{ chapterId, step, type, title, description }
const createWizard = ref(null)
const creatingLesson = ref(false)
const titleInput = ref(null)

// 编辑章节标题（抽屉）
const editingChapter = ref(null)
const chapterEditTitle = ref('')
const savingChapterEdit = ref(false)

// 课时移动到其他章节（弹窗）
const movingLesson = ref(null) // { id, title, targetId, targetTitle }
const moveTargetChapterId = ref(null)
const savingMove = ref(false)

// 删除确认：{ kind: 'chapter' | 'lesson', title, lessonCount? }
const deleteTarget = ref(null)
const deleting = ref(false)
const unpublishing = ref(false)
const chapterResult = ref('')

const previewLesson = ref(null)
const previewHtml = ref('')
// 学生视角预览：本地视频的签名播放地址（外链直接使用 video_url）
const previewVideoUrl = ref('')
const previewVideoLoading = ref(false)
const previewVideoError = ref('')

const settingsOpen = ref(false)
const archiveImpactOpen = ref(false)
const whitelistPanel = ref(null)
const whitelistManagerOpen = ref(false)
const whitelistState = ref({ count: null, loading: false, failed: false })
const settingsConfirmPayload = ref(null)
const savingSettings = ref(false)
const settings = ref({})
let settingsBaseline = {}
const academicTerms = ref([])
const publishMissingFields = ref([])
// 封面上传/移除期间禁用保存按钮，避免与普通设置提交互相覆盖
const coverBusy = ref(false)
const publishingCourse = ref(false)

const courseId = computed(() => route.params.courseId || route.params.id)
const rolePrefix = computed(() => route.path?.startsWith('/admin') ? '/admin' : '/teacher')
const gradingReturn = computed(() => {
  const path = safeInternalPath(route.query?.return_to)
  return path.startsWith(rolePrefix.value + '/') && /^\/(teacher|admin)\/submissions\/[1-9]\d*(?:\?|$)/.test(path)
    ? path : ''
})
const sourceLessonId = computed(() => {
  const id = route.query?.lesson_id
  return gradingReturn.value && typeof id === 'string' && /^[1-9]\d*$/.test(id) ? id : ''
})
const isAdmin = computed(() => rolePrefix.value === '/admin')
const canManageCourse = computed(() => {
  if (!course.value) return false
  if (course.value.can_manage !== undefined) return Boolean(course.value.can_manage)
  if (isAdmin.value) return true
  if (course.value.teacher_id != null && auth.user?.id != null) {
    return Number(course.value.teacher_id) === Number(auth.user.id)
  }
  return true
})
const canEditCourseContent = computed(() => (
  canManageCourse.value && course.value?.can_write !== false && !course.value?.read_only
))
const courseOwnerText = computed(() => course.value?.teacher_name || '课程负责人')
const materialsActive = computed(() => route.query?.tab === 'materials')
const settingsVisible = computed(() => canEditCourseContent.value && (settingsActive.value || settingsOpen.value))
const settingsBlocked = computed(() => Boolean(course.value) && !canEditCourseContent.value && settingsActive.value)
const contentActive = computed(() => !gradesActive.value && !materialsActive.value && !settingsVisible.value && !settingsBlocked.value)
const pageTitle = computed(() => {
  if (settingsVisible.value) return '课程设置'
  if (materialsActive.value) return '课程资料'
  return course.value?.title || '课程管理'
})
const lessons = computed(() => chapters.value.flatMap((chapter) => chapter.lessons || []))
const publishedLessonCount = computed(() => lessons.value.filter(isPublished).length)
const experimentCount = computed(() => lessons.value.filter((lesson) => ['notebook', 'experiment'].includes(lesson.content_type)).length)
const allChaptersExpanded = computed(() => chapters.value.length > 0 && chapters.value.every((chapter) => expanded.value[chapter.id]))

function courseTabLocation(tab) {
  return {
    path: `${rolePrefix.value}/courses/${courseId.value}/manage`,
    query: {
      ...(tab ? { tab } : {}),
      ...(route.query?.offering_id ? { offering_id: route.query.offering_id } : {}),
      ...(gradingReturn.value ? { return_to: gradingReturn.value } : {}),
      ...(sourceLessonId.value ? { lesson_id: sourceLessonId.value } : {}),
    },
  }
}

const courseStatusLabel = computed(
  () => ({ published: '已发布', draft: '草稿', archived: '已归档' })[course.value?.status] || '待发布',
)
const canPublishCourse = computed(() => canEditCourseContent.value && course.value?.status === 'draft')
function settingsFromCourse(value) {
  return {
    title: value?.title || '',
    code: value?.code || '',
    description: value?.description || '',
    status: value?.status || 'draft',
    // datetime-local 只需 YYYY-MM-DDTHH:mm，截掉秒与时区
    start_time: (value?.start_time || '').slice(0, 16),
    visibility: value?.visibility || 'class',
    default_score: value?.default_score ?? 100,
    academic_term_id: value?.academic_term_id ?? null,
  }
}

async function loadPage() {
  loading.value = true
  try {
    const [courseResponse, chapterItems] = await Promise.all([
      coursesAPI.get(courseId.value),
      fetchAllPages((params) => coursesAPI.getChapters(courseId.value, params)),
    ])
    course.value = courseResponse.data
    chapters.value = chapterItems
    resetSettingsDraft()
    restoreExpandedState()
  } catch {
    app.showToast('课程内容加载失败', 'error')
  } finally {
    loading.value = false
  }
}

function restoreExpandedState() {
  try {
    const raw = sessionStorage.getItem(`teacher-course-${courseId.value}-chapters`)
    const saved = raw ? JSON.parse(raw) : null
    // A01：首次进入仅展开首章，其余章节折叠为一行；教师手动展开/收起后按记忆恢复。
    expanded.value = Object.fromEntries(chapters.value.map((chapter, index) => {
      if (saved && Object.prototype.hasOwnProperty.call(saved, chapter.id)) return [chapter.id, saved[chapter.id] !== false]
      return [chapter.id, index === 0]
    }))
  } catch {
    expanded.value = Object.fromEntries(chapters.value.map((chapter, index) => [chapter.id, index === 0]))
  }
}

function toggleChapter(chapterId) {
  expanded.value[chapterId] = !expanded.value[chapterId]
  persistExpandedState()
}

function toggleAllChapters() {
  const next = !allChaptersExpanded.value
  expanded.value = Object.fromEntries(chapters.value.map((chapter) => [chapter.id, next]))
  closeMenus()
  persistExpandedState()
}

function persistExpandedState() {
  try { sessionStorage.setItem(`teacher-course-${courseId.value}-chapters`, JSON.stringify(expanded.value)) } catch { /* optional preference */ }
}

function closeMenus() {
  openMenu.value = null
}

// ── TeacherActionMenu 条目（与旧内联菜单能力一致） ────────────────────
function chapterMenuItems(chapter, index) {
  const items = []
  if (API_CAPS.chapterEdit) items.push({ key: 'edit', label: '编辑章节' })
  if (API_CAPS.chapterCopy) items.push({ key: 'copy', label: '复制章节' })
  if (API_CAPS.chapterMove) {
    items.push({ key: 'up', label: '上移', dividerBefore: true, disabled: index === 0 })
    items.push({ key: 'down', label: '下移', disabled: index === chapters.value.length - 1 })
  }
  if (API_CAPS.lessonPublish && chapterLessons(chapter).length) {
    items.push({
      key: 'unpublish',
      label: '取消发布章节',
      dividerBefore: true,
      disabled: chapterLessons(chapter).every(lesson => lesson.status === 'draft'),
    })
  }
  if (API_CAPS.chapterDelete) items.push({ key: 'delete', label: '删除章节', danger: true, dividerBefore: true })
  return items
}

function onChapterMenu(chapter, item) {
  if (item.disabled) return
  switch (item.key) {
    case 'edit': openEditChapter(chapter); break
    case 'copy': copyChapter(chapter); break
    case 'up': moveChapter(chapter, -1); break
    case 'down': moveChapter(chapter, 1); break
    case 'unpublish': unpublishChapter(chapter); break
    case 'delete': askDeleteChapter(chapter); break
    default: break
  }
}

function lessonMenuItems(lesson) {
  const items = []
  if (API_CAPS.lessonCopy) items.push({ key: 'copy', label: '复制课时' })
  if (API_CAPS.lessonMove) items.push({ key: 'move', label: '移动到其他章节' })
  if (API_CAPS.lessonPublish) {
    items.push({ key: 'publish', label: isPublished(lesson) ? '设为草稿' : '发布课时', dividerBefore: true })
  }
  if (API_CAPS.lessonDelete) items.push({ key: 'delete', label: '删除课时', danger: true, dividerBefore: true })
  return items
}

function onLessonMenu(lesson, item) {
  if (item.disabled) return
  switch (item.key) {
    case 'copy': copyLesson(lesson); break
    case 'move': openMoveLesson(lesson); break
    case 'publish': toggleLessonPublish(lesson); break
    case 'delete': askDeleteLesson(lesson); break
    default: break
  }
}

function onDocumentClick(event) {
  if (openMenu.value && !event.target.closest('[data-menu]')) openMenu.value = null
}

function onKeydown(event) {
  if (event.key !== 'Escape') return
  openMenu.value = null
  createWizard.value = null
  chapterDialog.value = false
  previewLesson.value = null
  editingChapter.value = null
  movingLesson.value = null
  if (!deleting.value) deleteTarget.value = null
}

// ── 展示辅助 ──────────────────────────────────────────────────────────
function isPublished(lesson) {
  return lesson.status === 'published' || lesson.published === true
}

function chapterLessons(chapter) {
  return chapter.lessons || []
}

function statusLabel(lesson) {
  if (isPublished(lesson)) return '已发布'
  if (lesson.status === 'pending') return '待发布'
  return '草稿'
}

function statusClass(lesson) {
  if (isPublished(lesson)) return 'published'
  if (lesson.status === 'pending') return 'pending'
  return 'draft'
}

function typeLabel(type) {
  return { markdown: '讲义', notebook: 'Notebook', experiment: '实验', video: '视频' }[type] || '讲义'
}

function durationLabel(lesson) {
  if (!lesson.duration && !lesson.duration_minutes) return ''
  return `约 ${lesson.duration_minutes || lesson.duration} 分钟`
}

function chapterSummary(chapter) {
  return `${chapterLessons(chapter).length} 个课时`
}

function renderMarkdown(src) {
  const raw = marked.parse(src || '', { async: false })
  return sanitizeHtml(typeof raw === 'string' ? raw : '')
}

// ── 章节 ──────────────────────────────────────────────────────────────
const chapterTitleInput = ref(null)
const creatingChapter = ref(false)
watch(chapterDialog, (open) => {
  if (open) nextTick(() => chapterTitleInput.value?.focus())
})

async function createChapter() {
  if (!chapterTitle.value.trim() || creatingChapter.value) return
  creatingChapter.value = true
  try {
    await coursesAPI.createChapter(courseId.value, { title: chapterTitle.value.trim(), order_index: chapters.value.length })
    chapterTitle.value = ''
    chapterDialog.value = false
    await loadPage()
    app.showToast('章节已创建', 'success')
  } catch {
    app.showToast('创建章节失败', 'error')
  } finally {
    creatingChapter.value = false
  }
}

async function copyChapter(chapter) {
  closeMenus()
  try {
    const response = await coursesAPI.createChapter(courseId.value, {
      title: `${chapter.title}（副本）`,
      order_index: chapters.value.length,
    })
    for (const lesson of chapter.lessons || []) {
      await coursesAPI.createLesson(response.data.id, {
        title: lesson.title,
        content_type: lesson.content_type,
        content: lesson.content || undefined,
        notebook_path: lesson.notebook_path || undefined,
        video_url: lesson.video_url || undefined,
        order_index: lesson.order_index || 0,
      })
    }
    await loadPage()
    app.showToast('章节已复制', 'success')
  } catch {
    app.showToast('复制章节失败', 'error')
  }
}

// ── 添加课时（居中弹窗两步创建 → 跳转专属编辑页） ──────────────────
const TYPE_ICONS = { markdown: 'book', notebook: 'cube', experiment: 'experiment', video: 'video' }

// ── Notebook 创建的环境选择（Phase 4） ─────────────────────────────
const notebookEnvOptions = ref([])
const notebookEnvId = ref(null)
const notebookPolicy = ref('unrestricted')
const notebookAllowedImports = ref([])

function onNotebookEnvLoaded(options) {
  notebookEnvOptions.value = options
  if (options.length && !notebookEnvId.value) {
    notebookEnvId.value = options[0].environment_version_id
  }
}

const selectedNotebookEnv = computed(
  () => notebookEnvOptions.value.find((o) => o.environment_version_id === notebookEnvId.value) || null,
)
const notebookImportCandidates = computed(() => {
  if (!selectedNotebookEnv.value) return []
  const seen = new Set()
  const names = []
  for (const p of selectedNotebookEnv.value.packages || []) {
    for (const name of p.import_names || []) {
      if (!seen.has(name)) { seen.add(name); names.push(name) }
    }
  }
  return names
})
const notebookMismatch = computed(() => {
  if (notebookPolicy.value !== 'restricted' || notebookAllowedImports.value.length === 0) return ''
  const installed = new Set(notebookImportCandidates.value)
  const missing = notebookAllowedImports.value.filter((name) => !installed.has(name))
  return missing.length ? `注意：${missing.join('、')} 未在当前环境安装` : ''
})

function toggleNotebookImport(name) {
  const idx = notebookAllowedImports.value.indexOf(name)
  if (idx >= 0) notebookAllowedImports.value.splice(idx, 1)
  else notebookAllowedImports.value.push(name)
}

function openAddLesson(chapterId) {
  closeMenus()
  createWizard.value = { chapterId, step: 1, type: null, title: '', description: '' }
  notebookEnvId.value = null
  notebookPolicy.value = 'unrestricted'
  notebookAllowedImports.value = []
}

function chooseType(type) {
  if (!createWizard.value) return
  createWizard.value.type = type
  createWizard.value.step = 2
}

function backToTypePicker() {
  if (createWizard.value) createWizard.value.step = 1
}

// 进入第二步时聚焦课时名称输入框（v-if 切换后 autofocus 属性不生效）
watch(
  () => createWizard.value?.step,
  async (step) => {
    if (step === 2) {
      await nextTick()
      titleInput.value?.focus()
    }
  },
)

async function createLesson() {
  const wizard = createWizard.value
  if (!wizard?.title.trim() || creatingLesson.value) return
  if (wizard.type === 'notebook' && !notebookEnvId.value) {
    app.showToast('请先选择运行环境再创建 Notebook 课时', 'error')
    return
  }
  creatingLesson.value = true
  try {
    let payload
    switch (wizard.type) {
      case 'experiment':
        payload = {
          title: wizard.title.trim(),
          content_type: 'experiment',
          content: `# 实验任务\n\n${wizard.description.trim()}\n\n# 提交要求\n\n`,
          order_index: 0,
        }
        break
      case 'video':
        payload = {
          title: wizard.title.trim(),
          content_type: 'video',
          content: wizard.description.trim() || undefined,
          order_index: 0,
        }
        break
      case 'notebook':
        // 简介不写入 content，随模板创建传入 description
        payload = {
          title: wizard.title.trim(),
          content_type: 'notebook',
          order_index: 0,
        }
        break
      default: // markdown 讲义
        payload = {
          title: wizard.title.trim(),
          content_type: 'markdown',
          content: wizard.description.trim() || undefined,
          order_index: 0,
        }
        break
    }
    const response = await coursesAPI.createLesson(wizard.chapterId, payload)
    const lessonId = response.data?.id ?? response.id
    let target = `${rolePrefix.value}/courses/${courseId.value}/lessons/${lessonId}/edit`
    if (wizard.type === 'notebook') {
      // 创建模板并绑定课时（Phase 4：携带教师选择的环境与白名单）；编辑页凭 ?template 进入 Studio
      const template = await studioAPI.createTemplate({
        name: wizard.title.trim(),
        description: wizard.description.trim() || undefined,
        lesson_id: lessonId,
        environment_version_id: notebookEnvId.value,
        import_policy_mode: notebookPolicy.value,
        allowed_imports: notebookPolicy.value === 'restricted' ? [...notebookAllowedImports.value] : [],
      })
      const templateId = template.data?.id ?? template.id
      target += `?template=${templateId}`
    }
    createWizard.value = null
    router.push(target)
  } catch (err) {
    app.showToast('创建课时失败', 'error')
    console.error('[ChapterManageView] 创建课时失败', err)
  } finally {
    creatingLesson.value = false
  }
}

// ── 课时操作 ──────────────────────────────────────────────────────────
function openEditLesson(lesson) {
  closeMenus()
  if (!canEditCourseContent.value) {
    openPreview(lesson)
    return
  }
  // 统一跳转专属编辑页（Notebook 模板解析由编辑页负责，不再依赖 template_id）
  router.push(`${rolePrefix.value}/courses/${courseId.value}/lessons/${lesson.id}/edit`)
}

function openPreview(lesson) {
  closeMenus()
  previewLesson.value = lesson
  previewHtml.value = lesson.content_type === 'video' ? '' : renderMarkdown(lesson.content)
  // 本地视频来源：请求签名播放地址（外链来源不需要）
  previewVideoUrl.value = ''
  previewVideoError.value = ''
  if (lesson.content_type === 'video' && (lesson.video_source === 'upload' || lesson.video_filename)) {
    fetchPreviewVideoUrl(lesson.id)
  }
}

async function fetchPreviewVideoUrl(lessonId) {
  previewVideoLoading.value = true
  previewVideoError.value = ''
  try {
    const res = await coursesAPI.getLessonVideoPlaybackUrl(lessonId)
    previewVideoUrl.value = res.data.url
  } catch (err) {
    previewVideoError.value = '视频预览加载失败，请稍后重试'
    console.error('[ChapterManageView] 获取预览播放地址失败', err)
  } finally {
    previewVideoLoading.value = false
  }
}

function openStudioForPreview(lesson) {
  // 经课时入口重新读取当前绑定，Studio 同时拿到课时标题以核对草稿。
  if (lesson.template_id && canEditCourseContent.value) openEditLesson(lesson)
}

async function copyLesson(lesson) {
  closeMenus()
  try {
    await coursesAPI.createLesson(lesson.chapter_id, {
      title: `${lesson.title}（副本）`,
      content_type: lesson.content_type,
      content: lesson.content || undefined,
      notebook_path: lesson.notebook_path || undefined,
      video_url: lesson.video_url || undefined,
      order_index: (lesson.order_index || 0) + 1,
    })
    await loadPage()
    app.showToast('课时已复制', 'success')
  } catch {
    app.showToast('复制课时失败', 'error')
  }
}

// ── 删除（章节 / 课时） ──────────────────────────────────────────────
function askDeleteChapter(chapter) {
  closeMenus()
  deleteTarget.value = {
    kind: 'chapter',
    id: chapter.id,
    title: chapter.title,
    lessonCount: chapterLessons(chapter).length,
  }
}

function askDeleteLesson(lesson) {
  closeMenus()
  deleteTarget.value = { kind: 'lesson', id: lesson.id, title: lesson.title }
}

async function confirmDelete() {
  const target = deleteTarget.value
  if (!target || deleting.value || target.blocked) return
  target.error = ''
  deleting.value = true
  const { kind, id } = target
  try {
    if (kind === 'chapter') {
      await coursesAPI.deleteChapter(id)
    } else {
      await coursesAPI.deleteLesson(id)
    }
    deleteTarget.value = null
    await loadPage()
    app.showToast(kind === 'chapter' ? '章节已删除' : '课时已删除', 'success')
  } catch (error) {
    const detail = error.response?.data?.detail
    target.blocked = ['LESSON_HAS_HISTORY', 'LESSON_IN_USE'].includes(detail?.code)
    target.error = detail?.message || '删除结果未确认，请先刷新课程目录再核对。'
  } finally {
    deleting.value = false
  }
}

// ── 编辑章节 ─────────────────────────────────────────────────────────
function openEditChapter(chapter) {
  closeMenus()
  editingChapter.value = chapter
  chapterEditTitle.value = chapter.title || ''
}

async function saveEditChapter() {
  if (!editingChapter.value || !chapterEditTitle.value.trim()) return
  savingChapterEdit.value = true
  try {
    await coursesAPI.updateChapter(editingChapter.value.id, { title: chapterEditTitle.value.trim() })
    editingChapter.value = null
    await loadPage()
    app.showToast('章节已保存', 'success')
  } catch {
    app.showToast('保存章节失败', 'error')
  } finally {
    savingChapterEdit.value = false
  }
}

// ── 移动章节（上移 / 下移）：重排全部章节的 order_index ──────────────
async function moveChapter(chapter, direction) {
  closeMenus()
  const list = [...chapters.value]
  const index = list.findIndex((item) => item.id === chapter.id)
  const targetIndex = index + direction
  if (index < 0 || targetIndex < 0 || targetIndex >= list.length) return
  const [moved] = list.splice(index, 1)
  list.splice(targetIndex, 0, moved)
  try {
    await Promise.all(
      list.map((item, position) => coursesAPI.updateChapter(item.id, { order_index: position })),
    )
    await loadPage()
  } catch {
    app.showToast('移动章节失败', 'error')
  }
}

// ── 取消发布章节：章节内全部课时设为草稿 ─────────────────────────────
async function unpublishChapter(chapter) {
  if (unpublishing.value) return
  closeMenus()
  chapterResult.value = ''
  const pending = chapterLessons(chapter).filter(lesson => lesson.status !== 'draft')
  if (!pending.length) return
  const id = courseId.value
  unpublishing.value = true
  try {
    // Each PATCH commits separately. Wait for every response before reconciling,
    // and keep each confirmed result even when reloading the catalog fails.
    const uncertain = []
    const batchSize = 5
    for (let offset = 0; offset < pending.length; offset += batchSize) {
      const group = pending.slice(offset, offset + batchSize)
      const results = await Promise.allSettled(group.map(lesson => coursesAPI.updateLesson(lesson.id, { status: 'draft' })))
      results.forEach((result, index) => {
        const lesson = group[index]
        if (result.status === 'fulfilled') {
          lesson.status = 'draft'
          lesson.published = false
        } else {
          uncertain.push(lesson)
        }
      })
    }
    let remaining = uncertain
    let refreshError = ''
    try {
      const items = await fetchAllPages(params => coursesAPI.getChapters(id, params))
      if (courseId.value !== id) return
      chapters.value = items
      const current = items.find(item => item.id === chapter.id)
      const drafts = new Set((current?.lessons || []).filter(item => item.status === 'draft').map(item => item.id))
      remaining = pending.filter(lesson => !drafts.has(lesson.id))
    } catch {
      refreshError = '目录刷新失败，请重新加载后核对。'
    }
    if (courseId.value !== id) return
    if (remaining.length) {
      const names = remaining.slice(0, 3).map(lesson => lesson.title).join('、')
      chapterResult.value = `“${chapter.title}”还有 ${remaining.length} 个课时未确认转为草稿：${names}${remaining.length > 3 ? '…' : ''}。${refreshError || '请核对后重试。'}`
    } else if (refreshError) {
      chapterResult.value = `“${chapter.title}”已取消发布。${refreshError}`
    } else {
      app.showToast('章节已取消发布', 'success')
    }
  } finally {
    unpublishing.value = false
  }
}

// ── 课时发布状态切换 ─────────────────────────────────────────────────
async function toggleLessonPublish(lesson) {
  closeMenus()
  const next = isPublished(lesson) ? 'draft' : 'published'
  try {
    await coursesAPI.updateLesson(lesson.id, { status: next })
    await loadPage()
    app.showToast(next === 'published' ? '课时已发布' : '课时已设为草稿', 'success')
  } catch {
    app.showToast('操作失败', 'error')
  }
}

// ── 课时移动到其他章节 ───────────────────────────────────────────────
function openMoveLesson(lesson) {
  closeMenus()
  movingLesson.value = lesson
  moveTargetChapterId.value = lesson.chapter_id
}

async function confirmMoveLesson() {
  if (!movingLesson.value || !moveTargetChapterId.value) return
  savingMove.value = true
  try {
    await coursesAPI.updateLesson(movingLesson.value.id, {
      chapter_id: moveTargetChapterId.value,
      order_index: 0,
    })
    movingLesson.value = null
    await loadPage()
    app.showToast('课时已移动', 'success')
  } catch {
    app.showToast('移动课时失败', 'error')
  } finally {
    savingMove.value = false
  }
}

// ── 课程设置 ──────────────────────────────────────────────────────────
const VISIBILITY_LABELS = {
  private: '仅自己可见',
  class: '教学班可见',
  whitelist: '指定学生可见',
}
const COURSE_STATUS_LABELS = {
  draft: '草稿',
  published: '已发布',
  archived: '已归档',
}
function visibilityLabel(value) {
  return VISIBILITY_LABELS[value] || '教学班可见'
}
function termNameById(id) {
  if (id == null || id === '') return '未设置学期'
  return academicTerms.value.find(t => Number(t.id) === Number(id))?.name || `学期 #${id}`
}

function resetSettingsDraft() {
  // Compare against what the editor opened, not a later cover-upload response.
  settingsBaseline = settingsFromCourse(course.value)
  settings.value = { ...settingsBaseline }
  whitelistManagerOpen.value = false
  whitelistState.value = { count: null, loading: false, failed: false }
  settingsConfirmPayload.value = null
}

function changedSettings() {
  // Only the fields that belong to this form may be patched. In particular,
  // don't replay an unchanged term, visibility, status or truncated timestamp.
  const payload = {}
  for (const key of Object.keys(settingsBaseline)) {
    const current = settings.value[key]
    if (current === settingsBaseline[key]) continue
    if (key === 'start_time') payload[key] = current ? current.slice(0, 16) : null
    else if (key === 'default_score') payload[key] = current === '' || current == null ? 100 : Number(current)
    else if (key === 'code') payload[key] = String(current ?? '').trim() || null
    else payload[key] = current
  }
  return payload
}

const pendingSettingsChanges = computed(() => {
  const payload = changedSettings()
  const items = []
  const pushItem = (label, before, after) => items.push({ label, before, after })
  if ('title' in payload) pushItem('课程名称', settingsBaseline.title || '未设置', payload.title || '未设置')
  if ('code' in payload) pushItem('课程编号', settingsBaseline.code || '未设置', payload.code || '未设置')
  if ('status' in payload) pushItem('课程状态', COURSE_STATUS_LABELS[settingsBaseline.status] || settingsBaseline.status, COURSE_STATUS_LABELS[payload.status] || payload.status)
  if ('description' in payload) pushItem('课程简介', settingsBaseline.description ? '已修改' : '未填写', payload.description ? '已更新' : '清空')
  if ('academic_term_id' in payload) pushItem('所属学期', termNameById(settingsBaseline.academic_term_id), termNameById(payload.academic_term_id))
  if ('start_time' in payload) pushItem('开课时间', settingsBaseline.start_time || '未设置', payload.start_time || '未设置')
  if ('visibility' in payload) pushItem('可见范围', visibilityLabel(settingsBaseline.visibility), visibilityLabel(payload.visibility))
  if ('default_score' in payload) pushItem('默认评分', String(settingsBaseline.default_score ?? 100), String(payload.default_score))
  return items
})

const showWhitelistPanel = computed(() => settings.value.visibility === 'whitelist' || whitelistManagerOpen.value)
const switchingToEmptyWhitelist = computed(() => (
  settings.value.visibility === 'whitelist'
  && !whitelistState.value.loading
  && !whitelistState.value.failed
  && whitelistState.value.count === 0
))

function onWhitelistStateChange(next) {
  whitelistState.value = next || { count: null, loading: false, failed: false }
}

async function commitSaveSettings(payload, emptyConfirmed = false) {
  if (!canEditCourseContent.value || savingSettings.value || coverBusy.value) return
  const id = courseId.value
  savingSettings.value = true
  try {
    if (payload.visibility === 'whitelist' && !emptyConfirmed) {
      // 切换可见范围时重新核实名单，避免沿用打开设置时的旧人数。
      let count
      try {
        const { data } = await coursesAPI.listWhitelist(id, { page: 1, page_size: 1 })
        count = data?.total
        if (!Number.isSafeInteger(count) || count < 0) throw new Error('Invalid whitelist total')
      } catch {
        app.showToast('未能核实指定学生名单，设置未保存。请重试。', 'error')
        return
      }
      if (courseId.value !== id || !settingsVisible.value || !canEditCourseContent.value) return
      if (JSON.stringify(changedSettings()) !== JSON.stringify(payload)) {
        app.showToast('设置已变化，请核对后重新保存。', 'warning')
        return
      }
      whitelistState.value = { count, loading: false, failed: false }
      if (count === 0) {
        settingsConfirmPayload.value = payload
        return
      }
    }
    if (payload.status === 'published' && course.value?.status !== 'published') {
      publishMissingFields.value = getCoursePublishMissingFields({
        ...course.value,
        ...payload,
        cover: course.value?.cover,
      })
      if (publishMissingFields.value.length) {
        app.showToast(`发布前请完善：${publishMissingFields.value.join('、')}`, 'error')
        return
      }
    }
    const res = await coursesAPI.update(courseId.value, payload)
    course.value = res.data
    settingsOpen.value = false
    resetSettingsDraft()
    publishMissingFields.value = []
    archiveImpactOpen.value = false
    leaveSettingsTab()
    app.showToast('课程设置已保存', 'success')
  } catch (err) {
    app.showToast(err.response?.data?.detail?.message || '课程设置保存失败', 'error')
  } finally {
    savingSettings.value = false
  }
}

async function saveSettings() {
  if (savingSettings.value || coverBusy.value) return
  const payload = changedSettings()
  if (!Object.keys(payload).length) {
    closeCourseSettings()
    return
  }
  await commitSaveSettings(payload)
}

async function confirmEmptyWhitelistSave() {
  const payload = settingsConfirmPayload.value
  settingsConfirmPayload.value = null
  if (!payload || !settingsVisible.value || JSON.stringify(payload) !== JSON.stringify(changedSettings())) return
  await commitSaveSettings(payload, true)
}

function openCourseSettings() {
  if (!canEditCourseContent.value) return
  publishMissingFields.value = []
  resetSettingsDraft()
  archiveImpactOpen.value = false
  settingsOpen.value = true
  if (typeof router.push === 'function') {
    Promise.resolve(router.push(courseTabLocation('settings'))).catch(() => {})
  }
}

function leaveSettingsTab() {
  if (route.query?.tab !== 'settings' || typeof router.replace !== 'function') return
  Promise.resolve(router.replace(courseTabLocation(''))).catch(() => {})
}

function closeCourseSettings() {
  if (savingSettings.value || coverBusy.value) return
  resetSettingsDraft()
  publishMissingFields.value = []
  settingsOpen.value = false
  archiveImpactOpen.value = false
  leaveSettingsTab()
}

function focusWhitelistManager() {
  // 仅展开并定位到名单管理区，不暗改当前课程可见范围设置
  whitelistManagerOpen.value = true
  nextTick(() => {
    whitelistPanel.value?.scrollIntoView?.({ block: 'center' })
    whitelistPanel.value?.querySelector?.('button, input, select')?.focus?.()
  })
}

function toggleArchiveImpact() {
  archiveImpactOpen.value = !archiveImpactOpen.value
}

function chooseArchiveStatus() {
  settings.value.status = 'archived'
  archiveImpactOpen.value = false
}

async function publishCourse() {
  if (!course.value || publishingCourse.value || !canPublishCourse.value) return
  const missing = getCoursePublishMissingFields(course.value)
  if (missing.length) {
    openCourseSettings()
    publishMissingFields.value = missing
    app.showToast(`发布前请完善：${missing.join('、')}`, 'error')
    return
  }

  publishingCourse.value = true
  try {
    const res = await coursesAPI.update(courseId.value, { status: 'published' })
    course.value = res.data
    settings.value = { ...settings.value, status: 'published' }
    app.showToast('课程已发布', 'success')
  } catch (err) {
    app.showToast(err.response?.data?.detail?.message || '课程发布失败', 'error')
  } finally {
    publishingCourse.value = false
  }
}

// 封面上传/移除完成：用 API 返回的课程更新当前课程，无需重新加载整个章节列表
function handleCoverUpdated(updatedCourse) {
  course.value = updatedCourse
}

watch(() => route.query?.tab, (tab) => {
  if (tab !== 'settings') {
    settingsConfirmPayload.value = null
    settingsOpen.value = false
    archiveImpactOpen.value = false
  }
})

onMounted(() => {
  document.addEventListener('click', onDocumentClick)
  document.addEventListener('keydown', onKeydown)
  academicsAPI.listTerms({ page_size: 100 }).then((termsRes) => {
    academicTerms.value = termsRes.data.items || []
  }).catch(() => {})
  loadPage().then(async () => {
    if (!sourceLessonId.value) return
    const chapter = chapters.value.find(row => row.lessons?.some(lesson => String(lesson.id) === sourceLessonId.value))
    if (!chapter) return
    expanded.value[chapter.id] = true
    await nextTick()
    document.querySelector('.lesson-row.is-grading-source')?.scrollIntoView?.({ block: 'center' })
  })
})

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick)
  document.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <AppLayout content-mode="list">
    <div class="catalog-page ta-page" :class="{ 'is-gradebook': gradesActive }">
      <header v-if="!gradesActive" class="course-overview ta-page-head">
        <div class="overview-heading">
          <RouterLink class="course-back ta-link" :to="gradingReturn || `${rolePrefix}/courses`">
            <AppIcon name="back" :size="14" />{{ gradingReturn ? '返回实验批改' : '返回课程列表' }}
          </RouterLink>
          <h1 class="ta-page-title course-title">{{ pageTitle }}</h1>
          <p class="ta-page-sub course-meta">
            <template v-if="course">
              <template v-if="materialsActive || settingsVisible">
                <span class="meta-course-title">{{ course.title }}</span>
                <span class="ta-sep" aria-hidden="true">/</span>
              </template>
              <span>课程编号 {{ course.code || '未设置' }}</span>
              <span class="ta-sep" aria-hidden="true">/</span>
              <span>{{ chapters.length }} 章 · {{ lessons.length }} 课时</span>
              <span class="ta-sep" aria-hidden="true">/</span>
              <span class="course-status-text" :class="`is-${course.status || 'draft'}`">{{ courseStatusLabel }}</span>
              <template v-if="isAdmin">
                <span class="ta-sep" aria-hidden="true">/</span>
                <span>管理员视图</span>
              </template>
            </template>
            <template v-else>
              <span>课程编号 未设置</span>
            </template>
          </p>
        </div>
        <div class="overview-actions ta-page-actions">
          <button
            v-if="contentActive && canPublishCourse"
            class="ta-btn"
            type="button"
            :disabled="publishingCourse"
            @click="publishCourse"
          >
            <AppIcon name="send" :size="15" />{{ publishingCourse ? '发布中…' : '发布课程' }}
          </button>
          <button v-if="contentActive && canEditCourseContent" class="ta-btn ta-btn-primary" type="button" :disabled="loading || !course" @click="chapterDialog = true">
            <AppIcon name="plus" :size="15" />新增章节
          </button>
          <button
            v-if="settingsVisible"
            class="ta-btn ta-btn-primary"
            type="submit"
            form="course-settings-form"
            :disabled="savingSettings || coverBusy"
          >{{ savingSettings ? '保存中…' : '保存设置' }}</button>
        </div>
      </header>

      <div v-if="!gradesActive && course && !canEditCourseContent" class="ta-alert is-warning course-readonly-banner" role="status" data-testid="course-readonly-banner">
        <span>
          当前课程为只读查看（课程负责人：{{ courseOwnerText }}）。你可查看课程目录、预览课时，并在「课程资料」与「成绩管理」中管理本人授课班级；共享课程结构、课时与设置由课程负责人维护。
        </span>
      </div>

      <nav v-if="!gradesActive" class="course-sections tabs ta-tabs" aria-label="课程管理栏目">
        <RouterLink :to="courseTabLocation('')" :aria-current="contentActive ? 'page' : undefined" class="tab ta-tab" :class="{ active: contentActive, 'is-active': contentActive }">
          课程内容
        </RouterLink>
        <RouterLink :to="courseTabLocation('materials')" :aria-current="materialsActive ? 'page' : undefined" class="tab ta-tab" :class="{ active: materialsActive, 'is-active': materialsActive }">
          课程资料
        </RouterLink>
        <RouterLink :to="courseTabLocation('grades')" :aria-current="gradesActive ? 'page' : undefined" class="tab ta-tab" :class="{ active: gradesActive, 'is-active': gradesActive }">
          成绩管理
        </RouterLink>
        <button
          v-if="canEditCourseContent"
          type="button"
          class="tab ta-tab settings-tab"
          :class="{ active: settingsVisible, 'is-active': settingsVisible }"
          :aria-current="settingsVisible ? 'page' : undefined"
          @click="openCourseSettings"
        >课程设置</button>
      </nav>
      <div v-if="gradesActive" class="gradebook-parent-actions" :class="{ 'has-admin-tabs': isAdmin }">
        <nav v-if="isAdmin" class="course-sections tabs ta-tabs admin-gradebook-tabs" aria-label="课程管理栏目">
          <RouterLink :to="courseTabLocation('')" class="tab ta-tab">课程内容</RouterLink>
          <RouterLink :to="courseTabLocation('materials')" class="tab ta-tab">课程资料</RouterLink>
          <RouterLink :to="courseTabLocation('grades')" aria-current="page" class="tab ta-tab active is-active">成绩管理</RouterLink>
          <button v-if="canEditCourseContent" type="button" class="tab ta-tab settings-tab" @click="openCourseSettings">课程设置</button>
        </nav>
        <button v-if="canEditCourseContent" class="ta-btn" type="button" :disabled="loading || !course" @click="templateOpen = true">
          <AppIcon name="book" :size="15" />新开班默认模板
        </button>
      </div>

      <section v-if="settingsBlocked" class="empty-card ta-empty" role="status">
        <h2>当前课程设置为只读</h2>
        <p>课程设置仅由课程负责人（{{ courseOwnerText }}）或管理员维护，请返回课程内容或管理本人教学班资料与成绩。</p>
        <RouterLink class="ta-btn ta-btn-primary" :to="courseTabLocation('')">返回课程内容</RouterLink>
      </section>

      <!-- 课程设置（?tab=settings 或页签进入；原设置弹窗的全部字段与能力保留） -->
      <template v-else-if="settingsVisible">
        <form id="course-settings-form" class="side-panel course-settings-form" novalidate @submit.prevent="saveSettings">
          <div class="settings-layout">
            <section class="settings-main" aria-label="基本信息">
              <h2 class="settings-section-title">基本信息</h2>
              <div class="course-settings-content" :inert="savingSettings">
                <label class="settings-field">
                  <span class="settings-label">课程名称</span>
                  <input v-model="settings.title" class="ta-input" type="text" :disabled="savingSettings || coverBusy" />
                </label>
                <div class="settings-grid">
                  <label class="settings-field">
                    <span class="settings-label">课程编号</span>
                    <input v-model="settings.code" class="ta-input" type="text" maxlength="50" placeholder="例如：PY-AI-01" :disabled="savingSettings || coverBusy" />
                  </label>
                  <label class="settings-field">
                    <span class="settings-label">课程状态</span>
                    <DsSelect v-model="settings.status" :disabled="savingSettings || coverBusy">
                      <option value="draft">草稿</option>
                      <option value="published">已发布</option>
                      <option value="archived">已归档</option>
                    </DsSelect>
                  </label>
                </div>
                <label class="settings-field">
                  <span class="settings-label">课程简介</span>
                  <textarea v-model="settings.description" class="ta-textarea" rows="4" placeholder="课程简介"></textarea>
                </label>
                <div v-if="publishMissingFields.length" class="publish-requirements ta-alert is-warning" role="alert">
                  <strong>发布前还需完善</strong>
                  <span>{{ publishMissingFields.join('、') }}</span>
                </div>

                <div class="settings-subsection">
                  <h3 class="settings-subtitle">开课与封面</h3>
                  <div class="settings-grid">
                    <label class="settings-field">
                      <span class="settings-label">所属学期</span>
                      <DsSelect v-model="settings.academic_term_id">
                        <option :value="null">未设置学期</option>
                        <option v-for="term in academicTerms" :key="term.id" :value="term.id" :disabled="term.status === 'closed'">{{ term.name }}</option>
                      </DsSelect>
                    </label>
                    <label class="settings-field">
                      <span class="settings-label">开课时间</span>
                      <input v-model="settings.start_time" class="ta-input" type="datetime-local" />
                    </label>
                  </div>
                  <div class="settings-field-full">
                    <strong class="settings-label">课程教学班</strong>
                    <p class="settings-field-hint">课程内容不直接绑定学期教学班。课程负责人可在「教学班」中建立独立教学班并导入名单，教师据此开展任务与成绩管理。</p>
                  </div>
                  <CourseCoverUploader
                    v-if="course"
                    :course-id="courseId"
                    :course="course"
                    @updated="handleCoverUpdated"
                    @busy-change="coverBusy = $event"
                  />
                </div>
              </div>
            </section>

            <aside class="settings-side" aria-label="教学设置">
              <h2 class="settings-section-title">教学设置</h2>
              <div class="settings-side-item">
                <div class="settings-side-copy">
                  <strong>指定学生名单</strong>
                  <p>仅「指定学生可见」范围生效</p>
                </div>
                <button type="button" class="ta-link" @click="focusWhitelistManager">管理</button>
              </div>
              <div class="settings-side-item">
                <div class="settings-side-copy">
                  <strong>新班计分模板</strong>
                  <p>设置新教学班的初始比例</p>
                </div>
                <button type="button" class="ta-link" @click="templateOpen = true">配置</button>
              </div>
              <div class="settings-side-item settings-archive-item">
                <div class="settings-side-copy">
                  <strong>课程归档</strong>
                  <p>已发布的成绩快照继续保留。归档前需核对进行中任务与班级。</p>
                </div>
                <button type="button" class="ta-btn ta-btn-sm archive-impact-btn" :aria-expanded="archiveImpactOpen" @click="toggleArchiveImpact">查看归档影响</button>
                <div v-if="archiveImpactOpen" class="archive-impact" role="region" aria-label="归档影响">
                  <p>归档后课程转为「已归档」，不再出现在进行中的开放范围；已有成绩快照与历史仍按原权限保留。进行中的任务与教学班请先处理。</p>
                  <button type="button" class="ta-link" @click="chooseArchiveStatus">将状态设为已归档</button>
                </div>
              </div>
              <div v-if="pendingSettingsChanges.length" class="settings-change-summary" role="status" data-testid="settings-change-summary">
                <strong>待保存变更（{{ pendingSettingsChanges.length }} 项）</strong>
                <ul>
                  <li v-for="item in pendingSettingsChanges" :key="item.label">
                    <span>{{ item.label }}：</span>
                    <span>{{ item.before }} → <strong>{{ item.after }}</strong></span>
                  </li>
                </ul>
                <p v-if="switchingToEmptyWhitelist" class="settings-empty-wl-warn" role="alert">
                  当前指定学生名单为 0 人，保存为「指定学生可见」后学生将无法看到本课程。
                </p>
              </div>
              <div class="settings-actions">
                <button class="ta-btn ta-btn-ghost button-secondary" type="button" :disabled="savingSettings || coverBusy" @click="closeCourseSettings">取消</button>
                <button class="ta-btn ta-btn-primary button-primary" type="submit" :disabled="savingSettings || coverBusy">
                  {{ savingSettings ? '保存中…' : '保存设置' }}
                </button>
              </div>
            </aside>
          </div>

          <div class="settings-visibility-panel" :class="{ 'is-open': showWhitelistPanel }">
            <div class="settings-subsection-title">
              <h3 class="settings-subtitle">可见范围与默认评分</h3>
              <p class="ta-help">课程共享权限由课程负责人维护，指定学生名单仅对「指定学生可见」生效。</p>
            </div>
            <div class="settings-grid">
              <label class="settings-field">
                <span class="settings-label">课程可见范围</span>
                <DsSelect v-model="settings.visibility" data-testid="visibility-select">
                  <option value="private">仅自己可见</option>
                  <option value="class">教学班可见</option>
                  <option value="whitelist">指定学生可见</option>
                </DsSelect>
              </label>
              <label class="settings-field">
                <span class="settings-label">默认评分设置</span>
                <input v-model.number="settings.default_score" class="ta-input" type="number" placeholder="100" min="0" />
              </label>
            </div>
            <div v-if="settings.visibility === 'private'" class="settings-note">
              仅教师及存量已选学生访问，学生无法自行发现或选课。
            </div>
            <div v-else-if="settings.visibility === 'class'" class="settings-note">
              只有绑定教学班的学生可发现并选课，学生名单会随教学班自动同步。
            </div>
            <div v-else class="settings-note">
              只有指定学生可发现并选课；切换离开本范围不会删除已有名单。
            </div>
            <div v-if="showWhitelistPanel" ref="whitelistPanel" class="settings-whitelist">
              <div v-if="settings.visibility !== 'whitelist'" class="settings-whitelist-preview-note ta-alert" role="status">
                <span>当前可见范围仍为「{{ visibilityLabel(settings.visibility) }}」，查看或增删名单不会自动切换可见范围；如需按此名单开放课程，请在上方切换为「指定学生可见」后保存。</span>
                <button type="button" class="ta-link" @click="whitelistManagerOpen = false">收起名单</button>
              </div>
              <CourseWhitelistManager :course-id="courseId" @state-change="onWhitelistStateChange" />
            </div>
          </div>
        </form>
        <CourseGradebookTemplateModal v-if="templateOpen" :course="course" @close="templateOpen = false" @saved="templateOpen = false" />
      </template>

      <template v-else-if="gradesActive">
        <div v-if="loading" role="status" class="loading-card ta-empty">正在加载课程…</div>
        <template v-else-if="course">
          <!-- 成绩页自行同步 offering_id，切换班级时不能再靠 key 重建，否则会重复请求并丢失未保存的栏目编辑。 -->
          <CourseGrades :key="courseId" :course-id="courseId" />
          <CourseGradebookTemplateModal v-if="templateOpen" :course="course" @close="templateOpen = false" @saved="templateOpen = false" />
        </template>
        <div v-else role="alert" class="empty-card ta-empty">
          <h2>课程加载失败</h2>
          <p>请检查网络连接后重试。</p>
          <button class="ta-btn ta-btn-primary" type="button" @click="loadPage">重新加载</button>
        </div>
      </template>

      <template v-else-if="materialsActive">
        <div v-if="loading" role="status" class="loading-card ta-empty">正在加载课程…</div>
        <CourseMaterials
          v-else-if="course"
          :key="`${courseId}:${route.query.offering_id || ''}`"
          embedded
          :course-id="courseId"
          :offering-id="route.query.offering_id || ''"
        />
        <div v-else role="alert" class="empty-card ta-empty">
          <h2>课程加载失败</h2>
          <p>请检查网络连接后重试。</p>
          <button class="ta-btn ta-btn-primary" type="button" @click="loadPage">重新加载</button>
        </div>
      </template>

      <template v-else>
        <div v-if="loading" class="loading-card ta-empty" role="status">正在加载课程目录…</div>
        <section v-else-if="!course" class="empty-card ta-empty" role="alert">
          <h2>课程加载失败</h2>
          <p>请检查网络连接后重试。</p>
          <button class="ta-btn ta-btn-primary" type="button" @click="loadPage">重新加载</button>
        </section>
        <template v-else>
          <header class="content-section-head">
            <div>
              <h2 class="content-heading">课程目录</h2>
              <p class="catalog-summary">
                {{ chapters.length }} 章 · {{ lessons.length }} 课时 · {{ experimentCount }} 实验 · {{ publishedLessonCount }} / {{ lessons.length }} 已发布
                <template v-if="lessons.length"> · {{ canEditCourseContent ? '点击课时标题编辑' : '点击课时标题预览' }}</template>
              </p>
            </div>
            <div class="catalog-actions">
              <button v-if="chapters.length" class="ta-btn ta-btn-text ta-btn-sm catalog-toggle-all" type="button" @click="toggleAllChapters">
                {{ allChaptersExpanded ? '全部收起' : '全部展开' }}
              </button>
            </div>
          </header>
          <p v-if="unpublishing" role="status" class="catalog-status">正在逐一取消发布课时…</p>
          <p v-else-if="chapterResult" class="chapter-result ta-alert is-warning" role="alert">{{ chapterResult }}</p>
          <section v-if="chapters.length === 0" class="empty-card ta-empty course-empty-card">
            <h3>尚未创建课程章节</h3>
            <p>{{ canEditCourseContent ? '创建章节后，可以在章节中添加讲义、Notebook 和实验内容。' : '课程负责人尚未添加章节内容。' }}</p>
            <button v-if="canEditCourseContent" class="ta-btn ta-btn-primary" type="button" @click="chapterDialog = true">创建第一个章节</button>
          </section>
          <section v-else class="chapter-stack" aria-label="课程章节">
            <article v-for="(chapter, index) in chapters" :key="chapter.id" class="chapter-card">
              <header class="chapter-header" :class="{ 'is-expanded': expanded[chapter.id] }">
                <div class="chapter-heading">
                  <h3 class="chapter-name">
                    <button
                      class="chapter-toggle"
                      type="button"
                      :aria-expanded="!!expanded[chapter.id]"
                      :aria-controls="`chapter-lessons-${chapter.id}`"
                      @click="toggleChapter(chapter.id)"
                    >
                      <AppIcon :name="expanded[chapter.id] ? 'chevron-down' : 'chevron-right'" :size="17" />
                      <span v-if="!/^第\s*[0-9一二三四五六七八九十百零〇]+\s*章/.test(chapter.title)" class="chapter-label">第 {{ index + 1 }} 章</span>
                      <span class="chapter-title-text">{{ chapter.title }}</span>
                    </button>
                  </h3>
                </div>
                <div class="chapter-actions">
                  <span class="chapter-meta">{{ chapterSummary(chapter) }}</span>
                  <button v-if="canEditCourseContent" class="ta-btn ta-btn-text ta-btn-sm chapter-add-lesson" type="button" @click="openAddLesson(chapter.id)">
                    <AppIcon name="plus" :size="14" />添加课时
                  </button>
                  <TeacherActionMenu
                    v-if="canEditCourseContent"
                    :items="chapterMenuItems(chapter, index)"
                    label="章节更多操作"
                    :disabled="unpublishing"
                    @select="onChapterMenu(chapter, $event)"
                  />
                </div>
              </header>

              <div :id="`chapter-lessons-${chapter.id}`" v-show="expanded[chapter.id]" class="chapter-body">
                <template v-if="chapter.lessons?.length">
                  <div class="lesson-columns" aria-hidden="true">
                    <span>序号</span>
                    <span>课时名称</span>
                    <span>形式</span>
                    <span>可见性</span>
                    <span>操作</span>
                  </div>
                  <ol class="lesson-list">
                    <li
                      v-for="(lesson, lessonIndex) in chapter.lessons"
                      :key="lesson.id"
                      class="lesson-row"
                      :class="{ 'is-grading-source': String(lesson.id) === sourceLessonId }"
                      @click="openEditLesson(lesson)"
                    >
                      <span class="lesson-index">{{ index + 1 }}.{{ lessonIndex + 1 }}</span>
                      <button class="lesson-title" type="button" :aria-label="`${canEditCourseContent ? '编辑' : '预览'}课时：${lesson.title}`" :title="canEditCourseContent ? '点击编辑课时' : '点击预览课时'" @click.stop="openEditLesson(lesson)">
                        {{ lesson.title }}
                      </button>
                      <div class="lesson-meta">
                        <span class="type-cell">
                          <em class="lesson-type">{{ typeLabel(lesson.content_type) }}</em>
                          <span v-if="durationLabel(lesson)" class="duration">{{ durationLabel(lesson) }}</span>
                        </span>
                        <em class="publish-status" :class="statusClass(lesson)">
                          <i class="status-dot" aria-hidden="true"></i>{{ statusLabel(lesson) }}
                        </em>
                      </div>
                      <div class="lesson-actions" @click.stop>
                        <button class="ta-link row-action" type="button" @click="openPreview(lesson)">预览</button>
                        <button v-if="canEditCourseContent" class="ta-link row-edit" type="button" :aria-label="`编辑课时：${lesson.title}`" @click="openEditLesson(lesson)">编辑</button>
                        <TeacherActionMenu
                          v-if="canEditCourseContent"
                          :items="lessonMenuItems(lesson)"
                          label="更多操作"
                          :disabled="unpublishing"
                          @select="onLessonMenu(lesson, $event)"
                        />
                      </div>
                    </li>
                  </ol>
                </template>
                <div v-else class="chapter-empty">
                  <h4>本章节暂无课时</h4>
                  <p>{{ canEditCourseContent ? '添加讲义、Notebook 或实验，开始构建课程内容。' : '课程负责人尚未在本章节添加课时。' }}</p>
                  <button v-if="canEditCourseContent" class="ta-btn ta-btn-sm" type="button" @click="openAddLesson(chapter.id)">添加课时</button>
                </div>
              </div>
            </article>
          </section>
        </template>
      </template>
    </div>

    <!-- 添加课时两步弹窗 -->
    <div v-if="createWizard" class="modal-backdrop create-backdrop" @click.self="createWizard = null">
      <div class="create-panel" v-dialog-focus role="dialog" aria-modal="true" aria-label="添加课时">
        <header class="create-heading">
          <div>
            <strong>添加课时</strong>
            <p class="create-subtitle">{{ createWizard.step === 1 ? '选择课时形式，再填写名称与简介。' : `新建${typeLabel(createWizard.type)}课时` }}</p>
          </div>
          <button class="icon-button create-close" type="button" aria-label="关闭" @click="createWizard = null">
            <AppIcon name="close" :size="16" />
          </button>
        </header>

        <!-- 第一步：选择类型 -->
        <div v-if="createWizard.step === 1" class="create-types">
          <button
            v-for="item in CONTENT_TYPES"
            :key="item.type"
            class="create-type-card"
            type="button"
            @click="chooseType(item.type)"
          >
            <span class="create-type-icon"><AppIcon :name="TYPE_ICONS[item.type]" :size="20" /></span>
            <span class="create-type-copy">
              <strong>{{ item.label }}</strong>
              <span>{{ item.desc }}</span>
            </span>
            <AppIcon name="chevron-right" :size="16" />
          </button>
        </div>

        <!-- 第二步：课时名称 + 简介 -->
        <form v-else class="create-form" @submit.prevent="createLesson">
          <label class="create-field">
            <span class="settings-label">课时名称</span>
            <input ref="titleInput" v-model="createWizard.title" class="ta-input" type="text" placeholder="例如：变量与数据类型" />
          </label>
          <label class="create-field">
            <span class="settings-label">课时简介（可选）</span>
            <textarea v-model="createWizard.description" class="ta-textarea" rows="4" placeholder="课程简介（可选）"></textarea>
          </label>
          <p v-if="createWizard.type === 'video'" class="create-hint create-hint-video">
            视频可在创建后进入编辑页上传。
          </p>
          <!-- Notebook 环境选择（Phase 4：教师选择） -->
          <template v-if="createWizard.type === 'notebook'">
            <EnvironmentProfilePicker
              v-model="notebookEnvId"
              show-memory
              label="运行环境"
              @loaded="onNotebookEnvLoaded"
            />
            <p v-if="!notebookEnvOptions.length" class="create-hint env-warn">暂无可用环境，请联系管理员</p>
            <label class="create-field">
              <span class="settings-label">导入规则</span>
              <DsSelect v-model="notebookPolicy" class="import-policy-select">
                <option value="unrestricted">不限制</option>
                <option value="restricted">限定白名单</option>
              </DsSelect>
            </label>
            <div v-if="notebookPolicy === 'restricted'" class="import-candidates">
              <label v-for="name in notebookImportCandidates" :key="name" class="import-chip">
                <input type="checkbox" :checked="notebookAllowedImports.includes(name)" @change="toggleNotebookImport(name)" />
                {{ name }}
              </label>
              <p v-if="!notebookImportCandidates.length" class="create-hint">当前环境未提供教学库，可留空白名单</p>
            </div>
            <p v-if="notebookMismatch" class="create-hint env-warn">{{ notebookMismatch }}</p>
          </template>
          <div class="create-actions">
            <button class="ta-btn ta-btn-ghost button-secondary" type="button" @click="backToTypePicker">上一步</button>
            <button
              class="ta-btn ta-btn-primary button-primary"
              type="submit"
              :disabled="!createWizard.title.trim() || creatingLesson || (createWizard.type === 'notebook' && !notebookEnvId)"
            >
              {{ creatingLesson ? '创建中…' : '创建并编辑' }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <!-- 添加章节弹窗 -->
    <div v-if="chapterDialog" class="modal-backdrop create-backdrop" @click.self="!creatingChapter && (chapterDialog = false)">
      <form class="create-panel" v-dialog-focus role="dialog" aria-modal="true" aria-label="添加章节" @submit.prevent="createChapter">
        <header class="create-heading">
          <div>
            <strong>添加章节</strong>
            <p class="create-subtitle">章节用于组织讲义、视频与实验课时。</p>
          </div>
          <button class="icon-button create-close" type="button" aria-label="关闭" :disabled="creatingChapter" @click="chapterDialog = false">
            <AppIcon name="close" :size="16" />
          </button>
        </header>
        <div class="create-form">
          <label class="create-field">
            <span class="settings-label">章节名称</span>
            <input ref="chapterTitleInput" v-model="chapterTitle" class="ta-input" type="text" placeholder="例如：Python 基础" :disabled="creatingChapter" />
          </label>
          <div class="create-actions">
            <button class="ta-btn ta-btn-ghost button-secondary" type="button" :disabled="creatingChapter" @click="chapterDialog = false">取消</button>
            <button class="ta-btn ta-btn-primary button-primary" type="submit" :disabled="!chapterTitle.trim() || creatingChapter">{{ creatingChapter ? '创建中…' : '创建章节' }}</button>
          </div>
        </div>
      </form>
    </div>

    <!-- 学生视角预览 -->
    <div v-if="previewLesson" class="modal-backdrop preview-backdrop" @click.self="previewLesson = null">
      <div class="preview-panel" v-dialog-focus role="dialog" aria-modal="true" aria-label="课时预览">
        <header class="preview-header">
          <div>
            <p class="panel-eyebrow">学生视角预览</p>
            <h2>{{ previewLesson.title }}</h2>
            <p class="preview-meta">
              <em class="lesson-type">{{ typeLabel(previewLesson.content_type) }}</em>
              <span v-if="durationLabel(previewLesson)">· {{ durationLabel(previewLesson) }}</span>
              <em class="publish-status" :class="statusClass(previewLesson)">
                <i class="status-dot"></i>{{ statusLabel(previewLesson) }}
              </em>
            </p>
          </div>
          <button class="icon-button" type="button" aria-label="关闭" @click="previewLesson = null">
            <AppIcon name="close" :size="18" />
          </button>
        </header>
        <div v-if="previewLesson.content_type === 'video'" class="preview-body">
          <!-- 本地视频：内嵌播放器 -->
          <template v-if="previewLesson.video_source === 'upload' || previewLesson.video_filename">
            <p v-if="previewVideoLoading" class="preview-video-state">视频加载中…</p>
            <p v-else-if="previewVideoError" class="preview-video-state preview-video-error">
              {{ previewVideoError }}
              <button class="ta-btn ta-btn-sm retry-btn" type="button" @click="fetchPreviewVideoUrl(previewLesson.id)">重试</button>
            </p>
            <video
              v-else-if="previewVideoUrl"
              controls
              playsinline
              preload="metadata"
              class="preview-video"
              :src="previewVideoUrl"
            ></video>
            <p v-else class="preview-video-state">该课时尚未上传视频。</p>
          </template>
          <!-- 外链视频：打开视频 -->
          <p v-else-if="previewLesson.video_url">
            视频地址：
            <a :href="previewLesson.video_url" target="_blank" rel="noopener noreferrer">{{ previewLesson.video_url }}</a>
          </p>
          <p v-else>该课时尚未设置视频地址。</p>
        </div>
        <SafeHtml v-else class="preview-body lesson-content" :html="previewHtml" />
        <footer v-if="canEditCourseContent && previewLesson.content_type === 'notebook' && previewLesson.template_id" class="preview-footer">
          <button class="ta-btn ta-btn-primary" type="button" @click="openStudioForPreview(previewLesson)">
            在 Studio 中打开
          </button>
        </footer>
      </div>
    </div>

    <!-- 空名单保存为「指定学生可见」二次确认弹窗 -->
    <div v-if="settingsConfirmPayload" class="modal-backdrop confirm-backdrop" @click.self="!savingSettings && (settingsConfirmPayload = null)">
      <div class="confirm-panel" v-dialog-focus role="dialog" aria-modal="true" aria-labelledby="empty-wl-confirm-title">
        <h2 id="empty-wl-confirm-title">指定学生名单当前为空</h2>
        <p>
          当前指定学生名单为 <strong>0 人</strong>。将课程可见范围保存为「指定学生可见」后，学生将无法发现或访问本课程。
        </p>
        <ul v-if="pendingSettingsChanges.length" class="confirm-change-list">
          <li v-for="item in pendingSettingsChanges" :key="item.label">
            {{ item.label }}：{{ item.before }} → <strong>{{ item.after }}</strong>
          </li>
        </ul>
        <div class="confirm-actions">
          <button class="ta-btn ta-btn-ghost button-secondary" type="button" :disabled="savingSettings" @click="settingsConfirmPayload = null">返回调整</button>
          <button class="ta-btn ta-btn-primary button-primary" type="button" :disabled="savingSettings" @click="confirmEmptyWhitelistSave">
            {{ savingSettings ? '保存中…' : '仍要保存' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 删除确认弹窗 -->
    <div v-if="deleteTarget" class="modal-backdrop confirm-backdrop" @click.self="!deleting && (deleteTarget = null)">
      <div class="confirm-panel" v-dialog-focus role="dialog" aria-modal="true" aria-labelledby="delete-confirm-title">
        <h2 id="delete-confirm-title">确认删除{{ deleteTarget.kind === 'chapter' ? '章节' : '课时' }}？</h2>
        <p>
          {{ deleteTarget.kind === 'chapter' ? '章节' : '课时' }}“{{ deleteTarget.title }}”删除后将无法恢复。
          <template v-if="deleteTarget.kind === 'chapter' && deleteTarget.lessonCount > 0">
            章节内 {{ deleteTarget.lessonCount }} 个课时将一并删除。
          </template>
          如果已有学生学习记录，不建议直接删除。
        </p>
        <p v-if="deleteTarget.error" class="confirm-error" role="alert">{{ deleteTarget.error }}</p>
        <div class="confirm-actions">
          <button class="ta-btn ta-btn-ghost button-secondary" type="button" :disabled="deleting" @click="deleteTarget = null">取消</button>
          <button class="ta-btn ta-btn-danger button-danger" type="button" :disabled="deleting || deleteTarget.blocked" @click="confirmDelete">
            {{ deleting ? '删除中…' : '确认删除' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 编辑章节抽屉 -->
    <div v-if="editingChapter" class="modal-backdrop" @click.self="editingChapter = null">
      <form class="side-panel edit-chapter-panel" v-dialog-focus role="dialog" aria-modal="true" aria-label="编辑章节" @submit.prevent="saveEditChapter">
        <div class="panel-header">
          <div>
            <p class="panel-eyebrow">编辑章节</p>
            <h2>{{ editingChapter.title }}</h2>
          </div>
          <button class="icon-button" type="button" aria-label="关闭" @click="editingChapter = null">
            <AppIcon name="close" :size="18" />
          </button>
        </div>
        <label class="edit-chapter-field">
          <span class="settings-label">章节名称</span>
          <input v-model="chapterEditTitle" class="ta-input" type="text" />
        </label>
        <div class="form-actions">
          <button class="ta-btn ta-btn-ghost button-secondary" type="button" @click="editingChapter = null">取消</button>
          <button class="ta-btn ta-btn-primary button-primary" type="submit" :disabled="savingChapterEdit">
            {{ savingChapterEdit ? '保存中…' : '保存章节' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 移动到其他章节弹窗 -->
    <div v-if="movingLesson" class="modal-backdrop confirm-backdrop" @click.self="movingLesson = null">
      <form class="confirm-panel" v-dialog-focus role="dialog" aria-modal="true" aria-label="移动到其他章节" @submit.prevent="confirmMoveLesson">
        <h2>移动课时</h2>
        <p>课时“{{ movingLesson.title }}”将移动到：</p>
        <label class="move-select">
          <DsSelect v-model="moveTargetChapterId">
            <option v-for="chapter in chapters" :key="chapter.id" :value="chapter.id">
              {{ chapter.title }}
            </option>
          </DsSelect>
        </label>
        <div class="confirm-actions">
          <button class="ta-btn ta-btn-ghost button-secondary" type="button" @click="movingLesson = null">取消</button>
          <button class="ta-btn ta-btn-primary button-primary" type="submit" :disabled="savingMove || !moveTargetChapterId">
            {{ savingMove ? '移动中…' : '确认移动' }}
          </button>
        </div>
      </form>
    </div>
  </AppLayout>
</template>

<style scoped>
.lesson-row.is-grading-source { background: #edf7f1; box-shadow: inset 3px 0 #136548; }
/* DAI 教师端 A01：课程章节课时与课程设置。白底细线、衬线标题、主绿按钮、无卡片墙。 */
.catalog-page { min-width: 0; color: #222a29; }
.course-overview { align-items: flex-start; gap: 24px; margin-bottom: 0; }
.gradebook-parent-actions { display: flex; justify-content: flex-end; margin-bottom: 10px; }
.gradebook-parent-actions.has-admin-tabs { align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
.admin-gradebook-tabs { flex: 1; min-width: 0; }
.overview-heading { min-width: 0; flex: 1; }
.course-back { display: inline-flex; align-items: center; gap: 5px; margin-bottom: 6px; padding: 2px 0; border: 0; background: transparent; color: #136548; font-size: 13px; text-decoration: none; }
.course-back:hover { text-decoration: underline; }
.course-title { margin: 0; font: 600 32px/1.22 Georgia, "Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif; letter-spacing: -0.015em; color: #202827; overflow-wrap: anywhere; }
.course-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 10px 0 0; color: #66706c; font-size: 14px; }
.course-meta .ta-sep { color: #a2aaa6; }
.meta-course-title { color: #37433f; font-weight: 500; }
.course-status-text.is-published { color: #136548; }
.course-status-text.is-draft { color: #9a5a16; }
.course-status-text.is-archived { color: #66706c; }
.overview-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; align-items: center; gap: 10px; flex: none; }
.overview-actions .ta-btn { display: inline-flex; align-items: center; gap: 6px; min-height: 37px; padding: 0 16px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 14px; font-weight: 500; cursor: pointer; white-space: nowrap; }
.overview-actions .ta-btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.overview-actions .ta-btn-primary { border-color: #136548; background: #136548; color: #fff; }
.overview-actions .ta-btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.overview-actions .ta-btn:disabled { opacity: .48; cursor: not-allowed; }

/* Tabs */
.course-sections { display: flex; align-items: center; gap: 30px; margin-top: 22px; border-bottom: 1px solid #cfd5cf; overflow-x: auto; }
.course-sections .tab { position: relative; display: inline-flex; align-items: center; min-height: 44px; padding: 0 1px; border: 0; background: transparent; color: #34413e; font-size: 15px; text-decoration: none; white-space: nowrap; cursor: pointer; }
.course-sections .tab:hover { color: #136548; }
.course-sections .tab.active { color: #136548; font-weight: 600; }
.course-sections .tab.active::after { content: ""; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: #136548; }

.loading-card { margin-top: 24px; border: 0; }
.empty-card.ta-empty { margin-top: 20px; border: 0; min-height: 240px; }
.empty-card.ta-empty h2, .empty-card.ta-empty h3 { margin: 0; color: #202827; font: 600 20px/1.4 Georgia, "Noto Serif SC", "SimSun", serif; }
.empty-card.ta-empty p { margin: 0; max-width: 440px; color: #66706c; font-size: 13px; }

/* Settings (B06) */
.course-settings-form { display: block; width: auto; max-width: none; margin-top: 24px; padding: 0; border: 0; border-radius: 0; background: transparent; box-shadow: none; color: #222a29; }
.settings-layout { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 44px; align-items: start; }
.settings-main { min-width: 0; }
.settings-section-title { margin: 0 0 18px; color: #202827; font: 600 19px/1.4 Georgia, "Noto Serif SC", "SimSun", serif; }
.course-settings-content { display: flex; flex-direction: column; gap: 18px; }
.settings-field { display: flex; flex-direction: column; gap: 7px; min-width: 0; color: #222a29; font-size: 14px; }
.settings-label { display: block; color: #222a29; font-size: 13px; font-weight: 500; line-height: 1.5; }
.settings-field .ta-input, .settings-field .ta-textarea { width: 100%; min-width: 0; min-height: 42px; padding: 8px 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 14px; }
.settings-field .ta-textarea { min-height: 104px; resize: vertical; line-height: 1.65; }
.settings-field .ta-input:focus, .settings-field .ta-textarea:focus { border-color: #136548; outline: none; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.settings-field :deep(.ds-select) { width: 100%; }
.settings-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
.settings-subsection { display: flex; flex-direction: column; gap: 16px; padding-top: 20px; border-top: 1px solid #e1e4df; }
.settings-subtitle { margin: 0; color: #202827; font: 600 17px/1.4 Georgia, "Noto Serif SC", "SimSun", serif; }
.settings-field-full { display: flex; flex-direction: column; gap: 4px; }
.settings-field-hint { margin: 0; color: #66706c; font-size: 13px; line-height: 1.65; }
.publish-requirements { display: flex; flex-direction: column; gap: 4px; margin: 0; padding: 12px 14px; border-left: 3px solid #b67b25; background: #fff6df; color: #694817; font-size: 13px; }
.publish-requirements strong { font-weight: 600; }
.settings-side { min-width: 0; padding-left: 34px; border-left: 1px solid #e1e4df; }
.settings-side-item { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 10px 14px; padding: 16px 0; border-bottom: 1px solid #e1e4df; }
.settings-side-copy { min-width: 0; flex: 1 1 160px; }
.settings-side-copy strong { display: block; color: #202827; font-size: 15px; font-weight: 500; line-height: 1.45; }
.settings-side-copy p { margin: 4px 0 0; color: #66706c; font-size: 13px; line-height: 1.6; }
.settings-side .ta-link { padding: 2px 0; border: 0; background: transparent; color: #136548; font-size: 14px; font-weight: 500; cursor: pointer; white-space: nowrap; }
.settings-side .ta-link:hover { text-decoration: underline; }
.settings-archive-item .ta-btn-sm { min-height: 34px; padding: 0 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 13px; cursor: pointer; }
.settings-archive-item .ta-btn-sm:hover { border-color: #8f9e96; background: #f8f9f6; }
.archive-impact { width: 100%; margin-top: 2px; padding: 10px 12px; border-left: 2px solid #b67b25; background: #fafaf8; color: #5c5a4f; font-size: 13px; line-height: 1.65; }
.archive-impact p { margin: 0 0 8px; color: #665b45; font-size: 13px; line-height: 1.65; }
.archive-impact .ta-link { border: 0; background: transparent; color: #136548; font-size: 13px; font-weight: 500; cursor: pointer; padding: 0; }
.archive-impact .ta-link:hover { text-decoration: underline; }
.settings-actions { display: flex; justify-content: flex-end; align-items: center; gap: 10px; margin-top: 22px; }
.settings-visibility-panel { display: flex; flex-direction: column; gap: 14px; margin-top: 28px; padding-top: 22px; border-top: 1px solid #e1e4df; }
.settings-subsection-title { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 6px 16px; }
.settings-subsection-title .ta-help { margin: 0; color: #66706c; font-size: 13px; }
.settings-note { padding: 10px 12px; border-left: 2px solid #cfd5cf; background: #f7f7f3; color: #5f6b66; font-size: 13px; line-height: 1.65; }
.settings-whitelist { padding: 14px; border: 1px solid #e1e4df; border-radius: 4px; background: #fff; }

/* Content tab */
.content-section-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin: 22px 0 10px; }
.content-heading { margin: 0; color: #202827; font: 600 20px/1.4 Georgia, "Noto Serif SC", "SimSun", serif; }
.catalog-summary { margin: 6px 0 0; color: #66706c; font-size: 13px; line-height: 1.6; }
.catalog-actions { display: flex; align-items: center; gap: 8px; flex: none; }
.catalog-toggle-all { border: 0; background: transparent; color: #136548; font-size: 13px; font-weight: 500; padding: 6px 4px; min-height: 34px; cursor: pointer; }
.catalog-toggle-all:hover { text-decoration: underline; }
.catalog-status { margin: 10px 0 0; color: #66706c; font-size: 13px; }
.chapter-result { margin: 10px 0 0; padding: 10px 12px; border-left: 3px solid #b67b25; background: #fff6df; color: #694817; font-size: 13px; line-height: 1.65; }
.course-empty-card { border: 1px solid #e1e4df; }

.chapter-stack { margin-top: 4px; border-top: 1px solid #cfd5cf; }
.chapter-card { margin: 0; padding: 0; border: 0; border-bottom: 1px solid #e1e4df; border-radius: 0; background: #fff; box-shadow: none; }
.chapter-header { display: flex; align-items: center; justify-content: space-between; gap: 16px; min-height: 58px; padding: 8px 0; }
.chapter-heading { flex: 1; min-width: 0; }
.chapter-name { margin: 0; font-size: inherit; font-weight: inherit; }
.chapter-toggle { display: inline-flex; align-items: center; gap: 8px; width: 100%; min-width: 0; padding: 6px 0; border: 0; background: transparent; color: #202827; font-family: inherit; font-size: 16px; font-weight: 600; line-height: 1.45; text-align: left; cursor: pointer; }
.chapter-toggle:hover { color: #136548; }
.chapter-toggle > :first-child { flex: none; color: #2f3b37; }
.chapter-label { flex: none; }
.chapter-title-text { min-width: 0; overflow-wrap: anywhere; }
.chapter-actions { display: flex; align-items: center; gap: 8px; flex: none; }
.chapter-meta { margin-right: 6px; color: #66706c; font-size: 13px; white-space: nowrap; }
.chapter-add-lesson { display: inline-flex; align-items: center; gap: 5px; min-height: 36px; padding: 0 8px; border: 0; background: transparent; color: #136548; font-size: 14px; font-weight: 500; cursor: pointer; white-space: nowrap; }
.chapter-add-lesson:hover { text-decoration: underline; }
.chapter-actions :deep(.ta-icon-button) { width: 34px; height: 34px; }
.chapter-actions :deep(.ta-icon-button:hover) { background: #f0f2ed; color: #136548; }
.chapter-body { container: lesson-catalog / inline-size; padding: 0 0 12px; overflow-x: auto; }

.lesson-columns { display: grid; grid-template-columns: 72px minmax(0, 1fr) 130px 110px 180px; align-items: center; gap: 8px; min-width: 720px; height: 42px; padding: 0 14px; border-top: 1px solid #e1e4df; border-bottom: 1px solid #cfd5cf; background: #f6f6f2; color: #37433f; font-size: 13px; font-weight: 500; }
.lesson-columns span:last-child { text-align: right; }
.lesson-list { list-style: none; margin: 0; padding: 0; }
.lesson-row { display: grid; grid-template-columns: 72px minmax(0, 1fr) 130px 110px 180px; align-items: center; gap: 8px; min-width: 720px; min-height: 54px; padding: 6px 14px; border-bottom: 1px solid #e1e4df; cursor: pointer; }
.lesson-row:last-child { border-bottom: 0; }
.lesson-row:hover { background: #fafaf7; }
.lesson-index { color: #37433f; font-size: 13px; font-variant-numeric: tabular-nums; }
.lesson-title { min-width: 0; padding: 4px 0; border: 0; background: transparent; color: #202827; font-family: inherit; font-size: 15px; font-weight: 500; line-height: 1.5; text-align: left; cursor: pointer; overflow-wrap: anywhere; }
.lesson-title:hover { color: #136548; }
.lesson-meta { display: contents; }
.type-cell { grid-column: 3; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; min-width: 0; }
.lesson-type { color: #37433f; font-size: 14px; font-style: normal; }
.duration { color: #66706c; font-size: 12px; white-space: nowrap; }
.publish-status { grid-column: 4; display: inline-flex; align-items: center; gap: 6px; color: #136548; font-size: 14px; font-style: normal; white-space: nowrap; }
.publish-status.draft { color: #9a5a16; }
.publish-status.pending { color: #8a6a28; }
.status-dot { display: inline-block; width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
.lesson-actions { grid-column: 5; display: flex; align-items: center; justify-content: flex-end; gap: 12px; }
.lesson-actions .ta-link { padding: 4px 0; border: 0; background: transparent; color: #136548; font-size: 14px; font-weight: 500; cursor: pointer; white-space: nowrap; }
.lesson-actions .ta-link:hover { text-decoration: underline; }
.lesson-actions :deep(.ta-icon-button) { width: 32px; height: 32px; }
.lesson-actions :deep(.ta-icon-button:hover) { background: #f0f2ed; color: #136548; }
.chapter-empty { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 22px 16px 10px; color: #66706c; text-align: center; }
.chapter-empty h4 { margin: 0; color: #202827; font-size: 14px; font-weight: 500; }
.chapter-empty p { margin: 0; font-size: 13px; }
.chapter-empty .ta-btn { margin-top: 6px; min-height: 34px; padding: 0 14px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-size: 13px; cursor: pointer; }
.chapter-empty .ta-btn:hover { border-color: #8f9e96; background: #f8f9f6; }

/* Overlay panels inside this view (A01 look; mounted within AppLayout content). */
.modal-backdrop { position: fixed; inset: 0; z-index: 1000; display: flex; align-items: center; justify-content: center; padding: 16px; background: rgb(23 34 30 / 40%); }
.create-backdrop { align-items: center; }
.create-panel { width: min(620px, calc(100vw - 32px)); max-height: 90dvh; overflow: auto; padding: 0; border: 1px solid #e1e4df; border-radius: 9px; background: #fff; color: #222a29; box-shadow: 0 26px 80px rgb(16 33 26 / 24%); font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.create-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 22px 28px 16px; border-bottom: 1px solid #eef0ec; }
.create-heading strong { display: block; color: #202827; font: 600 23px/1.3 Georgia, "Noto Serif SC", "SimSun", serif; }
.create-subtitle { margin: 5px 0 0; color: #66706c; font-size: 13px; }
.create-close, .icon-button { display: inline-grid; place-items: center; width: 36px; height: 36px; flex: none; padding: 0; border: 0; border-radius: 4px; background: transparent; color: #2a3633; cursor: pointer; }
.create-close:hover, .icon-button:hover { background: #f4f5f1; }
.create-types { display: flex; flex-direction: column; gap: 8px; padding: 20px 28px 24px; }
.create-type-card { display: flex; align-items: center; gap: 14px; width: 100%; padding: 13px 14px; border: 1px solid #e1e4df; border-radius: 4px; background: #fff; color: #222a29; font-family: inherit; text-align: left; cursor: pointer; }
.create-type-card:hover { border-color: #136548; background: #f8faf7; }
.create-type-icon { display: grid; place-items: center; width: 38px; height: 38px; flex: none; border: 1px solid #e1e4df; border-radius: 4px; color: #136548; }
.create-type-copy { flex: 1; min-width: 0; }
.create-type-copy strong { display: block; color: #202827; font-size: 15px; font-weight: 500; }
.create-type-copy span { display: block; margin-top: 2px; color: #66706c; font-size: 13px; }
.create-form { display: flex; flex-direction: column; gap: 16px; padding: 20px 28px 24px; }
.create-field { display: flex; flex-direction: column; gap: 7px; min-width: 0; color: #222a29; font-size: 14px; }
.create-field .ta-input, .create-form :deep(.ta-select) { width: 100%; min-height: 42px; padding: 8px 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 14px; }
.create-field .ta-textarea { width: 100%; min-height: 96px; padding: 8px 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 14px; line-height: 1.65; resize: vertical; }
.create-field .ta-input:focus, .create-field .ta-textarea:focus { border-color: #136548; outline: none; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.create-hint { margin: 0; color: #66706c; font-size: 13px; line-height: 1.6; }
.create-hint.env-warn { color: #9a5a16; }
.create-form :deep(.import-policy-select) { width: 100%; }
.import-candidates { display: flex; flex-wrap: wrap; gap: 8px; }
.import-chip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fafaf8; font-size: 13px; }
.create-actions { display: flex; justify-content: flex-end; align-items: center; gap: 10px; margin-top: 6px; }

.confirm-panel { width: min(540px, calc(100vw - 32px)); max-height: 90dvh; overflow: auto; padding: 26px 28px 22px; border: 1px solid #e1e4df; border-radius: 9px; background: #fff; color: #222a29; box-shadow: 0 26px 80px rgb(16 33 26 / 24%); font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.confirm-panel h2 { margin: 0 0 12px; color: #202827; font: 600 22px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.confirm-panel p { margin: 0 0 12px; color: #37433f; font-size: 14px; line-height: 1.75; }
.confirm-panel .confirm-error { color: #a23e33; }
.confirm-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 20px; }
.move-select { display: block; margin: 4px 0 0; }
.move-select :deep(.ds-select) { width: 100%; }

.side-panel[role="dialog"] { display: flex; flex-direction: column; gap: 16px; width: min(440px, 100vw); height: 100dvh; max-height: none; margin-left: auto; padding: 24px 26px; overflow: auto; border: 0; border-radius: 0; background: #fff; color: #222a29; box-shadow: -18px 0 52px rgb(20 36 29 / 18%); font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.panel-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.panel-eyebrow { margin: 0 0 4px; color: #66706c; font-size: 12px; letter-spacing: .04em; }
.panel-header h2 { margin: 0; color: #202827; font: 600 23px/1.3 Georgia, "Noto Serif SC", "SimSun", serif; }
.edit-chapter-panel { align-self: stretch; }
.edit-chapter-field { display: flex; flex-direction: column; gap: 7px; }
.edit-chapter-field .ta-input { width: 100%; min-height: 42px; padding: 8px 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font: inherit; font-size: 14px; }
.form-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 8px; }

.preview-panel { display: flex; flex-direction: column; width: min(900px, calc(100vw - 32px)); max-height: 88dvh; overflow: hidden; border: 1px solid #e1e4df; border-radius: 9px; background: #fff; color: #222a29; box-shadow: 0 26px 80px rgb(16 33 26 / 24%); font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.preview-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; padding: 18px 24px 16px; border-bottom: 1px solid #eef0ec; }
.preview-header h2 { margin: 2px 0 0; color: #202827; font: 600 22px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; overflow-wrap: anywhere; }
.preview-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin: 8px 0 0; color: #66706c; font-size: 13px; }
.preview-meta .publish-status { display: inline-flex; }
.preview-body { padding: 20px 24px 24px; overflow: auto; color: #37433f; font-size: 14px; line-height: 1.75; }
.preview-body.lesson-content { color: #222a29; }
.preview-video { display: block; width: 100%; max-height: 60dvh; margin-bottom: 12px; background: #000; }
.preview-video-state { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; margin: 0 0 12px; padding: 14px 16px; border-left: 2px solid #cfd5cf; background: #f7f7f3; color: #66706c; font-size: 13px; }
.preview-video-error { border-left-color: #a23e33; background: #faeae6; color: #8d352b; }
.preview-footer { display: flex; justify-content: flex-end; gap: 10px; padding: 14px 24px; border-top: 1px solid #eef0ec; }
.lesson-content :deep(h1), .lesson-content :deep(h2), .lesson-content :deep(h3) { color: #202827; font-family: Georgia, "Noto Serif SC", "SimSun", serif; }
.lesson-content :deep(p) { margin: 0 0 12px; }
.lesson-content :deep(pre) { overflow-x: auto; padding: 12px 14px; border-radius: 4px; background: #f7f7f3; }
.lesson-content :deep(code) { background: #f7f7f3; color: #222a29; }
.lesson-content :deep(a) { color: #136548; }
.lesson-content :deep(blockquote) { margin: 0 0 12px; padding-left: 12px; border-left: 3px solid #e1e4df; color: #66706c; }

.settings-change-summary { padding: 12px 14px; border: 1px solid #d7e2da; border-radius: 6px; background: #f5f9f6; font-size: 13px; color: #222a29; }
.settings-change-summary strong { display: block; margin-bottom: 6px; font-weight: 600; }
.settings-change-summary ul { margin: 0; padding-left: 18px; display: grid; gap: 4px; color: #47534e; }
.settings-empty-wl-warn { margin: 8px 0 0; color: #9a3412; font-weight: 500; }
.settings-whitelist-preview-note { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 12px; }
.confirm-change-list { margin: 10px 0 0; padding-left: 18px; font-size: 13px; color: #47534e; display: grid; gap: 4px; }

/* A01 buttons inside local panels (also keeps admin reuse pages consistent). */
.create-panel .ta-btn, .confirm-panel .ta-btn, .side-panel .ta-btn, .preview-panel .ta-btn { display: inline-flex; align-items: center; justify-content: center; gap: 7px; min-height: 37px; padding: 0 16px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-family: inherit; font-size: 14px; font-weight: 500; line-height: 1.2; white-space: nowrap; cursor: pointer; }
.create-panel .ta-btn:hover:not(:disabled), .confirm-panel .ta-btn:hover:not(:disabled), .side-panel .ta-btn:hover:not(:disabled), .preview-panel .ta-btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.create-panel .ta-btn-primary, .confirm-panel .ta-btn-primary, .side-panel .ta-btn-primary, .preview-panel .ta-btn-primary { border-color: #136548; background: #136548; color: #fff; }
.create-panel .ta-btn-primary:hover:not(:disabled), .confirm-panel .ta-btn-primary:hover:not(:disabled), .side-panel .ta-btn-primary:hover:not(:disabled), .preview-panel .ta-btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.create-panel .ta-btn-danger, .confirm-panel .ta-btn-danger, .side-panel .ta-btn-danger, .preview-panel .ta-btn-danger { border-color: #a23e33; background: #a23e33; color: #fff; }
.create-panel .ta-btn-danger:hover:not(:disabled), .confirm-panel .ta-btn-danger:hover:not(:disabled) { border-color: #8d352b; background: #8d352b; }
.create-panel .ta-btn:disabled, .confirm-panel .ta-btn:disabled, .side-panel .ta-btn:disabled, .preview-panel .ta-btn:disabled { opacity: .48; cursor: not-allowed; }

@media (max-width: 1120px) {
  .settings-layout { grid-template-columns: minmax(0, 1fr); gap: 28px; }
  .settings-side { padding-left: 0; padding-top: 22px; border-left: 0; border-top: 1px solid #e1e4df; }
}
@media (max-width: 900px) {
  .course-overview { flex-direction: column; gap: 14px; }
  .overview-actions { justify-content: flex-start; width: 100%; }
  .course-title { font-size: 27px; }
}
@media (max-width: 720px) {
  .course-sections { gap: 22px; }
  .settings-grid { grid-template-columns: minmax(0, 1fr); }
  .overview-actions .ta-btn { min-height: 44px; }
  .course-sections .tab { min-height: 44px; }
  .chapter-header { flex-wrap: wrap; gap: 4px 12px; }
  .chapter-actions { width: 100%; justify-content: flex-start; flex-wrap: wrap; }
  .chapter-meta { margin-right: auto; }
  .create-panel, .confirm-panel { width: 100%; max-height: 90dvh; }
  .preview-panel { width: calc(100vw - 16px); max-height: 92dvh; }
  .modal-backdrop { padding: 8px; }
  .settings-actions .ta-btn, .create-actions .ta-btn, .confirm-actions .ta-btn, .form-actions .ta-btn { min-height: 44px; }
}
@container lesson-catalog (max-width: 719px) {
  .lesson-columns { display: none; }
  .lesson-row { min-width: 0; grid-template-columns: auto minmax(0, 1fr); gap: 4px 10px; padding: 8px; }
  .lesson-index { grid-column: 1; grid-row: 1; }
  .lesson-title { grid-column: 2; grid-row: 1; min-height: 44px; }
  .lesson-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; grid-column: 1 / -1; }
  .lesson-actions { grid-column: 1 / -1; flex-wrap: wrap; justify-content: flex-start; }
  .lesson-actions .row-action, .lesson-actions .row-edit, .lesson-actions :deep(.ta-icon-button) { min-height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .catalog-page * { transition-duration: .01ms !important; animation-duration: .01ms !important; }
}
</style>
