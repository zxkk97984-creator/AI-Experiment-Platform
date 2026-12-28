<script setup>
// 普通实验编辑页：实验任务描述 / 提交要求 两个输入框。
// 后端无独立字段 → 按 `# 实验任务 / # 提交要求` 标题拼接为 markdown 存 content，学生端渲染天然兼容。
import { computed, onMounted, ref } from 'vue'
import { marked } from 'marked'
import AppIcon from '../../components/ui/AppIcon.vue'
import ConfirmDialog from '../../components/ui/ConfirmDialog.vue'
import SafeHtml from '../../components/common/SafeHtml.vue'
import { useLessonEditor } from '../../composables/useLessonEditor.js'
import { sanitizeHtml } from '../../utils/sanitize.js'

const props = defineProps({
  initialLesson: { type: Object, default: null },
  courseId: { type: [String, Number], required: true },
  lessonId: { type: [String, Number], required: true },
  backPath: { type: [String, Object], required: true },
})

const title = ref('')
const task = ref('')
const submission = ref('')
const mode = ref('edit') // edit | preview
const snapshot = ref(null)

function readForm() {
  return { title: title.value, task: task.value, submission: submission.value }
}

function isDirty() {
  if (!snapshot.value) return false
  return title.value !== snapshot.value.title
    || task.value !== snapshot.value.task
    || submission.value !== snapshot.value.submission
}

const {
  lesson, loading, loadError, saving, publishing, saveState, showLeaveDialog,
  load, save, publish, goBack, onConfirmLeave, onCancelLeave,
} = useLessonEditor({
  courseId: props.courseId,
  lessonId: props.lessonId,
  backPath: props.backPath,
  isDirty,
  buildPayload: () => ({
    title: title.value.trim(),
    content: buildContent(),
  }),
})

/**
 * 解析历史 content：仅精确匹配 `# 实验任务` / `# 提交要求` 标题行切分；
 * 无标题头的老数据全文归"实验任务描述"。
 */
