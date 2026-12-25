<script setup>
// 课时编辑分派壳：加载课时 → 按 content_type 渲染对应编辑器。
// URL 唯一（/teacher/courses/:courseId/lessons/:lessonId/edit），刷新可恢复，不复制四份路由表。
// 已绑定课时以最新的 template_id 为准，刚创建的课时可从 query.template 恢复。
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppLayout from '../../components/layout/AppLayout.vue'
import AppIcon from '../../components/ui/AppIcon.vue'
import CourseFormModal from '../../components/teacher/CourseFormModal.vue'
import StudioEditor from '../../components/notebook/StudioEditor.vue'
import EnvironmentProfilePicker from '../../components/common/EnvironmentProfilePicker.vue'
import LessonMarkdownEditor from './LessonMarkdownEditor.vue'
import LessonExperimentEditor from './LessonExperimentEditor.vue'
import LessonVideoEditor from './LessonVideoEditor.vue'
import { coursesAPI } from '../../api/courses.js'
import { studioAPI } from '../../api/studio.js'
import { useAppStore } from '../../stores/app.js'

const route = useRoute()
const router = useRouter()
const app = useAppStore()

const courseId = computed(() => route.params.courseId || route.params.id)
const lessonId = computed(() => route.params.lessonId)
const rolePrefix = computed(() => (route.path?.startsWith('/admin') ? '/admin' : '/teacher'))
const managePath = computed(() => `${rolePrefix.value}/courses/${courseId.value}/manage`)

const loading = ref(true)
const loadError = ref('')
const readOnlyDenied = ref(false)
const courseOwnerName = ref('')
const lesson = ref(null)
const catalogChapters = ref([])
const showCatalog = computed(() => !loading.value && !loadError.value && !readOnlyDenied.value && catalogChapters.value.length > 0)

function contentTypeLabel(type) {
  return { markdown: '讲义', notebook: 'Notebook实验', experiment: '普通实验', video: '视频' }[type] || '讲义'
}

/**
 * A01 课程目录：一次分页读取当前课程章节与课时，同时用于定位当前课时。
 * 保留原 findCourseLesson 的分页与失败语义（找不到＝不存在，读取异常＝加载失败）。
 */
async function fetchCourseCatalog(id) {
  let page = 1
  let pageSize = 100
  const collected = []
  for (;;) {
    const { data } = await coursesAPI.getChapters(id, { page, page_size: pageSize })
    if (Array.isArray(data)) {
      collected.push(...data)
      break
    }
    const items = data?.items || []
    collected.push(...items)
    const total = Number(data?.total)
    if (!items.length || !Number.isFinite(total)) break
    pageSize = Math.max(1, Number(data?.page_size) || items.length)
    if (page * pageSize >= total) break
    page += 1
  }
  return collected
}

function openLesson(item) {
  if (!item || String(item.id) === String(lessonId.value)) return
  router.push(`${rolePrefix.value}/courses/${courseId.value}/lessons/${item.id}/edit`)
}

// notebook 模板解析：resolvingTemplate 解析中；templateId 命中；noTemplate 首次初始化
const resolvingTemplate = ref(false)
const templateId = ref(null)
const noTemplate = ref(false)
const creatingTemplate = ref(false)

// ── 首次进入的环境选择（避免静默创建错误环境） ──────────────────
const fallbackEnvOptions = ref([])
const fallbackEnvId = ref(null)
const fallbackPolicy = ref('unrestricted')
const fallbackAllowedImports = ref([])

function onFallbackEnvLoaded(options) {
  fallbackEnvOptions.value = options
  if (options.length && !fallbackEnvId.value) {
    fallbackEnvId.value = options[0].environment_version_id
  }
}

const selectedFallbackEnv = computed(
  () => fallbackEnvOptions.value.find((o) => o.environment_version_id === fallbackEnvId.value) || null,
)
const fallbackImportCandidates = computed(() => {
  if (!selectedFallbackEnv.value) return []
  const seen = new Set()
  const names = []
  for (const p of selectedFallbackEnv.value.packages || []) {
    for (const name of p.import_names || []) {
      if (!seen.has(name)) { seen.add(name); names.push(name) }
    }
  }
  return names
})
const fallbackMismatch = computed(() => {
  if (fallbackPolicy.value !== 'restricted' || fallbackAllowedImports.value.length === 0) return ''
  const installed = new Set(fallbackImportCandidates.value)
  const missing = fallbackAllowedImports.value.filter((name) => !installed.has(name))
  return missing.length ? `注意：${missing.join('、')} 未在当前环境安装` : ''
})

function toggleFallbackImport(name) {
  const idx = fallbackAllowedImports.value.indexOf(name)
  if (idx >= 0) fallbackAllowedImports.value.splice(idx, 1)
  else fallbackAllowedImports.value.push(name)
}

let lessonRequest = 0
async function loadLesson() {
  const request = ++lessonRequest
  const id = courseId.value
  loading.value = true
  loadError.value = ''
  readOnlyDenied.value = false
  courseOwnerName.value = ''
  lesson.value = null
  catalogChapters.value = []
  templateId.value = null
  noTemplate.value = false
  try {
    const [courseCheck, chapters] = await Promise.all([
      coursesAPI.get(id),
      fetchCourseCatalog(id),
    ])
    if (request !== lessonRequest) return
    const courseData = courseCheck.data
    if (!courseData?.can_write || courseData.can_manage === false || courseData.read_only) {
      courseOwnerName.value = courseData?.teacher_name || '课程负责人'
      readOnlyDenied.value = true
      return
    }
    catalogChapters.value = chapters
    const found = chapters
      .flatMap(chapter => chapter.lessons || [])
      .find(item => String(item.id) === String(lessonId.value)) || null
    if (!found) {
      loadError.value = '课时不存在或已被删除'
      return
    }
    lesson.value = found
    if (found.content_type === 'notebook') {
      await resolveTemplate(found)
    }
  } catch (err) {
    if (request !== lessonRequest) return
    loadError.value = '课时加载失败，请稍后重试'
    console.error('[LessonEditView] 加载课时失败', err)
  } finally {
    if (request === lessonRequest) loading.value = false
  }
}

/** 旧链接的模板编号不能覆盖课时实际绑定。 */
function resolveTemplate(ls) {
  resolvingTemplate.value = true
  try {
    if (ls.template_id) {
      templateId.value = Number(ls.template_id)
      return
    }
    const queryId = route.query.template
    if (queryId && /^[1-9]\d*$/.test(String(queryId))) {
      templateId.value = Number(queryId)
      return
    }
    // 3. 历史孤立课时：首次进入时选择环境并自动完成初始化
    noTemplate.value = true
  } catch (err) {
    console.error('[LessonEditView] 解析模板失败', err)
  } finally {
    resolvingTemplate.value = false
  }
}

/** 首次初始化并进入 Studio（同路由 replace 追加 ?template，供刷新恢复） */
async function createTemplateAndEnter() {
  if (creatingTemplate.value || !lesson.value || !fallbackEnvId.value) return
  creatingTemplate.value = true
  try {
    const res = await studioAPI.createTemplate({
      name: lesson.value.title || '未命名实验',
      description: lesson.value.content || undefined,
      lesson_id: lesson.value.id,
      environment_version_id: fallbackEnvId.value,
      import_policy_mode: fallbackPolicy.value,
      allowed_imports: fallbackPolicy.value === 'restricted' ? [...fallbackAllowedImports.value] : [],
    })
    const template = res.data || res
    // 同路由 query 变化不会重新挂载组件，需同步更新本地状态立即进入 Studio；
    // replace 同步 URL 保证 F5 刷新后可直接恢复
    templateId.value = template.id
    noTemplate.value = false
    router.replace({ query: { ...route.query, template: template.id } })
  } catch (err) {
    app.showToast('进入 Studio 失败', 'error')
    console.error('[LessonEditView] 初始化 Notebook 失败', err)
  } finally {
    creatingTemplate.value = false
  }
}