function splitContent(src = '') {
  const lines = src.split('\n')
  let taskTitleLine = -1
  let subTitleLine = -1
  lines.forEach((line, i) => {
    if (/^#\s*实验任务\s*$/.test(line)) taskTitleLine = i
    if (/^#\s*提交要求\s*$/.test(line)) subTitleLine = i
  })
  // 老数据：无任何标题头 → 全文进任务框
  if (taskTitleLine === -1 && subTitleLine === -1) {
    return { task: src.trim(), submission: '' }
  }
  // 标题行之间为对应内容；标题行本身与后续空白剔除
  const section = (from, to) => lines.slice(from, to === -1 ? undefined : to).join('\n').trim()
  let taskContent = ''
  let subContent = ''
  if (taskTitleLine !== -1) {
    taskContent = section(taskTitleLine + 1, subTitleLine > taskTitleLine ? subTitleLine : -1)
  }
  if (subTitleLine !== -1) {
    subContent = section(subTitleLine + 1, -1)
  }
  // 只有"提交要求"标题：标题前内容归任务框
  if (taskTitleLine === -1 && subTitleLine !== -1) {
    taskContent = lines.slice(0, subTitleLine).join('\n').trim()
  }
  return { task: taskContent, submission: subContent }
}

/** 保存拼接格式（学生端按 markdown 渲染） */
function buildContent() {
  return `# 实验任务\n\n${task.value.trim()}\n\n# 提交要求\n\n${submission.value.trim()}`
}

async function initForm() {
  await load(props.initialLesson)
  if (lesson.value) {
    title.value = lesson.value.title || ''
    const split = splitContent(lesson.value.content ?? '')
    task.value = split.task
    submission.value = split.submission
    snapshot.value = readForm()
  }
}
onMounted(initForm)

async function submit(status) {
  if (!canSave.value) return
  const sent = readForm()
  const ok = status ? await publish(status) : await save()
  if (ok) snapshot.value = sent
}

const previewHtml = computed(() => {
  const raw = marked.parse(buildContent(), { async: false })
  return sanitizeHtml(typeof raw === 'string' ? raw : '')
})

const totalChars = computed(() => task.value.length + submission.value.length)
const canSave = computed(() => !!lesson.value && !saving.value && !publishing.value && title.value.trim().length > 0)

// 发布状态判断：兼容后端旧字段 published 布尔值（与 ChapterManageView 一致）
const isPublished = computed(() =>
  lesson.value?.status === 'published' || lesson.value?.published === true
)
</script>

<template>
  <div class="editor-page ta-lesson-editor">
    <header class="editor-header lesson-head">
      <div class="lesson-head-info">
        <button class="back-btn" type="button" @click="goBack">
          <AppIcon name="back" :size="15" />返回课时列表
        </button>
        <h1 class="lesson-title-heading">
          <input v-model="title" class="title-input" placeholder="课时标题" aria-label="课时标题" />
        </h1>
        <p class="lesson-meta">
          <em class="type-badge">普通实验</em>
          <span class="meta-sep" aria-hidden="true">/</span>
          <span class="save-state" :class="{ dirty: isDirty() }" aria-live="polite">{{ saveState }}</span>
          <span class="meta-sep" aria-hidden="true">/</span>
          <span class="meta-count">{{ totalChars }} 字</span>
        </p>
      </div>
      <div class="lesson-head-actions">
        <button class="save-btn ta-btn" type="button" :disabled="!canSave" @click="submit()">保存草稿</button>
        <button
          v-if="lesson"
          class="publish-btn ta-btn ta-btn-primary"
          type="button"
          :disabled="!canSave"
          @click="submit(isPublished ? 'draft' : 'published')"
        >{{ isPublished ? '转为草稿' : '发布课时' }}</button>
      </div>
    </header>

    <nav class="type-tabs ta-tabs" aria-label="课时类型">
      <span class="type-tab is-disabled" title="当前课时类型为普通实验，创建后不可切换">讲义</span>
      <span class="type-tab is-disabled" title="当前课时类型为普通实验，创建后不可切换">视频</span>
      <span class="type-tab is-disabled" title="当前课时类型为普通实验，创建后不可切换">Notebook实验</span>
      <span class="type-tab is-active" aria-current="page">普通实验</span>
      <span class="type-tab is-disabled" title="课时设置在课程目录与课程设置中维护">课时设置</span>
    </nav>

    <div v-if="loading" class="editor-body">
      <div v-for="i in 4" :key="i" class="skeleton skeleton-line"></div>
    </div>

    <!-- 加载失败 / 课时不存在 -->
    <div v-else-if="loadError" class="error-card">
      <h2>{{ loadError }}</h2>
      <p>请返回课时列表确认该课时仍然存在。</p>
      <button class="ta-btn ta-btn-primary" type="button" @click="goBack">返回</button>
    </div>

    <div v-else class="editor-body">
      <div class="mode-switch mode-tabs" role="tablist" aria-label="编辑/预览切换">
        <button type="button" class="tab" role="tab" :aria-selected="mode === 'edit'" :class="{ active: mode === 'edit' }" @click="mode = 'edit'"><AppIcon name="edit" :size="14" />编辑</button>
        <button type="button" class="tab" role="tab" :aria-selected="mode === 'preview'" :class="{ active: mode === 'preview' }" @click="mode = 'preview'"><AppIcon name="eye" :size="14" />预览</button>
      </div>
      <div class="lesson-split" :class="`mode-${mode}`">
        <section class="editor-pane pane-edit" :class="{ 'is-mobile-hidden': mode === 'preview' }" aria-label="普通实验内容编辑">
          <div class="pane-head">
            <h2 class="pane-title">实验说明</h2>
            <span class="pane-hint">任务描述与提交要求 · 右侧实时预览</span>
          </div>
          <label class="field-label" for="experiment-task">实验任务描述</label>
          <textarea
            id="experiment-task"
            v-model="task"
            class="content-textarea"
            rows="8"
            placeholder="描述实验目标、步骤与要求…"
            aria-label="实验任务描述"
          ></textarea>
          <label class="field-label" for="experiment-submission">提交要求</label>
          <textarea
            id="experiment-submission"
            v-model="submission"
            class="content-textarea"
            rows="6"
            placeholder="说明提交内容与形式…"
            aria-label="提交要求"
          ></textarea>
          <p class="char-count">{{ totalChars }} 字</p>
        </section>
        <section class="preview-pane pane-preview" :class="{ 'is-mobile-hidden': mode === 'edit' }" aria-label="实时预览">
          <div class="pane-head">
            <h2 class="pane-title">实时预览</h2>
            <span class="pane-hint">随编辑同步更新</span>
          </div>
          <SafeHtml class="preview-body lesson-content" :html="previewHtml" />
        </section>
      </div>
    </div>

    <!-- 未保存离开确认（四页统一文案） -->
    <ConfirmDialog
      v-if="showLeaveDialog"
      title="有未保存的修改"
      message="确定离开吗？未保存的内容将丢失。"
      confirm-text="离开"
      cancel-text="取消"
      @confirm="onConfirmLeave"
      @cancel="onCancelLeave"
    />
  </div>
</template>

<style scoped>
/* A01 普通实验编辑：H1 衬线页头、类型页签、左编辑右实时预览。 */
.editor-page { max-width: none; margin: 0; padding: 0 0 48px; color: #222a29; font-family: "Noto Sans SC", "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; }
.editor-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin: 0; padding: 0 0 4px; border: 0; background: transparent; }
.lesson-head-info { flex: 1; min-width: 0; }
.back-btn { display: inline-flex; align-items: center; gap: 5px; padding: 2px 0; border: 0; background: transparent; color: #136548; font-family: inherit; font-size: 13px; font-weight: 500; line-height: 1.4; cursor: pointer; }
.back-btn:hover { color: #0e5239; text-decoration: underline; }
.lesson-title-heading { margin: 8px 0 0; padding: 0; color: #202827; font-family: Georgia, "Noto Serif SC", "Source Han Serif SC", "Songti SC", SimSun, serif; font-size: 32px; font-weight: 600; line-height: 1.25; letter-spacing: -0.015em; }
.title-input { display: block; width: 100%; min-width: 0; margin: 0; padding: 0; border: 0; outline: none; background: transparent; color: #202827; font: inherit; letter-spacing: inherit; }
.title-input::placeholder { color: #9aa39f; }
.title-input:focus-visible { outline: none; box-shadow: 0 2px 0 #136548; }
.lesson-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; margin: 10px 0 0; color: #66706c; font-size: 13px; line-height: 1.6; }
.meta-sep { color: #a2aaa6; }
.type-badge { flex: none; padding: 2px 8px; border: 1px solid #d9e5dc; border-radius: 3px; background: #eef4ef; color: #136548; font-size: 12px; font-style: normal; font-weight: 500; white-space: nowrap; }
.save-state { color: #66706c; white-space: nowrap; }
.save-state.dirty { color: #9a5a16; font-weight: 500; }
.meta-count { color: #8a938f; }
.lesson-head-actions { display: flex; align-items: center; gap: 10px; flex: none; padding-top: 24px; }
.ta-btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 37px; padding: 0 16px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #222a29; font-family: inherit; font-size: 14px; font-weight: 500; line-height: 1.2; white-space: nowrap; cursor: pointer; }
.ta-btn:hover:not(:disabled) { border-color: #8f9e96; background: #f8f9f6; }
.ta-btn-primary { border-color: #136548; background: #136548; color: #fff; }
.ta-btn-primary:hover:not(:disabled) { border-color: #0e5239; background: #0e5239; }
.ta-btn:disabled { opacity: .48; cursor: not-allowed; }

.type-tabs { display: flex; align-items: center; gap: 30px; margin-top: 20px; border-bottom: 1px solid #cfd5cf; overflow-x: auto; }
.type-tab { position: relative; display: inline-flex; align-items: center; min-height: 44px; padding: 0 1px; color: #66706c; font-size: 15px; white-space: nowrap; }
.type-tab.is-active { color: #136548; font-weight: 600; }
.type-tab.is-active::after { content: ""; position: absolute; left: 0; right: 0; bottom: -1px; height: 3px; background: #136548; }
.type-tab.is-disabled { color: #7c8883; }

.editor-body { min-height: 260px; margin-top: 18px; }
.skeleton-line { height: 18px; margin-bottom: 14px; border-radius: 3px; background: #eef0ec; }
.mode-switch.mode-tabs { display: none; align-items: center; gap: 6px; margin-bottom: 12px; }
.mode-tabs .tab { display: inline-flex; align-items: center; gap: 5px; min-height: 34px; padding: 0 12px; border: 1px solid #cfd5cf; border-radius: 4px; background: #fff; color: #34413e; font-family: inherit; font-size: 13px; cursor: pointer; }
.mode-tabs .tab.active { border-color: #136548; background: #e1ebe3; color: #136548; font-weight: 500; }

.lesson-split { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); align-items: start; }
.pane-edit { min-width: 0; padding-right: 30px; }
.pane-preview { min-width: 0; min-height: 480px; padding-left: 32px; border-left: 1px solid #e1e4df; }
.pane-head { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
.pane-title { margin: 0; color: #202827; font-family: Georgia, "Noto Serif SC", "SimSun", serif; font-size: 21px; font-weight: 600; line-height: 1.4; }
.pane-hint { color: #8a938f; font-size: 12px; white-space: nowrap; }
.field-label { display: block; margin: 0 0 7px; color: #222a29; font-size: 13px; font-weight: 500; }
.content-textarea { display: block; width: 100%; min-height: 168px; margin-bottom: 18px; padding: 16px 18px; border: 1px solid #cfd5cf; border-radius: 4px; background: #f8f8f5; color: #222a29; font-family: "JetBrains Mono", Consolas, "SFMono-Regular", monospace; font-size: 14px; line-height: 1.85; resize: vertical; }
.content-textarea:focus { outline: none; border-color: #136548; background: #fff; box-shadow: 0 0 0 3px rgb(19 101 72 / 10%); }
.char-count { margin: 8px 0 0; color: #8a938f; font-size: 12px; text-align: right; }

/* 预览渲染（实时同步） */
.preview-body { max-width: none; margin: 0; padding: 2px 0 24px; color: #222a29; font-size: 15px; line-height: 1.85; overflow-wrap: anywhere; }
.preview-body :deep(p) { margin: 0 0 12px; }
.preview-body :deep(h1), .preview-body :deep(h2), .preview-body :deep(h3) { margin: 22px 0 10px; color: #202827; font-family: Georgia, "Noto Serif SC", "Source Han Serif SC", "SimSun", serif; font-weight: 600; line-height: 1.4; }
.preview-body :deep(h1) { font-size: 26px; }
.preview-body :deep(h2) { font-size: 22px; }
.preview-body :deep(h3) { font-size: 18px; }
.preview-body :deep(pre) { overflow-x: auto; margin: 0 0 14px; padding: 14px 16px; border: 1px solid #e1e4df; border-radius: 4px; background: #f8f8f5; font-family: "JetBrains Mono", Consolas, monospace; font-size: 13px; line-height: 1.8; }
.preview-body :deep(code) { padding: 1px 4px; border-radius: 3px; background: #f3f4f0; color: #222a29; font-family: "JetBrains Mono", Consolas, monospace; font-size: .92em; }
.preview-body :deep(pre code) { padding: 0; background: transparent; font-size: inherit; }
.preview-body :deep(a) { color: #136548; }
.preview-body :deep(ul), .preview-body :deep(ol) { margin: 0 0 12px; padding-left: 22px; }
.preview-body :deep(blockquote) { margin: 0 0 12px; padding: 10px 14px; border-left: 3px solid #b9c7bd; background: #f7f7f3; color: #4f5d58; }

.error-card { max-width: 640px; margin: 36px auto; padding: 36px 24px; border: 1px solid #e1e4df; border-radius: 4px; background: #fff; text-align: center; }
.error-card h2 { margin: 0 0 10px; color: #202827; font: 600 22px/1.35 Georgia, "Noto Serif SC", "SimSun", serif; }
.error-card p { margin: 0 0 18px; color: #66706c; font-size: 14px; }

@media (max-width: 1080px) {
  .editor-header { flex-wrap: wrap; }
  .lesson-head-actions { padding-top: 0; }
  .mode-switch.mode-tabs { display: flex; }
  .lesson-split { grid-template-columns: minmax(0, 1fr); }
  .pane-edit { padding-right: 0; }
  .pane-preview { min-height: 0; margin-top: 18px; padding: 18px 0 0; border-left: 0; border-top: 1px solid #e1e4df; }
  .pane-edit.is-mobile-hidden, .pane-preview.is-mobile-hidden { display: none; }
}
@media (max-width: 720px) {
  .lesson-title-heading { font-size: 26px; }
  .ta-btn { min-height: 44px; }
  .type-tabs { gap: 22px; }
  .lesson-head-actions { width: 100%; }
  .lesson-head-actions .ta-btn-primary { flex: 1; }
  .pane-hint { display: none; }
}
</style>