function goBack() {
  router.push(managePath.value)
}

onMounted(loadLesson)
watch(() => [route.params?.courseId, route.params?.lessonId], ([nextCourse, nextLesson], [prevCourse, prevLesson]) => {
  if (String(nextCourse) === String(prevCourse) && String(nextLesson) === String(prevLesson)) return
  loadLesson()
})
</script>

<template>
  <AppLayout content-mode="workspace" hide-sidebar>
    <div class="lesson-edit-page">
      <div class="lesson-studio-layout" :class="{ 'no-catalog': !showCatalog }">
        <aside v-if="showCatalog" class="lesson-catalog" aria-label="课程目录">
          <div class="catalog-head">
            <strong>课程目录</strong>
            <AppIcon name="chevron-down" :size="16" />
          </div>
          <nav class="catalog-tree" aria-label="章节课时目录">
            <div v-for="(chapter, chapterIndex) in catalogChapters" :key="chapter.id" class="catalog-chapter">
              <p class="catalog-chapter-no">第 {{ chapterIndex + 1 }} 章</p>
              <p class="catalog-chapter-title">{{ chapter.title || '未命名章节' }}</p>
              <ul v-if="chapter.lessons?.length" class="catalog-lessons">
                <li v-for="item in chapter.lessons" :key="item.id">
                  <button
                    type="button"
                    class="catalog-lesson"
                    :class="{ 'is-active': String(item.id) === String(lessonId) }"
                    :aria-current="String(item.id) === String(lessonId) ? 'page' : undefined"
                    @click="openLesson(item)"
                  >
                    <span class="catalog-lesson-title">{{ item.title || '未命名课时' }}</span>
                    <span class="catalog-lesson-type">{{ contentTypeLabel(item.content_type) }}</span>
                  </button>
                </li>
              </ul>
              <p v-else class="catalog-chapter-empty">本章节暂无课时</p>
            </div>
          </nav>
          <button type="button" class="catalog-back" @click="goBack"><AppIcon name="back" :size="14" />返回课程章节课时</button>
        </aside>

        <section class="lesson-stage">
          <!-- 加载骨架屏 -->
          <div v-if="loading" class="loading-card">
            <div v-for="i in 4" :key="i" class="skeleton skeleton-line"></div>
          </div>

          <!-- 无权编辑共享课程课时 -->
          <div v-else-if="readOnlyDenied" class="error-card" role="status">
            <h2>当前课时为只读</h2>
            <p>该课程由 {{ courseOwnerName }} 维护，你无权编辑共享课程内容；请返回课程目录使用只读预览。</p>
            <button class="ta-btn ta-btn-primary" type="button" @click="goBack">返回课程目录</button>
          </div>

          <!-- 加载失败 / 课时不存在 -->
          <div v-else-if="loadError" class="error-card">
            <h2>{{ loadError }}</h2>
            <p>请返回课时列表确认该课时仍然存在。</p>
            <button class="ta-btn ta-btn-primary" type="button" @click="goBack">返回</button>
          </div>

          <!-- notebook 模板解析中 -->
          <div v-else-if="resolvingTemplate" class="loading-card">
            <div v-for="i in 3" :key="i" class="skeleton skeleton-line"></div>
          </div>

          <!-- 历史 Notebook 首次进入：在当前页面弹窗选择环境并自动初始化 -->
          <CourseFormModal
            v-else-if="noTemplate"
            title="首次进入 Notebook"
            description="请选择运行环境，完成后即可进入 Studio。"
            title-id="notebook-setup-title"
            body-class="notebook-setup-body"
            :busy="creatingTemplate"
            @close="goBack"
            @submit="createTemplateAndEnter"
          >
            <div class="fallback-env">
              <EnvironmentProfilePicker
                v-model="fallbackEnvId"
                show-memory
                label="运行环境"
                @loaded="onFallbackEnvLoaded"
              />
              <p v-if="!fallbackEnvOptions.length" class="fallback-hint env-warn">暂无可用环境，请联系管理员</p>
              <div class="fallback-field">
                <label class="fallback-field-label" for="fallback-import-policy">导入规则</label>
                <DsSelect id="fallback-import-policy" v-model="fallbackPolicy" class="fallback-select">
                  <option value="unrestricted">不限制</option>
                  <option value="restricted">限定白名单</option>
                </DsSelect>
              </div>
              <div v-if="fallbackPolicy === 'restricted'" class="fallback-chips">
                <label v-for="name in fallbackImportCandidates" :key="name" class="fallback-chip">
                  <input type="checkbox" :checked="fallbackAllowedImports.includes(name)" @change="toggleFallbackImport(name)" />
                  {{ name }}
                </label>
                <p v-if="!fallbackImportCandidates.length" class="fallback-hint">当前环境未提供教学库，可留空白名单</p>
              </div>
              <p v-if="fallbackMismatch" class="fallback-hint env-warn">{{ fallbackMismatch }}</p>
            </div>
            <template #actions>
              <button class="btn btn-ghost" type="button" :disabled="creatingTemplate" @click="goBack">取消</button>
              <button class="btn btn-primary" type="submit" :disabled="creatingTemplate || !fallbackEnvId">
                <AppIcon name="arrow-right" :size="16" /> 进入 Studio
              </button>
            </template>
          </CourseFormModal>

          <!-- 分派：四类编辑器（按课时键隔离草稿与本地状态） -->
          <LessonMarkdownEditor
            v-else-if="lesson?.content_type === 'markdown'"
            :key="`md-${lessonId}`"
            :course-id="courseId"
            :lesson-id="lessonId"
            :initial-lesson="lesson"
            :back-path="managePath"
          />
          <LessonExperimentEditor
            v-else-if="lesson?.content_type === 'experiment'"
            :key="`exp-${lessonId}`"
            :course-id="courseId"
            :lesson-id="lessonId"
            :initial-lesson="lesson"
            :back-path="managePath"
          />
          <LessonVideoEditor
            v-else-if="lesson?.content_type === 'video'"
            :key="`video-${lessonId}`"
            :course-id="courseId"
            :lesson-id="lessonId"
            :initial-lesson="lesson"
            :back-path="managePath"
          />
          <StudioEditor
            v-else-if="lesson?.content_type === 'notebook' && templateId"
            :key="`studio-${lessonId}-${templateId}`"
            :template-id="templateId"
            :lesson-title="lesson?.title || ''"
            :back-to="managePath"
          />
        </section>
      </div>
    </div>
  </AppLayout>
</template>

<style scoped>
/* A01 课时编辑外框：左侧课程目录 + 右侧编辑/实时预览舞台。 */
.lesson-edit-page { min-height: 0; background: transparent; color: #222a29; font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.lesson-studio-layout { display: grid; grid-template-columns: 236px minmax(0, 1fr); gap: 34px; align-items: start; }
.lesson-studio-layout.no-catalog { grid-template-columns: minmax(0, 1fr); }

.lesson-catalog { position: sticky; top: 88px; max-height: calc(100dvh - 120px); overflow-y: auto; padding: 18px 14px 18px; border: 1px solid #e8ebe5; border-radius: 3px; background: #f7f7f3; }
.catalog-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 2px 6px 14px; color: #202827; font-size: 16px; }
.catalog-head strong { font-weight: 600; }
.catalog-tree { display: flex; flex-direction: column; gap: 18px; }
.catalog-chapter-no { margin: 0; padding: 0 8px; color: #8a938f; font-size: 12px; letter-spacing: .04em; }
.catalog-chapter-title { margin: 4px 0 8px; padding: 0 8px; color: #37433f; font-size: 13px; font-weight: 500; line-height: 1.5; overflow-wrap: anywhere; }
.catalog-lessons { display: flex; flex-direction: column; gap: 3px; margin: 0; padding: 0; list-style: none; }
.catalog-lesson { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; width: 100%; padding: 9px 10px 9px 11px; border: 0; border-left: 3px solid transparent; border-radius: 0 4px 4px 0; background: transparent; color: #37433f; font-family: inherit; text-align: left; cursor: pointer; }
.catalog-lesson:hover { background: #eef0ec; color: #136548; }
.catalog-lesson.is-active { border-left-color: #136548; background: #e1ebe3; color: #136548; }
.catalog-lesson-title { min-width: 0; font-size: 14px; font-weight: 500; line-height: 1.5; overflow-wrap: anywhere; }
.catalog-lesson-type { flex: none; padding-top: 2px; color: #8a938f; font-size: 11px; white-space: nowrap; }
.catalog-lesson.is-active .catalog-lesson-type { color: #4d7665; }
.catalog-chapter-empty { margin: 2px 0 0; padding: 0 8px; color: #8a938f; font-size: 12px; }
.catalog-back { display: inline-flex; align-items: center; gap: 5px; margin: 18px 6px 0; padding: 6px 0; border: 0; background: transparent; color: #136548; font-family: inherit; font-size: 13px; font-weight: 500; cursor: pointer; }
.catalog-back:hover { text-decoration: underline; }

.lesson-stage { min-width: 0; }
.loading-card { padding: 8px 0 32px; }
.skeleton-line { height: 18px; margin-bottom: 14px; border-radius: 3px; background: #eef0ec; }
.error-card { max-width: 640px; margin: 36px auto; padding: 36px 24px; border: 1px solid #e1e4df; border-radius: 4px; background: #fff; text-align: center; }
.error-card h2 { margin: 0 0 10px; color: #202827; font: 600 22px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.error-card p { margin: 0 0 18px; color: #66706c; font-size: 14px; }
.error-card .ta-btn { display: inline-flex; align-items: center; min-height: 37px; padding: 0 16px; border: 1px solid #136548; border-radius: 4px; background: #136548; color: #fff; font-family: inherit; font-size: 14px; cursor: pointer; }

/* ── 历史 Notebook 首次进入环境选择（沿用原 CourseFormModal 字段与交互） ── */
.fallback-env { display: flex; flex-direction: column; gap: 12px; width: 100%; max-width: 420px; margin: 0 auto 20px; text-align: left; }
.fallback-field { display: flex; flex-direction: column; gap: 6px; color: var(--muted); font-size: 13px; font-weight: 600; line-height: var(--lh-body, 1.55); }
.fallback-field-label { display: block; padding-top: var(--space-1); color: inherit; font-size: inherit; font-weight: inherit; line-height: var(--lh-body, 1.55); }
.fallback-select { width: 100%; height: auto; min-height: 38px; padding: 8px 12px; border: 1px solid var(--border); border-radius: var(--radius-control, 7px); background: var(--surface); color: var(--fg); font-family: inherit; font-size: var(--text-sm, 13px); line-height: 1.4; }
.fallback-chips { display: flex; flex-wrap: wrap; gap: 8px; }
.fallback-chip { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border: 1px solid var(--border); border-radius: var(--radius-full); background: var(--surface-raised, var(--surface-subtle)); font-size: var(--text-sm, 13px); cursor: pointer; }
.fallback-chip input { margin: 0; }
.fallback-hint { margin: 0; color: var(--faint); font-size: var(--text-xs, 12px); }
.env-warn { color: var(--warning, var(--warning)); }

@media (max-width: 1080px) {
  .lesson-studio-layout { grid-template-columns: minmax(0, 1fr); gap: 18px; }
  .lesson-catalog { position: static; max-height: 230px; }
  .catalog-tree { gap: 12px; }
  .catalog-back { margin-top: 10px; }
}
@media (max-width: 720px) {
  .lesson-catalog { padding: 14px 10px; }
  .catalog-head { padding-bottom: 10px; }
  .error-card .ta-btn { min-height: 44px; }
}
</style>
